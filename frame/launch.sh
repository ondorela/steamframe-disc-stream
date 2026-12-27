#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export DISPLAY="${DISPLAY:-:0}" GDK_BACKEND=x11 GTK_THEME=Adwaita:dark PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
exec /usr/bin/python3 app.py "$@" > "/tmp/disc-theater-$(id -u).log" 2>&1
