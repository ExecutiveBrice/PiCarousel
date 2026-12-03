# Recette réseau sur Raspberry Pi

Exécuter ces essais depuis une console HDMI ou série disponible pendant toute la recette. Utiliser un Raspberry Pi sous Raspberry Pi OS Bookworm ou supérieur avec NetworkManager, et un navigateur client sur Android, iOS, Windows et macOS. Pour valider plusieurs modèles, conserver la version de Raspberry Pi OS, la référence de l’interface Wi-Fi et la version de NetworkManager avec les résultats.

## Installation et démarrage

1. Installer l’application, les dépendances système et la configuration Nginx du dépôt. Régler le pays Wi-Fi avec `raspi-config`. Débrancher Ethernet et désactiver les données mobiles du téléphone.
2. Repérer l’interface Wi-Fi avec `nmcli device status` et lancer `sudo sh deploy/network/install-hotspot.sh wlan0`, en adaptant l’interface. Relever les identifiants avec `sudo /usr/libexec/picarousel-hotspot credentials`. Vérifier que le fichier `/etc/NetworkManager/system-connections/picarousel-hotspot.nmconnection` est propriété de root en mode `0600`.
3. Sur une installation neuve, scanner l’image **Connexion Wi-Fi** affichée dans le carrousel avec Android et iOS, puis confirmer la connexion au SSID `PiCarousel`. Sur Windows et macOS, utiliser au besoin les identifiants de la console. Vérifier une adresse DHCP dans `192.168.4.0/24` et un masque /24. Ouvrir `http://192.168.4.1/`, se connecter à l’administration et ouvrir le lecteur. Conserver la connexion lorsqu’un système signale l’absence d’Internet.
4. Redémarrer électriquement le Pi. Vérifier que le SSID et le mot de passe sont conservés et que l’administration est accessible sans Internet à l’adresse `http://192.168.4.1/` affichée sous le QR.
5. Scanner les deux QR codes avec un second appareil. Vérifier que le QR Wi-Fi crée une connexion et que le QR d’administration ouvre directement le tableau de bord.

## Modification et retour arrière

1. Depuis un téléphone connecté, modifier le SSID et le mot de passe. Après l’interruption, rejoindre le nouveau réseau, revenir dans **Paramètres** et cliquer sur **Confirmer le réseau**. Redémarrer le Pi et vérifier la persistance des nouvelles valeurs.
2. Lancer un autre essai puis laisser passer le délai de trois minutes. Vérifier le retour du dernier SSID et du dernier mot de passe confirmés. Refaire en redémarrant le Pi pendant l’essai, avant la confirmation.
3. Vérifier que l’interface refuse un mot de passe invalide sans redémarrage du point d’accès. Sur un Pi de recette, pour contrôler le chemin d’échec d’activation, rendre temporairement l’interface indisponible pendant le délai d’activation puis la rétablir. Vérifier le retour du profil confirmé. La console permet d’annuler immédiatement l’essai au besoin avec `sudo /usr/libexec/picarousel-hotspot recover`.
4. Brancher Ethernet sur un réseau dont le sous-réseau diffère de `192.168.4.0/24`. Vérifier l’adresse Ethernet et l’accès simultané au hotspot, puis débrancher le câble et vérifier que l’administration reste joignable. Si une liaison Wi-Fi cliente est nécessaire en plus, effectuer l’essai avec une seconde interface.
5. Vérifier avec `systemctl show -p User picarousel.service` que le service web tourne sous `picarousel`. Vérifier qu'une réponse d'état ne contient aucune clé Wi-Fi.
6. Après avoir confirmé un SSID et un mot de passe personnalisés, lancer `sudo /usr/libexec/picarousel-hotspot reset-password` depuis la console. Vérifier que le SSID est conservé et que la nouvelle image QR permet de rejoindre le réseau. Vérifier sa position et sa durée dans la playlist. Depuis un appareil connecté au hotspot, vérifier que la playlist publique exclut cette image et que sa miniature apparaît dans la médiathèque.

## Diagnostic local

Lancer cette commande depuis la console du Pi juste après une tentative de connexion depuis le téléphone.

```sh
sudo sh scripts/diagnostic.sh --wifi
```

Ajouter le nom de l'interface après `--wifi` pour la choisir explicitement. Les mesures d'association et de canal sont disponibles si `iw` est installé.

| Étape | Observation attendue |
| --- | --- |
| Radio | Wi-Fi activé, interface en mode `AP` sur le canal 6 en 2,4 GHz et profil `PiCarousel-hotspot` actif sur `192.168.4.1/24`. |
| Association | Le téléphone apparaît parmi les stations associées, ou la tentative est visible dans les journaux. Oublier le réseau enregistré et ressaisir le mot de passe affiché par `sudo /usr/libexec/picarousel-hotspot credentials` pour tester sans QR. Sous Windows, `netsh wlan show interfaces` affiche après connexion l'authentification WPA2-Personal et le chiffrement CCMP. |
| DHCP | `dnsmasq` écoute en UDP sur le port 67, le téléphone obtient une adresse `192.168.4.x` et les journaux peuvent montrer un `DHCPACK`. Les voisins IPv4 sont une indication complémentaire après du trafic. |
| HTTP | La sonde locale reçoit l'état de santé via Nginx. Depuis le téléphone, ouvrir `http://192.168.4.1/` et accepter de conserver la connexion Wi-Fi si le téléphone indique l'absence d'Internet. |

Pour réappliquer le profil confirmé après mise à jour, lancer `sudo /usr/libexec/picarousel-hotspot repair` depuis la console. L'opération annule un éventuel essai en cours et déconnecte brièvement les clients Wi-Fi. Après la reconnexion, vérifier que les identifiants confirmés fonctionnent encore et que le test HTTP passe.
