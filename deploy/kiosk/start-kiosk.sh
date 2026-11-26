#!/bin/sh
set -eu

base_url=http://127.0.0.1
until curl --fail --silent --max-time 2 "$base_url/api/v1/health" >/dev/null; do
    sleep 2
done

exec chromium \
    --ozone-platform=wayland \
    --kiosk \
    --autoplay-policy=no-user-gesture-required \
    --no-first-run \
    --noerrdialogs \
    --disable-background-networking \
    --user-data-dir="${STATE_DIRECTORY:?Service kiosque systemd requis}" \
    "$base_url/player"
