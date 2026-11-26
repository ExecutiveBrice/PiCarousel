#!/bin/sh
set -eu

case "${1:-}" in
    wayland)
        systemctl --user import-environment WAYLAND_DISPLAY
        systemctl --user set-environment PICAROUSEL_GRAPHICS=wayland
        exec systemctl --user start picarousel-kiosk.service
        ;;
    x11)
        xset s off
        xset s noblank
        xset -dpms || :
        systemctl --user import-environment DISPLAY
        if [ -n "${XAUTHORITY:-}" ]; then systemctl --user import-environment XAUTHORITY; fi
        systemctl --user set-environment PICAROUSEL_GRAPHICS=x11
        openbox &
        wm=$!
        trap 'systemctl --user stop picarousel-kiosk.service; kill "$wm" 2>/dev/null || :' EXIT
        trap 'exit 143' TERM
        trap 'exit 130' INT
        systemctl --user start picarousel-kiosk.service
        wait "$wm"
        ;;
    *) exit 2 ;;
esac
