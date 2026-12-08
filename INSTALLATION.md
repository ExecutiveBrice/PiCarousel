# Installation et maintenance de PiCarousel

## Première installation

Utiliser Raspberry Pi OS Bookworm ou supérieur en **64 bits (arm64)** sur un Raspberry Pi avec une interface Wi-Fi compatible point d’accès. Les éditions avec bureau et Lite utilisent LightDM pour la session kiosque. Brancher l’écran HDMI. Lancer l’installation depuis la console locale, car l’interface Wi-Fi sélectionnée va devenir un point d’accès. Une liaison Ethernet ou une autre interface réseau peut fournir Internet pendant le provisionnement.

Télécharger l’archive `PiCarousel-<version>-raspberry-pi-arm64.tar.gz` et le fichier `SHA256SUMS` de la version choisie. Placer les deux fichiers dans le même dossier sur le Pi et y ouvrir un terminal. Adapter le numéro de version dans les commandes suivantes. [GitHub Releases](https://github.com/ExecutiveBrice/PiCarousel/releases)

```sh
sha256sum --strict --check SHA256SUMS &&
  tar -xzf 'PiCarousel-<version>-raspberry-pi-arm64.tar.gz' &&
  cd 'PiCarousel-<version>-raspberry-pi-arm64' &&
  sudo ./scripts/install.sh
```

L’installation depuis cette archive télécharge les dépendances APT et Python. [Préparation d’un paquet hors ligne](#préparer-un-paquet-hors-ligne)

Le script choisit l’interface Wi-Fi intégrée `wlan0` si elle est disponible. S’il manque le pays Wi-Fi, il le demande sur une console interactive. Pour une installation sans interaction ou avec une autre interface, fournir les paramètres explicitement. `FR` ci-dessous est un exemple à remplacer par le code du pays où le Pi est utilisé.

```sh
sudo ./scripts/install.sh --wifi-interface wlan0 --wifi-country FR --graphics auto
```

La sélection graphique automatique reprend la session détectée ou un choix déjà installé. Elle utilise labwc sur une installation sans choix graphique existant. `--graphics wayland` et `--graphics x11` permettent de fixer le mode. L’installation crée `picarousel` pour l’API et `picarousel-kiosk` pour Chromium. LightDM ouvre la session du kiosque au prochain démarrage. Sous Wayland, cette session labwc ne lance aucun gestionnaire d’inactivité. Sous X11, elle utilise Openbox et désactive l’économiseur et DPMS avec `xset`. Le profil dédié désactive aussi la suspension et l’hibernation du système.

L’environnement Python actif est accessible à `/opt/picarousel/.venv`. L’API initialise et vérifie le catalogue dans `/var/lib/picarousel` sous le compte de service. Nginx expose l’interface web et le hotspot persistant répond à `192.168.4.1`. systemd supervise l’API et Chromium, et relance les services réseau et graphiques en cas d’échec. Le script contrôle Nginx, l’API via le proxy, l’adresse du hotspot et la génération des QR codes. Le contrôle visuel HDMI se fait après redémarrage. [Configuration de Raspberry Pi OS](https://www.raspberrypi.com/documentation/computers/configuration.html)

### Première connexion

1. Scanner le QR code de l’image **Connexion Wi-Fi** affichée sur l’écran HDMI, puis confirmer la connexion au réseau **PiCarousel** sur le téléphone. Chaque Pi génère un mot de passe aléatoire de 32 caractères. Pour une connexion manuelle, consulter les identifiants en service sur la console avec `sudo /usr/libexec/picarousel-hotspot credentials`.
2. Ouvrir [l’administration](http://192.168.4.1/) pour accéder directement au tableau de bord.
3. Les QR codes initiaux se trouvent sous `/etc/picarousel/enrollment/`, en mode privé. `wifi.png` contient le mot de passe Wi-Fi. `admin.png` contient uniquement l’URL. Après une modification Wi-Fi, utiliser les QR codes à jour dans l’administration.
4. Redémarrer le Pi et vérifier la session kiosque. [Recette réseau sur Raspberry Pi](NETWORK_VALIDATION.md)

Une relance de l’installation conserve le catalogue, les médias et le mot de passe Wi-Fi configuré. L’ancien mot de passe fixe est remplacé automatiquement par un mot de passe aléatoire. Les appareils qui l’avaient enregistré doivent oublier le réseau, puis scanner le QR code ou saisir le nouveau mot de passe. Si des fichiers de médias existent sans catalogue, le script demande de restaurer un catalogue avant le démarrage. Les fichiers trouvés sans référence pendant la récupération du catalogue sont conservés dans `/var/lib/picarousel/.recovered/` pour examen. Le dossier contient des fichiers qui ne figurent pas dans la médiathèque.

### Accès HTTPS facultatif

Pour ouvrir l'administration en HTTPS, le navigateur doit reconnaître le certificat du Pi.

1. Obtenir un certificat TLS contenant `192.168.4.1` comme adresse IP dans le champ SAN. Avec [mkcert](https://github.com/FiloSottile/mkcert#readme) sur un poste de confiance, exécuter `mkcert -cert-file picarousel.pem -key-file picarousel-key.pem 192.168.4.1`. Relever le dossier de l'autorité locale avec `mkcert -CAROOT`.
2. Installer le certificat public de cette autorité (`rootCA.pem`) sur les appareils de gestion. Sur iPhone ou iPad, activer ensuite la confiance totale dans les réglages de confiance des certificats. Conserver la clé privée de l'autorité (`rootCA-key.pem`) sur le poste qui émet les certificats.
3. Transférer `picarousel.pem` et `picarousel-key.pem` sur le Pi par un canal de confiance. Depuis le répertoire où ils se trouvent, exécuter ces commandes sur le Pi après l'installation ou la mise à jour de PiCarousel.

```sh
sudo install -d -m 0700 /etc/picarousel/nginx-https
sudo install -m 0644 picarousel.pem /etc/picarousel/nginx-https/
sudo install -m 0600 picarousel-key.pem /etc/picarousel/nginx-https/
sudo tee /etc/picarousel/nginx-https/tls.conf >/dev/null <<'EOF'
listen 443 ssl;
ssl_protocols TLSv1.2 TLSv1.3;
ssl_certificate /etc/picarousel/nginx-https/picarousel.pem;
ssl_certificate_key /etc/picarousel/nginx-https/picarousel-key.pem;
EOF
sudo nginx -t && sudo systemctl reload nginx
```

4. Depuis un appareil connecté au Wi-Fi de PiCarousel, vérifier que [l'adresse HTTPS](https://192.168.4.1/) s'ouvre sans alerte de certificat. Le QR d'administration ouvre l'adresse HTTP. Pour retirer l'écoute HTTPS, retirer `tls.conf`, puis vérifier et recharger Nginx.

### Réinitialiser le mot de passe Wi-Fi

Exécuter cette commande depuis la console du Pi pour générer un nouveau mot de passe aléatoire et conserver le SSID actuel.

```sh
sudo /usr/libexec/picarousel-hotspot reset-password
```

Le hotspot redémarre et déconnecte les appareils. Au redémarrage du service PiCarousel, le carrousel remplace l’image **Connexion Wi-Fi** en conservant ses réglages dans les playlists. Si elle a été retirée de la playlist active, la nouvelle image est ajoutée à la fin, dans la limite de 1 000 entrées. Sur le téléphone, oublier le réseau enregistré puis le rejoindre avec le nouveau QR code ou les identifiants de la console.

Sur une ancienne installation où Nginx et le hotspot utilisaient `10.42.0.0/24`, réaliser la migration depuis la console. L’ancien profil reste disponible tant que vous ne désactivez pas son démarrage automatique.

## Mise à jour et retour arrière

Sur un Pi précédemment configuré avec le nom DNS local, redémarrer le Pi après une mise à jour manuelle pour que le hotspot recharge sa configuration. Utiliser ensuite [l'adresse IP du Pi](http://192.168.4.1/), affichée sous le QR de connexion.

Dans **Paramètres → Mise à jour de PiCarousel**, renseigner si nécessaire le nom et le mot de passe du Wi-Fi Internet (WPA-Personal avec clé partagée), puis cliquer sur **Rechercher et installer**. Le Pi essaie GitHub via sa connexion existante. S’il doit basculer sur le Wi-Fi renseigné, le téléphone perd temporairement l’accès à l’administration. Le Pi télécharge et vérifie le paquet signé de la dernière release stable, puis rétablit le hotspot avant d’installer. Après la reconnexion, rouvrir les paramètres pour retrouver le résultat.

Pour mettre à jour un Pi sans accès Internet, télécharger le fichier signé `.picarousel-update` sur le téléphone. Rejoindre le Wi-Fi de PiCarousel, choisir le paquet dans **Paramètres → Installer depuis un fichier** et cliquer sur **Envoyer, installer et redémarrer**. Les deux méthodes contrôlent la compatibilité du paquet, installent hors ligne et redémarrent le Pi après vérification. La taille maximale du paquet est de 1 Gio.

Prévoir sur le Pi de la place pour le transfert, le paquet décompressé et la sauvegarde des médias.

Sur un Pi déjà installé, activer ce bouton en installant par USB ou SSH un dossier hors ligne préparé avec une version qui inclut cette fonctionnalité. Depuis ce dossier, lancer `sudo sh ./scripts/update.sh --offline .` et installer la clé publique comme décrit plus bas. Les commandes de mise à jour en ligne de commande restent disponibles depuis le dossier de la version souhaitée.

Pour une mise à jour avec Internet, vérifier et extraire l’archive de la nouvelle release comme pour une première installation, puis exécuter les commandes suivantes depuis le dossier extrait.

```sh
sudo ./scripts/update.sh
sudo ./scripts/diagnostic.sh
```

Consulter le journal avec `sudo journalctl -u picarousel-update-online.service -u picarousel-update.service`.

La mise à jour prépare un environnement Python séparé, arrête l’API, sauvegarde le catalogue et les fichiers, puis contrôle la nouvelle version. En cas d’échec, elle rétablit l’environnement, les fichiers de configuration et la sauvegarde des données. Les paquets APT installés par le provisionnement restent en place. Prévoir l’espace nécessaire aux deux environnements Python et à la sauvegarde de tous les médias. La durée d’arrêt dépend de la taille de la sauvegarde.

Pour revenir manuellement à la version précédente, ou reprendre après une bascule interrompue, lancer la commande suivante.

```sh
sudo ./scripts/update.sh --rollback
```

Le retour arrière remet le catalogue et les médias du point de sauvegarde en service. Les données plus récentes restent dans un dossier `picarousel.previous-*` sous `/var/lib`. Les sauvegardes de déploiement sont sous `/var/backups/picarousel`. Un changement de session graphique se vérifie après redémarrage.

## Sauvegarde et restauration

```sh
sudo ./scripts/backup.sh
sudo ./scripts/backup.sh /mnt/usb/picarousel.tar.gz
sudo ./scripts/restore.sh /mnt/usb/picarousel.tar.gz
```

La sauvegarde arrête l’API le temps de copier la médiathèque. Elle contient une copie SQLite cohérente, les originaux et les miniatures, y compris le QR Wi-Fi s’il figure dans la médiathèque. Par défaut, l’archive est créée sous `/var/backups/picarousel` avec des permissions privées. Sur un support USB, les permissions effectives dépendent du système de fichiers et de son montage. La configuration NetworkManager est à sauvegarder séparément si nécessaire.

La restauration contrôle le contenu de l’archive et la base, puis synchronise les fichiers et leurs répertoires avant d’activer les données. Les anciennes données restent disponibles dans un dossier daté. Si la vérification de l’API échoue, l’arborescence précédente revient en service.

## Désinstallation

```sh
sudo ./scripts/uninstall.sh
```

La désinstallation arrête l’API et le kiosque, retire les composants de PiCarousel et restaure le mode de démarrage et le site Nginx par défaut lorsque l’installation les avait modifiés. Les dépendances système et les sauvegardes sont conservées. Les médias, la base et les identifiants Wi-Fi sont conservés par défaut pour une réinstallation.

```sh
sudo ./scripts/uninstall.sh --purge-data
```

L’option `--purge-data` supprime les données locales de PiCarousel, le répertoire personnel du compte kiosque et les secrets actifs. Les sauvegardes restent sous `/var/backups/picarousel`. Exécuter la désinstallation par la console locale, car elle arrête aussi le hotspot.

## Préparer un paquet hors ligne

Sur un Pi de préparation connecté, partir d’une image propre identique à la cible. Utiliser la même version et édition de Raspberry Pi OS, la même architecture et la même version majeure et mineure de Python. La liste de paquets APT téléchargés dépend des paquets préinstallés sur le Pi de préparation. Préparer l’archive avant d’installer PiCarousel sur ce Pi.

```sh
sudo ./scripts/prepare-offline.sh /mnt/usb/PiCarousel-offline
```

Le dossier contient les paquets Debian nécessaires à cette image, un dépôt de roues Python et les scripts de déploiement. Il inclut un manifeste de compatibilité et de sommes SHA-256. Transférer le dossier entier depuis un support de confiance, puis le copier dans le répertoire personnel du Pi isolé. Appeler le script via `sh` si le support de transfert n’a pas conservé les bits d’exécution.

```sh
cd ~/PiCarousel-offline
sudo sh ./scripts/install.sh --offline .
```

Une mise à jour hors ligne utilise `sudo ./scripts/update.sh --offline .` depuis le nouveau paquet. En mode hors ligne, l’installateur utilise APT sans téléchargement et pip sans index. Après installation, les deux modes utilisent le même runtime local.

### Signer un paquet pour l'envoi depuis le téléphone

Sur la machine de préparation, créer une paire de clés une seule fois. Garder la clé privée hors du dépôt, des archives et du Raspberry Pi cible.

```sh
umask 077
mkdir -p ~/picarousel-update-keys
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out ~/picarousel-update-keys/picarousel-update-private.pem
openssl pkey -in ~/picarousel-update-keys/picarousel-update-private.pem -pubout -out ~/picarousel-update-keys/picarousel-update-public.pem
```

Transférer la clé publique au Pi par USB ou SSH, puis l'installer depuis son dossier sur le Pi.

```sh
sudo install -o root -g root -m 0644 picarousel-update-public.pem /etc/picarousel/update-public.pem
```

À chaque version, récupérer les sources sur la machine de préparation, créer le dossier avec `prepare-offline.sh`, puis signer ce dossier depuis la racine des sources.

```sh
python3 scripts/offline_update.py sign /mnt/usb/PiCarousel-offline \
    ~/picarousel-update-keys/picarousel-update-private.pem /mnt/usb/PiCarousel-bookworm-arm64.picarousel-update
```

Pour alimenter la mise à jour en ligne, préparer le paquet depuis le commit de la release, sur un Raspberry Pi avec le même système et la même version de Python que les appareils destinataires. Utiliser `sign-release` pour produire le nom attendu par le Pi. Par exemple, pour une installation Debian 12 arm64 avec Python 3.11 et une release `v1.1.4` :

```sh
package=$(python3 scripts/offline_update.py sign-release /mnt/usb/PiCarousel-offline \
    ~/picarousel-update-keys/picarousel-update-private.pem /mnt/usb)
gh release upload v1.1.4 "$package" --repo ExecutiveBrice/PiCarousel
```

Le nom généré dans cet exemple est `PiCarousel-1.1.4-debian12-arm64-py311.picarousel-update`. Répéter la préparation pour chaque combinaison d’OS et de Python publiée. La publication de l’archive arm64 par GitHub Actions et le dépôt des paquets signés sur la release sont deux opérations. [Versions GitHub](https://github.com/ExecutiveBrice/PiCarousel/releases)

## Diagnostic

```sh
sudo ./scripts/diagnostic.sh
```

Le diagnostic affiche les services, les journaux récents, la session graphique, les interfaces, l’espace disque, l’état de l’API et l’intégrité SQLite. Pour une connexion qui reste bloquée, lancer `sudo ./scripts/diagnostic.sh --wifi` sur le Pi juste après un essai du téléphone. La sortie aide à distinguer un échec d’association, d’attribution DHCP ou d’accès à Nginx. [Recette réseau](NETWORK_VALIDATION.md)

Après redémarrage du Pi, le journal systemd est volatil et de taille bornée. Le profil du kiosque est dans le répertoire d’exécution utilisateur. Nginx reçoit des ACL de traversée limitées et sert les médias de secours en boucle locale. [Procédure d’exploitation et de recette matérielle](ROBUSTESSE.md)
