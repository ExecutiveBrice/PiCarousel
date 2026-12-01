# Recette réseau sur Raspberry Pi

Exécuter ces essais depuis une console HDMI ou série disponible pendant toute la recette. Utiliser un Raspberry Pi sous Raspberry Pi OS Bookworm ou supérieur avec NetworkManager, et un navigateur client sur Android, iOS, Windows et macOS. Pour valider plusieurs modèles, conserver la version de Raspberry Pi OS, la référence de l’interface Wi-Fi et la version de NetworkManager avec les résultats.

## Installation et démarrage

1. Installer l’application, les dépendances système et la configuration Nginx du dépôt. Régler le pays Wi-Fi avec `raspi-config`. Débrancher Ethernet et désactiver les données mobiles du téléphone.
2. Repérer l’interface Wi-Fi avec `nmcli device status` et lancer `sudo sh deploy/network/install-hotspot.sh wlan0`, en adaptant l’interface. Relever les identifiants avec `sudo /usr/libexec/picarousel-hotspot credentials`. Vérifier que le fichier `/etc/NetworkManager/system-connections/picarousel-hotspot.nmconnection` est propriété de root en mode `0600`.
3. Sur une installation neuve, scanner l’image **Connexion Wi-Fi** affichée dans le carrousel avec Android et iOS, puis confirmer la connexion au SSID `PiCarousel`. Sur Windows et macOS, utiliser au besoin les identifiants de la console. Vérifier une adresse DHCP dans `192.168.4.0/24` et un masque /24. Ouvrir `http://192.168.4.1/`, se connecter à l’administration et ouvrir le lecteur. Conserver la connexion lorsqu’un système signale l’absence d’Internet.
4. Redémarrer électriquement le Pi. Vérifier le retour du même SSID et du même mot de passe ainsi que l’accès à l’administration par les deux adresses affichées sous le QR. Depuis un client Wi-Fi, `nslookup picarousel.home.arpa 192.168.4.1` doit renvoyer `192.168.4.1` sans Internet.
5. Scanner les deux QR codes avec un second appareil. Vérifier que le QR Wi-Fi crée une connexion et que le QR d’administration ouvre directement le tableau de bord.

## Modification et retour arrière

1. Depuis un téléphone connecté, modifier le SSID et le mot de passe. Après l’interruption, rejoindre le nouveau réseau, revenir dans **Paramètres** et cliquer sur **Confirmer le réseau**. Redémarrer le Pi et vérifier la persistance des nouvelles valeurs.
2. Lancer un autre essai puis laisser passer le délai de trois minutes. Vérifier le retour du dernier SSID et du dernier mot de passe confirmés. Refaire en redémarrant le Pi pendant l’essai, avant la confirmation.
3. Vérifier que l’interface refuse un mot de passe invalide sans redémarrage du point d’accès. Sur un Pi de recette, pour contrôler le chemin d’échec d’activation, rendre temporairement l’interface indisponible pendant le délai d’activation puis la rétablir. Vérifier le retour du profil confirmé. La console permet d’annuler immédiatement l’essai au besoin avec `sudo /usr/libexec/picarousel-hotspot recover`.
4. Brancher Ethernet sur un réseau dont le sous-réseau diffère de `192.168.4.0/24`. Vérifier l’adresse Ethernet et l’accès simultané au hotspot, puis débrancher le câble et vérifier que l’administration reste joignable. Si une liaison Wi-Fi cliente est nécessaire en plus, effectuer l’essai avec une seconde interface.
5. Vérifier avec `systemctl show -p User picarousel.service` que le service web tourne sous `picarousel`. Vérifier qu’un appel de mutation ou de QR Wi-Fi avec une clé d’intégration reçoit `403` et qu’une réponse d’état ne contient aucune clé Wi-Fi.
6. Après avoir confirmé un SSID et un mot de passe personnalisés, lancer `sudo /usr/libexec/picarousel-hotspot reset-password` depuis la console. Vérifier que le SSID est conservé et que la nouvelle image QR permet de rejoindre le réseau. Vérifier sa position et sa durée dans la playlist. Depuis un appareil connecté au hotspot, vérifier que la playlist publique exclut cette image et que sa miniature apparaît dans la médiathèque.

## Diagnostic local

```sh
nmcli device status
nmcli -f NAME,TYPE,DEVICE connection show --active
ip -4 address show dev wlan0
systemctl status picarousel-hotspot.socket picarousel-hotspot-recover.service
journalctl -b -u 'picarousel-hotspot*' -u NetworkManager
```

L’interface reste accessible à l’adresse IP locale sans portail captif. Le test du portail de connexion automatique des téléphones est hors de cette recette.
