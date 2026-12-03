#!/usr/bin/env bash
# Contrôle Linux du vhost de production avec des chemins et des ports de test.
set -euo pipefail

temp=$(mktemp -d)
temp=$(cd "$temp" && pwd -P)
api_pid=
cleanup() {
    if [ -n "$api_pid" ]; then
        kill "$api_pid" 2>/dev/null || true
        wait "$api_pid" 2>/dev/null || true
    fi
    if [ -s "$temp/nginx.pid" ]; then
        nginx -p "$temp" -c "$temp/nginx.conf" -s quit
    fi
    rm -rf -- "$temp"
}
trap cleanup EXIT

mkdir "$temp/kiosk"
cp src/picarousel/web/player.html src/picarousel/web/assets/{player.js,site.css,icon.svg} "$temp/kiosk/"
sed -e 's/listen 80/listen 127.0.0.1:18080/g' \
    -e "s|/opt/picarousel/kiosk/|$temp/kiosk/|g" \
    -e "s|/var/lib/picarousel/|$temp/data/|g" \
    -e 's|127.0.0.1:8000|127.0.0.1:18000|g' deploy/nginx/picarousel.conf > "$temp/site.conf"
cat > "$temp/nginx.conf" <<CONFIG
pid $temp/nginx.pid;
error_log stderr;
events {}
http {
    access_log $temp/access.log;
    client_body_temp_path $temp/client_body;
    proxy_temp_path $temp/proxy;
    fastcgi_temp_path $temp/fastcgi;
    uwsgi_temp_path $temp/uwsgi;
    scgi_temp_path $temp/scgi;
    include /etc/nginx/mime.types;
    include $temp/site.conf;
}
CONFIG
nginx -p "$temp" -c "$temp/nginx.conf" -t
nginx -p "$temp" -c "$temp/nginx.conf"
PICAROUSEL_DATA_DIR="$temp/data" \
    python -m uvicorn picarousel.app:app --host 127.0.0.1 --port 18000 > "$temp/api.log" 2>&1 &
api_pid=$!
base=http://127.0.0.1:18080
for _ in {1..25}; do
    if curl --fail --silent "$base/api/v1/health" >/dev/null; then break; fi
    sleep 1
done
curl --fail --silent "$base/api/v1/health" > /dev/null
curl --fail --silent -H 'Host: 192.168.4.1' "$base/api/v1/health" > /dev/null
curl --fail --silent "$base/player" > "$temp/player.html"
grep -q '/assets/player.js' "$temp/player.html"
curl --fail --silent "$base/assets/icon.svg" > /dev/null
curl --fail --silent "$base/swagger" > /dev/null
curl --fail --silent "$base/assets/swagger/swagger-ui-bundle.js" > /dev/null

python - "$temp/fixture.png" <<'PY'
import sys
from PIL import Image
Image.new("RGB", (4, 4), "red").save(sys.argv[1])
PY
curl --fail --silent -F "files=@$temp/fixture.png" "$base/api/v1/media" > /dev/null
curl --fail --silent -H 'Content-Type: application/json' \
    -X PUT --data '{"name":"Test","items":[{"media_id":1}]}' "$base/api/v1/playlists/1" > /dev/null
kill "$api_pid"
wait "$api_pid" || true
api_pid=
curl --fail --silent "$base/api/v1/kiosk/fallback" > "$temp/playlist.json"
grep -q '/api/v1/kiosk/local-media/1.png' "$temp/playlist.json"
curl --fail --silent "$base/api/v1/kiosk/local-media/1.png" > "$temp/download.png"
cmp "$temp/fixture.png" "$temp/download.png"
