# Mise en production de PiCarousel 1.0.0

## Conditions de publication

1. Vérifier que le commit candidat contient la version 1.0.0 dans la métadonnée du paquet et dans OpenAPI. Faire passer les deux tâches du [workflow GitHub Actions](.github/workflows/ci.yml) sur le dépôt cible.
2. Exécuter la [recette fonctionnelle](RECETTE_FONCTIONNELLE.md) et la [checklist physique](VALIDATION_RASPBERRY_PI.md) sur les combinaisons annoncées. Archiver les mesures et la fiche de validation avec le rapport. Reporter la publication si une exigence bloquante échoue.
3. Vérifier les avis sur les paquets Python, Swagger UI, le système, le navigateur, FFmpeg et le firmware correspondant à l’image cible. Utiliser les mises à jour de sécurité de l’OS avant de préparer le paquet hors ligne.
4. Signer le tag `v1.0.0` après validation. Préparer l’archive source et les paquets hors ligne à partir de ce commit. Publier leurs sommes SHA-256, l’architecture, l’édition de Raspberry Pi OS et la version de Python utilisées pour chaque variante. Séparer les secrets d’exploitation des livrables publics.

## Déploiement pilote

1. Réserver un Pi en 64 bits, une carte et un support USB. Installer depuis la console en suivant le [guide d’installation](INSTALLATION.md). Configurer le Wi-Fi et la date, puis redémarrer.
2. Réserver le hotspot à l’équipe autorisée. Sans réseau de confiance isolé, utiliser un transport authentifié et chiffré avant d’exposer l’administration. Ne pas joindre de clés, de QR Wi-Fi ni de médias d’exploitation à la release.
3. Importer le lot de l’événement, activer la playlist et vérifier le rendu HDMI. Contrôler `sudo ./scripts/diagnostic.sh`, l’accès depuis le téléphone, l’espace disque, la température et l’heure.
4. Sauvegarder sur USB. Pour une mise à jour, planifier une fenêtre et exécuter `sudo ./scripts/update.sh`, vérifier les services et répéter les tests de lecture et de télécommande.

## Décision de retour arrière

Déclencher le retour arrière si la diffusion autonome, l’administration, la sécurité réseau ou le retour du kiosque échoue. Depuis la console, exécuter `sudo ./scripts/update.sh --rollback` et refaire le diagnostic. Si le catalogue doit être restauré, utiliser `sudo ./scripts/restore.sh /chemin/de/la/sauvegarde.tar.gz`. Lorsque le Pi n’amorce plus, repartir d’une carte de recette compatible et de la sauvegarde séparée. Vérifier la playlist et la lecture sur HDMI avant de remettre le Pi en service.
