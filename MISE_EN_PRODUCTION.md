# Mise en production de PiCarousel

## Conditions de publication

1. Renseigner la version dans `src/picarousel/__init__.py`. Cette valeur alimente la métadonnée du paquet et OpenAPI. Faire passer le [workflow GitHub Actions](.github/workflows/ci.yml) sur le commit candidat.
2. Exécuter la [recette fonctionnelle](RECETTE_FONCTIONNELLE.md) et la [checklist physique](VALIDATION_RASPBERRY_PI.md) sur les combinaisons annoncées. Archiver les mesures et la fiche de validation avec le rapport. Reporter la publication si une exigence bloquante échoue.
3. Vérifier les avis sur les paquets Python, Swagger UI, le système, le navigateur, FFmpeg et le firmware correspondant à l’image cible. Utiliser les mises à jour de sécurité de l’OS avant de préparer le paquet hors ligne.
4. Après validation, pousser sur `main` un commit dont le titre est exactement `release/MAJEUR.MINEUR.CORRECTIF`, par exemple `release/1.1.2`. Ce commit doit être le dernier du push et son titre doit correspondre à la version du paquet. Après les vérifications, GitHub Actions crée le tag `vMAJEUR.MINEUR.CORRECTIF` sur ce commit et publie l’archive arm64 avec `SHA256SUMS`. Pour une publication suivante, augmenter la version avant de pousser le commit de publication.
5. Pour une installation sans Internet ou une mise à jour depuis le téléphone, préparer le paquet hors ligne correspondant à l’image cible à partir du même commit. Indiquer sa somme SHA-256, l’architecture, l’édition de Raspberry Pi OS et la version de Python. Séparer les secrets d’exploitation des livrables publics. [Préparation et signature du paquet](INSTALLATION.md#préparer-un-paquet-hors-ligne)

## Déploiement pilote

1. Réserver un Pi en 64 bits, une carte et un support USB. Installer depuis la console en suivant le [guide d’installation](INSTALLATION.md). Configurer le Wi-Fi et la date, puis redémarrer.
2. Réserver le hotspot à l’équipe autorisée. Sans réseau de confiance isolé, utiliser un transport authentifié et chiffré avant d’exposer l’administration. Ne pas joindre de clés, de QR Wi-Fi ni de médias d’exploitation à la release.
3. Importer le lot de l’événement, activer la playlist et vérifier le rendu HDMI. Contrôler `sudo ./scripts/diagnostic.sh`, l’accès depuis le téléphone, l’espace disque, la température et l’heure.
4. Sauvegarder sur USB. Pour une mise à jour, planifier une fenêtre et exécuter `sudo ./scripts/update.sh`, vérifier les services et répéter les tests de lecture et de télécommande.

## Décision de retour arrière

Déclencher le retour arrière si la diffusion autonome, l’administration, la sécurité réseau ou le retour du kiosque échoue. Depuis la console, exécuter `sudo ./scripts/update.sh --rollback` et refaire le diagnostic. Si le catalogue doit être restauré, utiliser `sudo ./scripts/restore.sh /chemin/de/la/sauvegarde.tar.gz`. Lorsque le Pi n’amorce plus, repartir d’une carte de recette compatible et de la sauvegarde séparée. Vérifier la playlist et la lecture sur HDMI avant de remettre le Pi en service.
