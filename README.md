# PiCarousel

PiCarousel est un système d’affichage dynamique autonome pour Raspberry Pi 3 B+, 4 et 5. Un écran HDMI affiche les médias tandis qu’un smartphone connecté au Wi-Fi du Pi consulte le catalogue et utilise l’API locale.

La première release cible Raspberry Pi OS Bookworm ou supérieur en 64 bits. Consulter le [guide utilisateur](USER_GUIDE.md), l’[audit](AUDIT.md) et les [conditions de mise en production](MISE_EN_PRODUCTION.md).

Le kiosque `/player` diffuse la playlist active en plein écran. L’administration web à la racine du site permet de gérer les médias, les playlists et la diffusion depuis le hotspot du Raspberry Pi.

## Démarrer en local

Le développement nécessite Python 3.11 ou supérieur sous Linux ou macOS. Installer localement `ffmpeg` et `ffprobe` pour les imports vidéo et leur suite de tests.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
export PICAROUSEL_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m uvicorn picarousel.app:app --host 127.0.0.1 --port 8000
```

Visiter [l’administration](http://127.0.0.1:8000/), [le lecteur](http://127.0.0.1:8000/player), [la documentation de l’API](http://127.0.0.1:8000/docs) ou [Swagger UI](http://127.0.0.1:8000/swagger). Le schéma OpenAPI se trouve sur `/openapi.json`. Le premier démarrage crée `data/catalog.sqlite3`, `data/media/` et `data/thumbnails/`.

## Utiliser l’administration depuis un smartphone

Scanner avec l’appareil photo du téléphone le QR code affiché sur l’écran HDMI lorsque le carrousel est vide. Confirmer la connexion au Wi-Fi du Pi, ouvrir `http://192.168.4.1/` et saisir la clé principale `PICAROUSEL_API_KEY`. Le navigateur conserve la clé en mémoire jusqu’à la déconnexion ou au rechargement. Le thème clair, sombre ou système est mémorisé sur cet appareil. [Guide d’installation](INSTALLATION.md#première-connexion)

| Écran | Utilisation |
| --- | --- |
| Tableau de bord | Consulter le média confirmé par le kiosque, sa miniature, le nombre de médias actifs, la durée du cycle et les indicateurs du Pi. La durée reste indéterminée si une vidéo joue jusqu’à sa fin. Les métriques Linux indisponibles sont indiquées par un tiret. |
| Médiathèque | Sélectionner des images et vidéos dans la galerie, ou les déposer dans la zone d’import sur ordinateur. Suivre la progression, rechercher par nom, filtrer par type et supprimer un média inutilisé après confirmation. Lorsqu’un lot contient un doublon ou un fichier illisible, l’interface réessaie les fichiers individuellement et affiche les détails. |
| Playlists | Créer ou dupliquer une playlist, enregistrer les modifications, déplacer les entrées en les faisant glisser ou avec les boutons Monter et Descendre. La programmation utilise l’heure locale du téléphone et l’API stocke les dates en UTC. Une playlist inactive peut être supprimée. |
| Télécommande | Lancer, mettre en pause, reprendre ou changer de média. Lancer une diffusion prioritaire et revenir au carrousel. Régler le volume du kiosque, ou masquer et couper le son de l’affichage pendant une minute. |
| Paramètres | Régler l’orientation du kiosque, les valeurs par défaut des nouvelles playlists et la durée des images sans durée explicite. Créer et révoquer des clés d’intégration. Sur un Pi installé, régler aussi la date et l’heure, le nom du Pi et le point d’accès. |

Les clés d’intégration peuvent appeler la médiathèque, les playlists et la télécommande. La clé principale est requise pour consulter et modifier les paramètres et administrer les clés. Une clé d’intégration est affichée à la création puis enregistrée sous forme d’empreinte. La clé principale se renouvelle dans le fichier d’environnement du service.

### Configurer le backend

| Variable | Défaut | Usage |
| --- | --- | --- |
| `PICAROUSEL_DATA_DIR` | `./data` | Répertoire privé du catalogue et des fichiers. Le service système utilise `/var/lib/picarousel`. |
| `PICAROUSEL_API_KEY` | Absente | Clé envoyée dans l’en-tête `X-API-Key`. Sans clé configurée, l’administration est indisponible. |
| `PICAROUSEL_MAX_FILE_BYTES` | `134217728` | Limite individuelle en octets, soit 128 Mio. |
| `PICAROUSEL_MAX_BATCH_BYTES` | `268435456` | Limite cumulée en octets, soit 256 Mio, pour un maximum de huit fichiers. |
| `PICAROUSEL_DISK_RESERVE_BYTES` | `134217728` | Espace libre minimal réservé sur le volume des médias, soit 128 Mio. |
| `PICAROUSEL_UPLOAD_TIMEOUT_SECONDS` | `600` | Durée maximale de réception d’un lot, en secondes. |

La lecture locale, la santé, la liste des médias diffusables et les fichiers média restent accessibles sur le réseau du Pi. La médiathèque, la modification des playlists, l’état détaillé du lecteur, les commandes et les notifications externes exigent la clé API. La configuration Nginx fournie écoute en HTTP sur le réseau Wi-Fi local de confiance.

### Importer des médias et les diffuser

Exécuter les requêtes depuis un autre terminal en y définissant la même valeur de `PICAROUSEL_API_KEY`. Utiliser l’adresse `http://192.168.4.1` pour un client relié au hotspot du Pi.

