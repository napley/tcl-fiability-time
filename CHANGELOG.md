# Journal des changements

Ce qui change pour le lecteur du site : **calculs** (ce qui modifie les chiffres), **site** (affichage), **collecte** (données relevées) et **données** (constats sur le réseau ou les sources). Une ligne par changement ; le fonctionnement détaillé est dans le [README](README.md) et ses documents (`doc/calculs.md`, `doc/site.md`). Le serveur et le déploiement n’y figurent pas.

## 29/12/2026

### Site

- **Choix de la ligne** : flèche du champ centrée, menu ouvert ou fermé, et plus de vide sous le champ tant qu’aucune ligne n’est choisie ; police plus lisible (Inter), servie par le site.
- **Accueil** : le bandeau, les trois étapes et « Comment lire ces chiffres » présentent aussi l’état du réseau, la présentation de la ligne, ses ralentissements, ses passages en avance et la carte des vitesses.
- **Arrivées connues** : la grille, sa légende et les panneaux ne parlent plus d’arrivées « estimées » quand la plupart sont mesurées par GPS.
- **Moteurs de recherche** : la description de chaque ligne commence par sa ponctualité.
- **Retirer la ligne** : une croix dans le champ de choix ramène à l’accueil.
- **État du réseau** à l’accueil : part des arrivées à l’heure sur 7 jours, jour par jour, et lignes les plus et les moins ponctuelles, parmi celles dont au moins la moitié des arrivées sont mesurées par GPS (doc/site.md, « Le réseau ces 7 derniers jours »).
- **Filtre et comparaison à l’accueil** : état du réseau pour toutes les lignes, les trams, les lignes C ou les autres, comparé aux 7 jours précédents ; le filtre choisi est gardé dans l’adresse, pour un lien direct vers les trams par exemple (doc/site.md, « Le réseau ces 7 derniers jours »).
- **Comparer deux semaines** au choix, à l’accueil : ponctualité, écart jour par jour, lignes en progrès ou en recul, et ce qui rend deux semaines difficiles à comparer ; chaque ligne citée ouvre son détail heure par heure sur ces deux semaines (doc/site.md, « Comparer deux semaines »).
- **Présentation de la ligne** : une phrase d’accroche et des chiffres clés en tuiles ; ponctualité, terminus, nombre d’arrêts, temps de trajet prévu et mesuré par GPS (hors abords des terminus), courses par jour et suivi GPS (doc/site.md, « Référencement »).
- **Terminus mal suivis** : la présentation prévient quand la ponctualité d’une ligne n’est connue que vers certains terminus (T6 vers Debourg, RX vers l’aéroport, 214…) (doc/site.md, « Référencement »).
- **Retard et avance** (onglet) : tronçons en retard et arrêts en avance réunis par sens, sur la même carte ; moment de la journée où la ligne est le plus en retard, avec ses retards au départ et à l’arrivée, même quand aucun tronçon ne ressort ; ce moment a sa colonne dans le tableau (doc/site.md, « Où la ligne perd du temps »).
- **Lignes suivies par GPS mais absentes du flux des passages** (cars, comme la 217) : leurs heures et leurs journées ne sont plus affichées comme seulement planifiées.
- **Passages en avance** : part des passages plus d’une minute avant l’horaire dans la présentation de la ligne, arrêts concernés dans « Où la ligne perd du temps », lignes concernées à l’accueil (doc/calculs.md, « Passages en avance ») ; les lignes les moins ponctuelles précisent si elles sont surtout en retard ou en avance.
- **Lignes à plusieurs branches** (120, tracé en Y) : le départ de chaque branche est nommé sur la carte de la ligne, et le sens inverse a son propre bloc même s’il est peu desservi.
- **Lignes en boucle** (132) : une seule étiquette « Départ et arrivée » sur la carte, tableau et carte côte à côte sur grand écran.
- **Terminus** : même présentation partout, une flèche bleue suivie du nom.
- **Détail heure par heure** : dans son propre bloc, avec une introduction qui explique les barres.
- **Mobile** : réglages et légende de « Où la ligne perd du temps » sans débordement, tableau des tronçons plus compact, étiquettes de départ et d’arrivée jamais coupées sur les cartes, même après rotation du téléphone ; arrêts en avance sur une seule ligne, lignes les moins ponctuelles plus lisibles à l’accueil ; les trois étapes du bandeau disparaissent une fois la ligne choisie.
- **Cartes** : flèches de sens de circulation et étiquettes « Départ » et « Arrivée » aussi sur la carte d’une course ; sur celles de la ligne, un point marque l’endroit exact du départ et de l’arrivée (doc/site.md, « Carte »).
- **Où la ligne perd du temps** : encart toujours déplié ; deux grands onglets, chacun avec la question à laquelle il répond et le nombre de tronçons et d’arrêts concernés ; unités écrites partout (« 3 min 50 s », km/h), temps en plus en pastille sous chaque temps ralenti, couleurs des tableaux et des cartes expliquées séparément ; dans chaque bloc, les tronçons ralentis passent avant la carte ; choix du moment (heures calmes, matin, soir) commun à toutes les cartes, légende et crédits affichés une seule fois ; tronçons gris simplement dits « vitesse inconnue » ; toute la ligne d’un tableau se clique, et non plus le seul nom ; tableaux plus compacts, légendes limitées à ce qui est affiché ; les arrêts en avance sont annoncés en tête quand aucun tronçon ne ressort.

