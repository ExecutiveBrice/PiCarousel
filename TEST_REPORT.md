# Rapport de tests de PiCarousel 1.0.0

**Date** · 26 novembre 2026  
**Périmètre** · audit local et préparation de la première release. Les cases de validation matérielle restent ouvertes.

## Vérifications exécutées

| Vérification | Environnement et résultat |
| --- | --- |
| Suite Python avec avertissements bloquants | macOS ARM64, Python 3.11.13 et 3.12.10, pytest 9.2.0. **139 tests réussis par environnement** avec `python -m pytest -q -W error`. |
| Suite JavaScript | Node.js 24.19.0. **15 tests réussis** avec `node --test tests/*.test.cjs`. |
| Chrome sans fenêtre | **1 test réussi** avec Playwright, navigateur Chrome local, viewport mobile 390 × 844 et requêtes interceptées. Administration, lecteur, guide et Swagger ont été rendus. Le test a chargé les styles et icônes locaux, puis exécuté `GET /api/v1/health` via Swagger sans requête externe liée aux pages. |
| Analyse statique | Ruff et ShellCheck réussis sur le code et les scripts. `pip check` n’a relevé aucune incohérence sur l’environnement Python 3.12. |
| Roue de distribution | Construction de `picarousel-1.0.0-py3-none-any.whl`, inspection du contenu de la roue et présence du bundle, du CSS, du favicon et des licences Swagger. OpenAPI annonce 1.0.0. |
| Avis Python | `pip-audit` avec la source PyPI sur 25 distributions de l’environnement Python 3.11 à l’issue du correctif. Aucun avis connu signalé sur les versions vérifiées. |
| Avis Swagger | La requête GitHub Advisory Database pour `swagger-ui-dist@5.36.0` et `swagger-ui@5.36.0` a retourné une liste vide. Cette vérification couvre les avis référencés pour ces paquets. |
| Résolution de roues ARM | Résolution des roues Pillow et pydantic-core pour Linux aarch64 et CPython 3.11 réussie. Sur armv7l, la résolution binaire a échoué faute de roue Pillow conforme. L’installateur refuse armhf. |

L’audit initial de dépendances a signalé deux entrées du même avis pour pytest 8.4.2. La version minimale de test est désormais 9.0.3. La suite Python a également signalé un fichier temporaire ouvert sur formulaire tronqué lors de la première correction. La fermeture est maintenant contrôlée en mode avertissements bloquants. Le premier lancement de Chrome dans le sandbox a échoué. Le lancement autorisé a ensuite révélé un sélecteur de titre Swagger trop strict, corrigé avant le passage réussi. La suite Node a signalé que la nouvelle icône manquait dans la liste attendue des ressources, puis ce contrat de test a été mis à jour.

## Tests avec ressources réelles et simulations

| Domaine | Portée couverte |
| --- | --- |
| Données et médias | SQLite locale, écritures temporaires réelles, import et lecture par plages, miniatures, FFmpeg et MP4 H.264 généré pour les tests. La suite exécute ces opérations sur un volume de test. |
| API et sécurité | Requêtes ASGI avec TestClient. Authentification, révocation WebSocket, origines, OpenAPI, ressources locales, chemins, quotas, lots tronqués et interférences concurrentes. |
| Pannes | Le stockage en lecture seule, le manque d’espace, les pannes de service, la perte de temps et le hotspot sont simulés. Le scénario de déconnexion multipart interrompt le flux ASGI et inspecte la fermeture des fichiers temporaires. |
| Lecteur et affichage | Les tests Node simulent éléments, horloges, WebSocket et erreurs vidéo. Chrome a chargé les pages avec un backend ASGI de test. La charge réseau du hotspot, l’accélération vidéo et l’écran HDMI demandent le matériel. |
| Maintenance et droits | Les scripts testent localement l’archive, l’intégrité SQLite et la restauration. Les appels NetworkManager, système, démarrage et reprise Wi-Fi des tests Python sont simulés. |

## Validations restantes

- Le test d’intégration Nginx `tests/nginx_smoke.sh` a été contrôlé par ShellCheck. Son exécution sous Linux ARM64 via Docker a été refusée à l’étape d’autorisation. Le test doit encore tourner sous Linux. Il est inclus dans la CI.
- Exécuter le workflow sur le dépôt GitHub cible. Le runner CI couvre aussi Python 3.13.
- Exécuter la [checklist matérielle](VALIDATION_RASPBERRY_PI.md) sur Pi 3 B+, 4 et 5. Elle couvre Bookworm, les sessions graphiques, les ACL, le Wi-Fi, l’installation hors ligne sur carte vierge, le matériel HDMI, le watchdog et le redémarrage après coupure.
- Documenter les performances et la stabilité avec le lot cible pendant au moins 72 heures. L’audit ne fournit aucune mesure de CPU, mémoire ou débit sur Raspberry Pi physique.
