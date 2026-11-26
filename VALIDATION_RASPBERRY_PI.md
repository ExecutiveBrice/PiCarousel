# Checklist de validation sur Raspberry Pi physique

Remplir une fiche par combinaison Pi 3 B+, Pi 4 et Pi 5. Consigner le modèle, la RAM, le stockage, la version de Raspberry Pi OS, la sortie de `dpkg --print-architecture`, la session graphique, la résolution HDMI, les versions de Chromium et FFmpeg, le commit et les résultats. Les cases ci-dessous sont à remplir sur la cible.

## Installation et droits

- [ ] Installer sur une carte vierge sous Raspberry Pi OS Bookworm ou supérieur **arm64**. Tester l’installation connectée et l’installation depuis un paquet hors ligne correspondant à l’image.
- [ ] Relancer l’installation et vérifier la conservation du catalogue, des clés et du hotspot. Valider Wayland/labwc et X11 sur les configurations proposées.
- [ ] Vérifier `nginx -t`, les services systemd, le socket privilégié, les permissions du fichier d’environnement, de la base et des archives. Vérifier les UID non root des processus FastAPI et Chromium.
- [ ] Vérifier les ACL Nginx et les restrictions loopback des ressources de secours. Vérifier qu’un appareil hors du réseau autorisé ne peut pas accéder au site.
- [ ] Débrancher Ethernet et toute connexion Internet. Refaire la recette depuis Android et iOS, puis depuis Windows ou macOS si utilisés sur l’événement. [Recette réseau](NETWORK_VALIDATION.md)

## Diffusion, rétablissement et mesures

- [ ] Vérifier le démarrage automatique en HDMI, le plein écran, la lecture JPEG/GIF/MP4 H.264, le portrait et le paysage, les transitions, le son et les commandes.
- [ ] Charger l’administration, `/docs`, `/swagger`, leurs styles, scripts et icônes avec le WAN coupé. Vérifier dans l’onglet Réseau qu’aucune requête du document ne sort du Pi.
- [ ] Arrêter séparément Chromium et FastAPI. Simuler Chromium figé en suspendant son processus de test, puis mesurer sa relance. Vérifier la diffusion et la reprise de l’API sans changer arbitrairement le média courant.
- [ ] Couper le hotspot, interrompre un import depuis un téléphone et vérifier la récupération automatique ainsi que l’absence de fichiers partiels publiés.
- [ ] Simuler le stockage plein, le volume en lecture seule et l’absence de SQLite avec une carte de test. Vérifier l’affichage de secours et le diagnostic. Simuler un fichier illisible et confirmer son saut.
- [ ] Démarrer avec une horloge non fiable et régler l’heure depuis l’administration. Vérifier la programmation et la conservation de la date après redémarrage selon la RTC du Pi.
- [ ] Sur une carte de test, simuler les coupures électriques aux étapes décrites dans le guide de robustesse. Consigner toute corruption, attente ou perte de données.
- [ ] Faire tourner 72 heures sans Internet. Noter les températures, le CPU, la mémoire, l’espace libre, les images perdues, les redémarrages et les erreurs. Sur Pi 3 B+, mesurer spécifiquement à 1080p avec le lot prévu et un import simultané.
- [ ] Sauvegarder vers USB, restaurer sur une carte de recette et vérifier la diffusion. Tester une mise à jour et son retour arrière.

Date, matériel, observations et décision de validation à consigner avec le [rapport de tests](TEST_REPORT.md).