### Calculs

- **Lignes en boucle** (110, 126, 81, 62…) : retards arrêt par arrêt corrigés quand le bus était placé trop tôt sur le retour de la boucle, avec jusqu’à 10 min d’avance à tort (doc/calculs.md, « Repli GPS de l’arrivée »). Appliqué à toutes les journées depuis le 04/12/2026, premières positions GPS.
- **Arrivées des trams** : beaucoup plus souvent mesurées par GPS (T1, T2, T4 : d’environ une sur deux à neuf sur dix), les derniers mètres étant complétés quand la rame quitte le flux juste avant son terminus (doc/calculs.md, « Arrivée en approche »). Appliqué à toutes les journées depuis le 04/12/2026, premières positions GPS.

## 28/12/2026

### Site

- **Choix de la ligne** : grand champ en haut de la page, avant le résumé ; les filtres (terminus, période, comparaison) sont regroupés au-dessus de la grille, et leur réinitialisation garde la ligne.
- **Où la ligne perd du temps** : sous le résumé de la ligne, les tronçons où elle roule nettement moins vite qu’aux heures calmes et ceux où elle prend du retard sur l’horaire, du lundi au vendredi sur quatre semaines, avec une carte de la vitesse réelle par terminus (doc/site.md, « Où la ligne perd du temps »).
- **Lyon et TCL** : le bandeau, le titre des pages et leur description précisent qu’il s’agit des transports en commun lyonnais.
- **Carte des longues lignes** : traits et pastilles plus fins quand la course est vue en entier, terminus et arrêts en retard mis en avant ; carte agrandissable en plein écran, bouton « Course entière », et zoom sur l’arrêt choisi d’un clic dans la courbe ou la liste (doc/site.md, « Carte »).
- **Écart au tracé officiel** : un tronçon suivi normalement n’est plus rattaché à l’écart voisin ; la C25 à Saint-Priest, où le tracé officiel ne passe pas par deux arrêts pourtant desservis, n’est plus signalée à tort (doc/site.md, « Carte »).
- **Carte d’une course** : plus de trou entre un arrêt et le début de la trace GPS qui remplace le tracé officiel (C25 à Saint-Priest) ; un pointillé les relie quand il manque des positions (doc/site.md, « Carte »).
- **Toutes les lignes** : liste de liens en bas de page, et titre propre à chaque ligne (« Ligne C25 à Lyon : est-elle à l’heure ? »).
- **Vue d’une course** : retour à la liste sur la même ligne que « Fermer » ; sur mobile, le titre et le billet défilent avec la page, pour laisser plus de place aux arrêts et à la carte (doc/site.md, « Vue d’une course »).

### Calculs

- **Cars** : une course n’est plus rapprochée de celle d’une autre ligne qui portait le même numéro dans la version précédente du GTFS (doc/calculs.md).
- **Écart au tracé officiel** : la trace GPS est gardée d’un arrêt à l’autre, et non plus seulement à partir du relevé où le bus s’éloigne du tracé (doc/calculs.md, « Écart au tracé officiel »). Effet sur les journées déjà calculées après leur recalcul.

## 22/12/2026

### Site

