# Guide utilisateur de PiCarousel

## Ouvrir l’administration

1. Allumer le Raspberry Pi avec son écran HDMI branché.
2. Connecter le téléphone au SSID **PiCarousel** ou à son nom personnalisé. Utiliser le QR Wi-Fi fourni par l’opérateur. Si le téléphone indique que le réseau n’a pas Internet, choisir de rester connecté.
3. Ouvrir [l’administration du Pi](http://192.168.4.1/) et saisir la clé principale obtenue auprès de l’opérateur. Elle reste en mémoire dans la page jusqu’à la déconnexion ou au rechargement.

## Préparer une diffusion

1. Dans **Médiathèque**, sélectionner un ou plusieurs JPEG, PNG, GIF, WebP ou MP4. Pour la vidéo sur Pi 3 B+, privilégier un MP4 H.264 jusqu’à 1080p à 30 images/s et vérifier la fluidité sur l’écran cible.
2. Dans **Playlists**, créer une liste, ajouter des médias et les réordonner par glisser-déposer ou avec les boutons Monter et Descendre. Configurer les durées, le mode de lecture et les transitions, puis enregistrer.
3. Activer la playlist. La modification ordinaire prend effet à la prochaine transition. La **Télécommande** permet de couper immédiatement vers un média, puis de reprendre le carrousel.
4. Si des dates de diffusion sont utilisées, vérifier **Paramètres → Date et heure du Pi**. Après un démarrage sans horloge fiable, seules les entrées sans date s’affichent.

## Exploiter l’écran

- Utiliser **Tableau de bord** pour le média diffusé, l’espace disque, la température et l’état du Pi.
- Utiliser **Télécommande** pour jouer, mettre en pause, naviguer, régler le volume ou activer l’écran noir temporaire.
- Utiliser **Paramètres** pour l’orientation, les réglages par défaut, le hotspot et les clés d’intégration. Après un changement Wi-Fi, se reconnecter au nouveau réseau et confirmer l’essai. Sans confirmation, le Pi revient au profil précédent.
- Si l’administration ne répond plus, la diffusion locale peut continuer. En cas d’échec d’import, vérifier la progression, la taille et l’espace disque, puis chercher le fichier dans la médiathèque avant de réessayer.

## API et maintenance

La [documentation locale](http://192.168.4.1/docs) décrit les commandes. [Swagger UI](http://192.168.4.1/swagger) permet d’essayer l’API sans Internet. Transmettre une clé d’intégration dédiée aux applications tierces et réserver la clé principale à l’opérateur. Les commandes de sauvegarde, restauration et diagnostic sont décrites dans le [guide d’installation](INSTALLATION.md).
