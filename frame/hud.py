"""映像の上に描く半透明の操作パネル。mpv の OSD (ASS) として映像に合成するので、重ね窓が要らず点滅しない。

座標は高さ 1080 を基準にした仮想画面で扱う。
"""
from i18n import t

BAR_H = 108
ROW_H = 60
FONT = "Noto Sans CJK JP"
WHITE, DIM, BLUE, BLACK = "FFFFFF", "C3B3A9", "FF9B5A", "120E0C"  # ASS は BGR


def box(x, y, w, h, color, alpha, r=0):
    """塗りつぶし (角丸)。alpha は 0=不透明 .. 255=透明"""
    x, y, w, h, r = (round(v) for v in (x, y, w, h, min(r, w / 2, h / 2)))
    k = round(r * 0.45)
    if r:
        path = (f"m {r} 0 l {w - r} 0 b {w - k} 0 {w} {k} {w} {r} l {w} {h - r} b {w} {h - k} {w - k} {h} {w - r} {h} "
                f"l {r} {h} b {k} {h} 0 {h - k} 0 {h - r} l 0 {r} b 0 {k} {k} 0 {r} 0")
    else:
        path = f"m 0 0 l {w} 0 {w} {h} 0 {h}"
    return shape(x, y, path, color, alpha)


def shape(x, y, path, color=WHITE, alpha=0):
    return f"{{\\an7\\pos({round(x)},{round(y)})\\bord0\\shad0\\1c&H{color}&\\1a&H{alpha:02X}&\\p1}}{path}{{\\p0}}"


def text(x, y, s, size=26, color=WHITE, align=5, bold=0):
    s = s.replace("\\", "／").replace("{", "(").replace("}", ")").replace("\n", "\\N")
    return (f"{{\\an{align}\\q2\\pos({round(x)},{round(y)})\\fn{FONT}\\fs{size}\\b{bold}\\bord1.5\\shad0"
            f"\\1c&H{color}&\\3c&H{BLACK}&\\3a&H60&}}{s}")


ICONS = {  # 24x24 の図形
    "play": "m 5 2 l 21 12 5 22",
    "pause": "m 5 3 l 10 3 10 21 5 21 m 14 3 l 19 3 19 21 14 21",
    "prev": "m 3 4 l 6 4 6 20 3 20 m 21 4 l 21 20 8 12",
    "next": "m 18 4 l 21 4 21 20 18 20 m 3 4 l 16 12 3 20",
    "back": "m 11 3 l 14 6 8 11 22 11 22 14 8 14 14 19 11 22 2 12.5",
}


def icon(cx, cy, name, scale=1.25):
    body = shape(cx - 12 * scale, cy - 12 * scale, ICONS[name])
    s = round(scale * 100)
    return body.replace("\\p1}", f"\\fscx{s}\\fscy{s}\\p1}}")


