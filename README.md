# Papafly Laser Control

Console Web en français pour la découpeuse Papafly. Elle fonctionne sur un
Raspberry Pi Zero 2 W relié en USB à l’Arduino Mega 2560 avec MarlinLaser.

## Installation sur le Raspberry Pi

Installe Raspberry Pi OS Lite avec Raspberry Pi Imager. Pendant la
personnalisation, renseigne le Wi-Fi et active SSH. Copie ce dossier sur
le Pi. Dans ta session SSH sur le Pi, installe la bibliothèque USB série et
lance l’installateur depuis le dossier :

```sh
sudo apt install python3-serial
cd ~/Papafly-Laser-Control
bash installer-service.sh
```

Le script installe un service qui démarre avec le Pi. Il écoute sur
`192.168.0.100:8080`. L’identifiant Web est `papafly` et tu choisis
son mot de passe à la première installation. Après une mise à jour des
fichiers, redémarre le service avec `sudo systemctl restart papafly`
lorsque la machine est à l’arrêt.

## Usage quotidien

1. Importe un G-code ou choisis **Préparer** dans la bibliothèque du Pi.
   Papafly vérifie le parcours dans la table configurée et affiche
   l’aperçu. La durée présentée est indicative, hors accélérations.
2. Règle séparément **Coupe** et **À vide**, ou choisis un profil matière.
   Un champ vide conserve l’avance programmée dans le G-code pour cette
   catégorie. Le profil peut mémoriser l’une ou les deux valeurs. Une
   modification des avances change le fichier préparé, à retransférer.
   Les commandes de puissance du fichier sont conservées.
3. Machine à l’arrêt et laser physiquement hors tension, envoie le
   fichier sur la carte SD laissée dans l’Arduino. Le transfert s’exécute
   en arrière-plan, avec une progression affichée dans le navigateur.
   Utilise **Home auto** avant de lancer.
4. Lorsque la machine est prête, **Lancer la découpe SD** sélectionne
   le fichier sur la carte et demande à Marlin de le démarrer. Les segments
   colorés correspondent aux mouvements lus sur la carte. La lecture peut
   précéder leur exécution. Le viseur affiche la position planifiée par
   Marlin, sans synchroniser le planificateur. Lorsqu’une réponse tarde,
   le tableau de bord conserve le dernier relevé et signale l’attente.
   Pour éviter de redémarrer l’Arduino pendant la découpe, le suivi
   n’ouvre pas automatiquement une nouvelle connexion USB.

Le panneau Carte SD liste et supprime les G-codes présents à sa racine.
Il permet aussi de récupérer l’export préparé. La bibliothèque du Pi
conserve les **fichiers d’origine**, permet de les rechercher et de les
télécharger à nouveau. Supprimer un fichier de la bibliothèque ne touche
pas sa copie sur la carte de l’Arduino.

Le panneau **Commande machine** regroupe les axes X et Y, le choix du
pas (1, 5, 10 ou 50 mm) et **Home auto**. Les déplacements manuels sont
bornés par les dimensions enregistrées de la table. Dans **Parcours XY**,
le bouton **Pointer** arme un déplacement unique vers le prochain point
cliqué. Le bouton **Table** permet d’afficher toute la surface. Les
glissements déplacent la vue et la touche Échap quitte le mode Pointer.
L’avance manuelle accepte les valeurs supérieures à 2 400 mm/min.
Papafly applique les limites d’axe rapportées par Marlin selon la
direction du mouvement. Le viseur animé est une estimation basée sur
ces limites et sur l’accélération de Marlin. La position de la tête
est confirmée par Marlin une fois le déplacement terminé.

Les champs de table et les vitesses de déplacement peuvent être conservés
avec **Enregistrer les réglages sur le Pi**. Les profils matière sont
enregistrés dès leur création, modification ou suppression. Au premier
accès depuis un navigateur déjà utilisé, Papafly récupère ses anciens
réglages si le Pi n’a encore aucun réglage enregistré. La base SQLite se
trouve dans `~/.local/share/papafly/workspace.sqlite`.

Marlin exécute la découpe et sa finition SD. La pause réelle depuis
Papafly demande une validation séparée du comportement de la sortie laser
dans le firmware.

## Vérification

```sh
python3 -m unittest
```
