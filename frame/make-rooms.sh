#!/bin/bash
# SteamVR に付属する 360 度画像から、集中モードの背景 (箱の 6 面) を作る
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p rooms
src=/opt/steamvr/resources/backgrounds
for pair in aurora:aurorasky night:night_mountains; do
    for face in front:0:0 right:90:0 back:180:0 left:-90:0 up:0:90 down:0:-90; do
        IFS=: read -r name yaw pitch <<< "$face"
        ffmpeg -nostdin -loglevel error -y -i "$src/${pair#*:}.png" \
            -vf "v360=e:flat:yaw=$yaw:pitch=$pitch:h_fov=90:v_fov=90:w=1536:h=1536:interp=lanczos,format=rgba" -frames:v 1 "rooms/${pair%%:*}-$name.png"
    done
done
ls -sh rooms
