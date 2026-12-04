# Audit logiciel de Papafly Laser Control

## Ce qui a été revu

| Périmètre | Contrôles effectués |
| --- | --- |
| Entrées Web et stockage | Authentification, contrôle des requêtes d’écriture, taille et intégrité des corps HTTP, révision des réglages SQLite et bibliothèque |
| Préparation de découpe | Commandes G-code autorisées, état laser, vitesses, limites du parcours XY, arcs, export et réglages par matière |
| Conversion et étalonnage | Contrôles d’unités et de dimensions, ordre des contours DXF, série de vitesses, retour à l’origine en fin de figure |
| Contrôle matériel | Identification USB, verrouillage des échanges série, mouvements, transfert et sélection SD, démarrage et arrêt |
| Interface et installation | Groupement des commandes, disposition mémorisée, cohérence de la prévisualisation, validation de l’installateur et configuration réseau |

## Corrections de la mise à jour

- Le suivi SD est armé avant l’envoi de M24. Il reste actif si Marlin tarde
  à répondre. Le verrou USB empêche qu’une réponse tardive soit lue par une
  autre commande.
- Le refus d’une prise d’origine ou d’un transfert pendant une découpe
  préserve la connexion série. Le port est déclaré connecté après
  identification du firmware.
- L’arrêt Web attend l’arrêt de la lecture SD puis confirme la commande
  M5. La disponibilité du lien USB reste nécessaire.
- Les requêtes HTTP tronquées et les avances qui s’arrondiraient à zéro
  à l’export sont rejetées.
- La console attend la fin de la vérification avant d’activer l’envoi ou le
  départ. Une vérification refusée efface l’ancien aperçu de préparation.
- L’installateur accepte l’adresse du Pi et son port en paramètres. Il peut
  démarrer dès que le Pi a une adresse, indépendamment de l’adresse attribuée
  par le routeur.

## Limites de validation

La suite automatisée couvre la préparation, la persistance et les échanges
USB/SD simulés. Le suivi SD se fonde sur la lecture du fichier.
La vérification de transfert compare le nom et la taille. La carte n’est pas
relue octet par octet. La géométrie des arcs est échantillonnée pour classer
les contours DXF, tandis que le G-code conserve les commandes circulaires.

L’arrêt Web dépend de la file de commandes de l’Arduino. Fais valider la
coupure physique et les interverrouillages sur la machine. La console
utilise une authentification HTTP sur un réseau de confiance.
Cette mise à jour a été contrôlée en local, avec des périphériques simulés.
