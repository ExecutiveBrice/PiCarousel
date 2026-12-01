# Architecture de PiCarousel

```mermaid
flowchart LR
    Client[Smartphone ou client REST] -->|HTTP et WebSocket| Proxy[Nginx]
    Browser[Chromium en kiosque] -->|HTTP et WebSocket sur loopback| Proxy
    Proxy -->|127.0.0.1:8000| API[FastAPI et Uvicorn]
    API --> Database[(SQLite)]
    API --> Files[Originaux et miniatures]
    API --> Tools[Pillow et FFmpeg locaux]
    Browser --> Display[Écran HDMI]
```

## Décisions techniques

| Décision | Mise en œuvre |
| --- | --- |
| Un processus serveur | Uvicorn démarre un worker. Un verrou sur le répertoire de données empêche deux instances de migrer ou de récupérer les mêmes fichiers. Les opérations synchrones de SQLite et les imports passent dans le pool de threads. |
| Catalogue relationnel | Une table de médias, une table de playlists et une table d’entrées séparent les fichiers de leurs règles de diffusion. Les clés étrangères et `BEGIN IMMEDIATE` protègent les mutations concurrentes. L’identifiant SQLite auto-incrémenté est stable pour les URLs. |
| Migration versionnée | La migration SQLite vers v5 conserve les données et ajoute la révision d’édition des playlists. Le contrôle de révision se fait dans la transaction de remplacement. |
| Validation et miniatures locales | Pillow vérifie et décode les images. Pour un MP4, la marque du conteneur, la présence d’une véritable piste vidéo et le décodage d’une image sont contrôlés par les outils FFmpeg locaux. Les protocoles réseau et les références externes des pistes sont désactivés pour ces outils. |
| Limites d’import | Le corps multipart est plafonné avant son traitement complet. Les fichiers sont copiés par blocs vers un espace intermédiaire qui réside sur le même système de fichiers que le catalogue. Le SHA-256 est calculé lors de cette copie. Un seul lot est préparé à la fois par le worker. |
| Publication atomique | Les originaux et leurs miniatures sont synchronisés puis déplacés par renommage atomique avant la validation de la transaction SQLite. Un échec annule le lot. La suppression retire les lignes avant d’effacer les fichiers. Au démarrage, les fichiers finalisés sans référence sont mis à l’écart dans `.recovered` et les transferts temporaires incomplets sont retirés. |
| État du lecteur | SQLite conserve la playlist active, le dernier curseur enregistré par une commande, la pause, la graine aléatoire et la priorité. Les avances régulières mettent le curseur à jour en mémoire. Chromium gère le décodage, les durées et les reprises. Le kiosque signale la fin d’un média avec un identifiant d’affichage pour écarter les avances devenues obsolètes. |
| Notification après transaction | Le WebSocket déclenche une lecture de l’état REST après les mutations. Le kiosque vérifie aussi l’état à la prochaine borne horaire, toutes les 15 secondes en mode dégradé et toutes les 60 secondes si le WebSocket est établi. Il tente de rétablir un WebSocket fermé après cinq secondes. |
| Continuité d’affichage | Le lecteur distingue l’identifiant du média courant et la révision des commandes explicites. Une nouvelle file attend la fin de l’affichage courant. En cas de panne, Nginx sert les originaux en loopback et un manifeste de secours écrit atomiquement. Seules les entrées sans programmation sont relancées hors ligne. |
| Préchargement borné | Un élément assure la diffusion. Un seul élément détaché sert à préparer le suivant, avec `preload=metadata` pour une vidéo. Le lecteur réutilise l’élément préparé et libère les sources, écouteurs et minuteries du média remplacé. Les transitions n’utilisent ni canvas ni seconde vidéo en lecture. |
| Authentification et réseau | La clé API locale protège la gestion, le pilotage, l’état détaillé et les notifications externes. Le kiosque utilise des routes dédiées protégées par le contrôle du loopback et de l’origine. Nginx limite l’accès au sous-réseau Wi-Fi et au loopback. Uvicorn fait confiance aux en-têtes proxy du Nginx local. |
| Exécution hors ligne | Chromium utilise les ressources livrées avec l’application. FastAPI génère OpenAPI localement. Swagger UI, feuilles de style et icônes sont dans la roue Python. Les validateurs externes et la télémétrie de la documentation sont désactivés. |
| Administration locale | Le navigateur utilise une clé API en mémoire. Seul le thème utilise le stockage du navigateur. Les clés d’intégration sont aléatoires et stockées sous forme d’empreinte SHA-256. Les réglages système et les clés exigent la clé principale. |
| Tableau de bord | Le kiosque signale le média réellement affiché à l’API locale. Le serveur conserve ce signal en mémoire et l’expire en l’absence du kiosque. Les métriques de la machine sont lues dans `/proc` et `/sys` et restent facultatives hors Linux. |
| Réglages système | Le renommage utilise `hostnamectl` avec une règle Polkit facultative. Un auxiliaire systemd isolé par un socket Unix groupe `picarousel` contrôle le profil réseau dédié et peut régler l’horloge avec un horodatage borné. |
| Essai Wi-Fi transactionnel | L’auxiliaire écrit un journal root avant d’activer le profil candidat. Un timer systemd restaure le dernier profil confirmé si l’essai expire. L’échec d’activation et le service de démarrage déclenchent la même restauration. NetworkManager lit le secret dans un profil root en mode `0600`. |
| Première connexion Wi-Fi | L’auxiliaire génère un mot de passe aléatoire de 32 caractères à l’installation et remplace l’ancien mot de passe fixe. Une commande réservée à root peut renouveler le mot de passe avec retour au profil précédent si l’activation échoue. Le kiosque vide demande son QR PNG via une route réservée à la boucle locale. Il lit les identifiants actifs à chaque rafraîchissement et affiche le message d’attente si l’API ou l’outil de génération est indisponible. |
| Adressage fixe | NetworkManager publie le SSID et fournit DHCP. `192.168.4.1` fonctionne sans mDNS ou DNS externe. Le mode partagé de NetworkManager peut partager un éventuel accès amont. Pour une exploitation isolée, laisser Ethernet débranché. |

