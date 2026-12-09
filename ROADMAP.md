# ROADMAP.md — Tableau de bord de fiabilité TCL

Ce document décrit l’état du projet et la suite. Le fonctionnement détaillé est dans [`README.md`](README.md) (référence unique), les consignes pour les agents dans [`AGENTS.md`](AGENTS.md) et le format réel des sources dans [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md).

## État — 01/12/2026

**V1 implémentée** :

- **Collecte** 24 h/24 toutes les 2 minutes (systemd), écriture atomique des instantanés, archivage quotidien, marqueurs d’échec d’appel à l’API.
- **Agrégation quotidienne** (`tcl-aggregate.timer`, 09h00) avec rattrapage des dates de service closes non importées, import PostgreSQL transactionnel par date de service.
- **GTFS versionné** : chaque date de service est calculée avec la version en vigueur ce jour-là.
- **Calculs** : retards au départ et à l’arrivée = dernière estimation temps réel (`E`) près de chaque terminus − horaire GTFS du même arrêt (passages théoriques `T` écartés, disparition du flux non utilisée) ; durée complète et écart à la durée prévue par course.
- **GTFS chargé en flux** : 320 Mo au lieu de 3,5 Go pour le GTFS TCL complet, horaires de tous les arrêts disponibles.
- **Coupures de collecte** détectées et classées par cause (serveur ou collecteur arrêté, API indisponible).
- **Frontend** Next.js (grille « pyramide horaire », panneaux d’un créneau et d’une journée avec courses par terminus, alertes et coupures ; invitation à choisir une ligne, lignes sans temps réel en fin de sélecteur ; bandeau d’accueil, affichage mobile, mode production `next start`) et PostgreSQL 16 sous Docker Compose.

**Validé** : première agrégation quotidienne et import PostgreSQL réussis sur le serveur le 03/12/2026 ; tests unitaires Python (collecte, agrégation, GTFS et versions, coupures, rattrapage, import), typecheck et lint du frontend, banc d’essai synthétique au format réel de l’API (pipeline environ deux fois plus rapide qu’avant optimisation). Une agrégation réelle sur la ligne 115 (20–24/11) avait été contrôlée avec l’ancien calcul du retard au départ.

## Prochaines étapes

1. ~~**Déployer sur le serveur**~~ : fait. La première agrégation automatique (`tcl-aggregate.timer`) et l’import PostgreSQL ont réussi le 03/12/2026 ; suivi avec `journalctl -u tcl-aggregate.service`.
2. ~~**Recalculer l’historique**~~ : fait le 03/12/2026 (couverture du GTFS vérifiée avec `make gtfs-list`, puis `make pipeline` relancé sur toute la plage de dates avec les nouveaux calculs).
3. **Suivre la couverture des retards** avec `make diagnose` (la veille par défaut ; plusieurs jours : `DIAGNOSE_ARGS="--date-from AAAA-MM-JJ --date-to AAAA-MM-JJ"`) sur les nouvelles journées (référence au 01/12/2026 : départ 69 % des courses, arrivée 67 % avec le repli à 20 min, durée 65 %). Hypothèses tranchées le 01/12/2026 : `T` = horaire théorique ; la disparition d’un passage ne date pas son passage réel.
   - Relevé du 07/12/2026 sur T1, C3 et 115 (captures du jour, 499 courses) : départ 92 %, arrivée 91 % (77 % au terminus même, médiane +1,4 min, P10 −1,6, P90 +9,6), durée 91 % ; `T` égal au GTFS à 100 %, retrait du flux en 4,2 à 4,5 min en médiane quel que soit le type. Non comparable à la référence (toutes lignes, dont celles sans temps réel) : à refaire sur toutes les lignes, dans `tmux` (un lancement sans `--lines` a coupé la session SSH le 08/12/2026, cause à confirmer : mémoire saturée ?).
   - ~~**Départs presque toujours à l’heure**~~ : **artefact du flux**. Comparé le 08/12/2026 aux positions des véhicules (04/12, de 11:44 à minuit, T1 et 115, 261 courses ; contrôle à l’arrivée : GPS et `E` au terminus concordent à −0,2 min en médiane sur 78 courses de T1, les positions ne sont donc pas en retard) : départ réel (sortie à 250 m du premier arrêt) +2,2 min en médiane sur T1, +3,7 min sur 115, contre +0,0 annoncé ; 99 des 107 courses de T1 annoncées à l’heure sont parties plus d’1 min après. Aux arrêts 2 à 6, `E` reste plus tôt que le passage GPS au même arrêt (T1 : −1,7 min à l’arrêt 2, −0,8 à l’arrêt 6 ; 115 : −1 à −2,3 min) : mesurer le départ plus loin ne corrige pas. Le retard au départ est donc sous-estimé d’environ 2 à 3 min et la durée estimée (arrivée − départ) allongée d’autant ; l’arrivée n’est pas concernée. **Décision (08/12/2026)** : affichage inchangé jusqu’à la V2, qui datera les départs par les positions là où elles existent (lignes absentes du flux des véhicules : écart au départ toujours estimé).
   - ~~l’identifiant `n` des alertes est-il stable d’un appel à l’autre ?~~ Tranché le 04/12/2026 sur les relevés `.alerts.json` du 02/12 : **non**, `n` est le rang de l’alerte dans la réponse (une même alerte de la 115 porte les `n` 167 à 177 dans la journée). Voir l’étape suivante.