class Hud:
    """表示内容の組み立てと当たり判定だけを持つ。動作は呼び出し側が渡す。"""

    def __init__(self):
        self.visible = False
        self.notice = ""
        self.panel = None      # {"title", "items": [(表示, 動作, 選択中)], "top", "cursor"}
        self.pos = (-1, -1)
        self.width = 1920
        self.now = self.total = 0
        self.playing = True
        self.buttons = []      # [(キー, 幅, 表示 or アイコン名, 強調)]
        self.actions = {}
        self.drag = None       # シーク操作中の割合

    # ---- 配置 ----
    @property
    def top(self):
        return 1080 - BAR_H

    def seek_span(self):
        return 40, self.width - 40

    def places(self):
        """[(キー, x, y, w, h, 表示, 強調)]"""
        out, y, h = [], self.top + 42, 56
        left = [b for b in self.buttons if b[0].startswith("<")]
        right = [b for b in self.buttons if not b[0].startswith("<")]
        x = 28
        for key, w, label, on in left:
            out.append((key, x, y, w, h, label, on))
            x += w + 6
        self.time_x = x + 14
        x = self.width - 28 - sum(b[1] + 6 for b in right) + 6
        for key, w, label, on in right:
            out.append((key, x, y, w, h, label, on))
            x += w + 6
        return out

    def rows(self):
        """選択パネルの行 [(番号 or 'up'/'down'/'close', x, y, w, h)]"""
        p, w = self.panel, 540
        x, y = self.width - w - 24, 96
        fit = int((self.top - 24 - y) // ROW_H) - 1
        n = len(p["items"])
        page = fit if n <= fit else fit - 2
        p["top"] = max(0, min(p["top"], n - page))
        keys = list(range(p["top"], min(n, p["top"] + page)))
        if n > fit:
            keys = ["up"] + keys + ["down"]
        p["page"] = page
        return [(k, x, y + i * ROW_H, w, ROW_H - 6) for i, k in enumerate(keys + ["close"])]

    def hit(self, x, y):
        """押した場所の種類: ('row', k) / ('button', キー) / ('seek', 割合) / ('bar',) / ('panel',) / None"""
        if self.panel:
            rows = self.rows()
            for k, rx, ry, rw, rh in rows:
                if rx <= x < rx + rw and ry <= y < ry + rh:
                    return "row", k
            if x >= rows[0][1] - 20 and y < self.top:
                return ("panel",)
        if self.visible and y >= self.top - 14:
            for key, bx, by, bw, bh, _l, _o in self.places():
                if bx <= x < bx + bw and by - 4 <= y < by + bh + 8:
                    return "button", key
            if y < self.top + 40:
                a, b = self.seek_span()
                return "seek", max(0.0, min(1.0, (x - a) / (b - a)))
            return ("bar",)
        return None

    # ---- 描画 ----
    def render(self, clock):
        out = []
        over = self.hit(*self.pos)
        if self.visible:
            out.append(box(0, self.top, self.width, BAR_H, BLACK, 0x78))
            a, b = self.seek_span()
            f = self.drag if self.drag is not None else (self.now / self.total if self.total else 0)
            f, y = max(0.0, min(1.0, f)), self.top + 20
            big = self.drag is not None or (over and over[0] == "seek")
            thick = 10 if big else 6
            out.append(box(a, y - thick / 2, b - a, thick, WHITE, 0xB0, thick / 2))
            if f > 0:
                out.append(box(a, y - thick / 2, max(thick, (b - a) * f), thick, BLUE, 0, thick / 2))
            r = 13 if big else 9
            out.append(box(a + (b - a) * f - r, y - r, r * 2, r * 2, WHITE, 0, r))
            for key, x, by, w, h, label, on in self.places():
                if over == ("button", key):
                    out.append(box(x, by, w, h, WHITE, 0xC0, 12))
                elif on:
                    out.append(box(x, by, w, h, BLUE, 0x70, 12))
                out.append(icon(x + w / 2, by + h / 2, label) if label in ICONS else text(x + w / 2, by + h / 2, label, 25))
            shown = self.total * self.drag if self.drag is not None else self.now
            out.append(text(self.time_x, self.top + 70, f"{clock(shown)} / {clock(self.total)}", 25, WHITE, 4))
            if big:
                at = self.drag if self.drag is not None else over[1]
                out.append(text(max(70, min(self.width - 70, a + (b - a) * at)), self.top - 24, clock(self.total * at), 30, WHITE, 5, 1))
        if self.panel:
            rows, p = self.rows(), self.panel
            x, w = rows[0][1], rows[0][3]
            out.append(box(x - 20, 24, w + 44 - 4, rows[-1][2] + ROW_H - 24 + 8, BLACK, 0x48, 18))
            out.append(text(x + 8, 60, p["title"], 32, WHITE, 4, 1))
            for k, rx, ry, rw, rh in rows:
                chosen = isinstance(k, int) and p["items"][k][2]
                if over == ("row", k) or (isinstance(k, int) and k == p["cursor"]):
                    out.append(box(rx, ry, rw, rh, WHITE, 0xC0, 10))
                elif chosen:
                    out.append(box(rx, ry, rw, rh, BLUE, 0x60, 10))
                if isinstance(k, int):
                    out.append(text(rx + 20, ry + rh / 2, ("● " if chosen else "　 ") + p["items"][k][0], 27, WHITE, 4))
                else:
                    out.append(text(rx + rw / 2, ry + rh / 2, {"up": "▲", "down": "▼", "close": t("閉じる")}[k], 25, WHITE if k == "close" else DIM))
        if self.notice:
            lines = self.notice.split("\n")
            w = max(sum(1 if ord(c) > 255 else 0.56 for c in s) for s in lines) * 32 + 80
            h = len(lines) * 46 + 36
            out.append(box((self.width - w) / 2, 500 - h / 2, w, h, BLACK, 0x58, 18))
            out.append(text(self.width / 2, 500, self.notice, 32))
        return "\n".join(out)
