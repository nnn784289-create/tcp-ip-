import threading
import socket
import os
import json

BUFFER_SIZE = 4096
remote_addr = ('127.0.0.1', 6000)

nickname = input('請輸入你的遊戲暱稱：').strip()
while not nickname:
    nickname = input('暱稱不能為空，請重新輸入：').strip()

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.connect(remote_addr)
print(f'成功連線至伺服器 {sock.getpeername()}')

# 送出加入請求 (type=1)
msgdict = {
    "type": 1,
    "nickname": nickname
}
sock.sendall((json.dumps(msgdict, ensure_ascii=False) + '\n').encode('utf-8'))

f = sock.makefile(encoding='utf-8')
try:
    text = f.readline()
    if not text:
        raise ConnectionResetError
    msgdict = json.loads(text)
    if msgdict.get('type') == 2:
        print('成功進入遊戲大廳！等待其他玩家加入（滿 3 人自動開局）...')
    elif msgdict.get('type') == 99:
        print(f"無法進入：{msgdict.get('message')}")
        sock.close()
        os._exit(0)
    else:
        print('進入伺服器失敗！')
        sock.close()
        os._exit(0)
except (ConnectionAbortedError, ConnectionResetError, json.JSONDecodeError):
    print('伺服器斷線，結束程式！')
    sock.close()
    os._exit(0)


def send_message():
    while True:
        try:
            msgtext = input()
            if not msgtext.strip():
                continue
            msgdict = {
                "type": 3,
                "nickname": nickname,
                "message": msgtext.strip()
            }
            msgdata = (json.dumps(msgdict, ensure_ascii=False) + '\n').encode('utf-8')
            sock.sendall(msgdata)
        except (OSError, EOFError):
            break


def recv_message():
    while True:
        try:
            text = f.readline()
            if not text:
                print('\n[系統] 與伺服器斷開連線！')
                os._exit(0)
            msgdict = json.loads(text)
            msg_type = msgdict.get('type')
            if msg_type == 4:
                # 伺服器已收到輸入，不額外洗版
                pass
            elif msg_type == 5:
                print(f"[{msgdict['nickname']}] {msgdict['message']}")
            elif msg_type == 6:
                remaining = msgdict.get('remaining', '')
                print(f"[倒數 {remaining}s] {msgdict['message']}")
        except (ConnectionAbortedError, ConnectionResetError, json.JSONDecodeError):
            print('\n[系統] 伺服器連線異常，結束程式！')
            os._exit(0)


thread_client = threading.Thread(target=send_message, daemon=True)
thread_server = threading.Thread(target=recv_message, daemon=True)
thread_client.start()
thread_server.start()

thread_server.join()