```sh
BASE_URL=http://127.0.0.1:8000/api/v1
curl --fail-with-body --header "X-API-Key: $PICAROUSEL_API_KEY" \
  --form 'files=@image.jpg' --form 'files=@video.mp4' "$BASE_URL/media"

curl --fail-with-body --header "X-API-Key: $PICAROUSEL_API_KEY" \
  --json '{"name":"Accueil","transition":"fade","items":[{"media_id":1,"duration_seconds":12},{"media_id":2}]}' \
  "$BASE_URL/playlists"

curl --fail-with-body --header "X-API-Key: $PICAROUSEL_API_KEY" \
  --request POST "$BASE_URL/playlists/2/activate"
```

Les identifiants de cet exemple correspondent à un catalogue neuf. Avec un autre catalogue, réutiliser les identifiants renvoyés par les imports et la création de playlist. Le WebSocket avertit immédiatement le kiosque des changements. Un rafraîchissement HTTP assure la reprise en cas de perte du WebSocket.

### Configurer l’affichage du kiosque

Les paramètres se règlent pour chaque playlist lors du `POST /api/v1/playlists` ou du `PUT /api/v1/playlists/{id}`.

| Champ | Valeurs | Défaut |
| --- | --- | --- |
| `transition` | `cut` (sans transition), `fade` (fondu), `slide` (glissement) | `cut` |
| `fit` | `contain` (média entier), `cover` (remplissage recadré), `stretch` (étirement) | `contain` |
| `background` | Couleur hexadécimale `#RRGGBB` | `#000000` |
| `audio` | `true` ou `false` | `false` |
| `items[].duration_seconds` | Durée affichée en secondes. Une image dure 8 secondes par défaut et une vidéo joue jusqu’à la fin. | `null` |

Le lecteur utilise tout le viewport, en portrait comme en paysage. Régler la rotation physique de l’écran dans Raspberry Pi OS. Une modification de playlist s’applique à la prochaine transition. Pour basculer immédiatement, appeler `POST /api/v1/playlists/{id}/activate?immediate=true` ou utiliser une commande explicite du lecteur.

Le kiosque garde en mémoire la dernière file reçue. Si l’API est indisponible, il termine le média courant puis poursuit avec les entrées sans programmation encore accessibles. Dans l’installation native, Nginx offre aussi une liste de secours et les originaux locaux à un kiosque qui redémarre. Un média illisible est sauté. L’écran d’attente apparaît si aucun média ne peut être diffusé. Pour le Pi 3 B+, utiliser des fichiers MP4 H.264 jusqu’à 1080p à 30 images/s pour la recette. [Audit de robustesse et limites matérielles](ROBUSTESSE.md)

### Tests

```sh
python -m pytest
node --test tests/player.test.cjs tests/admin.test.cjs
```

La suite Python utilise des répertoires temporaires, le client FastAPI en mémoire et des médias générés localement. Elle nécessite FFmpeg avec `libx264`. Les tests du lecteur utilisent le module de test natif de Node.js à partir de la version 20. Node.js sert uniquement aux tests. La recette HDMI, Wi-Fi et démarrage à froid est décrite dans les [spécifications](SPECIFICATIONS.md).

La recette Chromium utilise Playwright uniquement côté test. Installer `.[test,browser]`, récupérer Chromium avec `python -m playwright install chromium`, puis lancer `python -m pytest tests/browser_smoke.py`. Le test intercepte les requêtes des pages et interdit leur accès réseau externe. Le [rapport de tests](TEST_REPORT.md) recense les vérifications exécutées et celles à mener sur Raspberry Pi.

## Déployer sur Raspberry Pi OS

Depuis la console d’un Raspberry Pi sous Raspberry Pi OS Bookworm ou supérieur en 64 bits, lancer la commande suivante.

```sh
sudo ./scripts/install.sh
```

Le script installe le backend, le point d’accès et la session Chromium du kiosque, puis vérifie l’API avant de proposer un redémarrage. Le [guide d’installation et de maintenance](INSTALLATION.md) décrit les options Wayland et X11, la sauvegarde, la mise à jour, la restauration, la désinstallation et la préparation hors ligne. La [procédure de recette réseau](NETWORK_VALIDATION.md) couvre les essais sur Raspberry Pi et les clients Wi-Fi.

## Organisation du dépôt

```text
PiCarousel/
├── README.md
├── AGENTS.md
├── SPECIFICATIONS.md
├── ARCHITECTURE.md
├── INSTALLATION.md
├── ROADMAP.md
├── pyproject.toml
├── deploy/
│   ├── kiosk/               # Lanceur Chromium et intégration labwc
│   ├── nginx/               # Reverse proxy IPv4 local
│   └── systemd/             # Services API et kiosque
├── src/picarousel/
│   ├── app.py               # Application ASGI et cycle de vie
│   ├── api.py               # Routes /api/v1 et authentification
│   ├── catalog.py           # Schéma et accès SQLite
│   ├── config.py            # Configuration locale
│   ├── events.py            # Notifications WebSocket
│   ├── media.py             # Import, miniatures et stockage
│   ├── models.py            # Contrats Pydantic
│   ├── playback.py          # Playlists, horaires et état du lecteur
│   └── web/                 # Pages, CSS et JavaScript natifs
├── scripts/                 # Installation et maintenance natives
└── tests/                   # Tests automatisés
```

Consulter les [décisions d’architecture](ARCHITECTURE.md) et les [règles de développement](AGENTS.md) avant de modifier le projet.
