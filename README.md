# Papafly Laser Control

Prototype en français d'une interface de commande pour la découpeuse de tissu Papafly. Le simulateur fonctionne sans Arduino et ne communique avec aucun port série.

## Essayer sur un ordinateur ou sur le Raspberry Pi

Installe Raspberry Pi OS Lite sur la microSD avec Raspberry Pi Imager. Pendant la personnalisation, renseigne le Wi-Fi et le compte du Pi. La box attribue l'adresse IP par DHCP. Tu peux la retrouver dans la liste des appareils de la box.

Copie le dossier du projet sur le Pi. Avec Python 3, depuis ce dossier, lance le simulateur avec un mot de passe de ton choix.

```sh
PAPAFLY_PASSWORD='remplacer-par-un-mot-de-passe' PAPAFLY_BIND=0.0.0.0 python3 app.py
```

Ouvre `http://ADRESSE_DU_PI:8080/` depuis ton réseau local. Le nom d'utilisateur est `papafly`. Le serveur utilise HTTP et doit rester sur un réseau de confiance. Pour un essai sur le même ordinateur, enlève `PAPAFLY_BIND=0.0.0.0`.

Déplace la tête simulée, charge un fichier G-code, puis teste le départ, la pause, la reprise et l'annulation. Le fichier est gardé en mémoire jusqu'au redémarrage du serveur. L'import accepte des programmes XY en millimètres avec G0–G3 et M3/M5, ainsi que G17, G21, G90 et G91. Si le laser est activé dans le fichier, le programme doit le couper avant la fin.

## Intégration matérielle à réaliser

Le Raspberry Pi Zero 2 W communiquera via un port USB hôte du HAT avec l'Arduino Mega 2560 à 250 000 bauds. Le travail doit s'exécuter sur la carte SD de MarlinLaser pour conserver la finition Papafly. La réalisation doit vérifier la transaction d'écriture sur carte, la position réelle et la synchronisation entre l'écran et le navigateur.

Dans le firmware actuel, M25 suspend la lecture SD. Les commandes déjà en file et la puissance laser doivent être prises en compte avant d'exposer une pause réelle. Vérifier la coupure du PWM en pause, la reprise pendant le mouvement et l'annulation, d'abord avec l'alimentation laser débranchée.

## Tests

```sh
python3 -m unittest
```

## Identifier l’Arduino depuis le Pi

Avec le Pi connecté à Internet, installe la dépendance sur le Pi avec
`sudo apt install python3-serial`. Coupe physiquement l’alimentation laser,
arrête toute découpe, puis relie le Mega au port USB hôte du Pi. Dans la page
Papafly, clique sur **Identifier l’Arduino**. Le diagnostic ouvre le port
à 250 000 bauds et affiche la réponse à M115. L’ouverture du port peut
redémarrer l’Arduino. L’interface reste en simulation pour les déplacements
et les découpes.

## Essai des déplacements réels

La section **Déplacements réels X/Y** utilise le port série du Mega. Avec
l’alimentation du laser physiquement coupée et le trajet dégagé, lance la
prise d’origine depuis cette section, puis utilise les flèches USB. Le test
est limité à la zone X0–10 mm, Y0–10 mm, à 300 mm/min, par pas de 1 ou 5 mm.
N’utilise pas les commandes de l’écran du Mega pendant ce test. Déconnecte
l’USB dans Papafly à la fin de l’essai. Les commandes de découpe en haut de
la page restent en simulation.

## Réglages d’origine et essai réel d’un G-code

Dans **Déplacements réels X/Y**, règle séparément la vitesse de prise
d’origine X et Y (300–2400 mm/min) et l’avance manuelle (60–2400 mm/min).
Le Pi règle les vitesses d’origine avec M210 avant G28. Elles restent
en mémoire vive dans Marlin jusqu’à une réinitialisation ou un changement
de réglage. L’interface ne demande pas d’écriture EEPROM.

