#!/usr/bin/env python3
"""集中モード: 見ている人を囲む箱を SteamVR のオーバーレイとして表示する。

標準入力から 1 行ずつモード名を受け取り、入力が閉じたら消えて終わる。
SteamVR の設定は変更しないので、異常終了しても元の景色に戻る。
"""
import ctypes as C
import math
import os
import select
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACES = {"front": (0, 0), "right": (-90, 0), "back": (180, 0), "left": (90, 0), "up": (0, 90), "down": (0, -90)}
MODES = {  # 名前: (画像の組, 不透明度, 明るさ)
    "dim": (None, 0.8, 0.0), "dark": (None, 1.0, 0.0),
    "aurora": ("aurora", 1.0, 0.55), "night": ("night", 1.0, 0.55),
}
DISTANCE = 12.0  # 箱の中心から面までの距離 (m)
STANDING = 1
# openvr_capi.h の VR_IVROverlay_FnTable (IVROverlay_029) での並び順
FN = {"FindOverlay": 0, "CreateOverlay": 1, "DestroyOverlay": 3, "GetOverlayErrorNameFromEnum": 8, "SetOverlayFlag": 11, "SetOverlayColor": 14,
      "SetOverlayAlpha": 16, "SetOverlaySortOrder": 20, "SetOverlayWidthInMeters": 22, "SetOverlayTransformAbsolute": 33,
      "ShowOverlay": 43, "HideOverlay": 44, "SetOverlayRaw": 63, "SetOverlayFromFile": 64}
VISIBLE_IN_DASHBOARD, IGNORE_ALPHA = 1 << 15, 1 << 22


class Matrix(C.Structure):
    _fields_ = [("m", C.c_float * 12)]


class Pose(C.Structure):
    _fields_ = [("mat", Matrix), ("vel", C.c_float * 3), ("ang", C.c_float * 3), ("result", C.c_int), ("valid", C.c_bool), ("connected", C.c_bool)]


class Room:
    def __init__(self):
        os.environ.setdefault("VR_OVERRIDE", "/opt/steamvr")
        self.lib = C.CDLL("libopenvr_api.so")
        self.lib.VR_InitInternal.restype = C.c_ssize_t
        self.lib.VR_GetGenericInterface.restype = C.c_ssize_t
        self.lib.VR_GetVRInitErrorAsEnglishDescription.restype = C.c_char_p
        err = C.c_int(0)
        self.lib.VR_InitInternal(C.byref(err), 2)  # VRApplication_Overlay
        if err.value:
            raise RuntimeError(self.lib.VR_GetVRInitErrorAsEnglishDescription(err.value).decode())
        self.table = self.lib.VR_GetGenericInterface(b"FnTable:IVROverlay_029", C.byref(err))
        if not self.table or err.value:
            raise RuntimeError("IVROverlay_029 is not available")
        self.faces = {}
        h, u, f, s = C.c_uint64, C.c_uint32, C.c_float, C.c_char_p
        for name in FACES:
            handle = h(0)
            self.call("CreateOverlay", [s, s, C.POINTER(h)], b"local.disctheater.room." + name.encode(), b"Disc Theater room", C.byref(handle))
            self.faces[name] = handle.value
            self.call("SetOverlayWidthInMeters", [h, f], handle.value, DISTANCE * 2)
            self.call("SetOverlaySortOrder", [h, u], handle.value, 0)
            self.call("SetOverlayFlag", [h, C.c_int, C.c_bool], handle.value, VISIBLE_IN_DASHBOARD, True)
        self.alpha = 0.0
        self.images = "?"

    def call(self, name, types, *args):
        address = C.cast(self.table, C.POINTER(C.c_void_p))[FN[name]]
        r = C.CFUNCTYPE(C.c_int, *types)(address)(*args)
        if r:
            raise RuntimeError(f"{name}: overlay error {r}")

    def head(self):
        """頭の位置と向き (左右だけ)。取れなければ部屋の中央・目の高さ。"""
        err = C.c_int(0)
        for v in range(26, 21, -1):
            t = self.lib.VR_GetGenericInterface(b"FnTable:IVRSystem_%03d" % v, C.byref(err))
            if t and not err.value:
                poses = (Pose * 64)()
                C.CFUNCTYPE(None, C.c_int, C.c_float, C.POINTER(Pose), C.c_uint32)(C.cast(t, C.POINTER(C.c_void_p))[12])(STANDING, 0.0, poses, 64)
                if poses[0].valid:
                    m = poses[0].mat.m
                    return (m[3], m[7], m[11]), math.atan2(m[2], m[10])
        return (0.0, 1.6, 0.0), 0.0

    def place(self):
        (px, py, pz), turn = self.head()
        for name, (yaw, pitch) in FACES.items():
            a, b = math.radians(yaw) + turn, math.radians(pitch)
            ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
            # R = Ry(a) * Rx(b)。面は +Z 側が表なので、中心から -Z 方向へ置けば内側を向く
            r = [[ca, sa * sb, sa * cb], [0, cb, -sb], [-sa, ca * sb, ca * cb]]
            p = [c - DISTANCE * row[2] for c, row in zip((px, py, pz), r)]
            m = Matrix((C.c_float * 12)(*[v for row, t in zip(r, p) for v in (*row, t)]))
            self.call("SetOverlayTransformAbsolute", [C.c_uint64, C.c_int, C.POINTER(Matrix)], self.faces[name], STANDING, C.byref(m))

    def each(self, name, types, *args):
        for handle in self.faces.values():
            self.call(name, [C.c_uint64, *types], handle, *args)

    def fade(self, target):
        import time
        start = self.alpha
        for i in range(1, 25):
            self.alpha = start + (target - start) * i / 24
            self.each("SetOverlayAlpha", [C.c_float], self.alpha)
            time.sleep(0.025)

    def show(self, mode):
        images, alpha, light = MODES[mode]
        if images != self.images:
            if self.alpha:
                self.fade(0)
            for name, handle in self.faces.items():
                if images:
                    path = HERE / "rooms" / f"{images}-{name}.png"
                    self.call("SetOverlayFromFile", [C.c_uint64, C.c_char_p], handle, str(path).encode())
                else:
                    self.call("SetOverlayRaw", [C.c_uint64, C.c_char_p, C.c_uint32, C.c_uint32, C.c_uint32], handle, b"\xff" * 256, 8, 8, 4)
                self.call("SetOverlayFlag", [C.c_uint64, C.c_int, C.c_bool], handle, IGNORE_ALPHA, True)
            self.images = images
        self.each("SetOverlayColor", [C.c_float] * 3, light, light, light)
        if not self.alpha:
            self.place()
            self.each("SetOverlayAlpha", [C.c_float], 0.0)
            self.each("ShowOverlay", [])
        self.fade(alpha)

    def close(self):
        try:
            if self.alpha:
                self.fade(0)
        finally:
            self.lib.VR_ShutdownInternal()


def main():
    try:
        room = Room()
    except (OSError, RuntimeError) as e:
        print("error", e, flush=True)
        return 1
    print("ready", flush=True)
    try:
        while True:
            line = sys.stdin.readline()
            while select.select([sys.stdin], [], [], 0)[0]:  # 連続で切り替えたら最後だけ使う
                newer = sys.stdin.readline()
                if not newer:
                    break
                line = newer
            mode = line.strip()
            if mode not in MODES:
                return 0
            try:
                room.show(mode)
                print("ok", mode, flush=True)
            except RuntimeError as e:
                print("error", e, flush=True)
    finally:
        room.close()


if __name__ == "__main__":
    sys.exit(main())
