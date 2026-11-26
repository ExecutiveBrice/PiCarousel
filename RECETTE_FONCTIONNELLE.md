# Recette fonctionnelle de PiCarousel 1.0.0

Préparer un Pi ou un environnement de recette isolé, un téléphone, des clés de test et un petit lot JPEG, PNG, GIF, WebP et MP4 H.264. Utiliser uniquement des médias de test. Reporter pour chaque ligne le résultat, la cible, la date et une preuve courte.

| Étape | Action et résultat attendu |
| --- | --- |
| 1 · Démarrage | Allumer, connecter le téléphone au Wi-Fi et ouvrir l’administration. La lecture sans playlist affiche un écran d’attente. |
| 2 · Accès | Essayer une clé absente, invalide, d’intégration puis principale. L’intégration pilote la lecture et les playlists. Les réglages système et les clés exigent la clé principale. |
| 3 · Import | Importer le lot, vérifier la progression et les miniatures. Refaire un import identique, soumettre un fichier inadapté, puis demander la suppression d’un média référencé. Vérifier les messages de rejet et l’absence de modification partielle. |
| 4 · Playlist | Créer, dupliquer, réordonner, programmer, désactiver et activer une liste. Ouvrir la même liste depuis deux sessions et vérifier que le second enregistrement est refusé si sa révision est ancienne. |
| 5 · Diffusion | Vérifier les formats, les durées, le plein écran, l’ajustement, les transitions et le volume sur l’écran cible. Une modification ordinaire attend la transition. L’affichage prioritaire prend effet immédiatement. |
| 6 · Télécommande | Tester pause, reprise, suivant, précédent, priorité, retour au carrousel et écran noir. Comparer le résultat à l’état confirmé dans le tableau de bord. |
| 7 · API hors ligne | Couper Internet. Consulter la documentation et ouvrir Swagger. Essayer `GET /api/v1/health`, puis une route protégée avec une clé d’intégration. Vérifier l’absence de requête externe liée aux pages. |
| 8 · Intégration | Ouvrir les notifications avec une clé dédiée. Modifier une playlist, vérifier la notification, révoquer la clé et vérifier la fermeture de l’abonnement. |
| 9 · Horloge et réseau | Modifier le SSID avec confirmation, puis refaire un essai sans confirmer. Vérifier le retour arrière, le QR code et la date après un démarrage hors ligne. |
| 10 · Continuité | Interrompre la connexion du téléphone pendant un import, arrêter l’API puis Chromium et relancer. Tester une sauvegarde et une restauration sur un support séparé. |

Critères de sortie · toutes les fonctions utilisées pendant l’événement passent sur le matériel cible et les écarts sont consignés. Les tests de panne détaillés sont dans la [checklist physique](VALIDATION_RASPBERRY_PI.md).
