#!/usr/bin/env python3
"""ディスクシアター: Windows PC の DVD / Blu-ray を Steam Frame で見る専用アプリ (GTK3 + mpv)。"""
import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("GDK_BACKEND", "x11")
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk  # noqa: E402,F401

from controller import Controllers  # noqa: E402
from hud import Hud  # noqa: E402
import i18n  # noqa: E402
from i18n import t  # noqa: E402

HERE = Path(__file__).resolve().parent


def servers():
    """PC の IP アドレス。環境変数 DISC_SERVER (カンマ区切り) か servers.txt (1 行に 1 つ) から読む"""
    text = os.environ.get("DISC_SERVER", "").replace(",", "\n")
    if not text and (HERE / "servers.txt").exists():
        text = (HERE / "servers.txt").read_text("utf-8-sig")
    return [s.strip() for s in text.splitlines() if s.strip() and not s.strip().startswith("#")]


SERVERS = servers()
STATE = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "disc-theater/state.json"
QUALITY = [("low", "低 2Mbps"), ("mid", "標準 5Mbps"), ("high", "高 10Mbps"), ("max", "最高 20Mbps")]
ROOMS = [("off", "切"), ("dim", "まわりを暗く"), ("dark", "真っ暗"), ("aurora", "オーロラの空"), ("night", "夜の山")]
HIDE_SEC = 3
DEINT = [("auto", "自動"), ("on", "入"), ("off", "切")]
LANG = {"ja": "日本語", "en": "英語", "fr": "フランス語", "de": "ドイツ語", "es": "スペイン語", "it": "イタリア語", "zh": "中国語", "ko": "韓国語"}
CSS = b"""
window, .page { background: #0c0e12; color: #eceff4; }
label { color: #eceff4; font-size: 24px; }
.title { font-size: 40px; font-weight: bold; }
.name { font-size: 32px; font-weight: bold; }
.dim { color: #a9b3c3; font-size: 20px; }
.warn { color: #ffd27a; }
.card { background: #161a21; border-radius: 18px; padding: 24px; }
button { background: #262c37; border: 3px solid #262c37; border-radius: 12px; box-shadow: none; text-shadow: none;
         min-height: 50px; padding: 4px 20px; }
button:hover { background: #3a4557; border-color: #3a4557; }
button:focus { border-color: #9cc8ff; }
button.main { background: #2467c9; border-color: #2467c9; }
button.main:hover { background: #3478dc; }
button.main:focus { border-color: #cfe3ff; }
"""


def clock(sec):
    sec = int(max(0, sec or 0))
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def lang(track):
    code = track.get("lang") or ""
    return t(LANG.get(code, code or "言語不明"))


class ServerError(Exception):
    def __str__(self):
        return t(super().__str__())