Dans **Essai d’un fichier sur la machine**, choisis le fichier, les
dimensions de la zone réellement dégagée et l’avance maximale. Clique sur
**Vérifier le parcours**, puis fais l’origine USB et lance l’essai réel.
Le Pi reconstruit des commandes absolues XY, omet les paramètres Z et
n’envoie aucune commande d’allumage. Il accepte les déplacements
rectilignes et les arcs XY à centre I/J, y compris les codes G00 à G03.
Il vérifie les extrémités et les extrema des arcs avant le départ.
L’alimentation laser doit rester physiquement coupée pendant l’essai.

Le Pi attend la fin de chaque segment avant d’en envoyer un autre. Le
bouton d’arrêt interrompt l’envoi après le segment en cours. Pendant
l’essai, ne pilote pas la machine depuis son écran. Après l’essai, refais
l’origine avant de déplacer la tête depuis Papafly. Ce parcours est
envoyé par USB. La coupe réelle et la fonction Fin de coupe SD ne sont
pas exécutées dans ce mode.

## Démarrer automatiquement avec le Pi

Une fois le dossier copié sur le Raspberry Pi, lance depuis la session SSH
`cd ~/Papafly-Laser-Control && bash installer-service.sh`. Le script installe
le service `papafly.service`, qui écoute uniquement sur `192.168.0.100:8080` avec les droits du
compte du Pi et démarre automatiquement. Choisis le mot de passe de
l’interface à la première installation. Il est lu depuis un fichier protégé.

Ouvre `http://192.168.0.100:8080/` avec l’identifiant `papafly`. Si le DHCP
attribue une autre IP au Pi, le service devra être reconfiguré. Tu peux fermer
SSH. Pour une mise à jour, copie les nouveaux fichiers et lance
`sudo systemctl restart papafly` depuis le Pi lorsque la machine est à
l’arrêt. Pour lire les journaux, lance
`sudo journalctl -u papafly -n 30 --no-pager`.

## Console d’atelier

La carte XY distingue les trajets et la coupe prévue. Le zoom, le déplacement
de la vue et les filtres n’affectent que l’aperçu. Les réglages du panneau sont
mémorisés dans le navigateur. Les coordonnées remontent de Marlin après
les déplacements manuels.

## Découpe avec le firmware déjà installé

La console vérifie le fichier dès sa sélection, en utilisant les dimensions
de table configurées (1930 × 1575 mm par défaut). Les champs Table X et
Table Y sont modifiables et mémorisés dans le navigateur. La vitesse d’origine
reste réglable. Les profils matière sont enregistrés dans le navigateur.
Le réglage « Vitesse du fichier » préserve toutes les avances. Un profil
matière règle seulement l’avance des segments sous puissance, sans
changer les déplacements à vide ni les valeurs M3.

Laisse la carte SD dans l’Arduino. Machine à l’arrêt et alimentation
laser physiquement coupée, clique sur « Envoyer sur la carte SD » puis
fais l’origine USB dans Papafly. Après le transfert vérifié, le bouton
« Lancer la découpe SD » sélectionne le fichier et demande à Marlin de
le démarrer. Aucune commande de départ n’est envoyée pendant le transfert. Les commandes de découpe s’exécutent à
leurs avances programmées, sous réserve des limites du firmware. La
coupe reste exécutée par Marlin et le navigateur suit les octets lus.

La console peut lister et supprimer les G-codes à la racine de la carte
via le firmware existant. L’export du fichier préparé peut être téléchargé
à nouveau. Le firmware actuel ne fournit pas de lecture du contenu des
autres fichiers déjà présents sur la carte.

## Suivi du parcours en découpe

Pour une découpe lancée depuis Papafly, les segments colorés correspondent
aux mouvements déjà lus depuis la carte SD. La lecture peut précéder
l’exécution physique, car Marlin prépare les mouvements en avance.
Le viseur affiche les coordonnées planifiées rapportées par M114 sans
attendre que le planificateur se vide. Le firmware installé ne fournit
pas ici une mesure instantanée de la tête.
