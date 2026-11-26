#!/bin/sh
# Ajouter au fichier ~/.config/labwc/autostart du compte graphique.
systemctl --user import-environment WAYLAND_DISPLAY && systemctl --user start picarousel-kiosk.service
