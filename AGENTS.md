# Règles de développement de PiCarousel

## Contraintes

- Cibler Raspberry Pi 3 B+, 4 et 5 sous Raspberry Pi OS Bookworm ou supérieur avec Python 3.11 au minimum.
- Garder l’exécution locale et autonome. Servir les pages, les scripts, les styles, les médias et la documentation depuis le Pi. Utiliser les polices système.
- Conserver FastAPI, Pydantic et le module standard `sqlite3`. Justifier toute dépendance supplémentaire.
- Écrire le frontend en HTML, CSS et JavaScript natifs. Éviter les tâches permanentes, les animations coûteuses et le chargement simultané de plusieurs vidéos.
- Déployer nativement avec Chromium en kiosque, NetworkManager, Nginx et systemd. Exécuter l’API et le navigateur sous des comptes non privilégiés.

## Organisation et contrats

- Placer le code Python sous `src/picarousel/`, les pages et ressources locales dans `web/` et les configurations système dans `deploy/`.
- Garder les routes HTTP et les contrôles d’origine dans `api.py`, les contrats dans `models.py` et l’assemblage ASGI dans `app.py`. Placer la gestion du stockage dans `media.py`, les règles de diffusion dans `playback.py` et le cycle de vie SQLite dans `catalog.py`.
- Garder les mutations NetworkManager dans l’auxiliaire privilégié du profil PiCarousel. Ne jamais donner au service web une autorisation NetworkManager générale ni transmettre une clé Wi-Fi en argument de commande.
- Versionner les routes REST sous `/api/v1`. Mettre à jour les modèles OpenAPI, la page `/docs` et les tests lorsqu’un contrat change.
- Paramétrer les requêtes SQLite. Versionner le schéma avec `PRAGMA user_version` et tester les migrations avec une base existante.
- Résoudre les chemins de médias à partir d’identifiants et de formats validés. Garder les libellés utilisateur hors des chemins de stockage.
- Donner accès aux opérations d’administration sans authentification depuis le réseau local de PiCarousel. Réserver les routes internes du kiosque à la boucle locale. Garder les secrets, les médias et les données de déploiement hors du dépôt.
- Garder la validation et la génération des miniatures sur le Pi. Restreindre les formats ouverts par Pillow et les protocoles utilisés par FFmpeg. Publier les notifications après validation des transactions.

## Vérification

- Installer les dépendances de test avec `python -m pip install -e '.[test]'`, puis lancer `python -m pytest`.
- Utiliser un répertoire temporaire par test et éviter le réseau dans les tests automatisés. Générer localement les fichiers de test vidéo avec FFmpeg et `libx264`.
- Documenter les hypothèses, les décisions et les limites dans `ARCHITECTURE.md`. Garder les critères matériels dans `SPECIFICATIONS.md` et l’état d’avancement dans `ROADMAP.md`.
