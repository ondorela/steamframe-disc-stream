"""Use SteamOS's running-client helper; inspect, never edit, shortcuts.vdf."""
from pathlib import Path
import shutil
import struct
import subprocess
import time

PROJECT = Path(__file__).resolve().parent
STEAM = Path.home() / ".local/share/Steam"
TITLE = "ディスクシアター"


def read_shortcuts(path):
    data = path.read_bytes()
    cursor = 0

    def string():
        nonlocal cursor
        end = data.index(0, cursor)
        text = data[cursor:end].decode("utf-8", errors="replace")
        cursor = end + 1
        return text

    def object_():
        nonlocal cursor
        result = {}
        while cursor < len(data):
            kind = data[cursor]
            cursor += 1
            if kind == 8:
                return result
            key = string()
            if kind == 0:
                result[key] = object_()
            elif kind == 1:
                result[key] = string()
            elif kind == 2:
                result[key] = struct.unpack_from("<I", data, cursor)[0]
                cursor += 4
            else:
                raise ValueError(f"Unsupported binary VDF type {kind}")
        return result

    return object_().get("shortcuts", {})


def matches():
    for path in (STEAM / "userdata").glob("*/config/shortcuts.vdf"):
        try:
            for shortcut in read_shortcuts(path).values():
                name = shortcut.get("AppName", shortcut.get("appname", ""))
                if name == TITLE and "disc-theater" in shortcut.get("Exe", shortcut.get("exe", "")):
                    yield path, shortcut
        except (OSError, ValueError, struct.error):
            continue


existing = list(matches())
if not existing:
    backup = Path.home() / ".local/share/disc-theater/steam-backups" / time.strftime("%Y%m%d-%H%M%S")
    for file in (STEAM / "userdata").glob("*/config/shortcuts.vdf"):
        target = backup / file.parent.parent.name / file.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, target)
    subprocess.run(["/usr/bin/steamos-add-to-steam", str(Path.home() / ".local/share/applications/disc-theater.desktop")], check=True)
for attempt in range(30):
    found = list(matches())
    if found:
        for path, shortcut in found:
            appid = shortcut.get("appid", shortcut.get("AppID"))
            print("REGISTERED:", TITLE, "appid=", appid, flush=True)
            print("Executable:", shortcut.get("Exe", shortcut.get("exe")), flush=True)
            print("Launch options:", shortcut.get("LaunchOptions", ""), flush=True)
            if appid is not None:
                grid = path.parent / "grid"
                grid.mkdir(exist_ok=True)
                shutil.copy2(PROJECT / "library.png", grid / f"{appid}p.png")
                shutil.copy2(PROJECT / "icon.png", grid / f"{appid}_icon.png")
        print("DISC_THEATER_READY", flush=True)
        break
    time.sleep(1)
else:
    raise SystemExit("Steam registration was requested, but the saved library entry is not confirmed yet.")