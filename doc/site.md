# Site (frontend)

Comportement du site Next.js : grille, panneaux, vue d’une course, encarts, référencement et routes d’API. Vue d’ensemble dans le [README](../README.md), calculs dans [`calculs.md`](calculs.md). Composants dans `frontend/src/components/`, fonctions dans `frontend/src/lib/`.

Le site appelle « terminus » le `direction_id` des données (ex. « Hôp. Feyzin Vénissieux ») ; les identifiants de code gardent leur nom.

## Fonctionnement technique

- Next.js (App Router, TypeScript) dans Compose, connecté à PostgreSQL par `DB_HOST=db`.
- `frontend/start.sh` lit `FRONTEND_MODE` : développement par défaut (`npm run dev`) ou production (`npm run build` puis `npm run start` ; build à chaque démarrage, site indisponible environ une minute).
- Commandes npm dans le conteneur : `make frontend-dev` (service), `make frontend-check` (lint, TypeScript, tests, build), `make frontend-install` (après un changement de dépendances), `make frontend-test` (tests de `lib/`).
- Image `node:26-alpine`. eslint reste en 9 (les plugins de `eslint-config-next` 16.4 ne gèrent pas eslint 10, malgré l’avertissement « deprecated ») ; TypeScript en 5.x (`typescript-eslint` exige moins de 6.1).
- `next.config.mjs` : en-têtes de sécurité (`nosniff`, pas de cadre, `Referrer-Policy`, `Permissions-Policy`, sans `X-Powered-By`) ; CSP limitée au site en production seulement (le développement a besoin d’`eval` et du WebSocket), plus `tiles.openfreemap.org` pour le fond de la carte d’une course et `worker-src 'self'` pour le worker de MapLibre.
- `lib/db.ts` : requêtes interrompues après 15 s, connexion après 5 s ; une requête bloquée (verrou d’import) renvoie une 500. Erreurs écrites par `console.error` (`make logs-frontend`).

## Page et sélecteurs

### Accueil et choix de la ligne

- Bandeau d’accueil : « À Lyon, votre ligne est-elle à l’heure ? », une phrase qui présente les transports en commun lyonnais (TCL : le sigle seul ne dit rien à qui ne connaît pas le réseau) et trois étapes (réseau ou ligne, points noirs, heure par heure), masquées sur mobile une fois la ligne choisie.
- « Comment lire ces chiffres », replié, dans l’ordre de la page : le réseau (état, classement, comparaison de semaines), la ligne en général (présentation, ralentissements, passages en avance, vitesse), heure par heure, repères et cas particuliers. GPS (◉) ou estimé, courses suivies, couleurs et hachures (seuils lus dans `lib/delays.ts`), coupures, alertes, annonces incohérentes.
- **Choix de la ligne** (`LineSelector`) : grand champ en tête de page, au-dessus de tout ce qui en dépend. La page se lit ensuite du général au détail : résumé de la ligne, « Où la ligne perd du temps », puis « Détail heure par heure » (introduction, filtres, légende, grille), chacun dans son bloc. Police Inter, fournie par le paquet `@fontsource-variable/inter` et servie par le site (`font-src 'self'`).
- Ligne choisie : une croix la retire et ramène à l’accueil (sans filtres, avec l’état du réseau).
- Sans `line` valide : le champ, mis en évidence, puis l’état du réseau ; ni filtres, ni légende, ni grille.
- `getLineGroupId` range les lignes par famille, tri numérique dans chaque famille :
  - avec estimations temps réel : tramway, Rhônexpress, C, trolleybus TB, bus, navettes, bus relais, cars (codes à 4 chiffres, temps réel partiel), autres ;
  - puis « sans temps réel » : métro, funiculaire et Pleine Lune (horaire `T` seulement), navette fluviale NAVI1 et scolaires JD (près de 600), absentes du flux.
- Champ de recherche ; Entrée choisit la ligne tapée, ou la seule trouvée ; sa croix l’efface et rend le focus au champ.

### Le réseau ces 7 derniers jours

`NetworkOverview`, sous le choix de la ligne tant qu’aucune n’est choisie : rendu par le serveur et envoyé en différé (`Suspense`), sans retarder la page. Requêtes dans `lib/network.ts` (`trip_journeys`, gardées une heure en mémoire), contenu dans `lib/networkSummary.ts` (testé). Erreur ou moins de 20 arrivées connues : pas de bloc.