- **Vue d’une course** : en-têtes « Prévu » et « Écart » de la liste des arrêts alignés sur leurs colonnes.
- **Marque ◉ (mesuré par GPS)** : centrée sur la hauteur des chiffres qu’elle suit, au lieu d’être posée sur leur ligne de base.
- **Écart au tracé officiel** : sur la carte d’une course de bus suivie par GPS, le trajet relevé hors du tracé officiel est dessiné en violet, le tracé non suivi en pointillés gris ; la liste des arrêts l’indique entre les deux arrêts concernés (doc/site.md, « Carte »).
- **Carte d’une course** : là où le tracé officiel ne passe pas par les arrêts, la trace GPS remplace les lignes droites qui traversaient les immeubles, sans être présentée comme un écart (doc/site.md, « Carte »).
- **Trace GPS sur la carte** : chaque position relevée est marquée d’un point ; le trait qui les relie, une position toutes les 30 s environ, peut couper les virages.
- **Mesure d’audience** : le site compte ses visites et ce qui est consulté (lignes, journées, courses, carte), en compteurs par jour, sans cookie ni donnée sur les visiteurs ; aucun comptage si le navigateur refuse le suivi (doc/site.md, « Mesure d’audience »).

### Calculs

- **Arrivée des lignes en boucle** : un bus qui frôle ou dessert son terminus en milieu de course (88, 84) n’est plus compté arrivé à ce passage ; la 88 affichait des arrivées 15 à 20 min en avance (doc/calculs.md, « Départ et arrivée mesurés par la position des véhicules »). Effet sur les journées déjà calculées après leur recalcul.
- **Écart au tracé officiel** : pour chaque course de bus suivie par GPS, les portions où le véhicule passe à plus de 150 m du tracé de la ligne sont relevées, avec la trace GPS, pour la carte ; aucun retard ni statistique n’en dépend (doc/calculs.md, « Écart au tracé officiel »).

### Données

- **Déviations** : ni le flux des prochains passages (SIRI *Estimated Timetables*), ni celui des perturbations (*Situation Exchange*), ni le NeTEx ne situent une déviation ; seules les positions des véhicules montrent le trajet suivi (doc/api-donnees-grand-lyon.md, section 5).

## 21/12/2026

### Site

- **Vue d’une course** : sur mobile, toucher un arrêt de la liste le sélectionne et place le curseur de la courbe sur lui, comme le survol à la souris.
- **Courbe d’une course** : sur mobile, glisser le doigt le long de la courbe parcourt les arrêts, et la liste défile avec lui.
- **Courbe d’une course** : petit titre « Retard au fil des arrêts » au-dessus de la courbe, et courbe plus large (marge des repères « max » et « min » réduite à leur texte).
- **Courbe d’une course** : à la souris, un clic sur un arrêt (courbe ou liste) le fige, le survol ne le déplace plus ; un second clic le libère.
- **Vue d’une course** redessinée : récapitulatif en billet (départ, durée du trajet sur le trait, arrivée), en-tête allégé, courbe plus haute à l’échelle d’au moins ±3 min graduée en minutes, écarts courants en texte neutre, dérives des tronçons montrées par la seule couleur du trait et détaillées sous la courbe pour l’arrêt sélectionné (doc/site.md, « Vue d’une course »).
- **Panneaux** : le « précédent » du navigateur ou du téléphone ferme le panneau (après être revenu de la vue d’une course à la liste), au lieu de quitter la page.
- **Vue d’une course** : traits de séparation entre le titre, le billet et la courbe.
- **Mobile** : « Détail de la journée » devient une ligne pleine largeur sous la date, alignée sur les heures, au lieu d’un petit bouton isolé.
- **Mobile** : la comparaison (« Comparer avec ») s’affiche aussi sur téléphone : seconde barre sous chaque heure, date comparée et sa pastille sous l’en-tête du jour, détail de chacune des deux journées.
- **Mobile** : période de service et comparaison repliées derrière « Plus de filtres », qui indique combien sont actives.
- **Mobile** : liens repliables (« Plus de filtres » et « Légende », « Statut » et « Les données du projet ») resserrés, heure alignée sur la barre du jour quand une comparaison ajoute une seconde barre ; badges ⚠️ et ⏸️ placés sous leur barre, comme sur ordinateur, pour que toutes les barres gardent le même axe, avec ou sans badge.
- **Comparaison** : les badges ⚠️ et ⏸️ de la période comparée sont estompés et plus petits, comme sa barre (nets au survol ou ouverts).
- **Panneaux** : tableau des courses allégé : terminus en une ligne sans encadré, en-têtes en petit gris, ◉ plus discret, « › » au bout de chaque course ; dans le détail d’une journée, chevron ▸/▾ devant chaque heure et courses dépliées sur un fond qui prolonge leur ligne.
- **Vocabulaire** : une course sans temps réel est « planifiée » (état, notes de la vue d’une course), « prévu » restant réservé aux horaires ; colonne « Estimées » du détail d’une journée renommée « Suivies », comme le récapitulatif.
- **Panneaux** : la phrase sur les écarts sous la légende rejoint la légende repliée ; « Cliquez une course » retiré (le « › » l’indique).
- **Vue d’une course** : onglet « Carte » : parcours de la course sur un plan OpenFreeMap, tronçons colorés par leur dérive et arrêts par leur retard, comme la liste ; tracé approximatif (lignes droites) signalé (doc/site.md, « Carte »). Sources en une ligne sous la carte, sans panneau sur le plan.
- **Vue d’une course** : les onglets « Arrêts » et « Carte » restent en haut, hors de la zone qui défile.
- **Icône du site** : une horloge sur fond bleu dans l’onglet et sur l’écran d’accueil du téléphone.
- **Vue d’une course** : sans valeur réelle, l’horaire prévu s’affiche en gris à sa place au lieu de « — » et de trois « écart inconnu » ; retour à la liste en simple lien, message sur les arrêts allégé.

