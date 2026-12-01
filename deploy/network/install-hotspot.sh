#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ] || [ "$#" -ne 1 ]; then
    echo "Usage depuis la console du Pi : sudo sh deploy/network/install-hotspot.sh INTERFACE_WIFI" >&2
    exit 1
fi

base=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
/usr/bin/getent group picarousel >/dev/null
/usr/bin/install -d /usr/libexec
/usr/bin/install -o root -g root -m 755 "$base/network/picarousel_hotspot.py" /usr/libexec/picarousel-hotspot
/usr/bin/install -o root -g root -m 644 "$base"/systemd/picarousel-hotspot*.service \
    "$base/systemd/picarousel-hotspot.socket" "$base/systemd/picarousel-hotspot-watch.timer" /etc/systemd/system/
/usr/bin/install -o root -g root -m 644 "$base/polkit/49-picarousel-system.rules" /etc/polkit-1/rules.d/
/usr/bin/install -d -o root -g root -m 755 /etc/NetworkManager/dnsmasq-shared.d
/usr/bin/install -o root -g root -m 644 "$base/network/picarousel-dns.conf" \
    /etc/NetworkManager/dnsmasq-shared.d/picarousel.conf
/usr/bin/systemctl daemon-reload
/usr/bin/systemctl enable --now NetworkManager.service
/usr/bin/systemctl enable picarousel-hotspot-recover.service
/usr/libexec/picarousel-hotspot install "$1"
/usr/bin/systemctl enable --now picarousel-hotspot.socket picarousel-hotspot-watch.timer
echo "Point d’accès prêt sur http://192.168.4.1/."
echo "Identifiants Wi-Fi : sudo /usr/libexec/picarousel-hotspot credentials"
