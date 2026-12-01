# Audit de PiCarousel 1.0.0

**Date de l’audit** · 26 novembre 2026  
**Avis** · candidat à la mise en production sur Raspberry Pi OS **64 bits**. La validation matérielle et le premier passage de la CI sur le dépôt GitHub cible restent des conditions de publication.

Le périmètre couvre le code Python et JavaScript, les pages et ressources, les tests, les scripts privilégiés, le déploiement et la documentation. Les résultats d’exécution et la portée des simulations figurent dans [TEST_REPORT.md](TEST_REPORT.md).

L’audit décrit la version examinée au 26 novembre. Depuis le retrait des clés API, le modèle d’accès en vigueur est décrit dans [ARCHITECTURE.md](ARCHITECTURE.md).

## Constats et corrections

| Priorité | Constat | Correction ou condition |
| --- | --- | --- |
| Élevée | La couche multipart pouvait accepter un préfixe valide d’un lot dont la borne finale manquait. Les limites par fichier étaient vérifiées après mise en tampon. | Borne finale obligatoire, fermeture des fichiers sur toutes les sorties de lecture, quotas par fichier et cumulés contrôlés pendant la réception. Réception plafonnée par durée et concurrence limitée à un lot actif. |
| Moyenne | La révocation d’une clé d’intégration laissait son WebSocket déjà ouvert. Le nombre de connexions persistantes n’était pas borné. | Fermeture à la révocation, refus interorigine, plafonds séparés pour les intégrations et le kiosque. |
| Moyenne | L’administration utilisait une clé explicite mais ne validait pas l’origine des mutations. Les pages du lecteur et de documentation avaient une politique de contenu incomplète. | Refus des mutations interorigines, aucune ouverture CORS et politique CSP sur toutes les pages. Le kiosque Nginx autorise la boucle locale pour son watchdog. |
| Moyenne | La documentation locale présentait OpenAPI sans interface Swagger interactive. | Swagger UI 5.36.0 embarqué à `/swagger`, ressources et icônes locales, validateur distant désactivé et aucune persistance de la clé dans Swagger. |
| Moyenne | Le scan de l’environnement initial a associé pytest 8.4.2 à l’avis CVE-2025-71176. | Version minimale relevée à 9.0.3 pour la suite de test. [Avis GitHub](https://github.com/advisories/GHSA-6w46-j5rx-g56g) |
| Condition d’exploitation | La publication se fait en HTTP sur un réseau de confiance et les originaux de la médiathèque sont lisibles sur ce réseau. | Réserver le hotspot à l’équipe autorisée et désactiver son partage avec le public. Un déploiement sur un réseau partagé requiert un transport chiffré authentifié et une politique d’accès aux médias. |

## Analyse technique

- **Architecture et maintenance** — Le worker Uvicorn unique est cohérent avec le curseur, les notifications et le verrou d’import en mémoire. La séparation du catalogue, de la logique de lecture, des routes et de la couche de stockage permet des tests ciblés. Garder un seul worker tant que ces états restent locaux au processus. L’installateur est le composant le plus complexe. Ses bascules et ses retours arrière font l’objet de simulations.
- **CPU et mémoire** — Le navigateur lit un média à la fois et précharge au plus le suivant. Les cycles n’écrivent pas dans SQLite. Les imports bornent la taille, le nombre de fichiers, la quantité de pixels et le temps des outils vidéo. Les entrées de playlist sont limitées à 1 000. Le tableau de bord et les notifications peuvent encore augmenter la charge avec beaucoup de clients. Aucun seuil de performance sur Pi n’a été mesuré ici.
- **Stockage et ressources** — Transactions SQLite paramétrées, publication atomique, réserve disque, nettoyage, journaux bornés, profil Chromium volatil et procédures de sauvegarde et de retour arrière. Les gros imports nécessitent l’espace de mise en tampon et de staging. Les contrôles électriques et la récupération après un crash du support restent matériels. [Robustesse](ROBUSTESSE.md)
- **ARM et générations** — Les roues natives Pillow et pydantic-core ont été résolues pour CPython 3.11 aarch64. Le portail PyPI n’a pas fourni de roue Pillow conforme aux contraintes testées pour armv7l. L’installateur refuse `armhf`. Le 32 bits reste hors périmètre de la release, y compris si des paquets locaux permettent une compilation. Les Pi 3 B+, 4 et 5 sont les cibles de la recette 64 bits. [Raspberry Pi OS](https://www.raspberrypi.com/documentation/computers/os.html)
- **Hors ligne** — Le runtime ne dépend d’aucun CDN. Les téléchargements APT, Python, Chromium de test et les consultations d’avis de sécurité concernent la préparation ou la CI. Le rendu Chromium, le paquet hors ligne sur système vierge et le démarrage sans WAN ont des niveaux de validation distincts dans le rapport.

## Analyse de sécurité

| Sujet | Contrôle examiné | Limite restante |
| --- | --- | --- |
| Authentification et clés | Clé principale aléatoire sur installation, clés d’intégration stockées sous forme d’empreinte, comparaisons adaptées, en-tête explicite, restrictions propriétaire et loopback, révocation WebSocket. | La clé principale est un secret local à protéger. Préserver la confidentialité de la session sur le réseau. |
| CSRF, XSS et CORS | Aucune session par cookie. Les mutations exigent une clé et vérifient l’origine. Les libellés de l’interface sont affectés via `textContent`. CSP, anti-framing et MIME explicites. | Swagger autorise les styles en ligne pour son rendu. Le script reste limité aux ressources de même origine. |
| SQL | Requêtes paramétrées. Les fragments SQL construits proviennent de constantes du programme, dont les numéros de schéma. | Une base manipulée par un opérateur privilégié reste hors du périmètre d’intégrité applicatif. |
| Commandes | Arguments séparés et validations pour les noms, l’horodatage, le Wi-Fi et les identifiants. Le socket privilégié limite les opérations exposées. | Valider les permissions, le routage et les commandes sur l’OS exact utilisé. |
| Chemins | Identifiants numériques, formats fermés, refus des liens de médias, extraction d’archive confinée. Nginx refuse les liens et ne sert directement des originaux qu’en loopback. | Utiliser des sauvegardes et paquets hors ligne issus d’une source de confiance. |
| Fichiers et stockage | Formats déterminés par le contenu, validation Pillow, FFmpeg sans références extérieures et avec délais, seuil de disque et limites multipart. | Un fichier validé peut encore présenter une corruption après sa première image. Le lecteur saute les médias illisibles. Les quotas ne couvrent pas les écritures des autres services. |
| Permissions et informations | Services API et kiosque séparés sans root, SQLite privé, ACL Nginx de traversée, secrets hors journaux applicatifs, diagnostic et QR Wi-Fi protégés. | Vérifier les droits effectifs sur la cible et sur le support USB. Les médias publics sont accessibles aux appareils connectés au réseau autorisé. |
| Dépendances | Avis PyPI pour les versions résolues. Recherche d’avis GitHub pour la version de Swagger distribuée et licences conservées. CI configurée pour répéter ces contrôles. | Les contrôles d’avis ne constituent pas une analyse exhaustive du code tiers. La validation des paquets et du firmware de Raspberry Pi OS reste liée à la cible. |

L’avis matériel reste soumis à la [checklist Raspberry Pi](VALIDATION_RASPBERRY_PI.md) et à la [procédure de mise en production](MISE_EN_PRODUCTION.md).