4. ~~**Clé stable pour les alertes**~~ : fait le 04/12/2026, `alert_id` = `alert_key` (empreinte de la ligne, du type d’objet, du titre et du début) dans `scripts/alerts_loader.py`, au lieu du rang `n` qui créait des doublons et écrasait des alertes (58 sur 354 le 02/12/2026). Le prochain import automatique suffit à retirer les doublons (les anciennes alertes sans équivalent, comme celles de novembre, sont conservées) et à enregistrer le message des alertes en cours. ~~Relancer `make pipeline` sur toute la plage~~ : fait (signalé le 08/12/2026), alertes terminées retrouvées et `has_alert` recalculé depuis le 01/12/2026.
5. **Récupérer le GTFS de novembre 2026** (piste notée le 04/12/2026) : seule source connue, Transitland (version du 18/11/2026, SHA-1 `e3452df5…`), au téléchargement payant ; procédure dans le README, « GTFS et versions ». En attendant, les journées de novembre gardent l’ancien calcul.
6. ~~**Recompresser les anciennes archives `.tar.gz` en `.tar.xz`**~~ : fait (signalé le 08/12/2026) avec `make recompress-archives` (environ 8 min et 200 Mo gagnés par journée).
7. **Améliorations envisagées pour les coupures et données manquantes** :
   - ~~afficher les lignes sans aucune observation d’une journée~~ : fait le 02/12/2026 dans le pipeline journalier (départs GTFS prévus en gris) ;
   - ~~signaler les captures vides alors que des courses sont prévues~~ : fait le 04/12/2026, cause `flux_vide`, incidents fusionnés (voir README, « Coupures de collecte ») ;
   - ~~signaler les captures anormalement pauvres sans être vides~~ : rien à détecter (mesuré le 08/12/2026 sur les 17 journées du 20/11 au 07/12, `nb_results` de chaque capture face à la médiane des jours comparables à la même heure). Les 4 passages de 00:50 le 03/12 sont l’extinction normale du flux chaque nuit (environ 1 100 passages à 00:00, 20 à 00:40, 0 à 00:50 en semaine), déjà classée `flux_vide` ; aucun flux dégradé en journée. Le 07/12, le flux est resté à 69 % de son volume toute la journée : **grève** (alertes « Mouvement social » et « Ne circule pas » sur 40 des 49 lignes absentes du flux), pas une panne. Un détecteur fondé sur le volume aurait pris la grève pour une coupure de collecte ; si un vrai flux dégradé apparaît, comparer chaque capture au volume des jours comparables à la même heure plutôt qu’aux courses prévues.
