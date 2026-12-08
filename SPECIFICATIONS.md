# Spécifications de PiCarousel

PiCarousel transforme un Raspberry Pi relié en HDMI en afficheur autonome. Une fois préparé, le Pi fournit son propre réseau Wi-Fi. Le kiosque continue de diffuser lorsque les téléphones sont déconnectés.

## Exigences produit

| Exigence | Comportement |
| --- | --- |
| Médiathèque | Importer entre 1 et 8 fichiers. Détecter le format à partir du contenu, calculer le SHA-256, créer une miniature JPEG et publier tout le lot dans une transaction. |
| Formats | JPEG, PNG, WebP, GIF et MP4. H.264 est le codec MP4 recommandé. Le lecteur Chromium détermine la prise en charge effective des autres codecs. |
| Stockage | Consulter l’espace disque. Détecter les doublons octet pour octet. Supprimer un média seulement s’il est absent de toutes les playlists et inutilisé par le lecteur. |
| Playlists | Créer, consulter, remplacer et supprimer une playlist inactive. Une seule playlist est active à la fois. Chaque média apparaît au plus une fois dans une playlist. |
| Programmation | Définir l’ordre, l’activation et une durée facultative par entrée. Le début de diffusion est inclusif et la fin est exclusive. Les horodatages contiennent un fuseau et sont comparés en UTC. |
| Diffusion | Boucler en mode séquentiel ou aléatoire sur les écrans portrait et paysage. L’affiche principale est centrée au premier plan et son cadre touche au moins deux bords opposés de l’écran en conservant le format choisi. À chaque avance, elle recule vers la gauche, celle de droite prend sa place et la suivante arrive à droite. Choisir une entrée directe, en fondu ou en glissement pour la nouvelle affiche de droite. Régler le fond et le son par playlist, l’ajustement par média et le format du cadre par image. |
| Pilotage | Démarrer, mettre en pause, reprendre, passer au média suivant ou précédent et afficher immédiatement un média prioritaire. À sa fin, retrouver la position et le mode de lecture précédents. |
| Résilience | Continuer avec les médias locaux non programmés quand l’API ou l’horloge est indisponible. Reprendre à partir du manifeste de secours après un redémarrage du kiosque. Sauter les médias illisibles, afficher l’attente si la file est vide et se resynchroniser après reconnexion. |
| Intégrations | Proposer une API REST versionnée et un WebSocket de notifications. Donner accès à la gestion et au contrôle depuis le réseau local sans clé API. |
| Administration mobile | Importer et gérer les médias, composer les playlists, suivre le Pi et télécommander le kiosque depuis le navigateur du smartphone. Les réglages système requièrent un Pi configuré pour autoriser ces opérations. |
| Autonomie | Fournir DHCP, Wi-Fi, interface, API et lecteur à partir du Pi. Démarrer les services et le kiosque à la mise sous tension. |

## Règles de lecture

- Une image dure 8 secondes par défaut. Une vidéo sans durée configurée se termine naturellement. Une vidéo à laquelle on attribue une durée est coupée ou répétée suivant la durée choisie.
- Une modification ou une activation ordinaire de playlist attend la fin du média à l’écran. Pause, reprise, navigation manuelle, priorité et activation avec `immediate=true` prennent effet dès réception.
- En mode aléatoire, chaque média éligible apparaît une fois par tour. L’ordre est conservé pendant la session et renouvelé au redémarrage explicite de la lecture ou à la sélection d’une playlist. Le média précédent suit cet ordre.
- La commande `play` repart du début de la file. `resume` reprend la lecture courante. `pause` conserve le temps restant, et conserve aussi la position vidéo dans le Chromium ouvert.
- Un média prioritaire interrompt la playlist et démarre sa propre lecture. Il peut être remplacé par un autre média prioritaire. Une fois la priorité terminée, le kiosque repart au début de l’entrée précédente si elle est encore éligible, ou à la première entrée éligible. Le statut de pause initial est restauré.
- L’heure du Raspberry Pi doit être réglée pour que la programmation corresponde aux heures souhaitées pendant une utilisation sans Internet.

Le contrat complet des routes REST est exposé par `/openapi.json`. La page locale `/docs` précise la sémantique du pilotage et du WebSocket.

## Critères de recette sur Raspberry Pi

1. Démarrer à froid avec HDMI raccordé, Ethernet débranché et sans réseau Wi-Fi externe. Le SSID `PiCarousel` apparaît et Chromium affiche `/player` automatiquement.
2. Sur une installation neuve, scanner l’image **Connexion Wi-Fi**, ajoutée automatiquement à la playlist active. Confirmer la connexion du smartphone au hotspot et vérifier qu’il obtient une adresse IPv4. Ouvrir `http://192.168.4.1/`, affichée sous le QR.
3. Importer via l'API un JPEG, un GIF animé et un MP4 H.264. Réordonner la playlist avec l'image **Connexion Wi-Fi**, puis la retirer. Vérifier sur l'écran HDMI le ratio A4 portrait, le mouvement des trois affiches, la boucle et la lecture vidéo au centre.
4. Appeler pause, reprise, suivant, précédent et affichage prioritaire depuis un client REST tiers. Observer la notification WebSocket et vérifier la reprise de la playlist sur l’écran. Vérifier que les commandes fonctionnent depuis le hotspot sans clé API.
5. Sur un Pi sans Ethernet, déclencher une mise à jour GitHub avec un Wi-Fi Internet valide. Vérifier que le hotspot revient avant l’installation, puis que le Pi redémarre, relance le kiosque et affiche le résultat. Réessayer avec un mot de passe erroné et vérifier le retour du hotspot et l’affichage de l’échec. Couper l’alimentation pendant le téléchargement et vérifier la récupération du hotspot au démarrage.
5. Redémarrer l’API pendant la lecture. Vérifier la reconnexion du lecteur, la persistance du catalogue et de l’état logique après redémarrage du Pi, et le comportement si un fichier est illisible.
6. Répéter sur Pi 3 B+, 4 et 5. Mesurer CPU, mémoire et fluidité pendant au moins 30 minutes sur le Pi 3 B+ avec des vidéos jusqu’à 1080p à 30 images/s. Fixer un budget de ressources d’après les mesures.

La recette de l'interface d'administration complète inclut l'import, la suppression, la réorganisation persistante et le contrôle de lecture depuis le navigateur du smartphone, sans accès Internet. La [recette de robustesse](ROBUSTESSE.md) détaille les essais de coupure, de stockage, d'horloge et d'endurance.
