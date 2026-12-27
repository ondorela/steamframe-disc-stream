"""VR コントローラーのスティックで早送り・巻き戻し、置いたら電源オフ (模型とビームが消える)。

入力は SteamVR (vrserver) が 127.0.0.1:27062 で配っている状態を読むだけで、他の操作は奪わない。
電源オフは SteamVR の電源メニューと同じ VRHTML.TurnOffVRController() を、ダッシュボードのデバッグ口
(127.0.0.1:8089、有効にする方法は README) から呼ぶ。どちらも非公式なので、使えなければ何もしない。
通信方法は Frametop (MIT License, Copyright (c) 2026 DeeJanuz) の input/vrws.py などを参考にした。
https://github.com/Frametop/frametop
"""
import base64
import json
import os
import select
import socket
import struct
import threading
import time
import urllib.request

VR, DASH = 27062, 8089
PUSH, RELEASE = 0.7, 0.35        # スティックを倒した / 戻したとみなす量
REPEAT_FIRST, REPEAT = 0.6, 0.3  # 倒し続けたときの間隔 (秒)
IDLE_OFF = 15                    # 触れなくなってから電源を切るまで (秒)


class WebSocket:
    """最小限の WebSocket クライアント (テキストのみ)"""

    def __init__(self, port, path="/", origin=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.buf, self.part = b"", b""
        head = [f"GET {path} HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket", "Connection: Upgrade",
                "Sec-WebSocket-Key: " + base64.b64encode(os.urandom(16)).decode(), "Sec-WebSocket-Version: 13"]
        if origin:
            head += [f"Origin: {origin}", f"Referer: {origin}/dashboard/controllerbinding.html"]
        try:
            self.sock.sendall(("\r\n".join(head) + "\r\n\r\n").encode())
            while b"\r\n\r\n" not in self.buf:
                self._more()
            head, self.buf = self.buf.split(b"\r\n\r\n", 1)
            if b" 101" not in head.split(b"\r\n")[0]:
                raise OSError("WebSocket refused")
        except BaseException:
            self.sock.close()
            raise

    def _more(self):
        data = self.sock.recv(65536)
        if not data:
            raise OSError("WebSocket closed")
        self.buf += data

    def _frame(self, op, data):
        n, mask = len(data), os.urandom(4)
        size = bytes([128 | n]) if n < 126 else bytes([254]) + struct.pack(">H", n)
        self.sock.sendall(bytes([128 | op]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send(self, text):
        self._frame(1, text.encode())

    def receive(self, timeout):
        """届いた文字列のリスト。timeout 秒待っても無ければ空"""
        out = self._parse()
        if not out and select.select([self.sock], [], [], timeout)[0]:
            self._more()
            out = self._parse()
        return out

    def _parse(self):
        out = []
        while len(self.buf) >= 2:
            op, n, at = self.buf[0], self.buf[1] & 127, 2
            if n > 125:
                at = 4 if n == 126 else 10
                if len(self.buf) < at:
                    break
                n = int.from_bytes(self.buf[2:at], "big")
            if len(self.buf) < at + n:
                break
            data, self.buf = self.buf[at:at + n], self.buf[at + n:]
            if op & 15 == 8:
                raise OSError("WebSocket closed")
            if op & 15 == 9:
                self._frame(10, data)
            elif op & 15 < 3:
                self.part += data
                if op & 128:
                    out.append(self.part.decode("utf-8", "replace"))
                    self.part = b""
        return out

    def close(self):
        self.sock.close()


def dashboard(expression):
    """SteamVR のダッシュボードで式を評価する"""
    with urllib.request.urlopen(f"http://127.0.0.1:{DASH}/json", timeout=3) as r:
        page = next((p for p in json.load(r) if p.get("title") == "systemui"), None)
    if not page:
        raise OSError("systemui not found")
    ws = WebSocket(DASH, "/" + page["webSocketDebuggerUrl"].split("/", 3)[3])
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expression, "returnByValue": True}}))
        end = time.monotonic() + 3
        while time.monotonic() < end:
            for m in map(json.loads, ws.receive(1)):
                if m.get("id") == 1:
                    if "error" in m or "exceptionDetails" in m["result"]:
                        raise OSError(f"dashboard: {str(m)[:200]}")
                    return m["result"]["result"].get("value")
        raise OSError("dashboard: no reply")
    finally:
        ws.close()


