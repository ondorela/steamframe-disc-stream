#!/bin/bash
# Steam ライブラリーの「非Steam」に登録する。SteamOS に付属する公式ヘルパーを使う。
#   steamos ユーザーの端末で:            bash install-vr-menu.sh
#   別のユーザーのフォルダーに置いたとき: sudo bash install-vr-menu.sh
set -euo pipefail
project=$(cd "$(dirname "$0")" && pwd)
home=/home/steamos
apps=$home/.local/share/applications
user=$(id -un)
if [ "$user" = steamos ]; then
    as_steamos=()
elif [ "$(id -u)" = 0 ]; then
    as_steamos=(runuser -u steamos --)
    owner=$(stat -c %U "$project")
    owner_home=$(getent passwd "$owner" | cut -d: -f6)
    # 別ユーザーのホームに置いてあるなら、steamos が通り抜けられるようにする (一覧は見せない)
    if [ "$owner" != steamos ] && [ "$owner" != root ] && [[ "$project" == "$owner_home"/* ]]; then
        setfacl -m u:steamos:--x "$owner_home"
    fi
else
    echo "Run: sudo bash $project/install-vr-menu.sh"
    exit 1
fi
cd /
"${as_steamos[@]}" mkdir -p "$apps"
sed "s|@DIR@|$project|g" "$project/disc-theater.desktop.in" | "${as_steamos[@]}" tee "$apps/disc-theater.desktop" > /dev/null
"${as_steamos[@]}" env HOME=$home DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus python "$project/register_steam.py"
