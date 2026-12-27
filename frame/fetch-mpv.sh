#!/bin/bash
# SteamOS 自身のパッケージ設定から mpv と不足している依存だけを取得し、vendor/ に展開する。
# システムには何も入れない。root も不要。
set -euo pipefail
cd "$(dirname "$0")"
rm -rf vendor pkg
mkdir -p vendor pkg
pacman -Sp --print-format '%r|%n|%v|%l' mpv | while IFS='|' read -r repo name version url; do
    want=$(bsdtar -xOf "/usr/lib/holo/pacmandb/sync/$repo.db" "$name-$version/desc" | awk '/^%SHA256SUM%$/{getline; print; exit}')
    [ -n "$want" ] || { echo "no checksum: $name" >&2; exit 1; }
    curl -sSfL -o "pkg/$name.pkg" "$url"
    echo "$want  pkg/$name.pkg" | sha256sum -c --quiet -
    bsdtar -xf "pkg/$name.pkg" -C vendor --exclude '.*' usr
    echo "$name $version"
done
rm -rf pkg
# mpv は libmujs を絶対パスで参照しているので、vendor 内から探せる名前に直す
python3 - <<'E'
from pathlib import Path
for f in ('vendor/usr/bin/mpv',):
    p = Path(f); b = p.read_bytes(); old = b'\0/usr/lib/libmujs.so\0'
    assert b.count(old) == 1
    p.write_bytes(b.replace(old, b'\0libmujs.so'.ljust(len(old), b'\0')))
E
LD_LIBRARY_PATH=$PWD/vendor/usr/lib vendor/usr/bin/mpv --no-config --version | head -3