8. **Préparer la production** : ~~frontend en `next start` plutôt qu’en mode développement~~ (fait le 08/12/2026 : `FRONTEND_MODE=production` dans le `.env`, voir README), hébergement, secrets, authentification si nécessaire, éventuelle base PostgreSQL managée (Neon, Supabase).
9. **Développer la V2 (positions des véhicules), puis la V3 (détail par arrêt)** (décision du 08/12/2026 ; versions renumérotées ce jour-là : l’ancienne V4 « positions » devient la V2, l’ancienne V2 « détail par arrêt » la V3, l’ancienne V3 « carte » la V4) : la V3 calcule la dérive de chaque tronçon avec les estimations `E`, or elles sont en avance de 1 à 2 min sur le passage réel aux premiers arrêts et ne se recalent qu’en approchant du terminus (étape 3) : la V3 désignerait de faux points noirs en début de ligne. Mesurer d’abord les passages par les positions des véhicules (V2), puis construire la V3 sur ces passages mesurés, avec les `E` seulement pour les lignes absentes du flux des véhicules (et leur biais signalé).
10. **Suites des mesures GPS du 09/12/2026** (relais d’arrivée, écart de 5 min, trajets modifiés : voir V2, étape 5) :
   - **Valider sur une journée normale** (04/12) puis sur plusieurs jours : relais, écart de 5 min et détection des demi-tours n’ont été mesurés que sur le 08/12, journée de mouvement social (le 07/12 aussi). À suivre dans le résumé du pipeline (arrivées par la course suivante du véhicule, trajets modifiés).
   - **Passer la collecte des positions à 30 s** (V2, étape 2) : remonté en priorité. L’erreur d’une arrivée datée vaut au plus la moitié de l’écart entre relevés, la détection des demi-tours exige deux relevés à 2 min au plus, et des relais sont perdus au-delà de 5 min ; 30 s diviserait ces imprécisions par deux. Ne règle pas les positions figées côté TCL (même relevé republié 4 min pour la 115 de 18:10 le 08/12).
   - **Arrêt desservi plus précis** pour un trajet modifié : l’arrêt suivant annoncé par le flux (`MonitoredCall`, `Order`) plutôt que l’arrêt le plus proche du point de retournement (décalé d’un arrêt pour la C13 `…01401013` le 08/12 : Feuillat Campus Pro retenu, Place Henri annoncé).
   - **Indicateur « trajets modifiés »** par ligne et par jour (frontend) : un demi-tour avant le terminus prive les usagers de fin de ligne de leur course, c’est une mesure de fiabilité en soi ; aujourd’hui seulement marqué ↺ dans le tableau des courses (288 trajets modifiés le 08/12, surtout C8, C10, C5, C13).
   - **Annonces incohérentes détectées par les positions** : un véhicule qui passe en route à une course de la même ligne **dans le même sens** (32 cas le 08/12 : rames 935, 930 et 830 du T2 sur trois courses consécutives) est l’erreur d’étiquette que la V2 promettait de détecter « de façon sûre » ; à marquer `is_suspect` sans passer par la règle des 20 min d’avance, après vérification sur plusieurs jours.
   - **Lecture des archives** : ne lire les captures de passages que de J−1 à J+1 (J+2 est un reste de l’ancienne journée de service 03:01–03:00 ; l’horaire GTFS le plus tardif est 24:46, la journée se clôt vers 02:00 UTC le lendemain) et ne plus ouvrir l’archive du jour même dans `last_capture_before` (environ 35 s perdues à chaque lancement, constaté le 09/12/2026).

## Choix de conception V1 conservés

### Classement par heure de départ théorique

Chaque course est classée dans le créneau de son **heure de départ théorique au terminus** (GTFS), pas de son heure d’arrivée :

