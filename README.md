# Papafly Laser Control

Console Web en français pour une découpeuse laser textile cartésienne à deux
axes. Le Raspberry Pi prépare les fichiers et les transfère par USB.
L’Arduino Mega et la RAMPS exécutent la découpe depuis la carte SD de l’écran.

```mermaid
flowchart LR
    Browser["Navigateur"] -->|"Réseau local"| Pi["Raspberry Pi Zero 2 W"]
    Pi <-->|"USB série"| Mega["Mega 2560 et RAMPS 1.4"]
    Card["Carte SD de l’écran"] --> Mega
    Mega -->|"A4988"| XY["Moteurs X et Y"]
    Mega -->|"PWM D5"| Laser["Commande du module laser"]
```

[Guide de montage et schémas de câblage](docs/montage.md) · [Firmware Papafly et compilation](docs/montage.md#6-préparer-le-firmware-et-le-pi) · [Audit logiciel](docs/audit.md)

## Installer sur le Raspberry Pi

1. Dans Raspberry Pi Imager, choisis **Raspberry Pi OS Lite**. Configure
   un compte, le nom d’hôte, le Wi-Fi si nécessaire et le serveur SSH.
2. Télécharge ou copie ce dépôt sur le Pi, dans
   `~/Papafly-Laser-Control`. Depuis ta session SSH sur le Pi, lance :

   ```sh
   sudo apt update
   sudo apt install python3-serial
   sudo usermod -aG dialout "$(id -un)"
   cd ~/Papafly-Laser-Control
   bash installer-service.sh
   ```

3. Ouvre l’adresse IP du Pi sur le **port 8080**, par exemple
   `http://192.168.0.100:8080`. Tu peux aussi utiliser
   `http://papafly.local:8080` si ton Pi s’appelle `papafly` et que ton
   réseau résout les noms en `.local`. L’identifiant Web est **papafly**.
   Le mot de passe est choisi pendant l’installation.
4. Dans **Découpe → Connexion**, connecte la machine à
   l’arrêt. Cette connexion peut redémarrer le Mega. **Home auto** est une
   commande distincte.

L’installation démarre Papafly au démarrage du Pi. Par défaut, le service
écoute sur les interfaces IPv4 du Pi. Pour choisir une adresse ou un port,
lance l’installateur avec `PAPAFLY_BIND` et `PAPAFLY_PORT`, par exemple
`PAPAFLY_BIND=192.168.0.100 PAPAFLY_PORT=8080 bash installer-service.sh`.
Utilise la console sur le réseau local de confiance. HTTP transmet
l’authentification sans chiffrement. Garde le port hors d’Internet.

Pour mettre à jour le code, remplace les fichiers du projet, puis exécute
`sudo systemctl restart papafly` à l’arrêt. Si tu veux aussi installer le
nouveau réglage d’écoute réseau sur un Pi déjà configuré, relance
`bash installer-service.sh`. Le mot de passe existant est réutilisé.
Les réglages et la bibliothèque sont dans
`~/.local/share/papafly/workspace.sqlite`.

## Utiliser la console

| Bloc | Fonction |
| --- | --- |
| **Préparer et lancer** | Ouvrir un G-code ou DXF, appliquer la matière, ajuster les avances et le plafond laser, transférer puis lancer |
| **Parcours XY** | Vérifier les contours et les trous, pointer un emplacement et lire la progression estimée |
| **Positionnement** | Connecter le Mega, prendre l’origine, déplacer la tête, enregistrer des repères et accéder aux commandes laser |
| **Bibliothèque du Pi / Carte SD** | Retrouver les fichiers préparés, télécharger l’export et gérer les fichiers de la carte |
| **Réglages machine** | Enregistrer la table et les avances manuelles sur le Pi. Lire et régler les paramètres XY exposés par Marlin, avec sauvegarde EEPROM explicite |
| **Profils matière** | Enregistrer une couleur, les avances de coupe et à vide, et le plafond de puissance |
| **Étalonnage des vitesses** | Générer les marques de comparaison avec plage, pas, axe, puissance et échelle |

La page **Découpe** rassemble la préparation, le parcours XY et le
positionnement. Les pages **Projets** et **Fichiers** restent dans le menu. Le menu **Atelier** donne accès à Nesting,
au texte, à l’étalonnage, aux matières et aux réglages machine.
La même barre latérale reste fixe dans la console et dans Nesting.
Sur un écran étroit, le bouton **Menu** ouvre cette barre.
La connexion et l’arrêt de la découpe restent disponibles dans l’en-tête
de la console.

Dans **Découpe → Positionnement → Laser**, **Envoyer l’impulsion**
permet de choisir une puissance de 1 à 100 % et une durée de 10 à
1 000 ms, lorsque la machine est à l’arrêt. Cette option complète
demande la version 2 du
[firmware Papafly compatible](docs/montage.md#6-préparer-le-firmware-et-le-pi).
L’Arduino coupe le signal à la fin de l’impulsion. La version 1 conserve
son impulsion de 100 ms entre 1 et 5 %.


### Préparer une découpe

1. Sélectionne un fichier, puis vérifie l’aperçu et les dimensions
   enregistrées de la table. Pour un G-code, un champ d’avance vide
   conserve celle du fichier. Le plafond laser réduit la puissance du
   programme préparé. Le maximum d’origine et le maximum préparé sont
   affichés avant envoi.
2. Pour un DXF texte 2D, saisis une vitesse et une puissance. Les lignes,
   polylignes R12 et légères, arcs et cercles sont pris en charge.
   Papafly interprète un DXF sans unité en millimètres et place le dessin
   à 5 mm des bords X0/Y0. Il prépare les marquages et les découpes
   intérieures avant leur contour extérieur. Les petits tracés passent
   en premier et les trajets à vide sont optimisés entre tailles proches.
3. À l’arrêt et avec l’alimentation laser physiquement coupée, envoie le
   fichier sur la carte SD de l’Arduino. Papafly vérifie le nom et la taille
   après transfert. La carte utilise les noms courts 8.3. Le téléchargement
   préparé garde un nom lisible, complété par les réglages qui le modifient.
4. Fais **Home auto**, vérifie la zone, puis lance la découpe depuis le
   bloc de préparation. Le viseur suit une estimation établie à partir de
   la lecture SD. Cette lecture peut devancer la tête.
5. Le bouton d’arrêt Web passe par la liaison série et dépend de Marlin.
   Pour une coupure immédiate, utilise le dispositif de coupure physique.
   La version actuelle ne propose pas de pause/reprise série pendant la
   découpe.

### Étalonner une vitesse

Choisis le minimum, le maximum et le pas en mm/min. Chaque marque grave
une croix, la vitesse, puis un tiret tracé à cette vitesse. Le premier
chiffre est continu, le deuxième en tirets et les suivants en points.
À 30 %, le tiret proposé mesure 5 mm. L’axe Y et la puissance de 100 %
sont proposés par défaut. Le plafond laser du travail peut réduire la
puissance. Le programme ramène la tête à X0 Y0, faisceau coupé.

Dans **Étalonnage des vitesses**, règle l’écart des pointillés
indépendamment de l’écart entre échantillons. À l’échelle de référence de
30 %, leur espacement par défaut est de 0,9 mm et varie avec l’échelle de la
figure. **Pause à l’allumage** programme une attente après chaque commande
d’allumage et avant le déplacement. Sa valeur par défaut est 0 ms.

Dans **Étalonnage des vitesses · mires sur X**, chaque rangée reproduit
le cercle, la pointe et le rectangle sur X. Les rangées se placent les unes
au-dessus des autres sur Y. La vitesse est inscrite dans le rectangle avant
sa découpe. Chaque rangée a un point dont le délai augmente selon
l’incrément choisi. Les contours et l’inscription s’exécutent à 100 %,
sans pause programmée.

## Comparer les accélérations et le passage des angles

Dans **Étalonnage des accélérations et des angles**, prépare une mire avec
un cercle, une pointe et un rectangle à trait long. Choisis la vitesse de
coupe du tissu, l’axe du rectangle et le départ de la mire sur ta chute.
Chaque mire utilise 100 % de puissance et 0 ms de pause programmée.
Entre deux mires, applique une seule valeur différente dans **Réglages
machine**. Compare T à J constant, puis J avec le T retenu. La mire ne
contient aucune commande de réglage Marlin.

## Étalonner les points de marquage

Dans **Étalonnage des points de marquage**, choisis une plage en millisecondes,
une puissance fixe et un axe. Prépare la série et découpe-la sur une chute.
Une fois le résultat observé, choisis la durée et enregistre-la avec la
puissance dans le profil matière. Le profil contient aussi l’avance de
marquage, modifiable dans **Profils matière**.

Nesting reprend ce profil pour les points et les repères dessinés en traits.
La durée mémorisée commande une pause sur place après chaque allumage dans
le G-code produit, y compris au début des contours et de la finition. Avec
un ancien profil sans durée, seuls les points gardent leur pause de 20 ms.
Les entités DXF `TEXT` et `MTEXT` doivent être converties en tracés dans le
logiciel de dessin pour être reprises comme repères.

## Enregistrer et découper un projet

Dans **Projets → Nouveau**, importe des G-code ou choisis des fichiers de la
bibliothèque. Donne un nom au projet puis indique l’ordre, la matière par
défaut et le nombre de découpes de chaque planche. Le Pi vérifie les fichiers
avant d’enregistrer le projet.

Pour un projet G-code, choisis la **Matière** directement sur la ligne de la
planche. Le profil est enregistré et appliqué à la prochaine préparation. Les avances de coupe et à vide et le plafond
laser viennent du profil si ces valeurs sont renseignées. Les réglages
manquants, les impulsions et les pauses restent ceux du fichier d’origine.
Le fichier téléchargeable dans le projet conserve ses octets d’origine.

Après avoir optimisé les planches dans Nesting, renseigne le nom du projet et
le nombre de coupes de chaque planche. **Enregistrer toutes les planches**
vérifie chaque parcours puis stocke les fichiers et leurs paramètres sur le Pi.
La page Nesting sépare le patron, le placement et l’export en trois étapes.

Les projets nouvellement enregistrés depuis Nesting gardent aussi leurs
fichiers sources et leur état d’édition. Rouvre-les avec **Modifier dans
Nesting** dans la console, ou via le sélecteur au début de la page Nesting.
**Mettre à jour le projet** conserve l’avancement des planches dont le
G-code est identique. Pour créer une autre version, utilise **Enregistrer
une copie**. Les projets antérieurs sans sources enregistrées restent
disponibles pour la découpe.

Dans **Projets**, choisis un projet à gauche. Chaque planche affiche la
matière, la longueur X à dérouler et le nombre de coupes restantes.
**Reprendre la prochaine coupe** ouvre la première planche encore à faire.
Tu peux aussi choisir une planche précise et cliquer sur **Préparer cette
planche** pour la vérifier dans **Découpe**. Transfère-la ensuite vers la SD,
refais l’origine et confirme explicitement le départ. À la fin, clique sur
**Confirmer la coupe terminée**. L’avancement est enregistré pour chaque planche,
même si tu les découpes dans un autre ordre. Une recoupe d’une planche terminée
conserve le compteur du projet. Chaque planche propose aussi son G-code.

**Découper du texte** transforme le texte saisi en contours, avec la police,
la hauteur réelle avant rotation et l’orientation choisies. Les courbes
vectorielles des polices intégrées sont subdivisées selon la taille de sortie.
Fredoka est intégrée avec cinq styles, de Légère à Grasse, dont Moyenne
et Demi-grasse. Inter, Source Serif 4 et IBM Plex Mono proposent trois styles.
L’aperçu affiche les mêmes contours et la même orientation que le G-code.
Pour utiliser Arial, Arial Gras, Times New Roman ou une autre police,
importe les variantes statiques .ttf ou .otf dans **Importer une police**.
Les variantes importées sont regroupées par famille dans le sélecteur de styles. Les fichiers restent dans ton navigateur
et les polices importées sont disponibles jusqu’à la fermeture de la page.

Le profil matière applique la vitesse, l’avance à vide, le plafond de
puissance et l’impulsion à l’allumage. Les paramètres manquants peuvent être
renseignés dans le formulaire. Les contours intérieurs sont
préparés en premier. Contrôle le résultat dans **Parcours XY** avant le transfert.
Les notices des polices sont dans [docs/fonts](docs/fonts).

## Nesting textile

Dans le menu Atelier, ouvre **Nesting textile**. La page de travail est
séparée. Le Pi lit le DXF et vérifie l’export. Ton navigateur effectue
l’optimisation en arrière-plan sur ton ordinateur.

Ajoute plusieurs fichiers en une seule fois ou ajoute-les au fur et à mesure.
Les pièces de tous les fichiers peuvent être placées ensemble. Pour répéter
un motif, augmente la quantité. Décoche **Alterner les copies en miroir** pour
obtenir des copies identiques.

Pour reproduire un ensemble de pièces en gardant leur disposition relative,
sélectionne-les au lasso puis clique sur **Grouper la sélection**. Le groupe
a une seule quantité et un seul profil matière. Le placement réserve le
rectangle qui entoure l’ensemble. L’export reprend les tracés de chaque
élément. **Dissocier le groupe** rend les pièces à nouveau indépendantes.

Nesting peut récupérer les contours d’un G-code 2D compatible Papafly
(`M3/M5`, déplacements XY et arcs à centre I/J). Les déplacements laser éteint
sont écartés. Les contours fermés définissent les pièces et leurs ouvertures.
Les tracés ouverts à l’intérieur d’une pièce deviennent des repères facultatifs.
Le G-code exporté utilise les réglages de l’atelier choisis dans Nesting.
Chaque fichier G-code ou copie d’un groupe est traité d’un bloc. Papafly y
termine les repères et les trous avant les contours, puis choisit le bloc
suivant en fonction de la distance à vide.

1. Choisis un DXF texte dont les pièces sont des contours fermés sur
   `CUT_OUTLINE` ou `cuts`. Sur `cuts`, les écarts de fermeture jusqu’à
   0,02 mm sont refermés. L’import démarre aussitôt et accepte les polylignes
   R12 et légères. Le patron complet apparaît à ses positions d’origine.
2. Clique sur une pièce ou glisse un rectangle sur le patron pour en
   sélectionner plusieurs. Maintiens **Maj** pour ajouter à la sélection.
   Le clic droit permet d’appliquer une matière et un nombre de copies
   par pièce. Laisse la quantité vide pour la conserver ou saisis 0
   pour exclure les pièces sélectionnées. Le panneau de gauche offre
   aussi ces commandes. **Exclure la sélection** retire les pièces de
   la composition. **Annuler l’exclusion** restaure le dernier lot retiré.
   Les copies alternent original et miroir
   (deux copies donnent une paire). Le miroir est appliqué au contour,
   aux trous et aux marquages avant les rotations de placement.
3. Règle la **hauteur Y du tissu** (1 560 mm par défaut), la longueur
   maximale X d’une planche, la marge aux bords opposés à l’origine,
   l’espacement entre les pièces et les rotations. Les pièces peuvent
   commencer à X0 et Y0.
   **Reprendre le X de la table** charge seulement la dimension X
   enregistrée sur le Pi. Les quarts de tour sont proposés par défaut.
4. Clique sur **Optimiser**. Pour chaque matière, le moteur compare
   plusieurs répartitions des pièces sur l’ensemble de ses planches et
   cherche à réduire la somme des longueurs X consommées, marges de
   séparation comprises. Il peut retenir une planche moins dense si
   la répartition économise du tissu au total. Il garde un
   premier placement complet des pièces compatibles même si le délai
   de recherche est écoulé. Pendant le calcul, la vue affiche les meilleures
   planches trouvées, l’étape en cours, les essais et le temps de recherche
   utilisé pour la matière. Les pièces hors dimensions sont signalées.
   **Toutes les
   planches** les affiche côte à côte par matière. Clique sur une
   planche pour la retoucher. Glisse une pièce pour la déplacer ou
   glisse le fond pour déplacer la vue. `Ctrl+Z` ou `⌘Z` annule le
   dernier ajustement.
5. Pour la planche affichée, télécharge le DXF ou prépare le G-code dans
   Papafly. Le nom indique la matière et le numéro de planche. Les avances
   du profil sont proposées et son plafond laser s’applique à l’export
   G-code. Le serveur vérifie les limites et l’espacement après les retouches.
   Le G-code découpe les trous sélectionnés avant le contour extérieur.
   Les autres calques choisis sont gravés avant la découpe. Les points
   sélectionnés sont marqués par un arrêt de 20 ms à la puissance de
   marquage saisie. Les éléments hors pièce restent hors placement.
6. **Après chaque planche** propose une coupe droite jusqu’au Y maximal
   de la table enregistré sur le Pi, à la fin de la longueur consommée sur X.
   Tu peux choisir un cadre sur les deux bords opposés à l’origine ou aucune
   coupe ajoutée. La coupe de finition est affichée en pointillés
   dans Nesting et placée après les pièces dans le G-code. Prévois
   une marge positive sur les bords opposés afin qu’elle soit séparée des pièces.
   Si tu as armé la finition SD sur l’écran de l’Arduino, désactive-la
   avant de lancer une planche qui inclut sa propre finition.

Un placement sur un rouleau plus long que la table peut être téléchargé
en DXF. Pour préparer directement une découpe, le lot doit tenir sur la
table enregistrée. Les courbes DXF sont converties en polylignes avec une
tolérance de flèche de 0,02 mm pour le placement. Le moteur cherche des
solutions sur une grille et peut laisser des pièces de côté même si un
autre agencement les ferait tenir.

## Vérifier le code

```sh
python3 -m unittest
node test_nesting_worker.js
bash -n installer-service.sh
```
