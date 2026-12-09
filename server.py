import socket
import threading
import json
import random

BUFFER_SIZE = 4096
bind_ip = '0.0.0.0'
bind_port = 6000
MAX_PLAYERS = 3

client_list = []
list_lock = threading.Lock()

# 遊戲狀態變數
game_started = False
secret_answer = ""
current_turn_idx = 0


def generate_answer():
    """產生 4 位不重複的數字謎底"""
    digits = random.sample('0123456789', 4)
    return ''.join(digits)


def calculate_ab(secret, guess):
    """計算幾A幾B"""
    a = sum(1 for s, g in zip(secret, guess) if s == g)
    b = sum(1 for g in guess if g in secret) - a
    return a, b


def is_valid_guess(guess):
    """檢查是否為 4 位不重複數字"""
    return len(guess) == 4 and guess.isdigit() and len(set(guess)) == 4


def broadcast(msg_dict, exclude_sock=None):
    """廣播 JSON 訊息給所有在線玩家"""
    data = (json.dumps(msg_dict, ensure_ascii=False) + '\n').encode('utf-8')
    for client in client_list:
        if client['socket'] != exclude_sock:
            try:
                client['socket'].sendall(data)
            except OSError:
                pass


def send_to_client(sock, msg_dict):
    """傳送 JSON 訊息給單一玩家"""
    try:
        data = (json.dumps(msg_dict, ensure_ascii=False) + '\n').encode('utf-8')
        sock.sendall(data)
    except OSError:
        pass


def start_new_game():
    """初始化並開始新遊戲（呼叫前需取得 list_lock）"""
    global game_started, secret_answer, current_turn_idx
    game_started = True
    secret_answer = generate_answer()
    current_turn_idx = 0
    print(f'[系統] 遊戲開始！謎底為: {secret_answer}')

    players_name = [c['nickname'] for c in client_list]
    broadcast({
        "type": 5,
        "nickname": "系統",
        "message": f"人數已達 {MAX_PLAYERS} 人，遊戲開始！玩家順序：{' -> '.join(players_name)}"
    })
    broadcast({
        "type": 5,
        "nickname": "系統",
        "message": f"現在輪到 【{client_list[current_turn_idx]['nickname']}】 猜數字（請輸入4位不重複數字）："
    })


def remove_client(sock_to_remove, nickname, sockname):
    global game_started, secret_answer, current_turn_idx
    with list_lock:
        for idx, client in enumerate(client_list):
            if client['socket'] == sock_to_remove:
                client_list.pop(idx)
                break

        if nickname:
            print(f'{nickname} at {sockname} 已離線')
            broadcast({
                "type": 5,
                "nickname": "系統",
                "message": f"玩家 【{nickname}】 已離開遊戲。目前人數：{len(client_list)}/{MAX_PLAYERS}"
            })

        # 若遊戲進行中有人離開導致不足 3 人，重置遊戲狀態
        if game_started and len(client_list) < MAX_PLAYERS:
            game_started = False
            secret_answer = ""
            current_turn_idx = 0
            broadcast({
                "type": 5,
                "nickname": "系統",
                "message": f"人數不足 {MAX_PLAYERS} 人，遊戲已暫停並重置，等待新玩家加入..."
            })

    try:
        sock_to_remove.close()
    except OSError:
        pass