1. **Pas d’effet « boule de neige »** : un bus parti à 8h avec 30 min de retard reste dans le créneau 8h au lieu de rougir artificiellement le créneau 9h.
2. **Cohérence pour l’usager** : le créneau 8h–9h liste les départs de 08h04, 08h12… même si le dernier termine à 09h35.
3. **Pyramide stable** : une course annulée ou très en retard ne change pas de case d’un jour à l’autre, ce qui permet de comparer deux mardis.

La couleur de la grille reflète le retard estimé à l’arrivée (`end_delay_sec`); le détail par course colore aussi l’écart de durée complète (`duration_delta_sec`). Ce sont des estimations temps réel de TCL, pas des mesures GPS.

### Journée de service

Une date de service est le jour civil du départ prévu (00:00 → 23:59, Europe/Paris), choisi le 01/12/2026 à la place de la coupure 03:01 → 03:00 : avec une collecte 24 h/24, la grille suit l’ordre naturel des heures, au prix d’une nuit coupée à minuit. Une journée n’est importée qu’après l’arrivée de sa dernière course plus 2 h 10 de marge.

## V2 — Passages mesurés par la position des véhicules

**Plan d’implémentation détaillé, étape par étape : [`doc/plan-v2.md`](doc/plan-v2.md)** (départ et arrivée mesurés ; arrêts intermédiaires en V3).

**Rôle des positions : mesurer, pas afficher** (décision du 02/12/2026, voir V4). Elles servent à dater les passages aux arrêts dans les statistiques, jamais à un affichage en direct.

**Ce qu’on peut en attendre** : le flux vient du même système de suivi que les estimations `E`. Il devrait combler les **fins de parcours** (positions publiées jusqu’au terminus alors que les prévisions s’arrêtent avant), les **tronçons déviés** (position GPS connue hors itinéraire de référence) et permettre de **détecter de façon sûre les annonces incohérentes** (identifiant d’une autre course du même véhicule). Il ne couvrira ni le métro et les funiculaires, ni les lignes absentes du flux, ni les véhicules non rattachés à une course. Aperçu sans coder : sur bus-tracker.fr, la part de bus en position « réelle » par ligne. Son historique ne conserve que des périodes d’activité véhicule × ligne (voir `doc/api-donnees-grand-lyon.md`, section 6) : aucune aide pour la ponctualité passée.

**Objectif** : sur les lignes suivies par le flux SIRI Lite *Vehicle Monitoring* (voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md), section 5), **mesurer** les passages aux arrêts par la position des véhicules au lieu de s’appuyer sur les estimations `E`.

- **Contenu du flux** : chaque véhicule y a un identifiant, une position GPS, sa course (même format que `coursetheorique`) et un retard (`Delay`). Les heures de passage réelles n’y sont pas renseignées : il faut les déduire des positions successives, d’où une collecte toutes les 30 à 60 s.
- **Usage hybride, course par course** : passage mesuré quand le véhicule est suivi, estimation `E` sinon. Chaque retard indique sa source (`mesure` ou `estimation`), affichée dans le frontend, pour ne pas comparer sans le dire une ligne mesurée et une ligne estimée.
- **Apports** : retards par arrêt plus fiables pour la V3, véhicules affichés sur la carte de la V4.

Étapes :