class Api:
    """PC 側サーバーとの通信。ワーカースレッドから呼ぶ。"""
    base = None

    def connect(self):
        if not SERVERS:
            raise ServerError("servers.txt に PC の IP アドレスを書いてください。")
        refused = None
        for s in SERVERS:
            base = "http://" + (s if ":" in s else s + ":8787")
            try:
                self._request(base, "/api/status", None, 3)
                self.base = base
                return
            except ServerError as e:
                refused = e  # 届いたが拒否された。理由を画面に出す
            except OSError:
                pass
        raise refused or ServerError("PC に接続できません。PC の電源とログオンを確認してください。")

    def call(self, path, body=None):
        if not self.base:
            self.connect()
        try:
            return self._request(self.base, path, body, 60)
        except OSError as e:
            self.base = None
            raise ServerError(f"PC との通信が切れました ({e})") from e

    @staticmethod
    def _request(base, path, body, timeout):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(base + path, data, {"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                text = json.loads(text)["error"]
            except (ValueError, KeyError, TypeError):
                pass
            raise ServerError(text or f"サーバーエラー ({e.code})") from e


class Mpv:
    """mpv を 1 プロセスだけ起動し、JSON IPC で操作する。イベントは GTK のスレッドへ渡す。

    映像は必ず通常の X 描画 (vo=x11) で出す。GPU 出力だと、Steam から起動したときに有効になる Gamescope WSI が
    映像を窓全体へ直接表示し、上に重ねた操作パネルが点滅して押せなくなる。
    """
    OBSERVE = ["time-pos", "pause", "core-idle", "paused-for-cache", "demuxer-cache-state", "current-ao", "current-vo"]

    def __init__(self, xid, on_event):
        self.path = f"{os.environ.get('XDG_RUNTIME_DIR') or '/tmp'}/disc-theater-{os.getpid()}.sock"
        self.props = {}
        self.on_event = on_event
        env = dict(os.environ, LD_LIBRARY_PATH=str(HERE / "vendor/usr/lib"), DISABLE_GAMESCOPE_WSI="1")
        for k in ("ENABLE_GAMESCOPE_WSI", "LD_PRELOAD"):
            env.pop(k, None)
        self.proc = subprocess.Popen([
            str(HERE / "vendor/usr/bin/mpv"), "--no-config", "--idle=yes", "--force-window=yes", f"--wid={xid}",
            f"--input-ipc-server={self.path}", "--no-input-default-bindings", "--input-vo-keyboard=no", "--no-osc", "--osd-level=0",
            "--no-terminal", "--vo=x11", "--hwdec=no", "--keep-open=no", "--load-scripts=no", "--ytdl=no",
            "--cache=yes", "--cache-secs=50", "--demuxer-max-bytes=200MiB", "--demuxer-max-back-bytes=100MiB",
            "--cache-pause-wait=2", "--network-timeout=60", "--demuxer-lavf-format=mpegts", "--cursor-autohide=3000",
            "--audio-client-name=disc-theater", "--title=disc-theater",
            *os.environ.get("DISC_MPV_ARGS", "").split()], env=env, stdin=subprocess.DEVNULL)
        self.sock = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                self.sock.connect(self.path)
                break
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError("mpv を起動できません")
                time.sleep(0.05)
        else:
            raise RuntimeError("mpv に接続できません")
        for i, name in enumerate(self.OBSERVE, 1):
            self.command("observe_property", i, name)
        self.command("keybind", "MBTN_LEFT", "script-message dt-click")
        threading.Thread(target=self._read, daemon=True).start()

    def command(self, *args):
        try:
            self.sock.sendall(json.dumps({"command": list(args)}).encode() + b"\n")
        except OSError:
            pass

    def command_named(self, name, **args):
        try:
            self.sock.sendall(json.dumps({"command": {"name": name, **args}}).encode() + b"\n")
        except OSError:
            pass

    def _read(self):
        try:
            for line in self.sock.makefile("rb"):
                m = json.loads(line)
                if "event" in m:
                    GLib.idle_add(self._dispatch, m)
        except (OSError, ValueError):
            pass
        GLib.idle_add(self._dispatch, {"event": "gone"})

    def _dispatch(self, m):
        if m["event"] == "property-change":
            self.props[m["name"]] = m.get("data")
            if m["name"].startswith("current-"):
                print(m["name"], m.get("data"))
        self.on_event(m)
        return False

    def cached_until(self):
        """移動せずに飛べる範囲 (秒)。"""
        ranges = (self.props.get("demuxer-cache-state") or {}).get("seekable-ranges") or []
        pos = self.props.get("time-pos") or 0
        for r in ranges:
            if r["start"] - 1 <= pos <= r["end"] + 1:
                return r["start"], r["end"]
        return None

    def quit(self):
        self.command("quit")
        try:
            self.proc.wait(3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        Path(self.path).unlink(missing_ok=True)


class RoomProcess:
    """集中モードの表示 (vr_room.py) を別プロセスで動かす。"""

    def __init__(self, on_error):
        self.proc, self.on_error = None, on_error

    def set(self, mode):
        if mode == "off":
            if self.proc:
                self.proc.stdin.close()
                self.proc = None
            return
        if not self.proc or self.proc.poll() is not None:
            env = {k: v for k, v in os.environ.items() if k not in ("LD_PRELOAD", "LD_LIBRARY_PATH")}
            self.proc = subprocess.Popen([sys.executable, str(HERE / "vr_room.py")], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        try:
            self.proc.stdin.write(mode + "\n")
            self.proc.stdin.flush()
        except OSError:
            pass

    def _read(self, proc):
        for line in proc.stdout:
            print("room:", line.strip())
            if line.startswith("error"):
                GLib.idle_add(self.on_error, line[6:].strip())
        proc.wait()


class Session:
    def __init__(self, disc, title, prefs=None):
        self.disc, self.title = disc, title
        self.dvd = disc["type"] == "dvd"
        self.info = next((t for t in disc["titles"] if t["n"] == title), {})
        self.duration = self.info.get("duration", 0)
        audio = self.info.get("audio") or []
        self.audio = next((a["index"] for a in audio if a["lang"] == i18n.code), 0 if audio else None)
        self.sub = None
        self.key = f"{disc['label']}:{disc['type']}:{title}"
        # 前に選んだ音声・字幕を使う。同じタイトルなら同じ番号、別のディスクなら同じ言語の同じ順番のもの
        prefs = prefs or {}
        for kind, key in (("audio", "audio"), ("sub", "subs")):
            mine = prefs.get("tracks", {}).get(self.key, {})
            if kind in mine:
                setattr(self, kind, mine[kind])
            elif kind in prefs:
                found = self.find(key, prefs[kind])
                if found is not None or prefs[kind] is None:
                    setattr(self, kind, found)
        self.offset = 0.0
        self.title_count = 0
        self.loading, self.failed, self.ended = True, False, False

    def find(self, key, pref):
        """pref = [言語, 同じ言語の中の順番] に合うトラック番号"""
        if not pref:
            return None
        same = [t["index"] for t in self.info.get(key) or [] if t.get("lang") == pref[0]]
        return same[min(pref[1], len(same) - 1)] if same else None

    def describe(self, key, index):
        """find の逆。番号を [言語, 順番] にする"""
        tracks = self.info.get(key) or []
        code = next((t.get("lang") for t in tracks if t["index"] == index), None)
        return [code, [t["index"] for t in tracks if t.get("lang") == code].index(index)] if code else None


class App(Gtk.Window):
    def __init__(self, fullscreen):
        try:
            self.state = json.loads(STATE.read_text())
            i18n.use(self.state.get("language", "ja"))  # 切り替え機能より前から使っている人は日本語のまま
        except (OSError, ValueError):
            self.state = {}
            i18n.use(i18n.guess())
        super().__init__(title=t("ディスクシアター"))
        self.set_default_size(1280, 720)
        self.set_wmclass("DiscTheater", "DiscTheater")
        icon = HERE / "icon.png"
        if icon.exists():
            self.set_icon_from_file(str(icon))
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.api = Api()
        self.io = ThreadPoolExecutor(1)       # 一覧・取り出し
        self.control = ThreadPoolExecutor(1)  # 再生の開始・停止 (順番を守る)
        self.serial = self.retries = 0
        self.cur = self.mpv = None
        self.shown = None
        self.loading_discs = False
        self.hud = Hud()
        self.room = RoomProcess(lambda e: self.flash(t("集中モードを使えません") + "\n" + e))
        self.jump = None           # スティックで選んでいる移動先 (秒)
        self.jump_id = self.jump_from = 0
        self.controllers = Controllers(lambda s: GLib.idle_add(self.nudge, s * 10), self.watching)
        self.sent = None
        self.anchor = (0, 0)       # 最後に反応したポインター位置
        self.wake_at = self.flash_until = 0

        self.pages = Gtk.Stack()
        self.pages.add_named(self.build_home(), "home")
        self.pages.add_named(self.build_player(), "player")
        self.add(self.pages)
        self.connect("destroy", self.on_destroy)
        self.connect("key-press-event", self.on_key)
        self.show_all()
        if fullscreen:
            self.fullscreen()
        self.load_discs()
        GLib.timeout_add(500, self.tick)
        GLib.timeout_add(50, self.poll_pointer)
        GLib.timeout_add_seconds(15, self.refresh)

    # ---- 部品 ----
    def button(self, text, action, *classes):
        b = Gtk.Button(label=text)
        for c in classes:
            b.get_style_context().add_class(c)
        b.connect("clicked", lambda _: action())
        return b

    @staticmethod
    def label(text, *classes):
        w = Gtk.Label(label=text, xalign=0)
        w.set_line_wrap(True)
        for c in classes:
            w.get_style_context().add_class(c)
        return w

    def build_home(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, margin=40)
        head = Gtk.Box(spacing=12)
        head.pack_start(self.label(t("ディスクシアター"), "title"), True, True, 0)
        other, name = ("ja", "日本語") if i18n.code == "en" else ("en", "English")
        head.pack_start(self.button(name, lambda: self.set_language(other)), False, False, 0)
        head.pack_start(self.button(t("再読込"), self.load_discs), False, False, 0)
        head.pack_start(self.button(t("終了"), self.destroy), False, False, 0)
        self.message = self.label("", "warn")
        self.disc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        for w in (head, self.message, self.disc_box):
            page.pack_start(w, False, False, 0)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.get_style_context().add_class("page")
        scroll.add(page)
        return scroll

    def set_language(self, code):
        i18n.use(code)
        self.state["language"] = i18n.code
        self.write_state()
        self.set_title(t("ディスクシアター"))
        self.pages.remove(self.pages.get_child_by_name("home"))
        home = self.build_home()
        home.show_all()
        self.pages.add_named(home, "home")
        self.shown = None
        if not self.cur:
            self.pages.set_visible_child_name("home")
            self.load_discs(quiet=True)

    def build_player(self):
        self.area = Gtk.DrawingArea()
        self.area.set_size_request(320, 180)
        self.actions = {
            "<back": self.leave, "<prev": lambda: self.chapter_step(-1), "<m10": lambda: self.seek_to(self.now() - 10), "<play": self.toggle_play,
            "<p30": lambda: self.seek_to(self.now() + 30), "<next": lambda: self.chapter_step(1), "chapter": self.pick_chapter,
            "audio": self.pick_audio, "sub": self.pick_sub, "room": self.pick_room, "more": self.pick_more}
        return self.area

    # ---- 操作パネル ----
    def say(self, text):
        if i18n.code == "en":
            lines = [part for line in text.split("\n") for part in textwrap.wrap(line, 60)]
        else:
            lines = [line[i:i + 36] for line in text.split("\n") for i in range(0, len(line), 36)]
        self.hud.notice = "\n".join(lines)
        self.flash_until = 0
        self.draw()

    def flash(self, text):
        """数秒だけ出すお知らせ"""
        if self.cur:
            self.say(text)
            self.flash_until = time.monotonic() + 4

    def draw(self):
        h, c = self.hud, self.cur
        if not self.mpv or not c:
            return
        w = self.area.get_allocation()
        h.width = round(1080 * w.width / max(1, w.height))
        h.now, h.total = self.now(), c.duration
        find = lambda key, i, none: next((lang(x) for x in c.info.get(key) or [] if x["index"] == i), none)
        i = self.chapter_at(h.now)
        stopped = c.failed or c.ended or (self.mpv.props.get("pause") and not c.loading)
        room = self.state.get("room", "off")
        wide = 40 if i18n.code == "en" else 0
        h.buttons = [
            ("<back", 60, "back", False), ("<prev", 60, "prev", False), ("<m10", 84, "−10", False), ("<play", 72, "play" if stopped else "pause", False),
            ("<p30", 84, "＋30", False), ("<next", 60, "next", False),
            *([("chapter", 180, f"{t('チャプター')} {i + 1}", False)] if c.info.get("chapters") else []),
            ("audio", 180 + wide, t("音声") + " " + find("audio", c.audio, t("自動")), False),
            ("sub", 180 + wide * 2, t("字幕") + " " + find("subs", c.sub, t("なし")), c.sub is not None),
            ("room", 100, t("集中"), room != "off"), ("more", 100 + wide // 2, t("設定"), False)]
        data = h.render(clock)
        if data != self.sent:
            self.sent = data
            self.mpv.command_named("osd-overlay", id=1, format="ass-events" if data else "none", data=data, res_x=h.width, res_y=1080)

    def pointer(self):
        """ポインター位置 (仮想画面の座標) と、押しているか"""
        win = self.area.get_window()
        dev = self.get_display().get_default_seat().get_pointer()
        _, x, y, mask = win.get_device_position(dev)
        k = 1080 / max(1, self.area.get_allocation().height)
        return x * k, y * k, bool(mask & Gdk.ModifierType.BUTTON1_MASK)

    def poll_pointer(self):
        if not self.cur or not self.mpv:
            return True
        x, y, down = self.pointer()
        h = self.hud
        moved = max(abs(x - self.anchor[0]), abs(y - self.anchor[1]))
        # VR のポインターは手の震えで常に少し動くので、はっきり動いたときだけ反応する
        if moved > (14 if h.visible and (h.panel or y >= h.top) else 45):
            self.anchor = (x, y)
            if 0 <= x < h.width and 0 <= y < 1080:
                self.controllers.touch()
                self.wake()
        if h.drag is not None:
            a, b = h.seek_span()
            h.drag = max(0.0, min(1.0, (x - a) / (b - a)))
            self.wake_at = time.monotonic()
            if not down:
                target, h.drag = h.drag * self.cur.duration, None
                self.seek_to(target)
        h.pos = (x, y)
        idle = time.monotonic() - self.wake_at
        if h.visible and idle > (12 if h.panel else HIDE_SEC) and not (self.cur.failed or self.cur.ended):
            h.visible, h.panel = False, None
        if self.flash_until and time.monotonic() > self.flash_until:
            self.flash_until, h.notice = 0, ""
        self.draw()
        return True

    def press(self):
        x, y, _ = self.pointer()
        h = self.hud
        h.pos = self.anchor = (x, y)
        shown, hit = h.visible, h.hit(x, y)
        if hit is None:
            if h.panel:
                h.panel = None
            elif shown:
                h.visible = False
                self.draw()
                return
        self.wake()
        if hit and hit[0] == "seek":
            h.drag = hit[1]
        elif hit and hit[0] == "button":
            self.actions[hit[1]]()
        elif hit and hit[0] == "row":
            self.pick_row(hit[1])
        self.draw()

    def pick_row(self, k):
        p = self.hud.panel
        if k == "up":
            p["top"] -= p["page"]
        elif k == "down":
            p["top"] += p["page"]
        else:
            self.hud.panel = None
            if k != "close":
                p["items"][k][1]()

    # ---- 一覧 ----
    def refresh(self):
        if not self.cur:
            self.load_discs(quiet=True)
        return True

    def load_discs(self, quiet=False):
        if self.loading_discs:
            return
        self.loading_discs = True
        if not quiet:
            self.shown = None
            self.message.set_text(t("ディスクを読み込んでいます…"))

        def work():
            try:
                discs, error = self.api.call("/api/discs" + ("" if quiet else "?force")), None
            except ServerError as e:
                discs, error = [], str(e)
            GLib.idle_add(done, discs, error)

        def done(discs, error):
            self.loading_discs = False
            if self.cur:
                return
            self.message.set_text(error or ("" if discs else t("光学ドライブが見つかりません。")))
            if discs != self.shown:
                self.shown = discs
                self.show_discs(discs)
        self.io.submit(work)

    def show_discs(self, discs):
        for w in self.disc_box.get_children():
            w.destroy()
        first = None
        for d in discs:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            card.get_style_context().add_class("card")
            kind = {"dvd": "DVD", "bluray": "Blu-ray", "none": t("ディスクなし"), "other": t("動画ディスクではありません")}.get(
                d["type"], t("読み取りエラー: ") + d.get("error", ""))
            card.pack_start(self.label(d["label"] or t("{0}: ドライブ", d["drive"]), "name"), False, False, 0)
            card.pack_start(self.label(f"{d['drive']}: ・ {kind}", "dim"), False, False, 0)
            shorts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            if d["type"] == "bluray":
                b = self.button(t("本編を再生"), lambda d=d: self.open(d, 0), "main")
                card.pack_start(b, False, False, 0)
                first = first or b
            longest = max((t["duration"] for t in d["titles"]), default=0)
            for x in d["titles"]:
                main = x["duration"] == longest
                at = self.state.get("pos", {}).get(f"{d['label']}:dvd:{x['n']}", 0)
                b = self.button(f"{t('タイトル')} {x['n']}  ({clock(x['duration'])})" + (t("  — {0} から続き", clock(at)) if at else ""),
                                lambda d=d, n=x["n"]: self.open(d, n), *(["main"] if main else []))
                # 警告・ロゴ・予告などの短いタイトルは畳んでおく
                (card if main or x["duration"] >= 120 else shorts).pack_start(b, False, False, 0)
                if main:
                    first = first or b
            if shorts.get_children():
                e = Gtk.Expander(label=t("短い映像 (警告・ロゴ・予告など)"))
                e.add(shorts)
                card.pack_start(e, False, False, 0)
            if d["type"] != "none":
                b = self.button(t("取り出す"), lambda d=d: self.eject(d["drive"]))
                b.set_halign(Gtk.Align.START)
                card.pack_start(b, False, False, 0)
            self.disc_box.pack_start(card, False, False, 0)
        self.disc_box.show_all()
        if first:
            first.grab_focus()

    def eject(self, drive):
        self.message.set_text(t("取り出しています…"))

        def work():
            try:
                self.api.call("/api/eject", {"drive": drive})
                GLib.idle_add(self.load_discs)
            except ServerError as e:
                GLib.idle_add(self.message.set_text, str(e))
        self.io.submit(work)

    # ---- 再生 ----
    def now(self):
        c = self.cur
        if not c:
            return 0
        return c.offset + (0 if c.loading or c.failed else (self.mpv.props.get("time-pos") or 0))

    def open(self, disc, title):
        self.cur = Session(disc, title, self.state)
        self.retries = 0
        self.pages.set_visible_child_name("player")
        self.hud.panel = None
        self.room.set(self.state.get("room", "off"))
        self.play(self.state.get("pos", {}).get(self.cur.key, 0))

    def play(self, at):
        c = self.cur
        self.serial += 1
        mine = self.serial
        c.offset, c.loading, c.failed, c.ended = max(0, at), True, False, False
        self.last_now = c.offset
        self.say(t("ディスクを読み込んでいます…"))
        if not self.mpv:
            self.area.get_window().ensure_native()
            self.sent = None
            self.get_display().sync()  # mpv に渡す前に X サーバー側で窓を確定させる
            try:
                self.mpv = Mpv(self.area.get_window().get_xid(), self.on_mpv)
            except (OSError, RuntimeError) as e:
                self.mpv = None
                self.fail(t(str(e)), at)
                return
        self.mpv.command("stop")
        self.mpv.props["time-pos"] = None
        q = {"drive": c.disc["drive"], "title": c.title, "time": c.offset,
             "quality": self.state.get("quality", "mid"), "deint": self.state.get("deint", "auto"), "lang": i18n.code}
        if c.audio is not None:
            q["audio"] = c.audio
        if c.sub is not None:
            q["sub"] = c.sub

        def work():
            if mine != self.serial:
                return  # 連続操作では最後の 1 回だけ実行する
            try:
                r = self.api.call("/api/play", q)
                while mine == self.serial:
                    s = self.api.call("/api/status")
                    if s.get("id") != r["id"]:
                        raise ServerError("別の再生が始まったため停止しました。")
                    if s.get("error"):
                        raise ServerError(s["error"])
                    if s.get("ready"):
                        GLib.idle_add(ready, r, s)
                        return
                    time.sleep(0.3)
            except ServerError as e:
                GLib.idle_add(lambda e=e: self.fail(str(e), c.offset) if mine == self.serial else None)

        def ready(r, s):
            if mine != self.serial:
                return
            c.offset = r["time"]
            c.duration = s.get("duration") or c.duration
            if not c.dvd:  # Blu-ray は再生を始めてから音声・字幕が分かる
                c.info = s
                c.title_count = s.get("titles", 0)
            self.mpv.command("set_property", "pause", False)
            self.mpv.command("loadfile", f"{self.api.base}/ts/{r['id']}", "replace")
        self.control.submit(work)

    def fail(self, text, at):
        self.serial += 1
        c = self.cur
        c.offset, c.loading, c.failed = at, False, True
        if self.mpv:
            self.mpv.command("stop")
        self.say(text + "\n" + t("「再生」でやり直せます。"))
        self.wake()

    def on_mpv(self, m):
        c, ev = self.cur, m["event"]
        if ev == "gone":
            self.mpv = None
            if c:
                self.fail(t("再生プログラムが終了しました。"), c.offset)
            return
        if not c:
            return
        if ev == "client-message" and m.get("args") == ["dt-click"]:
            self.press()
        elif ev == "property-change" and m["name"] == "time-pos":
            if m.get("data") is not None and c.loading:
                c.loading = False
                self.say("")
        elif ev == "property-change" and m["name"] == "paused-for-cache" and not c.loading and not c.failed and not c.ended:
            self.say(t("読み込み中…") if m.get("data") else "")
        elif ev == "property-change" and m["name"] == "pause":
            self.save()
            self.wake()
        elif ev == "end-file" and m.get("reason") in ("eof", "error") and not c.failed:
            at = self.last_now
            if c.duration and at > c.duration - 20:
                c.ended, c.offset, c.loading = True, c.duration, True
                self.state.get("pos", {}).pop(c.key, None)
                self.write_state()
                self.say(t("再生が終わりました"))
                self.wake()
            elif (edge := next((x for x in c.info.get("starts") or [] if x > c.offset + 5 and abs(x - at) < 10), None)) is not None:
                self.play(edge)  # 話の境目など、ディスクの区切り。次の区切りから続ける
            elif self.retries < 3:
                self.retries += 1
                self.play(at)
            else:
                self.fail(t("再生が止まりました。"), at)

    last_now = 0

    def seek_to(self, t):
        c = self.cur
        if not c:
            return
        t = min(max(0, t), max(0, c.duration - 3))
        r = None if c.loading or c.failed or not self.mpv else self.mpv.cached_until()
        local = t - c.offset
        # 受信済みの範囲ならそのまま移動し、それ以外はディスク側で頭出しする
        if r and r[0] <= local < r[1] - 1:
            self.mpv.command("seek", local, "absolute+exact")
        else:
            self.play(t)

    def watching(self):
        """再生中か (コントローラーの見張りのスレッドからも呼ぶ)"""
        c, mpv = self.cur, self.mpv
        return bool(c and mpv and not (c.failed or c.ended or c.loading or mpv.props.get("pause")))

    def nudge(self, sec):
        """10 秒ずつ動かす。続けて押した分はまとめて 1 回で移動する"""
        c = self.cur
        if not c or c.failed or c.ended:
            return
        if self.jump is None:
            self.jump_from = self.jump = self.now()
        self.jump = min(max(0, self.jump + sec), max(0, c.duration - 3))
        moved = round(self.jump - self.jump_from)
        self.say(f"{'▶▶ ＋' if moved >= 0 else '◀◀ −'}{abs(moved)}{t('秒')}\n{clock(self.jump)}")
        if self.jump_id:
            GLib.source_remove(self.jump_id)

        def go():
            t, self.jump, self.jump_id = self.jump, None, 0
            if self.cur is c:
                self.say("")
                self.seek_to(t)
            return False
        self.jump_id = GLib.timeout_add(400, go)

    def toggle_play(self):
        c = self.cur
        if c.failed:
            self.retries = 0
            self.play(c.offset)
        elif c.ended:
            self.play(0)
        elif self.mpv:
            self.mpv.command("cycle", "pause")

    def save(self):
        c = self.cur
        if not c or c.loading or c.failed or not self.mpv or not self.mpv.props.get("time-pos"):
            return
        t = self.now()
        pos = self.state.setdefault("pos", {})
        if 15 < t < c.duration - 60:
            pos[c.key] = int(t)
        else:
            pos.pop(c.key, None)
        self.write_state()

    def write_state(self):
        try:
            STATE.parent.mkdir(parents=True, exist_ok=True)
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False))
            tmp.replace(STATE)
        except OSError as e:
            print("state:", e, file=sys.stderr)

    def stop_server(self):
        try:
            self.api.call("/api/stop", {})
        except ServerError:
            pass

    def leave(self):
        self.save()
        self.serial += 1
        self.cur = None
        if self.mpv:
            self.mpv.command("stop")
        self.hud.panel, self.hud.visible = None, False
        self.room.set("off")
        self.pages.set_visible_child_name("home")

        def work():
            self.stop_server()
            GLib.idle_add(self.load_discs)
        self.control.submit(work)

    # ---- 選択 ----
    def choose(self, title, items, current):
        """items: (値, 表示, 選んだときの動作)"""
        at = next((i for i, x in enumerate(items) if x[0] == current), 0)
        self.hud.panel = {"title": title, "items": [(s, a, v == current) for v, s, a in items], "top": max(0, at - 4), "cursor": None}
        self.wake()

    def change(self, action):
        t = self.now()
        action()
        self.play(t)

    def pick_title(self):
        c = self.cur
        if c.dvd:
            items = [(t["n"], f"{t['n']}  ({clock(t['duration'])})") for t in c.disc["titles"]]
        else:
            items = [(n, str(n) if n else t("本編 (自動)")) for n in range(c.title_count + 1)]
        self.choose(t("タイトル"), [(n, s, lambda n=n: (self.save(), self.open(c.disc, n))) for n, s in items], c.title)

    def pick_chapter(self):
        ch = self.cur.info.get("chapters") or []
        self.choose(t("チャプター"), [(i, f"{i + 1}  ({clock(t)})", lambda t=t: self.seek_to(t)) for i, t in enumerate(ch)], self.chapter_at(self.now()))

    def pick_audio(self):
        c = self.cur

        def text(a):
            n = a.get("channels") or 0
            return f"{a['index'] + 1}: {lang(a)}  {a.get('codec', '')}" + (f"  {n - 1}.1ch" if n > 2 else f"  {n}ch" if n else "")
        self.choose(t("音声"), [(a["index"], text(a), lambda i=a["index"]: self.set_track("audio", "audio", i)) for a in c.info.get("audio") or []], c.audio)

    def pick_sub(self):
        c, items, seen = self.cur, [(None, t("なし"))], {}
        for s in c.info.get("subs") or []:
            n = seen[lang(s)] = seen.get(lang(s), 0) + 1
            items.append((s["index"], lang(s) + ("" if n == 1 else f" {n}" + t("（看板などの文字だけかも）"))))

        self.choose(t("字幕"), [(i, s, lambda i=i: self.set_track("sub", "subs", i)) for i, s in items], c.sub)

    def set_track(self, kind, key, i):
        """音声・字幕を選んで、次回のために覚える"""
        c = self.cur
        pref = c.describe(key, i)
        if pref or i is None:
            self.state[kind] = pref
        self.state.setdefault("tracks", {}).setdefault(c.key, {})[kind] = i
        self.write_state()
        self.change(lambda: setattr(c, kind, i))

    def pick_room(self):
        def set_(v):
            self.state["room"] = v
            self.write_state()
            self.room.set(v)
        self.choose(t("集中モード"), [(v, t(s), lambda v=v: set_(v)) for v, s in ROOMS], self.state.get("room", "off"))

    def pick_more(self):
        name = lambda key, values, default: t(dict(values)[self.state.get(key, default)])
        self.choose(t("設定"), [
            (0, f"{t('画質')}: " + name("quality", QUALITY, "mid"), lambda: self.pick_pref("quality", t("画質"), QUALITY)),
            (1, f"{t('横縞除去')}: " + name("deint", DEINT, "auto"), lambda: self.pick_pref("deint", t("横縞除去"), DEINT)),
            (2, f"{t('タイトル')}: {self.cur.title or t('本編')}", self.pick_title),
            (3, "Language / 言語: " + ("English" if i18n.code == "en" else "日本語"), self.pick_language)], None)

    def pick_language(self):
        self.choose("Language / 言語", [(v, s, lambda v=v: self.set_language(v)) for v, s in (("ja", "日本語"), ("en", "English"))], i18n.code)

    def pick_pref(self, key, title, values):
        def set_(v):
            self.state[key] = v
            self.write_state()
        self.choose(title, [(v, t(s), lambda v=v: self.change(lambda: set_(v))) for v, s in values], self.state.get(key, values[1 if key == "quality" else 0][0]))

    def chapter_at(self, t):
        return max((i for i, c in enumerate(self.cur.info.get("chapters") or []) if c <= t + 0.5), default=-1)

    def chapter_step(self, d):
        ch, t = self.cur.info.get("chapters") or [], self.now()
        i = self.chapter_at(t)
        if d > 0:
            if i + 1 < len(ch):
                self.seek_to(ch[i + 1])
        else:
            self.seek_to(ch[max(0, i if t - ch[i] > 5 else i - 1)] if ch else 0)

    # ---- 入力・表示 ----
    def wake(self):
        if self.cur:
            self.wake_at = time.monotonic()
            if not self.hud.visible:
                self.hud.visible = True
                self.draw()

    def on_key(self, _w, e):
        k = Gdk.keyval_name(e.keyval)
        if not self.cur:
            if k == "Escape":
                self.destroy()
                return True
            return False
        p = self.hud.panel
        self.wake()
        if p and k in ("Up", "Down"):
            n = len(p["items"])
            at = next((i for i, x in enumerate(p["items"]) if x[2]), 0) if p["cursor"] is None else p["cursor"] + (1 if k == "Down" else -1)
            p["cursor"] = at % n
            page = p.get("page", 8)
            p["top"] = min(p["cursor"], max(p["top"], p["cursor"] - page + 1))
        elif p and k in ("Return", "KP_Enter") and p["cursor"] is not None:
            self.pick_row(p["cursor"])
        elif k in ("space", "Return", "AudioPlay", "AudioPause"):
            self.toggle_play()
        elif k in ("Escape", "BackSpace", "XF86Back"):
            if p:
                self.hud.panel = None
            else:
                self.leave()
        elif k in ("Left", "Right"):
            self.nudge(10 if k == "Right" else -10)
        elif k in ("s", "a", "c", "f"):
            {"s": self.pick_sub, "a": self.pick_audio, "c": self.pick_chapter, "f": self.pick_room}[k]()
        else:
            return False
        self.draw()
        return True

    ticks = 0

    def tick(self):
        c = self.cur
        self.ticks += 1
        if not c:
            return True
        t = self.now()
        if self.mpv and self.mpv.props.get("time-pos") is not None and not (c.loading or c.failed):
            self.last_now = t
        if self.ticks % 20 == 0:
            self.save()
            if t - c.offset > 60:
                self.retries = 0
        if self.ticks % 120 == 0 and not c.loading:  # 一時停止中も PC 側を待機させておく
            self.io.submit(lambda: self._keepalive())
        return True

    def _keepalive(self):
        try:
            self.api.call("/api/status")
        except ServerError:
            pass

    def on_destroy(self, _w):
        self.save()
        self.serial += 1
        playing, self.cur = self.cur, None
        self.room.set("off")
        self.controllers.close()
        if self.mpv:
            self.mpv.quit()
        if playing:
            self.control.submit(self.stop_server)
        self.control.shutdown()
        self.io.shutdown(cancel_futures=True)
        Gtk.main_quit()


if __name__ == "__main__":
    GLib.set_prgname("disc-theater")
    app = App("--fullscreen" in sys.argv)
    for s in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, s, app.destroy)
    Gtk.main()
