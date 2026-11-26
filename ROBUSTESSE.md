# Robustesse en exploitation

PiCarousel sépare la diffusion HDMI de l’administration. Nginx sert la page kiosque, les originaux et le dernier manifeste de secours sur la boucle locale. Ces ressources restent accessibles pendant un arrêt de FastAPI ou une perte du Wi-Fi, tant que Nginx, Chromium et le volume de stockage restent disponibles. Le manifeste ne contient que les entrées actives sans programmation horaire. Il est réécrit quand la configuration utile change.

## Scénarios audités

| Panne | Comportement |
| --- | --- |
| Coupure électrique | L’import synchronise les fichiers et leurs répertoires avant de valider la transaction SQLite en mode `FULL`. Au démarrage, SQLite peut récupérer son journal sur un volume accessible en écriture. Les fichiers finalisés sans référence sont isolés dans `.recovered/` pour examen. |
| Redémarrage pendant un transfert | Les transferts incomplets ne sont jamais publiés. Le démarrage nettoie les répertoires d’import et les brouillons de manifeste abandonnés. |
| Média corrompu | L’import vérifie le contenu et doit pouvoir produire une miniature. En diffusion, le kiosque saute un fichier manquant, illisible ou une vidéo qui cesse de progresser. Il affiche un écran d’attente si la file ne contient plus de média lisible. |
| Base SQLite inaccessible | Le diagnostic reste accessible si l’API démarre en mode dégradé et une nouvelle initialisation est tentée toutes les 20 secondes. Si la base manque alors que des médias ou un manifeste existent, aucune base vide ne les remplace. Le lecteur continue avec les originaux et sa file de secours. |
| Carte SD presque pleine | Le service réserve par défaut 128 Mio et vérifie l’espace avant et pendant l’import. Une insuffisance retourne `507`. |
| Carte SD en lecture seule | Les mutations qui exigent une écriture retournent `503`. Les avances ordinaires se font en mémoire. Un catalogue propre peut être consulté en lecture seule et Nginx peut servir le manifeste et les originaux encore lisibles. |
| Chromium arrêté ou bloqué | systemd relance le kiosque à la sortie du navigateur. La page envoie un signal toutes les 15 secondes à un superviseur local indépendant de l’API. Après 90 secondes sans signal, le superviseur arrête Chromium pour permettre sa relance. |
| FastAPI arrêté | systemd redémarre le service en cas de plantage. Chromium termine l’affichage courant et poursuit avec les entrées sans programmation. Un Chromium relancé pendant la panne peut démarrer à partir du manifeste. Le polling prend le relais du WebSocket et rétablit les échanges. |
| Hotspot perdu | Un timer systemd vérifie le profil dédié chaque minute et tente de le réactiver. Le mécanisme de retour arrière couvre également les essais Wi-Fi non confirmés. La diffusion HDMI reste locale. |
| Téléphone déconnecté pendant un transfert | Une requête multipart interrompue libère les fichiers temporaires. Si la réponse est perdue après validation, consulter la médiathèque avant de réessayer. Le SHA-256 détecte un import déjà validé. |
| Administrateurs simultanés | SQLite sérialise les mutations. L’administration envoie la révision lue lors de l’ouverture d’une playlist. Une révision dépassée reçoit `409` et demande de recharger avant de rééditer. Les intégrations existantes qui omettent `edit_revision` conservent le comportement où la dernière écriture l’emporte. |
| Fichiers volumineux | Un lot actif à la fois, transfert traité progressivement, limites individuelles et cumulées, décodage vidéo borné. Les gros fichiers passent par un fichier temporaire multipart puis par la zone de validation. Prévoir l’espace pour les deux copies avant publication. |
| Playlist modifiée en diffusion | Les modifications ordinaires s’appliquent à la prochaine transition. Une commande explicite garde son effet immédiat. |
| Surchauffe | Le diagnostic signale 75 °C. À partir de 80 °C, un import est refusé avec `503` avant réception ou décodage. La diffusion et la protection thermique du Pi continuent. |
| Heure perdue hors ligne | En l’absence de preuve d’heure fiable, le kiosque diffuse les entrées actives sans date. La programmation revient après réglage manuel ou synchronisation reconnue. |

## Vérifier l’état du Pi

Le diagnostic JSON est disponible à `GET /api/v1/settings/diagnostic` avec la clé principale. Il indique l’accès au catalogue, l’état lecture seule, l’espace disponible et la réserve, le blocage des imports, la température, la confiance dans l’horloge, l’état du hotspot, la présence du manifeste et le dernier signal du kiosque reçu par l’API. La commande `sudo ./scripts/diagnostic.sh` affiche également l’état des services et vérifie la base avec SQLite.