1. ~~Confirmer l’accès~~ : fait le 02/12/2026, `https://data.grandlyon.com/siri-lite/2.0/vehicle-monitoring.json` répond avec les identifiants Grand Lyon actuels.
2. **Collecte d’essai** (en cours depuis le 04/12/2026 : `tcl-collect-vehicles.service`, toutes les 60 s, dans `TCL_VEHICLES_DIR`, voir README) ; reste à l’analyser sur plusieurs jours, y compris le **rythme réel des vagues de positions** (~30 s selon Lyon Pocket : à 60 s on en capte une sur deux ; 30 s serait l’optimum pour dater les passages, sans descendre plus bas pour ne pas charger Grand Lyon), les **véhicules en double sur deux courses consécutives** (fréquence, choix de l’entrée par `RecordedAtTime`, lien avec les annonces incohérentes) et `VehicleStatus` = `CANCELLED` face aux alertes « Trajet non effectué », le **départ réel au premier arrêt** (premier essai le 08/12/2026 : départs partis 2 à 4 min après l’heure annoncée par le flux, voir l’étape 3 des prochaines étapes ; à confirmer sur d’autres jours et d’autres lignes ; identifiants de course avec `_x0040_` pour `@`, comme dans le flux des passages) (voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md), section 5), dans un dossier à part : couverture par ligne (mesurée le 08/12/2026 sur le 04/12, courses au départ prévu entre 12 h et 23 h : **95 % des 7 779 courses qui ont au moins une estimation `E` sont dans le flux des véhicules** ; 136 des 144 lignes communes couvertes à 90 % ou plus, médiane 100 % ; 8 lignes avec des `E` mais absentes des positions : 128, 149, 230, 232, 248, C200, C201, 2006 ; le métro, les funiculaires et la C3 n’ont ni `E` ni positions ; le flux des véhicules a aussi des courses sans aucune `E`, par exemple 220 courses de T1 contre 200 estimées), part des courses suivies et sa stabilité selon l’heure et le jour, fréquence de mise à jour des positions.
3. Choisir les lignes éligibles à partir de ces chiffres, ajouter le flux à la collecte **en complément** des passages, et réviser le piège « aucun identifiant de véhicule » d’`AGENTS.md`.
4. Calculer les passages mesurés (proximité de l’arrêt dans l’ordre de la course) et les comparer aux estimations `E` sur les mêmes courses avant de les utiliser. **Commencé le 08/12/2026** : `make compare-positions` (voir README) ; premier résultat sur le 04/12 (T1, 115) dans l’étape 3 des prochaines étapes. **Confirmé le 08/12/2026 sur 5 lignes** (journée du 08/12) : estimé − GPS en médiane au départ T1 −2,0 min, T2 −1,8, 115 −2,6, C13 −3,1 (86 : aucune estimation au départ) ; aux arrêts 2 à 6, de −2,5 à −0,7 min, en diminuant le long de la ligne ; au terminus T1 +0,2, T2 −0,1, 86 +0,5 (115 et C13 sans estimation au terminus). Biais très variable d’une course à l’autre (P10 de −3,9 à −9,8 min au départ) : pas de correction par un décalage fixe. Les positions datent 57 % (T1) à 90 % (86) des départs et apportent des passages là où le flux n’a presque pas d’estimation (86 avant le terminus, 115 et C13 au terminus). Une partie de l’écart aux arrêts intermédiaires (peut-être 0,3 à 0,5 min) peut venir de la méthode (relevé le plus proche pendant l’arrêt du véhicule, `E` = arrivée). La C1 manque dans la sortie du 08/12 alors qu’elle est bien suivie le 04/12 (94 de ses 96 courses estimées) : cause non vérifiée. **Suite : [`doc/plan-v2.md`](doc/plan-v2.md)** (départ et arrivée mesurés dans l’agrégation).
5. ~~**Départ et arrivée mesurés dans l’agrégation**~~ : fait (plan V2, étapes 1 à 6), puis complété le 09/12/2026 : **arrivée par relais** sur la course suivante du même véhicule (`VehicleRef`) quand le flux change de course avant le terminus, **écart de 5 min** entre relevés pour dater une arrivée, et **trajets modifiés** (demi-tour avant le terminus, départ en cours de route) mesurés aux arrêts desservis et marqués ↺ (README, « Calculs »). Le 08/12/2026 : arrivées mesurées de 67 % à 77 % des courses suivies (5 588 → 6 369 sur 8 297), 288 trajets modifiés. Le piège « aucun identifiant de véhicule » d’`AGENTS.md` est révisé (étape 3). Suites : étape 10 des prochaines étapes.

