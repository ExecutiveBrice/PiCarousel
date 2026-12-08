# Guide utilisateur de PiCarousel

## Ouvrir l’administration

1. Allumer le Raspberry Pi avec son écran HDMI branché.
2. Scanner l’image **Connexion Wi-Fi** sur l’écran du carrousel et confirmer la connexion au SSID **PiCarousel** ou à son nom personnalisé. L’image se gère depuis la médiathèque et les playlists. Si le téléphone indique que le réseau n’a pas Internet, choisir de rester connecté.
3. Ouvrir [l’administration du Pi](http://192.168.4.1/) pour accéder directement au tableau de bord.

## Préparer une diffusion

1. Dans **Médiathèque**, sélectionner un ou plusieurs JPEG, PNG, GIF, WebP ou MP4. Pour la vidéo sur Pi 3 B+, privilégier un MP4 H.264 jusqu’à 1080p à 30 images/s et vérifier la fluidité sur l’écran cible.
2. Dans **Playlists**, créer une liste, ajouter des médias et les réordonner par glisser-déposer ou avec les boutons Monter et Descendre. Sur chaque média, choisir **Ajustement** pour l’afficher en entier, remplir son cadre en recadrant ou l’étirer. Sur chaque image, choisir aussi le **Format d’affichage** parmi A4 portrait, A4 paysage, 16:9, Instagram (4:5), carré (1:1), Story (9:16) et 4:3. Configurer les durées, le mode de lecture et l’entrée de la nouvelle affiche à droite, puis enregistrer.
3. Activer la playlist. La modification ordinaire prend effet à la prochaine transition. La **Télécommande** permet de couper immédiatement vers un média, puis de reprendre le carrousel.
4. Si des dates de diffusion sont utilisées, vérifier **Paramètres → Date et heure du Pi**. Après un démarrage sans horloge fiable, seules les entrées sans date s’affichent.

## Exploiter l’écran

- Utiliser **Tableau de bord** pour le média diffusé, l’espace disque, la température et l’état du Pi.
- Utiliser **Télécommande** pour jouer, mettre en pause, naviguer, régler le volume ou activer l’écran noir temporaire.
- Utiliser **Paramètres** pour l’orientation, les réglages par défaut, le hotspot. Après un changement Wi-Fi, se reconnecter au nouveau réseau et confirmer l’essai. Sans confirmation, le Pi revient au profil précédent.
- Si l’administration ne répond plus, la diffusion locale peut continuer. En cas d’échec d’import, vérifier la progression, la taille et l’espace disque, puis chercher le fichier dans la médiathèque avant de réessayer.

## API et maintenance

Dans **Paramètres → Mise à jour de PiCarousel**, renseigner au besoin le nom et le mot de passe du Wi-Fi Internet, puis choisir **Rechercher et installer**. Le hotspot peut disparaître pendant le téléchargement. Rejoindre le Wi-Fi de PiCarousel dès son retour et rouvrir les paramètres pour suivre l’installation ou consulter le résultat. Le Pi redémarre après installation.

Si le Pi est hors ligne, télécharger au préalable le fichier signé `.picarousel-update` sur le téléphone. Rejoindre le Wi-Fi de PiCarousel et utiliser **Paramètres → Installer depuis un fichier**.

La [documentation locale](http://192.168.4.1/docs) décrit les commandes. [Swagger UI](http://192.168.4.1/swagger) permet d’essayer l’API sans Internet. Les commandes de sauvegarde, restauration et diagnostic sont décrites dans le [guide d’installation](INSTALLATION.md).