## 17/12/2026

### Calculs

- **Demi-tours pendant un trou de relevés GPS** reconnus comme trajets modifiés : un véhicule repris en sens inverse alors qu’il n’a pas pu aller au terminus et revenir (trou de moins de la moitié du trajet prévu manquant, au moins 15 min) ; environ 25 trajets modifiés de plus par jour, et la course n’hérite plus du départ annoncé à un premier arrêt jamais desservi (115 de 13:40 le 16/12 : +24 min fictifs) (README, « Départ et arrivée mesurés par la position des véhicules »).

- **Attente avant un demi-tour** : une course dont le bus attend au moins 10 min avant de faire demi-tour se termine là où il s’est arrêté, attente non comptée (C14 de 19:15 le 14/12 : arrivée à St-Vincent à −1 min au lieu de La Feuillée à +51 min) (README, « Départ et arrivée mesurés par la position des véhicules »).
- **Départ en cours de route** d’un trajet modifié : son départ mesuré par GPS figure aussi à son premier arrêt desservi dans la liste des arrêts (C13 de 17:50 le 16/12, partie de Cuire) (README, « Retards à chaque arrêt (V3) »).

### Site

- **Alertes** : les simples informations de TCL (tarification de la Rhônexpress…) s’affichent ℹ️ en gris, séparées des perturbations ⚠️ (« 1 perturbation · 1 information ») (README, « Frontend »).
- **Changement de ligne** : titre de l’onglet et résumé de la ligne mis à jour sans recharger la page.
- **Vue d’une course** : premier tronçon d’un départ en cours de route laissé gris, comme celui d’un départ au premier arrêt.
- **Vue d’une course** : la barre de défilement de la liste des arrêts ne masque plus la fin de la colonne « Écart ».
- **◉** : « Donnée issue des relevés GPS du véhicule » au survol, partout où il apparaît.
- **Vue d’une course** : lieu des mesures et source des retards par arrêt affichés seulement quand ils sortent de l’ordinaire (estimations TCL, arrivée estimée avant le terminus) ; ◉ suffit pour une mesure GPS au premier arrêt ou au terminus.
- **Vue d’une course** revue : récapitulatif en trois tuiles (départ, arrivée, trajet) avec la valeur réelle en grand, la valeur prévue et l’écart coloré, durées arrondies à la minute (« 1 h 05 ») ; récapitulatif et courbe restent visibles, seule la liste des arrêts défile (README, « Frontend »).
- **Courbe d’une course** : placée sous le récapitulatif de la course, retard le plus fort et le plus faible indiqués en marge, curseur placé sur l’arrêt survolé dans la liste (README, « Frontend »).
- **« Lire cette vue »** d’une course : légende en liste avec les couleurs réelles des pastilles et des tronçons.

## 16/12/2026

### Calculs

- **Retards à chaque arrêt** d’une course calculés et enregistrés (passages GPS interpolés à 30 m avant l’arrêt, sinon dernière estimation de TCL à chaque arrêt, jamais mélangés) ; fiches et grille inchangées, affichage à venir (README, « Retards à chaque arrêt (V3) »).
- **Repli GPS de l’arrivée** : une course suivie par GPS sans arrivée mesurée ni estimée par TCL reçoit une arrivée estimée d’après sa dernière position sur le parcours, à 20 min prévues au plus du terminus (−48 s pour les bus) ; environ 150 à 300 courses de plus par jour, moins de 1 % des courses suivies (README, « Retards au départ et à l’arrivée »).

