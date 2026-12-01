# Guide utilisateur de PiCarousel

## Ouvrir l’administration

1. Allumer le Raspberry Pi avec son écran HDMI branché.
2. Scanner l’image **Connexion Wi-Fi** sur l’écran du carrousel et confirmer la connexion au SSID **PiCarousel** ou à son nom personnalisé. L’image se gère depuis la médiathèque et les playlists. Si le téléphone indique que le réseau n’a pas Internet, choisir de rester connecté.
3. Ouvrir [l’administration du Pi](http://192.168.4.1/) pour accéder directement au tableau de bord.

## Installer l'application

1. Connectez votre appareil au Wi-Fi de PiCarousel et ouvrez [l'administration en HTTPS](https://192.168.4.1/) après [configuration du certificat](INSTALLATION.md#activer-linstallation-de-la-pwa-sur-le-hotspot).
2. Dans Chrome ou Edge, utilisez **Installer** dans l'interface ou dans le menu du navigateur. Sur iPhone ou iPad, ouvrez la page dans Safari et utilisez **Partager → Sur l'écran d'accueil**.
3. Lancez **PiCarousel** depuis son icône. Si l'écran **Raspberry Pi inaccessible** s'affiche, rejoignez le Wi-Fi de PiCarousel puis sélectionnez **Réessayer**. Les imports, les réglages et la télécommande nécessitent une connexion au Pi. Une connexion Internet est facultative.

## Préparer une diffusion

1. Dans **Médiathèque**, sélectionner un ou plusieurs JPEG, PNG, GIF, WebP ou MP4. Pour la vidéo sur Pi 3 B+, privilégier un MP4 H.264 jusqu’à 1080p à 30 images/s et vérifier la fluidité sur l’écran cible.
2. Dans **Playlists**, créer une liste, ajouter des médias et les réordonner par glisser-déposer ou avec les boutons Monter et Descendre. Configurer les durées, le mode de lecture et l'entrée de la nouvelle affiche à droite, puis enregistrer.
3. Activer la playlist. La modification ordinaire prend effet à la prochaine transition. La **Télécommande** permet de couper immédiatement vers un média, puis de reprendre le carrousel.
4. Si des dates de diffusion sont utilisées, vérifier **Paramètres → Date et heure du Pi**. Après un démarrage sans horloge fiable, seules les entrées sans date s’affichent.

## Exploiter l’écran

- Utiliser **Tableau de bord** pour le média diffusé, l’espace disque, la température et l’état du Pi.
- Utiliser **Télécommande** pour jouer, mettre en pause, naviguer, régler le volume ou activer l’écran noir temporaire.
- Utiliser **Paramètres** pour l’orientation, les réglages par défaut, le hotspot. Après un changement Wi-Fi, se reconnecter au nouveau réseau et confirmer l’essai. Sans confirmation, le Pi revient au profil précédent.
- Si l’administration ne répond plus, la diffusion locale peut continuer. En cas d’échec d’import, vérifier la progression, la taille et l’espace disque, puis chercher le fichier dans la médiathèque avant de réessayer.

## API et maintenance

Sur le téléphone, télécharger le fichier signé `.picarousel-update` pendant qu'Internet est disponible. Rejoindre le Wi-Fi de PiCarousel, puis sélectionner le fichier dans **Paramètres → Mise à jour de PiCarousel** et choisir **Envoyer, installer et redémarrer**. Au retour du Wi-Fi, rouvrir les paramètres pour retrouver le résultat.

La [documentation locale](http://192.168.4.1/docs) décrit les commandes. [Swagger UI](http://192.168.4.1/swagger) permet d’essayer l’API sans Internet. Les commandes de sauvegarde, restauration et diagnostic sont décrites dans le [guide d’installation](INSTALLATION.md).