## Données et déploiement

- `PICAROUSEL_DATA_DIR` contient `catalog.sqlite3`, `media/`, `thumbnails/` et `.staging/`. Le service utilise `/var/lib/picarousel`. Laisser les noms de stockage, les écritures et le nettoyage à l’application.
- Les nouveaux imports ont tous une miniature. Les fichiers migrés conservent leurs URLs, et les anciens WebM restent servis. Une entrée migrée sans fichier reste dans la playlist et produit un `404` au téléchargement.
- Le serveur et le kiosque tournent sous des comptes non privilégiés. La configuration systemd charge la clé API depuis `/etc/picarousel/picarousel.env` et les médias restent lisibles sur le réseau de proximité. Protéger ce fichier d’environnement et les sauvegardes.
- L’aperçu distant consulte la liste publique. Il tourne dans son propre navigateur et les commandes du kiosque n’ont aucun effet sur cet aperçu.
- Le kiosque utilise un profil Chromium volatil. Le watchdog reçoit les battements de la page sur la boucle locale. Le timer de surveillance Wi-Fi réactive uniquement le profil géré. [Audit de robustesse et recette matérielle](ROBUSTESSE.md)

## Références techniques

- [FastAPI et le cycle de vie de l’application](https://fastapi.tiangolo.com/advanced/events/)
- [Formats image pris en charge par Pillow](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html)
- [Protocoles autorisés par FFmpeg](https://ffmpeg.org/ffmpeg-protocols.html)
- [Configuration de Raspberry Pi OS](https://www.raspberrypi.com/documentation/computers/configuration.html)
- [Paramètres NetworkManager](https://www.networkmanager.dev/docs/api/latest/nm-settings-nmcli.html)
- [Reverse proxy WebSocket avec Nginx](https://nginx.org/en/docs/http/websocket.html)
- [Répertoires gérés par systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)
