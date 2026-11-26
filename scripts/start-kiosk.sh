#!/bin/sh
set -eu

if [ "$(id -u)" -eq 0 ]; then
    echo "Chromium doit être lancé par le compte graphique PiCarousel." >&2
    exit 1
fi

case "${PICAROUSEL_GRAPHICS:-auto}" in
    auto) if [ -n "${WAYLAND_DISPLAY:-}" ]; then platform=wayland; else platform=x11; fi ;;
    wayland|x11) platform=$PICAROUSEL_GRAPHICS ;;
    *) echo "Session graphique inconnue." >&2; exit 1 ;;
esac
case "$platform" in
    wayland) : "${WAYLAND_DISPLAY:?Session Wayland absente}" ;;
    x11) : "${DISPLAY:?Session X11 absente}" ;;
esac

if command -v chromium >/dev/null 2>&1; then
    browser=chromium
else
    browser=chromium-browser
fi
profile=${RUNTIME_DIRECTORY:-${XDG_RUNTIME_DIR:?Session utilisateur absente}/picarousel-kiosk}
mkdir -p "$profile"

until curl --fail --silent --max-time 2 http://127.0.0.1/player >/dev/null; do
    sleep 2
done

# Le service utilisateur systemd supervise Chromium et le relance après sa fermeture.
exec /usr/bin/python3 /opt/picarousel/bin/kiosk-watchdog.py "$browser" \
    --ozone-platform="$platform" --kiosk --autoplay-policy=no-user-gesture-required \
    --no-first-run --noerrdialogs --disable-background-networking \
    --user-data-dir="$profile" --disk-cache-size=16777216