La réserve est réglable avec `PICAROUSEL_DISK_RESERVE_BYTES` dans `/etc/picarousel/picarousel.env`. Le nouveau seuil est lu au redémarrage de l’API. Une réserve préserve de la place pour les opérations courantes de l’application. Les écritures provenant des autres services sont indépendantes de ce seuil.

Les journaux systemd sont conservés en RAM avec rotation, cible de 24 Mio et segments de 4 Mio. Ce réglage s’applique à l’ensemble du journal du Pi après redémarrage. Les journaux détaillés disparaissent au redémarrage, donc capturer le diagnostic avant de redémarrer si la console répond. Les journaux génériques de Nginx suivent la configuration de rotation du système. Le profil Chromium est volatil et son cache HTTP est limité à 16 Mio. Les passages automatiques et signaux de vie n’écrivent pas dans SQLite. Après un redémarrage, le dernier curseur enregistré par une commande et la configuration active déterminent la reprise. [Configuration de journald](https://www.freedesktop.org/software/systemd/man/latest/journald.conf.html)

## Régler l’heure hors ligne

Dans **Paramètres → Date et heure du Pi**, renseigner l’heure locale du téléphone et enregistrer avec la clé principale. Ce réglage désactive la synchronisation réseau et met à jour l’horloge matérielle lorsqu’elle est disponible. La confirmation manuelle reste valable pour le démarrage courant. Au démarrage suivant, la programmation exige une source reconnue, comme une horloge matérielle utilisée au démarrage ou un signal de synchronisation de systemd-timesyncd. Une heure plausible fournie par une RTC peut malgré tout être erronée. Avant un événement, vérifier l’heure affichée sur la page après un démarrage hors ligne. [Documentation de timedatectl](https://www.freedesktop.org/software/systemd/man/latest/timedatectl.html)

## Sauvegarde et reprise

Avant un événement puis après chaque changement important, créer une archive sur un support séparé de la carte SD. Planifier l’opération pendant un créneau calme. L’API est arrêtée pendant la copie cohérente de la base et des fichiers. Le kiosque peut continuer avec sa file de secours. Garder une copie séparée des secrets de déploiement avec des permissions privées.

```sh
sudo ./scripts/backup.sh /mnt/usb/picarousel-evenement.tar.gz
sudo ./scripts/restore.sh /mnt/usb/picarousel-evenement.tar.gz
sudo ./scripts/diagnostic.sh
```

Tester la restauration sur un Pi de recette. Vérifier la playlist active et lire un échantillon de médias jusqu’à leur fin. La restauration contrôle l’archive et la cohérence interne de SQLite avant la bascule. Elle conserve l’arborescence précédente et la remet en service si l’activation échoue. La restauration et la mise à jour demandent suffisamment d’espace pour la copie de travail et les données précédentes. [Procédure d’installation et de maintenance](INSTALLATION.md)

## Validation matérielle restante

Réaliser un essai d’endurance d’au moins 72 heures sans Internet, en priorité sur un Pi 3 B+ à 1080p. Suivre la température, la mémoire et l’espace disque. Débrancher le smartphone pendant un import volumineux. Arrêter Chromium et FastAPI séparément et vérifier la reprise. Couper provisoirement le hotspot et vérifier son retour, y compris au cours d’un essai de configuration. Démarrer hors ligne avec une horloge non fiable et vérifier que les entrées datées reviennent après réglage manuel. Simuler un volume plein puis en lecture seule sur un support de test.

Sur une carte de test et après sauvegarde, répéter les coupures physiques pendant un import, une modification de playlist et une maintenance. Après chaque démarrage, contrôler l’intégrité du catalogue, le contenu des fichiers et la reprise HDMI. Une coupure pendant la restauration peut nécessiter de relancer la restauration depuis l’archive USB. Une carte SD peut perdre des données malgré les synchronisations, devenir illisible ou empêcher le démarrage du système ou de Nginx. Le mécanisme de secours dépend du dernier manifeste publié et des fichiers encore lisibles. Le décodage complet des vidéos, le comportement de la carte SD, la RTC, le watchdog Chromium en session graphique et la tenue thermique restent à valider sur matériel. [Garanties et hypothèses de SQLite](https://www.sqlite.org/atomiccommit.html) · [Gestion thermique du Raspberry Pi](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#frequency-management-and-thermal-control)