- **Filtre** (`NetworkCards`, `NETWORK_KINDS`) : toutes les lignes, trams, lignes C ou autres ; il porte sur tout le bloc. Les quatre contenus sont calculés d’un coup par le serveur (`networkViews`), sans requête au changement ; une famille sans assez d’arrivées connues n’est pas proposée. Le choix est gardé dans l’adresse et rendu directement par le serveur : `/?famille=trams`, `lignes-c` ou `autres` (`KIND_PARAM`, `parseKind`) ; une famille inconnue donne toutes les lignes.
- **Comparaison** avec les 7 jours précédents : écart en points dans la tuile des arrivées à l’heure, trait sur chaque barre pour le même jour de la semaine d’avant. Affichée seulement si ces 7 jours sont tous connus et si la part mesurée par GPS y est proche (`COMPARISON_MAX_GPS_GAP`, 10 points), sinon l’écart viendrait en partie de la mesure ; mise en garde quand les deux semaines n’ont pas autant de jours de vacances scolaires.
- Mêmes définitions et couleurs que la présentation d’une ligne : à ±5 min, vert dès 90 %, orange dès 75 %, annonces incohérentes exclues.
- Seules comptent les lignes qui ont au moins une arrivée connue sur la période : ni métro, ni funiculaires, ni scolaires, ce que le bloc précise, avec les journées de vacances scolaires.
- **Classement** : 5 lignes les plus et les moins ponctuelles, jamais la même dans les deux listes (une seule liste, de la plus à la moins ponctuelle, si moins de 10 lignes sont classées, comme les trams) ; au moins 100 arrivées connues et la moitié des courses prévues, sinon la part à l’heure ne représente pas la ligne. Au moins la moitié des arrivées mesurées par GPS (`RANKING_MIN_GPS_SHARE`), part affichée : un score fait d’estimations ne se compare pas à des mesures. Les lignes absentes du flux des véhicules, comme la 230, ou dont le terminus est rarement mesuré, comme le T6, ne sont donc pas classées, mais comptent dans le total. Chaque ligne mène à sa page. Les moins ponctuelles précisent si les arrivées manquées sont surtout en retard ou en avance.
- **Souvent en avance** (`rankEarlyLines`, « 35 % des passages aux arrêts ») : 5 lignes au plus, dès 5 % de [passages en avance](calculs.md#passages-en-avance) ; pas de liste sans ligne concernée.

### Comparer deux semaines

`WeekComparison`, replié, en bas du bloc du réseau à l’accueil (il suit le filtre choisi). La page d’une ligne ne l’a pas : son « Détail heure par heure » se compare déjà à une autre période. Rien n’est demandé avant l’ouverture ; `/api/weeks`, requêtes dans `lib/network.ts` (gardées une heure en mémoire, par semaine), règles dans `lib/weekComparison.ts` (testées).

- Deux listes de semaines, du lundi au dimanche, pour comparer toujours les mêmes jours ; seulement celles dont les sept journées sont calculées. Par défaut, les deux dernières.
- Part des arrivées à l’heure de chaque semaine, écart en points, puis jour par jour (sans l’unité dans le tableau et les listes : `signedPoints`). 5 lignes au plus en progrès et en recul, dès 5 points d’écart et au-delà de ce que le hasard explique (2 écarts types), avec au moins 100 arrivées connues et la moitié des courses prévues, comme le classement de l’accueil ; la part de GPS de la ligne n’est pas exigée, ses deux semaines étant comparées entre elles.
- **Liens** : une ligne en progrès ou en recul mène à son « Détail heure par heure » (`lineWeeksPath`, ancre `#detail`), sur la semaine la plus récente comparée à l’autre (`from`, `to`, `compare`). Le détail est gardé à l’écran pendant que les encarts du dessus se chargent (`Dashboard.tsx`).
- **Mises en garde** : nombre différent de jours de vacances scolaires ou de jours fériés, au moins 10 % de courses prévues en plus ou en moins. Parts mesurées par GPS éloignées de plus de 10 points (`COMPARISON_MAX_GPS_GAP`) : les deux parts restent affichées, sans écart, qui viendrait en partie de la mesure.

### Où la ligne perd du temps

`SlowSegments`, sous le résumé de la ligne et au-dessus des filtres, dont il ne dépend pas (comme le résumé) ; toujours déplié, avec en tête une phrase qui donne le pire ralentissement (`slowdownsHeadline`), sinon le pire retard sur l’horaire (`slowSegmentsHeadline`). `/api/lines/slow-segments` (requête dans `lib/slowSegmentsQuery.ts`, règles dans `lib/slowSegments.ts`, testées). Calculé à la demande depuis `trip_stop_delays`, rien de plus en base ; mesures gardées une heure en mémoire par ligne (`lib/lineCache.ts`).

- **Journées** : du lundi au vendredi, hors jours fériés (horaires du dimanche), sur les 28 jours finissant à la dernière journée calculée, à partir du 09/12/2026 (positions GPS incomplètes avant) : 8 jours ne suffisent pas aux lignes peu fréquentes. L’encart donne ses dates et le nombre de journées de vacances scolaires (zone A, liste `SCHOOL_HOLIDAYS` à compléter chaque année).
- **Tronçon** : deux arrêts consécutifs datés, courses `mesure` seulement (`E` est en avance aux premiers arrêts). Premier tronçon daté de chaque course écarté : le départ est daté à la sortie d’un rayon de 250 m. Au moins 30 passages pour chaque valeur, 20 aux heures calmes ; pointes de 7 h à 9 h et de 16 h à 19 h (heure prévue au premier arrêt du tronçon).
- **Onglet « Ralentissements »** (`groupSlowdowns`, ouvert par défaut) : temps réel d’une arrivée à la suivante, médian, aux heures calmes (avant 7 h et après 20 h), le matin et le soir. Retenu si une pointe prend au moins 45 s **et** 30 % de plus que les heures calmes ; rouge au-delà de 3 min de plus. Ne dépend pas de l’horaire prévu, qui compte déjà une partie des ralentissements.
- **Onglet « Retard et avance »** (`groupSlowSegments`) : retard à un arrêt − retard au précédent, borné à ±15 min, en moyenne sur la journée, le matin, le soir et au pire moment de la ligne. Retenu au-delà de 60 s (`DRIFT_STEADY_MAX_SEC`). Horaires de bus ronds à la minute : un écart d’une minute environ peut venir de l’arrondi, ce que l’encart signale (`hasRoundedSchedule`).
  - **Pire moment** (`worstMoment`) : parmi les plages limitées par 7 h, 9 h, 11 h, 14 h, 16 h et 19 h, celle où le retard médian à l’arrivée est le plus grand, toutes directions réunies (heure du départ, au moins 30 courses mesurées aux deux bouts, plus d’une minute de retard). Quatrième colonne, sauf si c’est une heure de pointe, qui a déjà la sienne.
  - En tête de l’onglet, à ce moment, retards médians au départ et à l’arrivée par terminus (`delayText`) : une ligne peut être très en retard sans aucun tronçon retenu, quand elle part en retard ou en prend un peu partout.
- Dans chaque onglet, les pires d’abord, 5 au plus par terminus ; un tronçon commun à plusieurs terminus est rangé sous le plus fréquent.
- **Terminus sans tronçon retenu** (`withMainDirections`) : affiché s’il fait au moins 10 % des courses mesurées, ou s’il est au bout d’une branche nommée sur une autre carte (`branchDirections` : St Fortunat sur la 120), avec sa carte et la raison (rien de marqué, tronçons communs rangés sous un autre terminus, ou trop peu de passages). « Ralentissements » n’est pas proposé si aucun tronçon ne se compare aux heures calmes.
- **Onglets** : deux grands boutons sur toute la largeur, chacun avec la question à laquelle il répond (`VIEW_HINTS`) et, en pastilles, le nombre de tronçons et d’arrêts listés dans ses blocs (rien à zéro), distincts du réglage des cartes ; absents s’il n’y a qu’une mesure.
- **Affichage** : au-dessus des blocs, une seule fois, le moment dont les cartes montrent la vitesse (commun à toutes, pour les comparer) et deux légendes distinctes, « Tableaux » (temps perdu) et « Cartes » (vitesse en km/h, ou retard), limitées à ce qui est affiché ; puis un bloc par terminus (flèche bleue et nom, `DirectionName`, comme dans les récapitulatifs et le titre d’une course), ses tronçons (ou pourquoi il n’y en a pas) avant son plan ; crédits des cartes une fois en bas ; blocs côte à côte si la place le permet, cartes alignées ; bloc unique (ligne en boucle) sur toute la largeur, tableau à gauche et carte à droite ; toute la ligne d’un tronçon ou d’un arrêt se clique (34 px de haut à la souris, 44 px au doigt) et le montre sur la carte ; trois valeurs par tronçon (temps ralenti : temps en plus dessous, en pastille, seule partie colorée du tableau), qui passent sous le nom sur mobile (celles d’un arrêt en avance restent à côté).
- **Arrêts où elle passe souvent en avance** (`groupEarlyStops`), dans le bloc de chaque sens de l’onglet « Retard et avance », sous ses tronçons : 5 au plus par terminus, dès 10 % de [passages en avance](calculs.md#passages-en-avance) et 30 passages, avec l’avance médiane ; mêmes journées que l’encart.
- **Plan par terminus** (`SlowSegmentsMap`, au bas du bloc), sur le tracé officiel de ce sens. Chargé quand le bloc approche de l’écran ; rien n’est demandé à OpenFreeMap avant.
  - Ralentissements : toute la ligne colorée par sa **vitesse réelle** (longueur du tracé / temps médian, arrêts compris ; `SPEED_CLASSES`), aux heures calmes, le matin ou le soir ; tronçons de la liste cerclés de noir, gris (« vitesse inconnue ») sans assez de passages ou sur le premier tronçon, jamais mesuré. Tout tronçon cliqué donne sa vitesse et son temps.
  - Retard et avance : tracé gris, tronçons de la liste colorés par leur pire moyenne, arrêts souvent en avance en points bleus.
  - Flèches dans le sens de circulation, point et étiquette « Départ » (clairs) et « Arrivée » (foncés) aux bouts du trajet le plus courant (`lineMapEnds`), plus un « Départ » par autre branche dessinée (la 120 vers Gare de Vaise en a deux), chaque étiquette du côté qui évite les boutons et couvre le moins le tracé et les arrêts en avance (`bestLabelBox`), sans sortir de la carte ; une seule étiquette « Départ et arrivée » si la ligne revient à son départ (`isLoop`). Carte redimensionnée (téléphone tourné, plein écran) : ligne recadrée et étiquettes replacées, sauf si le lecteur a choisi son cadrage. Un tronçon choisi est cerclé, cadré et nommé ; « Ligne entière » rétablit le cadrage.
  - `/api/lines/slow-segments/map` : tronçons de `pattern_shapes` des motifs qui font au moins 5 % des courses mesurées vers ce terminus, plus tous ceux des listes (`lineMapSections`, `lib/slowSegmentsMap.ts`) ; en pointillés hors du tracé officiel.
- **Pas de vitesse prévue** par tronçon : les horaires de bus sont ronds à la minute, elle montrerait surtout l’arrondi.
- Aucun tronçon retenu : « Aucun point noir marqué », ou le nombre d’arrêts où elle passe souvent en avance (`quietHeadline`), avec les cartes ; aucun tronçon avec assez de passages (métro, lignes sans GPS) ou erreur : pas d’encart. Pendant le chargement, une ligne garde la place.

### Filtres et légende

- Terminus, période (du → au) et comparaison sur une ligne ; aides courtes dessous. Le bouton de réinitialisation efface ces filtres, pas la ligne.
- Mobile (sous 640 px) : un filtre par ligne ; période, comparaison et leurs aides repliées derrière « Plus de filtres » (`more-filters-toggle`, « · N actif(s) » quand une période ou une comparaison est choisie) ; légende repliée derrière un bouton « Légende ».
- Date de fin : sélecteur natif sur écran tactile (`pointer: coarse`), valeur ramenée dans la période autorisée (iOS n’applique pas toujours `min`/`max`) ; à la souris, `EndDatePicker`, ouvert dès qu’un début est choisi, limité aux 8 jours à partir du début.
- Écran tactile : les bandeaux repliables (légende, aide, alertes, coupures) font au moins 44 px de haut.

### Période et comparaison

- **8 jours au maximum** (`MAX_PERIOD_DAYS`, `lib/period.ts`, où se font les calculs de dates) : sans période, les 8 dernières dates ; une date seule, 8 jours à partir d’elle (ou jusqu’à elle) ; au-delà, raccourcie par la fin (aussi par `/api/stats`).
- `service_date` arrive de `/api/stats` en horodatage : normalisé en `AAAA-MM-JJ` (`withPlainServiceDates`, `Dashboard.tsx`) avant tout calcul.
- **Comparaison** (« Comparer avec », `compare=-7`) : chaque date est comparée à la date décalée de N jours (−7, −14, −28, ou « Autre date… » ; un décalage non multiple de 7 est signalé).
  - Deux barres par heure, même échelle ; la comparée, plus fine et plus pâle, ouvre ses courses. Ses badges ⚠️ et ⏸️, comme ceux de la ligne de la date comparée, sont estompés et plus petits, nets au survol, au focus ou ouverts.
  - Seconde ligne dans l’en-tête du jour : date comparée et sa pastille, ou « sans données ».
  - Second appel à `/api/stats`.
  - **Mobile** : même seconde barre sous chaque heure ; sous l’en-tête du jour, « comparé au dim. 13/12 » avec sa pastille (ou « sans données ») ; deux lignes « Détail du … › », la journée affichée puis la journée comparée, plus discrète.

## Grille horaire

### Disposition

- Une colonne par jour, la plus récente à droite ; 24 créneaux de 00:00 à 23:00.
- Mobile : cartes empilées, la plus récente en haut et dépliée, chevron ▸/▾ ; badges ⏸️ et ⚠️ sous leur barre, comme sur ordinateur, à hauteur fixe ; avec une comparaison, l’heure s’aligne sur la barre du jour.

### Barre d’un créneau

- **Largeur** proportionnelle au volume : départs prévus, ou courses vues si elles sont plus nombreuses ; 4 px au minimum.
- **Nombre** dans la barre s’il y tient, sinon à droite (mesuré à l’affichage).
- **Couleur** : pire terminus, chacun coloré par le retard médian de ses arrivées connues, mesurées ou estimées (un terminus sans arrivée connue ne compte pas). Gris « prévu » si aucune course n’a été vue.
- **Hachures** si moins de la moitié des courses prévues ont une arrivée connue (`PARTIAL_ARRIVAL_COVERAGE`).
- Pas de popover. Toute la ligne du créneau est cliquable ; survol ou focus : mise en évidence ; clic, toucher ou Entrée : panneau des courses.
- Le badge ⚠️ d’un créneau ne compte que les alertes propres à certaines heures ; une alerte présente à toutes les heures avec données n’apparaît que dans l’en-tête du jour (`buildDayAlertKeys`, `HourlyGrid.tsx`).

### En-tête de jour

- **Pastille** : part des courses arrivées à l’heure (±5 min) **parmi les arrivées connues**, mesurées ou estimées, hors heures de coupure.
  - ≥ 90 % vert, 75–90 % orange, < 75 % rouge (`DAY_ON_TIME_GREEN_MIN`, `DAY_ON_TIME_ORANGE_MIN`).
  - Calcul course par course : les courses sans arrivée connue ou à l’annonce incohérente ne comptent pas.
  - Hachurée sous le même seuil que les barres (`isPartial`).
  - Popover : pourcentage, nombre d’arrivées connues, seuils.
- **⏸️** : coupures du jour, détail et cause au survol.
- **⚠️** : alertes du jour, compte des perturbations (ℹ️ neutre s’il n’y a que des informations) ; détail perturbations d’abord.
- ⏸️ et ⚠️ portent le sélecteur de variante `U+FE0F` (même rendu quelle que soit la police).
- Étiquettes « Offre −30 % » et « Ligne retirée » : voir [Offre réduite](#offre-réduite).
- Clic sur la date : panneau de la journée ; sur mobile, ligne « Détail de la journée › » pleine largeur sous l’en-tête du jour, alignée sur les heures.

`HoverPopover`, commun aux badges et à la pastille : ouvert au survol, clic, toucher ou focus ; fermé au clic extérieur ou par Échap ; rendu dans `document.body`, au-dessus ou en dessous du déclencheur.

## Panneaux

Coque commune `SidePanel` ; le panneau ne se ferme pas quand le pointeur s’éloigne (bouton, Échap, clic sur le fond ou « précédent »).

- **Historique** : le panneau ajoute une entrée (`tclPanel` dans l’état d’historique, même URL), la vue d’une course une autre au-dessus (`tclTrip`). Le « précédent » du navigateur ou du téléphone revient de la course à la liste, puis ferme le panneau. Fermer, Échap ou le fond retirent ces entrées en une fois (`history.go(-1)` ou `-2`), sans laisser de « précédent » vide ; l’état de Next.js est toujours recopié.

- **Créneau** (`TripsPanel`) : tableau des courses, chargées à l’ouverture ; note « couleur peu fiable » si la barre est hachurée (`partialColorNote`, `lib/journeys.ts`).
- **Journée** (`DayPanel`) : aide repliée, puis une ligne par heure : couleur, prévues, suivies (départ et arrivée connus), part à l’heure, ⏸️, ↺ (total dans l’en-tête), ⚠. Une heure (chevron ▸/▾) se déplie sur ses courses (`HourTrips`), chargées à ce moment (plusieurs centaines par jour), sur un fond gris clair qui prolonge sa ligne.
- **Avis** (`PanelNotices`) en tête des deux panneaux :
  - coupures ⏸️ (nombre, durée) et alertes en bandeau replié, déplié sur le contenu des popovers (`CollectionGapList`, `AlertList`) ;
  - offre réduite en bandeau toujours déplié ;
  - « Légende des états », repliée : états des courses, nature des écarts (◉ mesurés, sinon estimés), trajet modifié.

## Tableau des courses

Courses groupées par terminus, séparés par un trait, sous `DirectionSummary` (`SlotSummary.tsx` ; seul pendant le chargement), une ligne de sous-titre sans encadré :

- « Arrivée (médiane) » : écart médian à l’arrivée ;
- « Suivies N sur M » : départ et arrivée mesurés ou estimés, sur prévues ; « N prévue(s), toutes planifiées » si aucune n’a de temps réel ;
- « ↺ N trajets modifiés » (`modified_trip_count`, compté sur `trip_journeys.route_modified`) ;
- « ⚠ N annonces écartées » : annonces incohérentes.

`TripTable`, une ligne par course :

- Colonnes « Départ », « Arrivée », « Trajet », sous-titrées « prévu · écart » (en petit gris, sur la même ligne si elle le permet) : heure ou durée prévue, puis écart en minutes (coloré, barré pour une annonce incohérente).
- **◉** (`MeasuredMark`, discret) : mesuré par GPS ; la durée l’est si départ et arrivée le sont.
- Survol : sens et nature en toutes lettres (« Arrivée mesurée par GPS 3 min après l’heure prévue » ; le repli sur la dernière position GPS n’a pas ◉).
- État : pastille pleine (départ et arrivée connus), demi-pastille (l’un des deux), cercle vide « Planifiée » (dans le flux avec l’horaire théorique seulement aux extrémités), point « Planifiée, absente du flux », ⚠ (annonce incohérente). « Planifiée » désigne une course sans temps réel, « prévu » un horaire.
- **↺** trajet modifié, détail au survol (« terminé 8 min avant le terminus prévu »).
- Clic : vue de la course dans le même panneau ; « › » en bout de ligne l’indique.

## Vue d’une course

`TripView` et sa navigation `useTripView` ; conception dans [`archives/plan-v3.md`](archives/plan-v3.md), étape 6.

### Navigation

- Un clic sur une course **remplace le contenu du panneau**. La liste reste montée, cachée : retour à la même position de défilement, focus sur la ligne de la course, par :
  - « ← Courses de 08 h » (« ← Journée du 4 décembre » depuis une journée), sur la même ligne que « Fermer » (`SidePanel`) ;
  - Échap (premier appui : la liste ; second : fermeture) ;
  - le « précédent » du navigateur ou du téléphone (`pushState` à l’ouverture, `popstate`) ; un second « précédent » ferme le panneau.
- URL `…&date=2026-12-04&hour=8&trip=<trip_id>` : ouvre le créneau sur la course (`/api/stats?date=…`, même hors période) ; course introuvable : liste du créneau, paramètres retirés.

### Mise en page

- Partie fixe en haut : navigation (retour, « Fermer »), ligne et date, « Course de 08:04 → terminus » (état et identifiant GTFS au survol), billet, courbe, ligne de détail, onglets **Arrêts** et **Carte** ; un trait fin sépare le titre, le billet, la courbe et la liste.
- Seule la partie basse défile : la liste sous l’en-tête Arrêt, Prévu, Écart, ou la carte ; « Lire cette vue » en fin de liste.
- Écran de moins de 640 px de large : tout le panneau défile, seuls restent en haut la navigation, la courbe, sa ligne de détail et les onglets (`.trip-view-sticky`).
- Écran de moins de 620 px de haut : tout défile.

### Billet

D’après `trip_journeys`, sans cadre :

- **Départ** à gauche, **Arrivée** à droite, durée du **Trajet** au centre sur le trait qui les relie (« Partie desservie » et trait pointillé pour un trajet modifié).
- Valeur réelle en grand (◉ si GPS), écart coloré (barré si annonce incohérente), valeur prévue. Valeur réelle inconnue : l’horaire prévu prend sa place, en gris, avec « écart inconnu » si la course a été vue dans le flux (rien de plus sinon, la note le dit). Durées à la minute (« 44 min », « 1 h 05 », `formatTripDuration`).
- Au-dessus : note « annonce incohérente », trajet modifié, ou course **planifiée** (`plannedNote`) : « aucune donnée temps réel collectée » (absente du flux), « TCL n’a publié aucun temps réel » (horaire théorique seulement), ou « pas de temps réel au départ ni à l’arrivée, seulement à quelques arrêts » quand des arrêts intermédiaires sont estimés. Course planifiée : pas de message sur les arrêts en dessous (la note suffit) ; course avec départ ou arrivée mais sans retards par arrêt : une ligne discrète.
- Dessous, le lieu de mesure **seulement s’il sort de l’ordinaire** (départ estimé près du départ, arrivée avant le terminus ou d’après la dernière position GPS, aucune estimation).
- Au-dessus de la courbe, une mention seulement si les retards sont **estimés par TCL** (« en avance en début de ligne ») ; la précision GPS (±30 s) est dans « Lire cette vue ».

### Courbe et ligne de détail

`DelayCurve`, « Retard au fil des arrêts », SVG d’environ 90 px sans bibliothèque :

- arrêts en abscisse ; échelle d’au moins ±3 min (une course calme paraît plate), graduée dans la marge (haut, 0, bas) ; référence à 0 ;
- tronçons colorés par leur dérive, arrêts non desservis grisés ;
- survol ou toucher d’un arrêt : la liste défile jusqu’à lui ; survol, toucher ou clic dans la liste : le curseur s’y place ;
- tactile : glisser le doigt parcourt les arrêts, la liste suit ; rien n’est figé ;
- souris : un clic (courbe ou liste) **fige l’arrêt** (curseur épais) ; un clic ailleurs le déplace, un second clic sur lui le libère ;
- `aria-hidden` : la liste est l’alternative textuelle.

Sous la courbe, une **ligne de détail** de hauteur réservée : arrêt sélectionné, écart, dérive du tronçon en toutes lettres.

### Liste des arrêts

« Thermomètre » d’après `trip_stop_delays` (`/api/trips/stops`) :

- pastille colorée par le retard (seuils de la grille), nom, heure prévue, retard (en couleur seulement hors de la plage « à l’heure ») ;
- arrêt non daté : cercle vide et « — » ; la dérive suivante part du dernier arrêt daté ;
- entre deux arrêts, **trait coloré par la dérive** (`DRIFT_*` dans `lib/delays.ts`, `driftClass` dans `lib/tripStops.ts`) : `< −60 s` bleu (rattrapée), `≤ 60 s` vert (bruit de mesure), `≤ 180 s` orange, au-delà rouge, gris inconnue ;
- le texte de la dérive (au-delà d’une minute : « ▲ +3 min sur ce tronçon », « ▼ −2 min rattrapées », « … depuis <arrêt> ») n’est pas dans la liste : ligne de détail, survol de l’arrêt, lecteurs d’écran ;
- **écart au tracé officiel** (bus suivis par GPS, [Calculs](calculs.md#écart-au-tracé-officiel)) : sous l’arrêt où il commence, une ligne violette « Trajet relevé par GPS, différent du tracé officiel entre <arrêt> et <arrêt> », alternative textuelle de la carte, sauf trace qui remplace des lignes droites (voir « Carte ») ; retards et dérives inchangés.

### Carte

Onglet « Carte » (`TripMap.tsx`, V4), chargé au premier clic (`next/dynamic`, sans rendu serveur) : MapLibre GL et son worker ne pèsent pas sur le reste du site.

- **Fond** : plan OpenFreeMap (style Liberty), demandé par le navigateur du visiteur. Une seule ligne sous la carte, plutôt qu’un panneau d’attribution qui la recouvre : OpenFreeMap, © OpenMapTiles, © contributeurs OpenStreetMap, tracés SYTRAL Mobilités (Licence Ouverte), adresse IP transmise à OpenFreeMap.
- **Worker** : servi par le site (`/api/map-worker`, lu dans `node_modules`, adresse versionnée, cache d’un an), MapLibre ne le trouvant pas une fois empaqueté.
- **Tracé** (`/api/trips/shape`, `tripMapData` dans `lib/tripShape.ts`) : tronçon coloré comme le trait de la liste (gris inconnu un peu plus foncé, lisible sur le plan), sur un liseré blanc ; pointillé hors du tracé WFS ou s’il touche un arrêt non desservi. Sans tracé calculé : arrêts reliés en ligne droite (`straightShape`). Mention « tracé approximatif » dans ces deux cas.
- **Écart au tracé officiel** (`detours` de `/api/trips/stops`, validés par `toDetours` dans `lib/tripStops.ts`) : trace GPS en trait plein violet (`DETOUR_COLOR`) au-dessus des tronçons, les tronçons qu’elle remplace en pointillés gris ; mention sous la carte « Trajet relevé par GPS, différent du tracé officiel : chaque point est une position relevée (une toutes les 30 s environ), le trait qui les relie est approximatif ». Le cadrage inclut la trace.
- **Tronçons suivis retirés de l’écart** (`trimDetour`) : le calcul prolonge un écart jusqu’à l’arrêt qui suit le premier relevé revenu sur le tracé ; un tronçon officiel de bout est retiré si la trace passe à moins de 150 m de son arrêt côté écart, sans position hors du tracé au-delà. Vaut pour la carte et la liste des arrêts.
- **Positions GPS** : chaque position d’une trace (écart ou ligne droite remplacée) est un point de la couleur du trait (`gpsPoints`) ; entre deux positions, la ligne droite peut couper un virage. Pas de recalage sur les rues : il resterait une approximation, plus crédible en apparence.
- **Trace GPS à la place des lignes droites** (`splitDetours`) : un écart qui ne remplace que des tronçons déjà hors du tracé WFS (le tracé officiel ne passe pas par ces arrêts) n’est pas montré comme un écart ; sa trace, qui suit la rue desservie, remplace les lignes droites, dans la couleur de la dérive (gris si les tronçons n’ont pas la même), avec la mention « Par endroits, tracé relevé par GPS (points : positions relevées, trait approximatif entre eux) ». Trace qui commence après l’arrêt ou finit avant (positions manquantes) : raccord droit en pointillés jusqu’à l’arrêt (`traceConnectors`), sans trou. Le tracé est chargé par la vue de la course (`useTripShape`) à l’ouverture de la carte, ou dès l’ouverture de la course si elle a des écarts, pour trier ceux de la liste.
- **Arrêts** : pastilles colorées par le retard comme dans la liste (cercle vide non daté, gris non desservi) ; l’arrêt sélectionné est entouré, ramené dans le cadre s’il en sort. Clic, survol et toucher sélectionnent comme dans la liste (14 px de tolérance), la ligne de détail sous la courbe en donne le nom et l’écart.
- **Départ, arrivée et sens** : mêmes étiquettes et flèches que sur les cartes de la ligne (`addEndLabels`, `addDirectionArrows`, `lib/mapBase.ts`) ; trajet modifié : bouts de la partie desservie ; flèches aussi sur la trace GPS d’un écart, pas sur les tronçons non desservis ou non suivis.
- **Longues lignes** : traits et pastilles s’affinent quand la carte est dézoomée (`sizeByZoom`, zooms 10 à 12,5), sinon les pastilles se toucheraient et cacheraient la dérive ; les terminus, puis les arrêts en retard de plus de 5 min (`rank` de `tripMapData`), restent plus gros et au-dessus.
- **Cadrage** : course entière à l’ouverture ; un arrêt figé d’un clic dans la courbe ou la liste rapproche la carte (zoom 13,5) si elle est plus loin, un arrêt choisi sur la carte ne la déplace pas. « Course entière » rétablit le cadrage. Bouton d’agrandissement en plein écran, où le nom et l’écart de l’arrêt sélectionné s’affichent sur la carte.
- **Gestes** : zoom à la molette avec Ctrl (⌘ sur Mac), déplacement à deux doigts sur mobile, pour ne pas piéger le défilement du panneau ; pas de rotation ; boutons ± ; clavier quand la carte a le focus. Libellés de MapLibre en français.
- WebGL absent : message à la place de la carte ; la liste des arrêts reste l’alternative textuelle.

### Cas particuliers

- **Premier tronçon d’une course mesurée** : gris, sans texte, raison au survol. Le départ est daté à la sortie du rayon de 250 m (30 s ou plus après le départ réel) : sa dérive paraîtrait rattrapée à tort.
- **Trajet modifié** : arrêts hors de la partie desservie (`start_delay_stop_id`, `end_delay_stop_id`, `servedRange`) en pastille grisée et nom barré, heure prévue seule ; bandeau à la coupure (« Demi-tour à Cuire : 6 arrêts non desservis », « Départ en cours de route à … »).
- **En-tête et liste peuvent différer** : une valeur estimée d’une course mesurée par GPS (`E`, repli `E`, repli GPS) reste dans le billet, pas dans la liste ; une arrivée peut être datée avant le terminus (repli `E`). Le terminus de la liste affiche alors « — » avec une courte mention.
- **Annonce incohérente** : note en tête, arrêts affichés.
- **Sans retards par arrêt** : billet seul et « Aucune donnée temps réel arrêt par arrêt pour cette course » (les arrêts d’une course sans données ne sont pas en base).

## Offre réduite

`OfferBadge`, `lib/offer.ts`.

- Étiquette indigo **« Offre −30 % »** dans l’en-tête du jour, seule sur sa ligne sous la date et les badges (à droite de la date sur mobile), quand la ligne a moins de 90 % des courses prévues une semaine avant (plan de transport publié au dernier moment, grève).
- Popover : baisse, courses prévues ce jour et une semaine avant (date de chaque horaire), même comparaison pour le réseau, rappel que la ponctualité porte sur les courses maintenues.
- `/api/stats` joint `planned_offer` à chaque créneau (`offer_*`, `network_*`).
- **Ligne retirée** (aucune statistique ce jour-là) : `/api/offer` donne ces journées, chargées après les statistiques sur la période demandée (sinon depuis la première date affichée). Colonne vide « Ligne retirée », sans pastille ni détail (`removedDays`, `HourlyGrid`).

## Encarts sous la grille

### Statut : collecte et calcul

`StatusInfo`, au-dessus de « Les données du projet », replié ; `/api/status` chargé à l’ouverture puis chaque minute. Conception : [`archives/plan-statut.md`](archives/plan-statut.md).

- Une ligne par tâche (« Horaires temps réel aux arrêts », « Positions GPS », « Calcul de la veille ») : pastille, dernière réussite (« il y a 3 min (15/12 à 16h02) », heure de Paris, âge calculé par le navigateur), prochaine exécution.
- Pastille : à jour vert ; en retard orange ; interrompue ou en échec rouge ; en cours ou inconnu gris.
- Règles (`lib/taskStatus.ts`, testées) : annonces en retard au-delà de 10 min, positions au-delà de 5 min, interrompues au-delà de 30 min ; calcul en cours 6 h après une tentative sans résultat puis en échec, en retard au-delà de 30 h.
- Ni erreur, ni chemin, ni nom d’unité.
- Horaires (120 s, 30 s, 05h30, 12h00) recopiés de `deployment/run.sh` et `deployment/tcl-aggregate.timer`, concordance vérifiée par `tests/test_deployment.py`.

### Les données du projet

`ProjectInfo`, replié, `/api/about` chargé à l’ouverture. Trois lignes (Données, Version, Changements) ; coupures, journées manquantes et à offre réduite en étiquettes.

- **Données** :
  - dernier calcul (heure de Paris, journée) et publication de l’horaire théorique de la dernière journée (`service_date_imports`) ;
  - journées manquantes entre la première et la dernière (10 au plus) ;
  - journées calculées (nombre, bornes) ; avant `FULL_CALCULATION_SINCE` (01/12/2026), mention de l’ancienne méthode (GTFS de novembre introuvable) ;
  - courses suivies, lignes, rythme de collecte (passages 2 min, positions 30 s) ; part mesurée par GPS sur 7 journées ;
  - disponibilité de la collecte sur 30 journées (durée par cause) ;
  - 10 dernières journées à offre réduite sur le réseau.
- **Version** : tag, lien vers le commit du dépôt public.
- **Changements** : une carte par journée pour les trois dernières du [`CHANGELOG.md`](../CHANGELOG.md), lien vers le journal complet.
- Dernière phrase, toujours affichée : le site compte ses visites et les pages consultées, sans cookie ni donnée sur les visiteurs ([Mesure d’audience](#mesure-daudience)).
- Le conteneur ne voit que `frontend/` : `deployment/site_info.sh` (`make update`, `site-info`, `up`, `frontend-dev`) écrit la version (`git describe`) et une copie du CHANGELOG dans `frontend/generated/` (ignoré par git), lus à chaque appel sans rebuild. Repli sur `../CHANGELOG.md` hors conteneur, « version de développement » sans fichier.

## Mesure d’audience

`lib/audience.ts`, testé par `make frontend-test`. Le navigateur envoie un signal à `POST /api/audience`, qui ajoute 1 au compteur du jour (heure de Paris) dans `site_audience` ([exploitation](exploitation.md#base-de-données)) : ni cookie, ni stockage dans le navigateur, ni adresse IP ou `User-Agent` enregistrés, donc pas de bandeau de consentement.

| Signal | Envoyé par | Quand |
|---|---|---|
| `visite` | `Dashboard` | chargement de la page, avec la ligne de l’adresse si elle existe ; un rechargement compte à nouveau |
| `ligne` | `Dashboard` | ligne affichée (adresse ou choix), une fois par ligne et non à chaque filtre |
| `journee` | `DayPanel` | panneau d’une journée ouvert, avec la journée |
| `course` | `TripView` | vue d’une course ouverte, avec sa journée |
| `carte` | `TripView` | premier passage sur l’onglet « Carte » d’une course |

- Envoi en tâche de fond (`sendBeacon`, repli `fetch` avec `keepalive`), erreurs ignorées : le comptage ne ralentit ni ne casse l’affichage.
- Aucun signal si le navigateur refuse le suivi (`navigator.globalPrivacyControl`, `doNotTrack` à `1`) ou est piloté par un robot (`navigator.webdriver`).
- La route répond toujours 204 ; elle n’écrit qu’un signal valide (type connu, ligne de `/api/lines`, journée entre le 01/12/2026 et le jour même) et au plus 120 signaux par minute et par adresse IP, comptés en mémoire. L’adresse vient de `X-Forwarded-For` ou `X-Real-IP` (proxy HTTPS) ; sans elles, pas de limite.
- Une visite est un chargement, pas une personne : chiffre à lire en tendance.

**Page privée `/audience`** (`app/audience/page.tsx`, rendu serveur) : visites par jour sur 30 jours (barres, info-bulle au survol, valeurs en tableau replié), totaux de chaque signal sur 7 et 30 jours, 15 lignes et 10 journées de service les plus consultées (`audienceSummary`, `lib/audienceSummary.ts`).

- Accès par authentification HTTP Basic : mot de passe `AUDIENCE_PASSWORD` ([Configuration](../README.md#configuration)), nom d’utilisateur libre, comparaison en temps constant (`isAudienceAuthorized`, `lib/audienceAuth.ts`). `proxy.ts` demande le mot de passe (401), la page le revérifie ; sans la variable, 404.
- Hors des moteurs : `noindex` (balise et en-tête `X-Robots-Tag`), `Disallow: /audience` dans `robots.txt`, absente du sitemap ; `Cache-Control: no-store`.

## Référencement

`lib/seo.ts`, testé par `make frontend-test` ; tout est lu à chaque requête.

- `generateMetadata` (`app/page.tsx`) pose côté serveur, d’après `line`, titre (« Ligne C13 : ponctualité heure par heure · Fiabilité des lignes TCL à Lyon »), description et Open Graph. Ligne inconnue (absente de `hourly_line_stats`) ou base injoignable : ceux de l’accueil.
- URL canonique : `/?line=C13`, sans date, terminus ni comparaison ; `/` pour l’accueil, quel que soit son filtre.
- `/robots.txt` (`app/robots.ts`) : tout sauf `/api/` et `/audience`.
- `/sitemap.xml` (`app/sitemap.ts`) : l’accueil et les lignes **avec temps réel** (une arrivée mesurée ou estimée sur les 30 dernières journées, `listRealtimeLineIds`, `lib/lines.ts`) ; les autres (métro, JD…) restent accessibles, hors sitemap.
- **Présentation de la ligne** rendue côté serveur en tête de page (`loadLineSummary`, `lib/lines.ts` ; contenu dans `lineCard`, `lib/lineSummary.ts` ; affichage `LinePresentation`), sur 7 journées : une phrase d’accroche (terminus et ponctualité en mots, aux seuils des journées), des chiffres clés en tuiles, puis la période et le nombre d’arrivées connues. Annonces incohérentes exclues, toutes heures comprises (contrairement à la pastille du jour). La part à l’heure ouvre la meta description (`lineDescription`), dont les moteurs coupent la fin.
  - La ligne : terminus (bouts de la ligne dès 20 % des courses, les autres cités à part), nombre d’arrêts et durée du trajet le plus courant vers chaque bout, courses par jour. Durée mesurée : médiane des courses mesurées par GPS au départ et à l’arrivée, dès 20 par sens, sinon durée prévue seule ; « hors abords des terminus », car elle va de la sortie du rayon de départ à l’entrée dans celui du terminus (doc/calculs.md). Fourchette quand les sens diffèrent ; ni arrêts ni durée si un sens n’a aucune course suivie.
  - Sa ponctualité : part à ±5 min (dès 20 arrivées), retard médian.
  - Mise en garde (`coverageCaution`) sous l’accroche quand moins de la moitié des arrivées sont connues vers un terminus principal, alors qu’elles le sont vers un autre (Debourg sur le T6, l’aéroport sur RX) : la ponctualité ne porte alors presque que sur ce dernier.
  - Ses passages en avance aux arrêts ([règle](calculs.md#passages-en-avance)) : part, et avertissement dans l’accroche dès 5 %.
  - Son suivi : arrivées connues, part mesurée par GPS.
- Changement de ligne sans rechargement : `Dashboard` met à jour le titre de l’onglet (`lineTitle`) et recharge le résumé par `/api/lines/summary` (l’ancien disparaît aussitôt).
- **Titre principal** (`PageHeading`, `pageHeading`) : « Ligne C13 à Lyon : est-elle à l’heure ? » dès le rendu serveur, mis à jour au changement de ligne (événement `LINE_CHANGE_EVENT` envoyé par `Dashboard`).
- **Liens vers toutes les lignes** (`LineLinks`), repliés en bas de page : les lignes du sitemap, en trams, lignes C et autres (`groupLines`) ; sans eux, les moteurs ne trouveraient ces pages que par le sitemap. Liste gardée une heure en mémoire (`cachedRealtimeLineIds`) ; base injoignable : pas de liens.
- Icône : `app/icon.svg` (horloge blanche sur fond bleu, aiguille des minutes verte), et `app/apple-icon.tsx` qui en génère une version PNG 180 px pour l’écran d’accueil iOS ; Next.js ajoute les balises.
- Adresse publique : `SITE_URL` ([Configuration](../README.md#configuration)), jamais dans le dépôt. Sans elle : ni canonique, ni lien vers le sitemap, sitemap vide.

## Routes d’API

| Route | Rôle |
|---|---|
| `GET /api/lines` | Lignes disponibles |
| `GET /api/lines/summary?line=C13` | Résumé de la ligne sur ses 7 dernières journées (`{ lineId, card }`, même contenu que la page serveur, `card` null sans données) ; 400 si `line` est invalide, erreur 500 générique |
| `GET /api/lines/slow-segments?line=C13` | Ralentissements et tronçons en retard sur l’horaire, par terminus, avec la période couverte ([détail](#où-la-ligne-perd-du-temps)) ; 400 si `line` est invalide, erreur 500 générique |
| `GET /api/lines/slow-segments/map?line=C13` | Tracé officiel vers chaque terminus de cet encart, un tronçon par paire d’arrêts avec ses temps réels ; mêmes erreurs |
| `GET /api/weeks[?week=YYYY-MM-DD&other=YYYY-MM-DD]` | Deux semaines comparées (lundis), pour le réseau par famille de lignes, et semaines proposées ([détail](#comparer-deux-semaines)) ; 400 si une semaine n’est pas proposée, erreur 500 générique |
| `GET /api/stats?line=T4[&date=…\|&from=…&to=…]` | Statistiques horaires par créneau et terminus, alertes et coupures qui chevauchent les créneaux, offre prévue de la ligne et du réseau ; période comme [ci-dessus](#période-et-comparaison) |
| `GET /api/trips?line=T4&date=YYYY-MM-DD&hour=8[&direction=…]` | Courses d’un créneau, chargées à l’ouverture du panneau ou de l’heure |
| `GET /api/trips/stops?line=T1&date=YYYY-MM-DD&trip=<trip_id>` | Arrêts d’une course dans l’ordre (`trip_stop_delays` dépliée par `unnest … WITH ORDINALITY`, noms de `stops`) : rang, horaire prévu, retard (null si inconnu), dérive (retard − retard du dernier arrêt connu, `withDrifts`), `source`, `detours` (écarts au tracé officiel, écart mal formé ignoré) ; `{ "source": null, "stops": [], "detours": [] }` sans retards par arrêt ; erreur 500 générique |
| `GET /api/trips/shape?line=T1&date=YYYY-MM-DD&trip=<trip_id>` | Tracé d’une course pour la carte (V4) : tronçons de son motif dans `pattern_shapes`, retrouvé par `md5(array_to_string(stop_ids, '|'))` ; version des tracés en vigueur à la date, sinon la plus proche après ; `route` `wfs`, `segments-droits` ou null ; tronçons en nombre différent des arrêts ou mal formés : pas de tracé (`toTripShape`, `lib/tripShape.ts`) ; erreur 500 générique |
| `GET /api/map-worker?v=<version>` | Worker de MapLibre (`maplibre-gl-worker.mjs` lu dans `node_modules`), en `text/javascript`, cache d’un an ; voir « Carte » |
| `GET /api/offer?line=JD1&from=YYYY-MM-DD[&to=…]` | Journées où la ligne a été retirée (aucune course prévue, au moins une dans l’horaire d’une semaine avant), avec l’offre du réseau |
| `GET /api/status` | Bloc « Statut » : dernière réussite et tentative des trois tâches (`task_runs`) ; `tasks` à `null` sans table ou sans base (gardée 30 s) |
| `GET /api/about` | Encart « Les données du projet » (gardée 5 min) |
| `POST /api/audience` | Signal de mesure d’audience (`{ kind, line, date }`) ; toujours 204, voir [Mesure d’audience](#mesure-daudience) |

## Fichiers utiles

- `lib/delays.ts` : seuils et couleurs des retards, seuils de dérive (seule définition côté frontend, aussi utilisée par `/api/stats`).
- `lib/journeys.ts` : formatage et état des courses ; `lib/tripStops.ts` : dérives et partie desservie d’une course (testé).
- `lib/period.ts` : dates et limite de période ; `lib/offer.ts` : offre réduite ; `lib/taskStatus.ts` : bloc « Statut » ; `lib/collectionGaps.ts` : libellés des causes de coupure.
- `lib/mapBase.ts`, `MapCredits` : fond, réglages et attributions communs aux deux cartes.
- Composants non cités plus haut : `HourlyBar`, `AlertBadge`, `CollectionGapBadge`.