### Site

- **Vue d’une course arrêt par arrêt** : un clic sur une course du panneau ouvre, dans le même panneau, ses arrêts avec l’heure prévue, le retard à chacun, la dérive de chaque tronçon en couleur et une courbe du retard le long de la ligne ; retour à la liste par le bouton, Échap ou le retour du navigateur, lien partageable vers la course (README, « Frontend »).
- **Résumé de la ligne** en tête de la grille : sur ses 7 dernières journées, courses prévues, part des arrivées à ±5 min, retard médian, part mesurée par GPS et terminus ; le plan du site ne liste plus que les lignes avec temps réel (README, « Frontend »).
- **Référencement** : chaque ligne a sa propre page pour les moteurs de recherche (titre et description « Ligne C13 : ponctualité heure par heure », aperçu de partage), et le site publie un `robots.txt` et un plan du site listant toutes les lignes (README, « Frontend »).
- Une arrivée estimée d’après la dernière position GPS l’indique au survol du tableau et dans le détail de la course (« arrivée estimée d’après la dernière position GPS, N min avant le terminus »), sans ◉ (README, « Frontend »).

## 15/12/2026

### Site

- Nouveau bloc **« Statut : collecte et calcul »**, au-dessus des données du projet : dernière réussite et prochaine exécution des horaires temps réel aux arrêts, des positions GPS et du calcul de la veille, avec un état (à jour, en retard, interrompue, en échec) (README, « Frontend »).
- Encart **« Les données du projet »** remis en forme : un panneau à trois lignes (Données, Version, Changements), chiffres clés en tête, journées à offre réduite et coupures en étiquettes, une carte par journée de changements (README, « Frontend »).

### Données

- Le flux des positions refuse parfois des identifiants valides pendant quelques minutes (10 min dans la nuit du 15/12) ; la collecte passe ces refus sans s’arrêter, la journée ne perd que ces minutes (README, « Collecte »).
- Ligne **115** : le GPS ne suit jamais les bus à l’approche de Bellecour (aucune arrivée mesurée de ce côté), et une course sur sept environ au départ de Bellecour n’a pas de départ mesuré, le plus souvent parce que le bus n’apparaît qu’après plusieurs kilomètres ; ces départs restent inconnus quand TCL ne les estime pas non plus (doc/api-donnees-grand-lyon.md, section 5).

## 11/12/2026

### Calculs

- **Offre réduite** : les courses prévues de chaque ligne sont comparées à celles que l’horaire publié une semaine avant prévoyait pour la même date ; un plan de transport adapté publié au dernier moment (grève du 08/12 : −35 % sur le réseau, 159 lignes retirées) ressort ainsi (README, « GTFS et versions »).
- Une course de nuit annoncée à quelques heures de son horaire reste à ce jour-là même si la version du GTFS de la veille ne l’y prévoyait pas : la PL1 de la nuit du 04 au 05/12 était comptée la veille et ses passages écartés (README, « Journée de service »).
- Un bus arrivé au terminus n’est plus compté comme « trajet modifié » quand le flux tarde à le rattacher à sa course suivante (environ 15 % des trajets modifiés des 09 et 10/12) ; son arrivée est mesurée au terminus (README, « Retards au départ et à l’arrivée »).

### Site

- Étiquette **« Offre −30 % »** sous la date d’une journée dont l’offre de la ligne a été réduite au dernier moment, avec le détail et la baisse sur tout le réseau au survol et en tête du détail de la journée ; une ligne entièrement retirée garde sa colonne, vide, marquée **« Ligne retirée »** ; l’encart « Les données du projet » liste ces journées (README, « Frontend »).
- Encart **« Les données du projet »**, replié sous la grille : dernier calcul et horaire théorique utilisé, journées manquantes, journées calculées, courses suivies, part mesurée par GPS, disponibilité de la collecte sur 30 jours, version du site et derniers changements ; il signale que les journées de novembre suivent l’ancienne méthode de calcul (README, « Frontend »).
- Nombre de **trajets modifiés** ↺ (bus retourné avant le terminus ou parti en cours de route) par heure et par journée, dans le détail d’une journée et le récapitulatif d’un créneau (README, « Frontend »).
- Chiffres de la veille publiés vers 6h (9h auparavant), avec une seconde tentative à midi si le calcul du matin échoue (README, « Déploiement sur le serveur »).

