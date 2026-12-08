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

Sous Windows, le développement local utilise un verrou natif sur le même fichier que sous Linux. Il suppose un volume accessible en écriture et synchronise le contenu des fichiers sans synchronisation explicite des répertoires. La gestion du hotspot et les services du kiosque requièrent Raspberry Pi OS.
| Catalogue relationnel | Une table de médias, une table de playlists et une table d’entrées séparent les fichiers de leurs règles de diffusion. Les clés étrangères et `BEGIN IMMEDIATE` protègent les mutations concurrentes. L’identifiant SQLite auto-incrémenté est stable pour les URLs. |
| Migration versionnée | SQLite v5 ajoute la révision d’édition des playlists. SQLite v6 identifie le média QR Wi-Fi et conserve l’empreinte des identifiants déjà publiés. SQLite v7 ajoute le format et l’ajustement à chaque entrée et initialise ces valeurs avec le format A4 portrait et l’ajustement historique de sa playlist. |
| Validation et miniatures locales | Pillow vérifie et décode les images. Pour un MP4, la marque du conteneur, la présence d’une véritable piste vidéo et le décodage d’une image sont contrôlés par les outils FFmpeg locaux. Les protocoles réseau et les références externes des pistes sont désactivés pour ces outils. |
| Limites d’import | Le corps multipart est plafonné avant son traitement complet. Les fichiers sont copiés par blocs vers un espace intermédiaire qui réside sur le même système de fichiers que le catalogue. Le SHA-256 est calculé lors de cette copie. Un seul lot est préparé à la fois par le worker. |
| Publication atomique | Les originaux et leurs miniatures sont synchronisés puis déplacés par renommage atomique avant la validation de la transaction SQLite. Un échec annule le lot. La suppression retire les lignes avant d’effacer les fichiers. Au démarrage, les fichiers finalisés sans référence sont mis à l’écart dans `.recovered` et les transferts temporaires incomplets sont retirés. |
| État du lecteur | SQLite conserve la playlist active, le dernier curseur enregistré par une commande, la pause, la graine aléatoire et la priorité. Les avances régulières mettent le curseur à jour en mémoire. Chromium gère le décodage, les durées et les reprises. Le kiosque signale la fin d’un média avec un identifiant d’affichage pour écarter les avances devenues obsolètes. |
| Notification après transaction | Le WebSocket déclenche une lecture de l’état REST après les mutations. Le kiosque vérifie aussi l’état à la prochaine borne horaire, toutes les 15 secondes en mode dégradé et toutes les 60 secondes si le WebSocket est établi. Il tente de rétablir un WebSocket fermé après cinq secondes. |
| Continuité d’affichage | Le lecteur distingue l’identifiant du média courant et la révision des commandes explicites. Une nouvelle file attend la fin de l’affichage courant. En cas de panne, Nginx sert les originaux en loopback et un manifeste de secours écrit atomiquement. Seules les entrées sans programmation sont relancées hors ligne. |
| Carrousel | Le lecteur positionne au plus trois cadres. Au centre, le cadre occupe toute la largeur ou toute la hauteur du kiosque, selon le format choisi. Chaque cadre conserve les proportions et l’ajustement de son entrée pendant la transition. L’administration propose des formats prédéfinis pour les images. Les nouvelles entrées ajoutées dans l’éditeur affichent le média en entier dans un cadre A4 portrait. Le lecteur réutilise le cadre de droite lorsqu’il passe au centre et déplace le cadre sortant à gauche. Une seule vidéo est chargée et lue au centre. Les cadres latéraux utilisent sa miniature JPEG ou le nom du média si la miniature est inaccessible. |
| Accès réseau | Nginx limite l’accès au sous-réseau Wi-Fi et à la boucle locale. Les mutations et le WebSocket vérifient l’origine lorsqu’elle est fournie. Le kiosque utilise des routes internes réservées à la boucle locale. Uvicorn fait confiance aux en-têtes proxy du Nginx local. |
| Exécution hors ligne | Chromium utilise les ressources livrées avec l’application. FastAPI génère OpenAPI localement. Swagger UI, feuilles de style et icônes sont dans la roue Python. Les validateurs externes et la télémétrie de la documentation sont désactivés. |
| Administration locale | Le tableau de bord, les réglages système et l’API sont accessibles sans clé aux clients du site local. Les anciennes empreintes restent dans le catalogue pour permettre un retour à la version précédente. |
| Tableau de bord | Le kiosque signale le média réellement affiché à l’API locale. Le serveur conserve ce signal en mémoire et l’expire en l’absence du kiosque. Les métriques de la machine sont lues dans `/proc` et `/sys` et restent facultatives hors Linux. |
| Réglages système | Le renommage utilise `hostnamectl` avec une règle Polkit facultative. Un auxiliaire systemd isolé par un socket Unix groupe `picarousel` contrôle le profil réseau dédié et peut régler l’horloge avec un horodatage borné. |
| Essai Wi-Fi transactionnel | L’auxiliaire écrit un journal root avant d’activer le profil candidat. Un timer systemd restaure le dernier profil confirmé si l’essai expire. L’échec d’activation et le service de démarrage déclenchent la même restauration. NetworkManager lit le secret dans un profil root en mode `0600`. |
| Reprise du hotspot | L'installation et le surveillant comparent le fichier NetworkManager au profil attendu à partir des identifiants confirmés. Un écart déclenche une réapplication. Si seul le réseau est arrêté, le fichier existant est rechargé puis réactivé. L'IPv4 partagée est obligatoire pour l'activation. Seule la recette sur un client Wi-Fi confirme l'association et l'attribution d'une adresse DHCP. |
| Canal du hotspot | Le profil fixe le canal 6 en 2,4 GHz. La mise en service du canal a été constatée sur le Pi de recette. Le dernier relevé sur ce canal ne montrait aucun appareil associé. |
| Connexion au hotspot | Le profil utilise WPA2-Personal avec AES-CCMP. Il désactive PMF pour écarter le mode de transition WPA3 de wpa_supplicant, ainsi que l'enrôlement WPS. La connexion par mot de passe partagé ou par QR utilise les mêmes identifiants confirmés. La compatibilité de ce réglage reste à valider sur le Pi avec le Pixel. |
| QR de connexion Wi-Fi | Le service génère le PNG à partir du profil confirmé au démarrage ou après une confirmation dans l’administration. La réinitialisation en console relance le service pour publier l’image. Le catalogue remplace l’ancien média et ses références dans une transaction qui conserve les réglages de diffusion. Le kiosque lit le fichier via la boucle locale. Le réseau local donne accès au téléchargement et à la miniature comme pour les autres médias. Les accès publics à la playlist le masquent. |
| Adressage fixe | NetworkManager publie le SSID et fournit DHCP en mode partagé. L'administration est accessible à `192.168.4.1`, l'adresse affichée sous le QR de connexion. Le mode partagé peut partager un éventuel accès amont. Pour une exploitation isolée, laisser Ethernet débranché. |