**Code de référence** : [`kevinbioj/gtfsrt-tcl`](https://github.com/kevinbioj/gtfsrt-tcl) (TypeScript, licence MIT) construit un GTFS-RT à partir des trois flux SIRI Lite : rapprochement véhicule ↔ course (`src/siri-lite/vehicle-monitoring.ts`, `src/pysae/match-course.ts`), journée de service d’une course (`resolveServiceRun`, marge de 2 h), déviations. **S’en inspirer**, en revérifiant chaque hypothèse sur nos données ; toute partie reprise garde sa mention de copyright et la licence MIT. **Ne pas utiliser son flux GTFS-RT comme source** : il dérive des mêmes flux SIRI Lite, ajoute ses propres interprétations entre la source et nos mesures, et n’a pas d’engagement de disponibilité.

## V3 — Vue détaillée inter-arrêt

**Plan d’implémentation détaillé, étape par étape : [`doc/plan-v3.md`](doc/plan-v3.md).** Les éléments ci-dessous en donnent le contexte.

**Objectif** : depuis une course listée dans le panneau d’un créneau (V1), afficher son déroulé arrêt par arrêt et la dérive de retard sur chaque tronçon.

**Après la V2** (décision du 08/12/2026, étape 9 des prochaines étapes) : la dérive se calcule sur les passages mesurés par les positions des véhicules là où elles existent ; les estimations `E` sont biaisées en début de ligne (en avance de 1 à 2 min sur le passage réel aux arrêts 2 à 6 le 04/12, sur T1 et 115).

### Parcours utilisateur

1. Clic sur une tranche V1 → panneau latéral : courses groupées par terminus, comparaison des durées prévue/estimée, alertes et coupures du créneau (existant).
2. Clic sur une course → le panneau affiche la vue de la course (retour au tableau par « ← », Échap ou le retour du navigateur ; course dans l’URL) : petite courbe du retard le long de la ligne, puis la liste des arrêts en « thermomètre », chacun coloré selon son retard, reliés par des segments colorés selon la dérive du tronçon (décision du 08/12/2026, `doc/plan-v3.md`, étape 6). La carte est reportée en V4.

### Mesure

**Dérive inter-arrêt** : `segment_drift = retard à l’arrêt B − retard à l’arrêt A`. Exemple : un bus qui passe de +2 min à +6 min entre deux arrêts perd 4 min sur ce tronçon (point noir); de +6 à +6, le tronçon est vert, le retard venait d’avant. Le retard à un arrêt se calcule comme pour le départ : heure estimée moins horaire GTFS à cet arrêt (`stop_times.txt`), ce qui impose de charger les horaires de chaque arrêt et pas seulement des terminus.

### Données à ajouter

Détail dans [`doc/plan-v3.md`](doc/plan-v3.md) (révisé le 08/12/2026) : table **`trip_stop_delays`**, une ligne par course avec ses arrêts, horaires prévus et retards (environ 10 Mo par jour de semaine ; rétention à décider), une seule source par course (positions GPS si la course est suivie, sinon estimations `E`, jamais mélangées : leur écart systématique créerait une fausse dérive) ; table **`stops`** (noms et coordonnées des arrêts, depuis le GTFS en vigueur), le flux ne donnant que des identifiants.

### Gestion des déviations

Ne pas faire de jointure rigide avec le GTFS :

1. **Course coupée** (même `trip_id`, arrêts sautés) : calculer sur les arrêts réellement observés, marquer les autres comme sautés. **Extrémités traitées en V2** (09/12/2026) : un demi-tour avant le terminus ou un départ en cours de route est détecté par les positions (`route_modified`, arrêts desservis dans `start_delay_stop_id` / `end_delay_stop_id`) ; la V3 reprend ces arrêts desservis et marque les autres comme sautés. Restent les arrêts sautés en milieu de ligne (déviations).
2. **Navette de remplacement** (`trip_id` inconnu du GTFS) : rattacher à la ligne et à l’heure de départ observée.
3. **Portion de ligne sans temps réel** : afficher un badge « service interrompu » plutôt qu’un retard. Piste : TCL ne décrit ces coupures que dans le texte des alertes (« la ligne D circule uniquement de Gare de Vaise à Saxe-Gambetta, les lundis et mardis à partir de 21h20 ») ; l’application Lyon Pocket ([`solal3105/alerte-tcl`](https://github.com/solal3105/alerte-tcl), dossier `coupures/`, licence libre pour un usage non commercial) en tire ligne, tronçon, arrêts et créneaux, exceptions comprises (« sauf le 7 décembre »), et publie `coupures.json` toutes les 5 min. S’en inspirer, ou lire ce fichier en citant la source.
4. **Courses supprimées** (grève, « Ne circule pas ») : le 07/12/2026, jour de grève, 49 lignes ont disparu du flux et leurs courses prévues apparaissent « non collectées », seulement expliquées par le badge ⚠️ de l’alerte. Les marquer comme supprimées à partir des alertes « Ne circule pas » / « Mouvement social » (texte libre, même difficulté que le point 3), ou de `VehicleStatus` = `CANCELLED` (V2), et les sortir de la couverture.

En V3, construire la séquence d’arrêts à partir des arrêts réellement desservis; les arrêts sautés apparaissent en pointillés.

## V4 — Carte de la course

**Plan d’implémentation détaillé, étape par étape : [`doc/plan-v4.md`](doc/plan-v4.md).** Archivage des tracés WFS en place depuis le 08/12/2026 (`make shapes-archive`, timer quotidien), la source n’ayant pas d’historique. Rapprochement courses ↔ tracés mesuré le même jour (`make diagnose-shapes`) : 97 % des courses, arrêts à 5 m du tracé en médiane.

**Objectif** : afficher le thermomètre de la V3 sur une carte, au choix sur fond plan ou satellite.

**Décision (02/12/2026) : pas de suivi en direct des véhicules.** De nombreuses applications le font déjà (application TCL, bus-tracker.fr…) ; l’apport du projet est l’historique de la ponctualité. La carte montre une **course passée** (son parcours et la dérive de chaque tronçon), jamais des véhicules en mouvement.

- **Tracé : WFS Grand Lyon seul** (décision du 08/12/2026 ; données officielles, licence ouverte ; couches bus, tram, métro-funiculaire, navette fluviale et Rhônexpress, voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md), section 4). Les données de bus-tracker.fr ne sont pas utilisées ; sa démarche (un tracé par course) inspire le rapprochement : pour chaque suite d’arrêts d’une course, choisir parmi les tracés de la ligne celui sur lequel ses arrêts se projettent au plus près et dans l’ordre, sinon segments droits entre arrêts (détail et seuils dans `doc/plan-v4.md`). Découper le tracé entre arrêts successifs pour colorer chaque tronçon par sa dérive.
- **Versions** : le WFS ne publie que la version en vigueur ; archivé chaque jour quand il change (`make shapes-archive`, depuis le 08/12/2026) pour afficher une course passée sur le tracé de son époque.
- **Fonds de carte** : bibliothèque Leaflet ou MapLibre, chargée côté client uniquement. Plan : tuiles OpenStreetMap (attribution visible, usage modéré) ou fournisseur configuré. Satellite : orthophotographies de l’IGN (Géoplateforme, données ouvertes, sans clé) de préférence ; Esri World Imagery impose ses propres conditions. Sélecteur plan / satellite, fournisseur et URL des tuiles configurables.
- **Préalables à vérifier** : correspondance des codes `ligne` du WFS avec ceux du GTFS et du flux (`3085`, `BRMC`), signification de `type_trace` ; conditions d’usage des tuiles retenues.

## Évolutions envisagées de la collecte

- **Format d’archive** : éventuellement un `.jsonl` journalier en ajout continu, plus robuste à un arrêt brutal que les JSON individuels.
