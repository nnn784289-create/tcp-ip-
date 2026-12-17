import socket
import threading
import json
import random

BUFFER_SIZE = 4096
bind_ip = '0.0.0.0'
bind_port = 6000
MAX_PLAYERS = 3
TURN_TIMEOUT = 30  # 每回合回答上限（秒）
COUNTDOWN_MARKS = (10, 5, 3, 2, 1)  # 剩餘幾秒時廣播倒數提醒

client_list = []
list_lock = threading.Lock()

# 遊戲狀態變數
game_started = False
secret_answer = ""
current_turn_idx = 0
turn_token = 0
turn_timers = []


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
    """廣播 JSON 訊息給所有在線玩家（呼叫前建議已取得 list_lock）"""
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


def cancel_turn_timer_locked():
    """取消目前進行中的所有回合計時器並使舊計時器失效（呼叫前需取得 list_lock）"""
    global turn_token, turn_timers
    turn_token += 1
    for t in turn_timers:
        t.cancel()
    turn_timers = []


def handle_countdown_tick(expected_token, remaining_sec):
    """廣播剩餘秒數倒數提醒"""
    with list_lock:
        if not game_started or expected_token != turn_token or not client_list:
            return
        current_player = client_list[current_turn_idx]['nickname']
        broadcast({
            "type": 6,
            "nickname": current_player,
            "remaining": remaining_sec,
            "message": f"【{current_player}】 回合剩餘 {remaining_sec} 秒..."
        })


def handle_turn_timeout(expected_token):
    """當玩家回答超過 TURN_TIMEOUT 秒時執行"""
    global current_turn_idx
    with list_lock:
        if not game_started or expected_token != turn_token or not client_list:
            return

        timed_out_player = client_list[current_turn_idx]['nickname']
        current_turn_idx = (current_turn_idx + 1) % len(client_list)
        next_player = client_list[current_turn_idx]['nickname']

        print(f'[系統] 【{timed_out_player}】 回答逾時（{TURN_TIMEOUT} 秒），跳至 【{next_player}】')
        broadcast({
            "type": 5,
            "nickname": "系統",
            "message": f"【{timed_out_player}】 回答超過 {TURN_TIMEOUT} 秒未作答，自動跳下一位！"
        })
        start_turn_locked(announce=True)


def schedule_timer_locked(delay_sec, callback, *args):
    """建立並啟動 daemon 計時器，納入 turn_timers 統一管理（呼叫前需取得 list_lock）"""
    if delay_sec <= 0:
        return
    timer = threading.Timer(delay_sec, callback, args=args)
    timer.daemon = True
    turn_timers.append(timer)
    timer.start()


def start_turn_locked(announce=True):
    """啟動當前玩家的回合、倒數提醒與 30 秒逾時計時器（呼叫前需取得 list_lock）"""
    cancel_turn_timer_locked()

    if not game_started or not client_list:
        return

    current_player = client_list[current_turn_idx]['nickname']
    if announce:
        broadcast({
            "type": 5,
            "nickname": "系統",
            "message": f"現在輪到 【{current_player}】 猜數字（限 {TURN_TIMEOUT} 秒內輸入4位不重複數字）："
        })

    token_snapshot = turn_token

    # 排程剩餘秒數倒數提醒
    for mark in COUNTDOWN_MARKS:
        if 0 < mark < TURN_TIMEOUT:
            delay = TURN_TIMEOUT - mark
            schedule_timer_locked(delay, handle_countdown_tick, token_snapshot, mark)

    # 排程回合逾時跳位
    schedule_timer_locked(TURN_TIMEOUT, handle_turn_timeout, token_snapshot)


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
        "message": f"人數已達 {MAX_PLAYERS} 人，遊戲開始！玩家順序：{' -> '.join(players_name)}（每人每回合限 {TURN_TIMEOUT} 秒）"
    })
    start_turn_locked(announce=True)


def remove_client(sock_to_remove, nickname, sockname):
    global game_started, secret_answer, current_turn_idx
    with list_lock:
        removed_idx = None
        for idx, client in enumerate(client_list):
            if client['socket'] == sock_to_remove:
                removed_idx = idx
                client_list.pop(idx)
                break

        if nickname:
            print(f'{nickname} at {sockname} 已離線')
            broadcast({
                "type": 5,
                "nickname": "系統",
                "message": f"玩家 【{nickname}】 已離開遊戲。目前人數：{len(client_list)}/{MAX_PLAYERS}"
            })

        # 若遊戲進行中有人離開導致不足 3 人，停止計時並重置遊戲狀態
        if game_started and len(client_list) < MAX_PLAYERS:
            cancel_turn_timer_locked()
            game_started = False
            secret_answer = ""
            current_turn_idx = 0
            broadcast({
                "type": 5,
                "nickname": "系統",
                "message": f"人數不足 {MAX_PLAYERS} 人，遊戲已暫停並重置，等待新玩家加入..."
            })
        elif game_started and removed_idx is not None and client_list:
            if removed_idx < current_turn_idx:
                current_turn_idx -= 1
            elif removed_idx == current_turn_idx:
                current_turn_idx %= len(client_list)
            start_turn_locked(announce=True)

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

                    # 合法作答：先取消本回合所有計時器
                    cancel_turn_timer_locked()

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
                            "message": "下一局新遊戲即將開始..."
                        })
                        # 重新產生謎底並開啟新局
                        secret_answer = generate_answer()
                        current_turn_idx = 0
                        print(f'[系統] 新的一局開始！謎底為: {secret_answer}')
                        broadcast({
                            "type": 5,
                            "nickname": "系統",
                            "message": f"--- 新局開始！輪到 【{client_list[current_turn_idx]['nickname']}】 猜數字（限 {TURN_TIMEOUT} 秒） ---"
                        })
                        start_turn_locked(announce=False)
                    else:
                        # 換下一位玩家並啟動新計時器
                        current_turn_idx = (current_turn_idx + 1) % len(client_list)
                        start_turn_locked(announce=True)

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