def connection_thread(new_sock, sockname):
    global game_started, secret_answer, current_turn_idx
    nickname = ''
    f = new_sock.makefile(encoding='utf-8')
    try:
        while True:
            text = f.readline()
            if text == '':
                break

            print(f'The client at {sockname} says {text!r}')
            message = json.loads(text)
            msg_type = message.get('type')

            # type 1: 玩家請求加入
            if msg_type == 1:
                with list_lock:
                    if len(client_list) >= MAX_PLAYERS:
                        send_to_client(new_sock, {
                            "type": 99,
                            "message": "房間人數已滿（限3人），無法加入！"
                        })
                        break

                    nickname = message['nickname']
                    new_client = {
                        'nickname': nickname,
                        'socket': new_sock
                    }
                    client_list.append(new_client)
                    print('Enter Request:', new_client)

                    # 回傳進入成功 (type=2)
                    send_to_client(new_sock, {"type": 2})

                    # 廣播目前人數狀態
                    broadcast({
                        "type": 5,
                        "nickname": "系統",
                        "message": f"歡迎 【{nickname}】 加入！目前人數：{len(client_list)}/{MAX_PLAYERS}"
                    })

                    # 人數達到 3 人時啟動遊戲
                    if len(client_list) == MAX_PLAYERS and not game_started:
                        start_new_game()

            # type 3: 玩家送出猜測 / 訊息
            elif msg_type == 3:
                guess_text = message['message'].strip()

                with list_lock:
                    # 1. 檢查遊戲是否已開始
                    if not game_started:
                        send_to_client(new_sock, {
                            "type": 5,
                            "nickname": "系統",
                            "message": f"遊戲尚未開始，還差 {MAX_PLAYERS - len(client_list)} 人..."
                        })
                        continue

                    # 2. 檢查是否輪到該玩家
                    current_player = client_list[current_turn_idx]
                    if current_player['socket'] != new_sock:
                        send_to_client(new_sock, {
                            "type": 5,
                            "nickname": "系統",
                            "message": f"還沒輪到你喔！現在是 【{current_player['nickname']}】 的回合。"
                        })
                        continue

                    # 3. 檢查猜測格式是否合法
                    if not is_valid_guess(guess_text):
                        send_to_client(new_sock, {
                            "type": 5,
                            "nickname": "系統",
                            "message": "格式錯誤！請輸入「4位不重複的數字」（例如：1234）。"
                        })
                        continue

                    # 回傳收到確認 (type=4)
                    send_to_client(new_sock, {"type": 4})

                    # 4. 計算幾A幾B並廣播結果
                    a, b = calculate_ab(secret_answer, guess_text)
                    broadcast({
                        "type": 5,
                        "nickname": nickname,
                        "message": f"猜測 【{guess_text}】 ➔ 結果：{a}A{b}B"
                    })

                    # 5. 判斷是否猜中 (4A0B)
                    if a == 4:
                        broadcast({
                            "type": 5,
                            "nickname": "系統",
                            "message": f" 恭喜 【{nickname}】 猜中正確答案 {secret_answer}！獲得勝利！"
                        })
                        broadcast({
                            "type": 5,
                            "nickname": "系統",
                            "message": "3 秒後自動開啟下一局新遊戲..."
                        })
                        # 重新產生謎底並開啟新局
                        secret_answer = generate_answer()
                        current_turn_idx = 0
                        print(f'[系統] 新的一局開始！謎底為: {secret_answer}')
                        broadcast({
                            "type": 5,
                            "nickname": "系統",
                            "message": f"--- 新局開始！輪到 【{client_list[current_turn_idx]['nickname']}】 猜數字 ---"
                        })
                    else:
                        # 換下一位玩家
                        current_turn_idx = (current_turn_idx + 1) % len(client_list)
                        next_player = client_list[current_turn_idx]['nickname']
                        broadcast({
                            "type": 5,
                            "nickname": "系統",
                            "message": f"輪到 【{next_player}】 猜數字："
                        })

    except (ConnectionAbortedError, ConnectionResetError, json.JSONDecodeError):
        pass
    finally:
        remove_client(new_sock, nickname, sockname)


sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind((bind_ip, bind_port))
sock.listen(5)
print(f'Listening at {sock.getsockname()}')

while True:
    print('Waiting to accept a new connection')
    new_sock, sockname = sock.accept()
    print('We have accepted a connection from', sockname)
    thread_client = threading.Thread(
        target=connection_thread,
        args=(new_sock, sockname),
        daemon=True
    )
    thread_client.start()