# Monter et mettre en service la découpeuse Papafly

La console tourne sur un Raspberry Pi. L’Arduino pilote les moteurs et le
laser avec le firmware Papafly. Il exécute les fichiers présents sur la
carte SD de son écran. Le navigateur sert à préparer le travail, à
envoyer le fichier et à suivre la découpe.

## 1. Matériel

| Élément | Rôle |
| --- | --- |
| Raspberry Pi Zero 2 W et carte microSD | Héberger Papafly Laser Control |
| Alimentation 5 V adaptée au Pi et à ses accessoires | Alimenter le Pi |
| Câble USB de données pour le Mega | Relier la console à l’Arduino |
| USB Ethernet HAT ou adaptateur OTG | Assurer la liaison USB côté Pi. L’Ethernet est facultatif si le Pi utilise le Wi-Fi |
| Arduino Mega 2560 et RAMPS 1.4 | Exécuter le firmware et distribuer les signaux |
| Deux A4988 et deux moteurs bipolaires NEMA 17 | Déplacer les axes X et Y |
| Deux fins de course mécaniques | Référencer X-MIN et Y-MIN |
| RepRapDiscount Full Graphic Smart Controller, adaptateur EXP et deux nappes | Utiliser l’écran et sa carte SD avec Marlin |
| Alimentation moteurs, module laser à entrée de commande documentée et alimentation laser dédiée | Fournir l’énergie adaptée aux composants |
| Enceinte adaptée, dispositif de coupure et interverrouillages indépendants | Empêcher l’exposition au faisceau et permettre la coupure de la machine |

## 2. Vue d’ensemble

```mermaid
flowchart LR
    Client["Navigateur"] -->|"Réseau local"| Box["Routeur"]
    Box <-->|"Wi-Fi 2,4 GHz ou Ethernet"| Pi["Raspberry Pi Zero 2 W"]
    PowerPi["Alimentation du Pi"] -->|"Micro-USB PWR IN"| Pi
    Pi <-->|"USB données, port USB"| Hub["HAT USB ou OTG"]
    Hub <-->|"Câble USB de données"| Mega["Arduino Mega 2560"]
    Mega <-->|"Connecteurs empilés"| RAMPS["RAMPS 1.4"]
    RAMPS <-->|"EXP1 et EXP2 via adaptateur"| LCD["Écran RepRap et carte SD machine"]
    RAMPS -->|"A4988 X / Y"| Motors["Moteurs X et Y"]
    Stops["Butées X-MIN et Y-MIN"] -->|"Contacts de signal"| RAMPS
    MotorPSU["Alimentation moteurs"] -->|"Circuit moteurs RAMPS"| RAMPS
    RAMPS -->|"PWM D5 via entrée logique compatible"| Laser["Commande du module laser"]
    LaserPSU["Alimentation laser dédiée"] -->|"Circuit de puissance selon la notice du module"| Laser
```

Effectue les raccordements et les changements de cavaliers hors tension.
Identifie chaque prise d’après la sérigraphie et les notices de tes cartes.
La disposition physique des connecteurs peut varier d’un clone à l’autre.

## 3. Relier le Raspberry Pi et l’Arduino

1. Pour le Pi Zero 2 W, le micro-USB marqué **PWR IN** sert à
   l’alimentation. Utilise le port marqué **USB** pour les données.
2. Avec un adaptateur OTG, branche-le sur le port **USB** et relie-y le
   Mega avec son câble de données. Avec un HAT, branche le Mega sur un port
   USB hôte du HAT. Le lien amont du HAT dépend de sa référence. Certaines
   cartes utilisent un pont micro-USB en U, d’autres des contacts à ressort.
   Respecte le montage mécanique et les consignes d’alimentation du modèle.
3. Pour Ethernet, relie le RJ45 du HAT au routeur. Pour le Wi-Fi, configure le
   réseau du Pi dans Raspberry Pi Imager. Le lien série avec le Mega reste en
   USB dans les deux cas.