def controllers():
    """電源の入っているコントローラー。切れたものも一覧には残るので is_connected で見分ける"""
    origin = f"http://127.0.0.1:{VR}"
    req = urllib.request.Request(origin + "/input/getstate.json", headers={"Referer": origin + "/dashboard/controllerbinding.html"})
    with urllib.request.urlopen(req, timeout=3) as r:
        devices = json.load(r).get("devices", [])
    return {d["root_path"] for d in devices if d.get("controller_type") == "frame_controller" and d.get("root_path") and d.get("is_connected")}


class Stick:
    """左右に倒した回数を数える。上下のほうが大きいときは無視する。"""

    def __init__(self):
        self.x = self.y = 0.0
        self.side, self.next = 0, 0.0

    def step(self, now):
        """今回送る分: -1 / 0 / +1"""
        if self.side and self.x * self.side < RELEASE:
            self.side = 0
        if not self.side:
            if abs(self.x) >= PUSH and abs(self.x) > abs(self.y) * 1.5:
                self.side, self.next = (1 if self.x > 0 else -1), now + REPEAT_FIRST
                return self.side
        elif now >= self.next:
            self.next = now + REPEAT
            return self.side
        return 0


class Controllers:
    def __init__(self, on_step, watching):
        """on_step(±1) は別スレッドから呼ばれる。watching() は再生中か"""
        self.on_step, self.watching = on_step, watching
        self.used = time.monotonic()
        self.closed = False
        threading.Thread(target=self._run, daemon=True).start()

    def touch(self):
        """ポインター操作など、使っている印"""
        self.used = time.monotonic()

    def close(self):
        self.closed = True

    def _run(self):
        said = None
        while not self.closed:
            try:
                self._watch()
            except (OSError, ValueError, KeyError) as e:
                if str(e) != said:
                    said = str(e)
                    print("controller:", said)
            time.sleep(3)

    def _watch(self):
        ws = WebSocket(VR, origin=f"http://127.0.0.1:{VR}")
        try:
            box = f"disc_theater_{os.getpid()}"
            ws.send("mailbox_open " + box)
            known, sticks, held, look = set(), {}, {}, 0.0
            off_at = 0.0
            while not self.closed:
                now = time.monotonic()
                if now >= look:
                    look = now + 2
                    found = controllers()
                    for path in found - known:
                        ws.send("mailbox_send input_server " + json.dumps(
                            {"type": "request_input_state_updates", "device_path": path, "returnAddress": box}))
                        self.touch()
                    for path in known - found:
                        sticks.pop(path, None)
                        held.pop(path, None)
                    if found != known:
                        print("controller:", sorted(found) or "none")
                    known = found
                for m in map(json.loads, ws.receive(0.05)):
                    path = m.get("device")
                    if path not in known:
                        continue
                    stick, on = sticks.setdefault(path, Stick()), held.setdefault(path, set())
                    for name, v in (m.get("components") or {}).items():
                        if name == "/input/thumbstick/x":
                            stick.x = v
                        elif name == "/input/thumbstick/y":
                            stick.y = v
                        elif name.endswith(("/touch", "/click")):
                            (on.add if v else on.discard)(name)
                now = time.monotonic()
                watching = self.watching()
                for stick in sticks.values():
                    s = stick.step(now)
                    if s:
                        self.on_step(s)
                if not watching or any(held.values()) or any(abs(s.x) > 0.2 or abs(s.y) > 0.2 for s in sticks.values()):
                    self.used = now
                elif known and now - self.used > IDLE_OFF and now > off_at:
                    off_at = now + 60  # 切れなかったときに何度も繰り返さない
                    print("controller: off", dashboard("VRHTML.TurnOffVRController(), 'ok'"))
        finally:
            ws.close()