## Données et déploiement

- GitHub Actions teste chaque push de branche et chaque pull request. L’archive arm64 est construite depuis les fichiers versionnés et vérifiée sur Ubuntu avec Python 3.11. À chaque push sur `main`, le workflow compare `picarousel.__version__` aux tags des releases déjà publiées. Il reconnaît les tags `v<version>` et les tags historiques `<version>`. Si la version est inédite, il crée le tag `v<version>` sur le commit testé et publie l’archive après les tests et l’audit. L’archive inclut les scripts natifs, les configurations et les ressources web. Le provisionnement télécharge les dépendances APT et Python. La recette matérielle et la préparation des paquets hors ligne signés se font sur la plateforme cible. [Installation](INSTALLATION.md) et [mise en production](MISE_EN_PRODUCTION.md)

- L'adresse historique `/admin-worker.js` permet aux navigateurs de supprimer le cache de l'ancienne application installée et de désinscrire son service worker.
- Au chargement de l’administration, l’API du Pi interroge la dernière publication stable de PiCarousel sur GitHub. Les trois composants du tag de publication sont comparés numériquement à la version embarquée. La requête HTTPS a un délai d’inactivité de trois secondes. Si GitHub est inaccessible, l’administration reste utilisable et le pictogramme reste masqué.
- Nginx peut écouter aussi sur HTTPS avec un certificat local reconnu par les appareils de gestion. Le fichier TLS est provisionné indépendamment de la version de l'application. [Configuration HTTPS](INSTALLATION.md#accès-https-facultatif)

- `PICAROUSEL_DATA_DIR` contient `catalog.sqlite3`, `media/`, `thumbnails/` et `.staging/`. Le service utilise `/var/lib/picarousel`. Laisser les noms de stockage, les écritures et le nettoyage à l’application.
- Les nouveaux imports ont tous une miniature. Les fichiers migrés conservent leurs URLs, et les anciens WebM restent servis. Une entrée migrée sans fichier reste dans la playlist et produit un `404` au téléchargement.
- Le serveur et le kiosque tournent sous des comptes non privilégiés. Toute personne accédant au site local peut modifier les médias, les playlists et les réglages. La protection de l’accès repose sur la configuration réseau du Pi.
- L'API diffuse le fichier envoyé par le téléphone vers un fichier temporaire, puis le dépose atomiquement dans la boîte de réception locale. Pour cette opération, Polkit autorise le compte de l'API à démarrer l'unité dédiée. L'unité contrôle la signature de l'archive avec une clé publique installée par root, avant extraction dans un répertoire privé. APT et pip utilisent les dépendances incluses dans le paquet. Le processus réutilise la sauvegarde, la vérification et le retour arrière du script de mise à jour. Un redémarrage complet suit une installation réussie. Le résultat survit au redémarrage.
- La mise à jour GitHub démarre une unité systemd dédiée avec le même verrou et le même état persistant que l’envoi de fichier. Le Pi tente d’abord une requête HTTPS via la connexion disponible, puis confie la bascule Wi-Fi à l’auxiliaire privilégié en cas d’échec. L’auxiliaire conserve les identifiants Internet en lecture root dans son répertoire privé et active un profil client distinct sans connexion automatique. Le surveillant respecte un délai maximal de douze minutes, puis rétablit le hotspot confirmé. L’arrêt de l’unité et la récupération au démarrage rétablissent aussi le hotspot en cas d’interruption.
- Le téléchargement GitHub est borné en durée et en taille. Le nom du paquet correspond à la plateforme et le manifeste signé doit correspondre au tag. Le hotspot est rétabli avant l’extraction et l’installation. Une horloge valide est nécessaire à la connexion TLS. Si l’alimentation est coupée pendant la bascule des fichiers d’installation, la procédure de retour arrière en console reste nécessaire. [Installation](INSTALLATION.md#mise-à-jour-et-retour-arrière)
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