[Raspberry Pi — ports et alimentation](https://www.raspberrypi.com/documentation/computers/getting-started.html) · [Exemple de HAT à pont micro-USB](https://www.waveshare.com/product/raspberry-pi/hats/interface-power/eth-usb-hub-hat.htm) · [Exemple de HAT à contacts à ressort](https://www.waveshare.com/product/eth-usb-hub-hat-b.htm)

## 4. Brancher la RAMPS, les axes et l’écran

Empile la RAMPS sur le Mega en contrôlant l’alignement de tous les
connecteurs. Monte les pilotes sur les emplacements **X** et **Y**.
Repère les broches par leur nom avant d’orienter chaque A4988. Pour la
configuration Papafly en 1/16 de pas, les trois sélecteurs de chaque
A4988 sont activés. Règle la limitation de courant d’après la
documentation du **pilote exact** et le courant nominal de chaque moteur.
Raccorde les deux paires de bobines à chaque sortie moteur correspondante.

```mermaid
flowchart LR
    X["Emplacement X RAMPS"] -->|"Pilote monté dans le bon sens"| DX["A4988 X"]
    Y["Emplacement Y RAMPS"] -->|"Pilote monté dans le bon sens"| DY["A4988 Y"]
    DX -->|"Sortie moteur X, deux paires de bobines"| MX["NEMA 17 X"]
    DY -->|"Sortie moteur Y, deux paires de bobines"| MY["NEMA 17 Y"]
    XMin["X-MIN, signal D3 et GND"] --- EX["Contact X, COM et NO"]
    YMin["Y-MIN, signal D14 et GND"] --- EY["Contact Y, COM et NO"]
    A["Adaptateur écran RAMPS"] <-->|"Nappe EXP1 vers EXP1"| LCD["Écran RepRap"]
    A <-->|"Nappe EXP2 vers EXP2"| LCD
```

Les branchements **COM/NO** ci-dessus correspondent à des contacts secs,
aux résistances de tirage internes activées et au déclenchement **LOW** de
ce firmware. Sur un capteur électronique, suis le brochage de son
fabricant. Contrôle les repères EXP1 et EXP2 aux deux extrémités avant de
brancher les nappes. La microSD du Pi sert au système, et la carte SD de
l’écran sert aux découpes.

Le réglage initial avec des moteurs 200 pas/tour, des A4988 au 1/16, une
courroie GT2 au pas de 2 mm et une poulie de 20 dents est
**200 × 16 / (2 × 20) = 80 pas/mm**. Les valeurs changent avec la
transmission ou les moteurs.

[Arduino Mega 2560](https://docs.arduino.cc/hardware/mega-2560/) · [Pololu — A4988 et limitation de courant](https://www.pololu.com/product/1182) · [Marlin — broches RAMPS](https://github.com/MarlinFirmware/Marlin/blob/bugfix-2.1.x/Marlin/src/pins/ramps/pins_RAMPS.h) · [Marlin — états des fins de course](https://marlinfw.org/docs/gcode/M119.html)

## 5. Raccorder la commande du laser

Le firmware Papafly utilise **D5**, le signal du connecteur servo
**SERVO2** de la RAMPS 1.4. C’est une sortie logique PWM du Mega. Le
module laser est alimenté par sa propre source. L’interface de commande
doit respecter la tension, la polarité, la référence et la fréquence
acceptées par ce module. Le réglage PWM demandé au firmware Papafly est
de 2 500 Hz. Vérifie également l’état du signal à la mise sous tension,
au redémarrage du Mega et en cas de perte du lien.

```mermaid
flowchart LR
    S["RAMPS SERVO2, signal D5"] -->|"Commande PWM logique"| I["Entrée compatible ou interface adaptée"]
    G["Référence GND RAMPS"] -.->|"Référence si entrée non isolée, selon la notice"| I
    I -->|"Entrée de commande du module"| L["Module laser"]
    P["Alimentation laser dédiée"] -->|"Circuit protégé prévu par le fabricant"| L
    E["Coupure physique et interverrouillages"] -.->|"Agissent indépendamment du Pi"| P
```

Le schéma représente les liaisons fonctionnelles. Le brochage de
l’alimentation laser, le circuit de puissance et les interverrouillages
dépendent de la référence du module et de l’enceinte. Le bouton **Arrêter
la découpe** passe par USB et Marlin. La coupure physique reste accessible
à l’opérateur pendant l’utilisation.

[Arduino — brochage du Mega, dont D5](https://docs.arduino.cc/resources/pinouts/A000067-full-pinout.pdf) · [Marlin — entrées de commande et modes laser](https://marlinfw.org/docs/features/laser_spindle.html)

## 6. Préparer le firmware et le Pi

La console attend le firmware **MarlinLaser Papafly XY** à **250 000
bauds**. Dans l’identification **M115**, elle vérifie le nom de machine
**MarlinLaser** et les deux axes. Le [correctif source Papafly](firmware/papafly-mega-ramps.patch)
s’applique à la révision `be07bf6594ec1f71f188ea9ca64ca3e306d98515` du
fork MarlinLaser. Il est distribué sous [licence GPLv3](firmware/COPYING).

Depuis ton ordinateur, après avoir téléchargé ou cloné le dépôt de la
console, prépare la source dans un dossier séparé :

```sh
git clone https://github.com/maximechiron/MarlinLaser.git
cd MarlinLaser
git checkout be07bf6594ec1f71f188ea9ca64ca3e306d98515
git apply ../Papafly-Laser-Control/docs/firmware/papafly-mega-ramps.patch
git apply ../Papafly-Laser-Control/docs/firmware/papafly-pointage.patch
```

Installe [U8glib-HAL 0.5.5](https://github.com/MarlinFirmware/U8glib-HAL/releases/tag/v0.5.5)
dans Arduino IDE, ouvre `Marlin/Marlin.ino` et choisis **Arduino Mega or
Mega 2560** avec **ATmega2560** et le cœur **Arduino AVR Boards**.
Compile avec **Vérifier**. Si tu montes un nouveau contrôleur, téléverse
le firmware après avoir coupé l’alimentation laser et validé son brochage.
Une machine déjà configurée peut continuer avec son firmware installé.
Le [correctif pointage](firmware/papafly-pointage.patch) ajoute M799 et
l’identification de cette fonction. La version 2 permet de régler la
puissance et la durée de l’impulsion. Il est requis uniquement pour le
pointage Web. Vérifie le signal de commande avec l’alimentation laser
coupée avant d’utiliser une impulsion sur la machine.

Dans la configuration de référence, la carte est **BOARD_RAMPS_14_EFB**,
les prises d’origine sont X-MIN et Y-MIN, les entrées déclenchent à
**LOW**, et l’écran est **REPRAP_DISCOUNT_FULL_GRAPHIC_SMART_CONTROLLER**
avec le lecteur SD LCD. Le firmware Papafly utilise **M3 S0…255** et
**M5** en mode standard. L’import et la découpe SD de la console se
fondent sur ce comportement.

Avec Raspberry Pi Imager, écris Raspberry Pi OS Lite sur la microSD.
Renseigne ton nom d’hôte, ton compte, ton Wi-Fi si nécessaire et active
SSH avant le premier démarrage. Sur le Pi, installe la console et le
service en suivant les [étapes d’installation de Papafly](../README.md).
Utilise l’adresse trouvée dans le routeur, ou le nom d’hôte en **.local**
si ton réseau le résout.

[Raspberry Pi — préparer le Wi‑Fi et SSH avec Imager](https://www.raspberrypi.com/documentation/computers/imager.html) · [Marlin — prise d’origine](https://marlinfw.org/docs/features/homing.html)

## 7. Mise en service

1. Garde l’alimentation laser physiquement coupée. Lance la console puis
   **Connexion Arduino**. L’ouverture du port USB peut redémarrer le
   Mega, ce qui doit être fait machine à l’arrêt.
2. Contrôle les fins de course avec **M119** depuis une session série
   dédiée, console déconnectée. Les états X-MIN et Y-MIN doivent basculer
   séparément de **open** à **TRIGGERED** quand tu appuies sur leur butée.
3. Reconnecte la console, puis lance **Home auto** avec le trajet dégagé.
   Vérifie les directions X et Y et la distance réellement parcourue par
   un petit déplacement. Enregistre les dimensions utiles de la table.
4. Envoie un premier petit fichier sur la carte SD de l’Arduino, laser
   toujours hors tension. Vérifie le transfert, le parcours, le suivi
   et le comportement de la commande d’arrêt.
5. Pour passer à la découpe, valide le fonctionnement du système de
   protection et de coupure avec le matériel de la machine. Effectue la
   première découpe avec l’opérateur à la machine.

[Marlin — tester les états des butées avec M119](https://marlinfw.org/docs/gcode/M119.html)
