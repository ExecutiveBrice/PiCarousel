# Feuille de route de PiCarousel

## 0.1 · Socle

- [x] Arborescence, règles de développement, spécifications et architecture.
- [x] Paquet Python, configuration locale, initialisation SQLite et API de lecture documentée hors ligne.
- [x] Consultation responsive et lecteur HTML pour images et vidéos.
- [x] Configurations Nginx, systemd et kiosque, avec procédure NetworkManager.

## 0.2 · Backend et pilotage

- [x] Gestion et pilotage depuis un client tiers sur le réseau local.
- [x] Imports simples et multiples, validation et miniatures locales, quotas, déduplication et suppression des médias inutilisés.
- [x] Plusieurs playlists, sélection active, ordre, durées, programmation, transitions et mode aléatoire.
- [x] Lecture, pause, reprise, navigation et affichage prioritaire. Le kiosque consomme l’état de l’API et ses notifications WebSocket.
- [x] Schéma OpenAPI, documentation locale, migration de la version 0.1 et tests automatisés du backend.

## Lecteur kiosque

- [x] Carrousel A4 portrait sur écrans portrait et paysage, réglage des durées, du son, du fond, de l'ajustement et de l'entrée à droite.
- [x] Affiches latérales précédente et suivante, miniatures vidéo, actualisation entre deux médias, reconnexion WebSocket et lecture de secours en mémoire.
- [x] Tests du contrat API, de la migration SQLite et de la logique du navigateur.

## Administration mobile

- [x] Accès direct depuis le réseau local, thèmes clair et sombre, tableau de bord et médiathèque.
- [x] Composition de playlists, programmation et sélection de la playlist active.
- [x] Contrôles du kiosque, état confirmé, volume et écran noir.
- [x] Valeurs d’affichage par défaut et réglages système sur Pi configuré.
- [x] PWA d'administration sur HTTPS local et écran de secours en cas de perte de connexion au Pi.
- [x] Transfert d'un paquet signé depuis le téléphone, installation hors ligne et redémarrage depuis les paramètres.
- [ ] Recette de l’administration dans les navigateurs mobiles du parc et validation du changement de hotspot sur Raspberry Pi.

## Réseau autonome

- [x] Profil NetworkManager dédié, DHCP local, WPA2, mot de passe aléatoire et démarrage automatique.
- [x] État du hotspot, QR codes locaux et essai de configuration avec confirmation et retour arrière.
- [x] QR de connexion Wi-Fi ajouté à la playlist active et géré dans la médiathèque.
- [x] Tests de commandes système simulées et procédure de recette réseau physique.

## Robustesse en exploitation

- [x] Continuité de diffusion par Nginx, manifeste local, reconnexion et surveillance de Chromium.
- [x] Imports temporaires, récupération du catalogue, réserve disque, contrôle thermique et journaux bornés.
- [x] Surveillance du hotspot, diagnostic en mode dégradé et réglage manuel de l’heure.
- [x] Tests de panne simulée. [Scénarios et limites](ROBUSTESSE.md)

## 1.0 · Validation terrain

- [x] Audit indépendant du code, régressions de sécurité, Swagger hors ligne et workflow GitHub Actions.
- [ ] Exécuter le workflow sur le dépôt GitHub cible avant de publier v1.0.0.

- [ ] Exécuter la recette de `SPECIFICATIONS.md` sur Pi 3 B+, 4 et 5.
- [ ] Vérifier le redémarrage après coupure de courant, l’absence d’accès Internet et la récupération après une panne d’API ou un fichier illisible.
- [ ] Mener la recette d’endurance hors ligne et de défaillance du stockage décrite dans `ROBUSTESSE.md`.
- [ ] Mesurer la mémoire, le CPU et la fluidité sur Pi 3 B+ et fixer les recommandations de format et de débit.
- [ ] Valider la sauvegarde et la restauration du catalogue et des médias.
- [ ] Valider sur Pi physique l’installation neuve, la session Wayland et la session X11, la désinstallation et le paquet hors ligne. Les scénarios de maintenance sont couverts par des tests locaux simulés.