## 10/12/2026

### Calculs

- Un passage annoncé après le calcul de sa journée est écarté (et signalé) au lieu de bloquer le calcul de toutes les journées suivantes (README, « Agrégation et import »).
- Une course est rattachée au jour le plus proche **où elle circule** selon le calendrier du GTFS, et non plus au jour le plus proche seulement. Une course de car annoncée 13 h avant son horaire bloquait le calcul des 08 et 09/12, désormais publiés (README, « Journée de service »).

## 09/12/2026

### Calculs

- Arrivée mesurée par GPS même quand le véhicule passe sous sa course suivante avant le terminus, et jusqu’à 5 min d’écart entre deux relevés (README, « Retards au départ et à l’arrivée »).
- **Trajets modifiés** (demi-tour avant le terminus, départ en cours de route) : départ et arrivée mesurés aux arrêts réellement desservis, course marquée ↺.

### Collecte

- Positions des véhicules relevées toutes les 30 s (60 s auparavant).

## 08/12/2026

### Calculs

- **Départ et arrivée mesurés par la position des véhicules** (GPS) quand la course est suivie, estimation temps réel sinon ; la source de chaque retard est conservée.
- Durée d’une course dont une seule extrémité est mesurée : gardée, et présentée comme estimée.

### Site

- Retards mesurés par GPS signalés comme tels.
- Aide « Comment lire ces chiffres », bandeau d’accueil, affichage sur mobile, panneau de détail plus lisible.

### Données

- Grève : programme du jour réduit dans le GTFS (environ 30 % de courses et 150 lignes de moins qu’un mardi ordinaire). Les courses supprimées par ce programme n’apparaissent pas comme manquantes.

## 07/12/2026

### Site

- Barres proportionnelles au nombre de courses du créneau ; colonnes dans l’ordre chronologique.

### Données

- Grève : 49 lignes absentes du flux toute la journée ; leurs courses prévues apparaissent « non collectées ».

## 04/12/2026

### Calculs

- Alertes identifiées par leur contenu au lieu de leur rang dans la réponse de l’API : fin des doublons et des alertes écrasées ; journées recalculées depuis le 01/12 (README, « Alertes trafic »).
- Nouvelle cause de coupure : flux vide alors que des courses sont prévues ; coupures qui se touchent regroupées en un seul incident (README, « Coupures de collecte »).

### Site

- Alertes et coupures de collecte affichées dans les panneaux, alertes dédoublonnées avec leur texte détaillé.
- Comparaison de deux périodes ; période de 8 jours au plus.

### Collecte

- Alertes relevées toutes les 2 min.
- Début de la collecte des positions des véhicules.

## 02/12/2026

### Calculs

- Courses rapprochées du GTFS par identifiant exact uniquement : un rapprochement approximatif rattachait des passages à des courses prévues 12 h plus tôt.
- Arrivée estimée jusqu’à 20 min avant le terminus quand le terminus n’a pas d’estimation.
- Toutes les courses prévues d’une journée sont enregistrées, même jamais vues dans le flux.
- **Annonces incohérentes** (avance impossible, course publiée sous l’identifiant d’une autre) signalées et exclues des statistiques.

### Site

- Part des courses arrivées à l’heure pour chaque jour, et couleur du jour selon cette part.
- Créneaux hachurés quand leur couleur repose sur peu de données ; statut des données de chaque course.
- Lignes rangées par famille ; tableau des courses dans un panneau latéral.

## 01/12/2026

### Calculs

- Retards calculés à partir des **annonces temps réel près des terminus**, comparées à l’horaire du GTFS ; les horaires théoriques du flux et la disparition d’un passage ne servent plus à dater un passage (README, « Retards au départ et à l’arrivée »).
- **Journée de service** = date civile du départ prévu (00:00 → 23:59) ; elle allait auparavant de 03:01 à 03:00. Journées recalculées le 03/12, sauf novembre, faute de GTFS de cette période (README, « GTFS et versions »).
- Courses de nuit et coupures de collecte prises en compte.

## 25/11/2026

- Premier calcul de la fiabilité par ligne, par sens et par heure, et premier tableau de bord.

## 20/11/2026

- Début de la collecte des prochains passages TCL, toutes les 2 min.
