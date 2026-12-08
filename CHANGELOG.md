# Journal des versions

## 1.1.4

- Mise à jour depuis GitHub dans les paramètres, avec Wi-Fi Internet temporaire, vérification du paquet signé et rétablissement du hotspot avant l’installation.

## 1.0.0 · Candidat à la première release

### Fonctionnalités

- Administration mobile hors ligne avec médiathèque, playlists programmées, télécommande et paramètres du Raspberry Pi.
- API REST versionnée, notifications WebSocket et Swagger UI embarqué. Accès direct à l’administration et à l’API depuis le réseau local.
- Kiosque Chromium HDMI, transitions, programmation, audio, reprise et liste de secours locale.
- Hotspot autonome, QR codes locaux, installation native et préparation de paquets hors ligne.
- Sauvegarde, restauration, retour arrière, diagnostic, watchdog et réglage manuel de l’heure.

### Corrections de validation

- Traitement indivisible des formulaires multipart incomplets, limites progressives et délai de réception.
- Fermeture des WebSockets dont la clé est révoquée et limitation des abonnements.
- Validation d’origine des opérations sensibles, CSP des pages, icônes locales et tests Chromium hors ligne.
- Mise à jour de la version minimale de pytest suite à CVE-2025-71176. Refus des répertoires de paquets hors ligne pointant vers des liens symboliques.
- Ajout des suites de vérification GitHub Actions et des procédures de recette, d’exploitation et de publication.

### Périmètre

- Raspberry Pi OS Bookworm ou supérieur en 64 bits. Les installations ARM 32 bits sont exclues.
- La publication est conditionnée aux vérifications de [mise en production](MISE_EN_PRODUCTION.md).
