# Calculs

Règles de calcul du projet : journée de service, rapprochement avec le GTFS, retards au départ, à l’arrivée et à chaque arrêt, couleurs, versions du GTFS, alertes et coupures de collecte. Vue d’ensemble dans le [README](../README.md) ; historique dans le [CHANGELOG](../CHANGELOG.md) et la [ROADMAP](../ROADMAP.md).

## Calculs

### Classement d’une course

Tous les cas possibles, de la course prévue à sa couleur. Pour suivre un exemple pas à pas : [D’une annonce TCL à une couleur sur le site](schemas.md). Les noms suivis de `()` sont les fonctions du code ; `tests/test_doc_diagrams.py` vérifie qu’elles existent.

```mermaid
flowchart TD
    C["Course prévue au GTFS"] --> VU{{"Vue dans le flux ou mesurée par GPS ?"}}
    VU -->|non| ABS["Planifiée, absente du flux"]
    VU -->|"oui : départ et arrivée,<br/>chacun de son côté"| GPS{{"Mesuré par GPS ?<br/>measured_endpoints(), relayed_arrival()"}}

    GPS -->|"oui : mesure ◉"| BILAN{{"Que sait-on de la course ?"}}
    GPS -->|non| EST{{"Estimation E de TCL ?<br/>_endpoint_delays()"}}
    EST -->|oui| SUS{{"En avance de plus de 20 min ?"}}
    EST -->|"non, arrivée seulement"| REP{{"Dernière position GPS exploitable ?<br/>gps_fallback_arrival()"}}
    EST -->|"non, départ : inconnu"| BILAN
    SUS -->|oui| SUSV["⚠ Annonce incohérente<br/>hors statistiques"]
    SUS -->|"non : estimation"| BILAN
    REP -->|"oui : repli GPS<br/>non : inconnue"| BILAN

    BILAN -->|"ni départ ni arrivée"| PLAN["Planifiée<br/>horaire théorique seul"]
    BILAN -->|"départ seul"| DEP["Départ connu seulement<br/>pas de couleur d’arrivée"]
    BILAN -->|"arrivée connue"| COUL{{"Retard à l’arrivée<br/>delayStatus()"}}

    COUL -->|"avance > 5 min"| BLEU["Bleu"]
    COUL -->|"± 5 min"| VERT["Vert"]
    COUL -->|"+5 à +15 min"| ORANGE["Orange"]
    COUL -->|"> +15 min"| ROUGE["Rouge"]

    classDef gris fill:#94a3b8,stroke:#64748b,color:#0f172a
    classDef bleu fill:#3b82f6,stroke:#1d4ed8,color:#ffffff
    classDef vert fill:#22c55e,stroke:#15803d,color:#0f172a
    classDef orange fill:#f97316,stroke:#c2410c,color:#0f172a
    classDef rouge fill:#ef4444,stroke:#b91c1c,color:#0f172a
    class ABS,PLAN,DEP,SUSV gris
    class BLEU bleu
    class VERT vert
    class ORANGE orange
    class ROUGE rouge
```

- La grille applique les mêmes seuils à la **médiane** des retards à l’arrivée du créneau, sans les annonces incohérentes.
- Trajet modifié (`detect_turns`) : du côté modifié, seule la mesure GPS à l’arrêt desservi compte, jamais l’estimation ni le repli.

### Journée de service

La date de service d’une course est la **date civile de son départ prévu** (heure de Paris) : la journée D regroupe les départs de 00:00 à 23:59. Un horaire GTFS au-delà de 24:00 (ex. `25:00`, course rattachée au calendrier de la veille) tombe sur le jour suivant : un bus de nuit du samedi à 01:00 apparaît dans la colonne du dimanche.

**Jour du calendrier GTFS d’un passage** (`calendar_service_date_for_trip`, `scripts/aggregation/service_dates.py`) : parmi la veille, le jour et le lendemain du passage, celui dont l’horaire de la course est le plus proche.

- À 6 h au plus de cet horaire (`OBVIOUS_CALENDAR_DAY_MAX_SEC`), ce jour est retenu quoi qu’en dise le calendrier : le calendrier d’une version ne vaut pas pour les jours suivants, et une course retirée de la version du jour serait sinon rattachée à la veille.
- Au-delà, on retient le plus proche **parmi les jours où la course circule**, sinon le plus proche (une course de 20:14 annoncée à 06:30 n’est pas rattachée à la veille si elle ne circule pas ce jour-là).

D est **close** après l’arrivée de sa dernière course, plus une marge (2 h par défaut, `--service-date-close-buffer-hours`) et 10 min de fraîcheur, soit tôt le matin de D+1.

**Limite connue** : les journées de novembre 2026 gardent l’ancien découpage (03:01 → 03:00) et ne peuvent pas être recalculées, faute de GTFS (voir [Limite connue : novembre 2026](#limite-connue--novembre-2026)).

### Rapprochement avec le GTFS

Pour chaque passage (`coursetheorique` + `ligne`) :

1. `trip_id` exact, après décodage des caractères échappés du flux (`_x0040_` → `@`, `_x00A3_` → `£`), sur la ligne annoncée (`route_id` ou nom court) : les numéros courts des cars (`410`) désignent d’autres courses d’une version du GTFS à l’autre ;
2. **pas de repli sur le dernier segment du `trip_id`** : il numérote une course dans chaque service et désigne des courses différentes d’un service à l’autre (`550_T4A-174AB_02201005`, vers 05:10, a pour homonyme `550_T4A-172AE_02201005`, prévue à 17:24) ; ce repli donnerait des retards faux et rattacherait des passages à une journée déjà importée ;
3. sinon pas de correspondance : la course est classée à l’heure de sa première observation, sans durée ni retard (`--require-gtfs` interdit ce repli en mode export ; le mode journalier exige le GTFS).

### Classement par heure de départ théorique

Chaque course est rangée dans le créneau (`hour_slot`) de son **heure de départ théorique au terminus**, pas de son arrivée : un bus parti à 7h50 avec 20 min de retard reste dans le créneau 7h, ce qui évite de rougir l’heure suivante et garde la « pyramide » comparable d’un jour à l’autre.

### Retards au départ et à l’arrivée

Chaque extrémité prend, dans cet ordre : la **mesure** par la position des véhicules ; sinon l’**estimation** temps réel de TCL (`type` = `E`) ; pour l’arrivée seulement, en dernier recours, le **repli GPS**. La source est enregistrée (`start_delay_source`, `end_delay_source`), l’estimation gardée à côté (`start_delay_estimate_sec`, `end_delay_estimate_sec`). Les statistiques (couleurs, pourcentages, médianes) utilisent les valeurs retenues.

#### Estimations temps réel

On retient la **dernière estimation `E`** faite juste avant le passage, comparée à l’horaire GTFS **du même arrêt** :

| Mesure | Arrêt utilisé | Formule |
|---|---|---|
| `start_delay_sec` | premier arrêt, sinon premier arrêt avec une estimation dans les 10 premières minutes prévues du trajet | heure estimée − départ GTFS de l’arrêt |
| `end_delay_sec` | terminus, sinon dernier arrêt avec une estimation dans les 20 dernières minutes prévues (le plus proche du terminus l’emporte) | heure estimée − arrivée GTFS de l’arrêt |

- Estimation fraîche (`last_update_fme` vieux de 10 min au plus), observée entre 10 min avant et 10 min après le passage annoncé (`ENDPOINT_ESTIMATE_MAX_LEAD`, `ENDPOINT_ESTIMATE_MAX_LAG`, `ENDPOINT_STOP_WINDOW` pour le départ, `ARRIVAL_FALLBACK_WINDOW` pour l’arrivée, dans `scripts/aggregation/constants.py`). Seule `heurepassage` compte : `Proche` ou `23h34` dans `delaipassage` n’empêchent pas le calcul.
- `start_delay_stop_id` et `end_delay_stop_id` indiquent l’arrêt de mesure, `end_delay_lead_sec` la durée prévue de cet arrêt au terminus. Le terminus a rarement une estimation : la plupart des arrivées estimées le sont à l’avant-dernier arrêt ou peu avant.
- **Fenêtre de 20 min à l’arrivée** : certains sens n’ont que l’horaire théorique sur leurs derniers arrêts (115 vers Bellecour) ; jusqu’à 20 min, le retard reste proche de celui du terminus (écart de 1,2 min en médiane avec une estimation à 10 min au plus, sous 3,4 min pour 90 % des courses), au-delà l’erreur croît pour un gain faible.
- Les passages théoriques (`type` = `T`, égaux à l’horaire GTFS) ne servent jamais : ils donneraient un retard nul par construction. Les sens sans estimation (métros A, B, D, funiculaires) restent non estimés.
- **Annonces incohérentes** (`is_suspect`) : un départ ou une arrivée estimés **en avance de plus de 20 min** (`IMPLAUSIBLE_EARLY_SEC`) sont impossibles (aucun départ estimé entre 10 et 20 min d’avance, moins de 1 % au-delà) ; le flux publie parfois une course sous l’identifiant d’une autre course du même véhicule. La fiche garde les heures publiées et le statut « Annonce incohérente », mais la course sort de toutes les statistiques, comme une course sans estimation ; rien n’est réattribué. La règle ne porte que sur les estimations `E`.
- **Retard au départ sous-estimé** : au premier arrêt, `E` reprend l’horaire prévu jusqu’au départ alors que les positions montrent des départs en retard de quelques minutes ; aux arrêts suivants, `E` reste en avance, l’écart se résorbant vers le terminus. L’écart au départ et l’écart de durée sont à lire avec prudence quand ils viennent d’estimations ; l’arrivée, qui donne les couleurs, n’est pas concernée ([mesures](archives/historique-roadmap.md)).
- **Pas de datation par la disparition du passage** : le flux retire un passage 2 à 7 min après son heure annoncée, estimé ou théorique, quel que soit le véhicule.

Ce sont des **estimations** de TCL faites au plus près du passage, pas des mesures.

#### Départ et arrivée mesurés par la position des véhicules

Positions disponibles depuis le 04/12/2026 (V2, [`plan-v2.md`](archives/plan-v2.md) ; `measured_endpoints`, `scripts/aggregation/positions.py`).

- **Départ** : sortie d’un rayon de 250 m autour du premier arrêt (la traversée ajoute environ 30 s, gardées). **Arrivée** : entrée dans un rayon de 150 m autour du terminus. Ligne en boucle qui frôle ou dessert son terminus en route (88, 84) : une entrée faite à plus de 1 km du terminus le long des arrêts (`EARLY_TERMINUS_PASS_M`, position de `locate_track`) est un passage en milieu de course, ignoré (`arrival_track`) ; l’arrivée est l’entrée suivante.
- Datation au milieu des deux relevés qui encadrent le franchissement, erreur au plus de la moitié de l’écart : écart maximal de 3 min au départ (comme `compare_positions`), 5 min à l’arrivée (`MAX_ARRIVAL_GAP`).
- **Garde-fous** : départ entre −5 et +90 min, arrivée entre −20 et +120 min, départ avant l’arrivée ; sinon l’estimation est gardée (un même véhicule apparaît parfois sous la course suivante).
- Une course prévue absente du flux des passages mais suivie par GPS devient observée.
- Les lignes absentes du flux des véhicules (métro, funiculaires, C3, cars 128, 149, 230, 232, 248, C200, C201…) gardent les estimations.

**Arrivée par relais** (`relayed_arrival`, `VehicleTracks.relays`) : le flux publie parfois un véhicule sous sa course suivante avant qu’il atteigne le rayon du terminus. Si la trace n’entre jamais dans ce rayon, l’arrivée est datée sur les relevés du **même véhicule** (`VehicleRef`) publiés ensuite sous une autre course de la **même ligne** (`route_id`), dans les 30 min et jusqu’au premier relevé d’une autre ligne, avec les mêmes règles et garde-fous. Source `mesure` ; le résumé du pipeline compte ces arrivées à part.

**Arrivée en approche** (`approach_arrival`) : les trams, dont la position n’est rafraîchie qu’une fois par minute, quittent souvent le flux à 150-500 m du terminus et n’y reviennent que 6 à 10 min plus tard, sous leur course suivante. L’entrée dans le rayon du terminus est alors datée depuis le dernier relevé, en comptant la distance restante à 5 m/s (`APPROACH_SPEED_MPS`), soit 70 s au plus. Conditions :

- dernier relevé à 500 m au plus du terminus (`APPROACH_RADIUS_M`), rapproché d’au moins 30 m depuis le précédent, 3 min au plus entre les deux ; dernière position répétée telle quelle admise 90 s (`APPROACH_MAX_REPEAT`) ;
- fin de parcours : 1 km au plus restant le long des arrêts (une ligne en boucle peut frôler son terminus en route) ;
- pas de demi-tour avant le terminus ; rayon du terminus jamais atteint ;
- pas de relais, ou relais daté plus d’une minute après le dernier relevé (`RELAY_PRECISE_DELAY`) : il est alors moins précis que l’approche.

Source `mesure` : l’erreur (90 % des cas à 35 s au plus sur les arrivées de tram vérifiables) est du même ordre que celle d’une entrée dans le rayon encadrée par deux relevés. Le résumé du pipeline compte ces arrivées à part.

**Trajet modifié** (`detect_turns`) : un véhicule fait parfois demi-tour avant le terminus et repart sous la course suivante (régulation). Un demi-tour est un changement de course d’un même véhicule, sur la même ligne (`route_id`), en **sens inverse** (`direction_id`), au plus 2 min et moins de 300 m entre les deux relevés, à plus de 500 m du terminus de la course quittée et du premier arrêt de la suivante (plus de 90 % des changements de course en sens inverse se font à moins de 500 m d’un terminus ; un passage au terminus entre deux relevés reste en deçà).

- Un changement dans le **même sens** est une erreur d’étiquette (rames de T2 qui s’échangent des courses), pas un demi-tour.
- Une course dont le véhicule est **entré dans le rayon de son terminus** n’est pas un trajet modifié : le flux garde parfois l’ancienne course sur le véhicule qui repart.

**Demi-tour pendant un trou de relevés** (`_gap_turn`) : au-delà de 2 min ou de 300 m entre les deux relevés, le changement de sens est un demi-tour si :

- le **trajet prévu manquant** (du dernier relevé au terminus de la course quittée, puis du premier arrêt de la suivante au premier relevé, horaires interpolés le long du parcours) dure au moins 15 min (`TURN_MIN_MISSING` : les boucles de terminus de 4 à 9 min, comme sur la 143 ou la 140, tiennent entre deux relevés) ;
- le trou en représente au plus la moitié (`TURN_MAX_GAP_RATIO`) : le véhicule n’a pas pu aller au terminus et revenir ;
- mêmes conditions de sens et de distance aux terminus que ci-dessus ;
- le premier relevé de la course suivante est sur le parcours des deux courses (150 m), le dernier de la course quittée à 1 km au plus (`TURN_MAX_PARKED_M` : garé à l’écart ; au-delà, au dépôt) ;
- aucun véhicule, quel qu’il soit, n’est vu au terminus de la course quittée ni au départ de la suivante (sinon erreur d’étiquette ; `_visited_endpoints`).

Le demi-tour est placé au relevé le plus avancé sur la course quittée, ou au point de reprise si le véhicule était garé hors du parcours.

**Attente avant le demi-tour** (`turn_dwell`) : si le véhicule reste au moins 10 min (`TURN_MIN_DWELL`) à 150 m au plus (`TURN_DWELL_M`) de son point de demi-tour, la course se termine à son arrivée dans cette zone (point de retournement), relevés gardés jusqu’à 2 min après (`TURN_DWELL_MARGIN` : l’entrée dans le rayon de l’arrêt peut suivre de peu). Sinon l’attente serait comptée comme du retard.

**Mesure d’un trajet modifié** : la position du véhicule fait foi.

- Départ et arrivée se mesurent aux **arrêts réellement desservis**, les plus proches du point de retournement (`served_stops`), comparés à leur horaire GTFS.
- L’estimation `E` du premier arrêt ou du terminus prévus annonce un passage qui n’a pas eu lieu : elle n’est pas reprise (gardée dans `*_delay_estimate_sec`), le côté modifié reste vide sans mesure ; pas de relais d’arrivée.
- La fiche décrit la partie desservie : `route_modified`, `scheduled_duration_sec` = sa durée prévue (durée et écart de durée aussi), `served_start_offset_sec` = décalage prévu de son premier arrêt (heures affichées par `/api/trips`), `start_delay_stop_id`/`end_delay_stop_id` = arrêts desservis, `end_delay_lead_sec` = durée prévue restante jusqu’au terminus.
- La course compte dans les statistiques comme les autres.

**Durée mixte** (une extrémité mesurée, l’autre estimée) : gardée et affichée comme estimée (◉ seulement si les deux sont mesurées). Elle peut être biaisée quand l’arrivée vient de la fenêtre de 20 min ; biais à chiffrer en comparant `end_delay_estimate_sec` et `end_delay_sec` des courses à arrivée mesurée.

#### Repli GPS de l’arrivée

Dernier niveau (`gps_fallback_arrival`, `scripts/aggregation/positions.py`), après la mesure (rayon du terminus ou relais), l’estimation `E` au terminus et la fenêtre de 20 min : pour une course suivie par GPS **toujours sans arrivée**, dont le trajet n’est pas modifié côté arrivée.

- **Position sur le parcours** (`locate_track`) : segments droits entre arrêts GTFS consécutifs (segment ignoré si un arrêt n’a pas de coordonnées). Chaque relevé postérieur à la sortie du rayon de départ y est projeté ; à plus de 150 m de tout segment, il est hors parcours (`GPS_OFF_ROUTE_M`). La progression ne recule jamais et n’avance pas plus vite que 30 m/s depuis le relevé situé précédent, plus 150 m (`GPS_MAX_SPEED_MPS`) : un relevé isolé projeté loin en avant ne la fige pas.
- **Boucles** : quand l’aller et le retour sont proches, un relevé placé trop tôt sur le retour laisserait les suivants hors parcours. Dès 2 relevés hors parcours, le trajet le plus cohérent sur l’ensemble des relevés est cherché (`_consistent_track`) et retenu s’il est nettement meilleur. Règle générale, sans exception par ligne.
- **Relevé retenu** : le premier à atteindre le **point le plus avancé** (le flux garde parfois un véhicule immobile sous la course une heure après) ; postérieur au départ mesuré s’il existe, sinon au départ prévu et au-delà du premier segment (le véhicule n’est peut-être pas parti).
- **Pas de repli si la trace est entrée dans le rayon du terminus** après sa sortie du rayon de départ : l’arrivée n’y est pas datable (relevés trop espacés, ou boucle dont le terminus est le premier arrêt) et le dernier relevé serait une attente au terminus comptée comme du retard.
- **Retard** = heure du relevé − horaire prévu interpolé à cet endroit (départ prévu de l’arrêt du segment + fraction du segment × durée prévue du segment), supposé conservé jusqu’au terminus ; seulement à 20 min prévues au plus du terminus (`GPS_FALLBACK_WINDOW`).
- **−48 s pour les bus** (`GPS_FALLBACK_BUS_CORRECTION_SEC` ; `is_bus_route_type` : `route_type` 3, 11, 700 à 799 et 800, dont trolleybus, Junior Direct et Pleine Lune), qui rattrapent en moyenne ce temps en fin de parcours ; rien pour le tram (RX et TS compris), le métro et les funiculaires.
- Garde-fous de l’arrivée mesurée (−20 à +120 min).
- Fiche : `end_delay_source` = `repli_gps`, `end_delay_stop_id` = arrêt suivant le relevé, `end_delay_lead_sec` = temps prévu restant, `end_delay_estimate_sec` vide. Compte comme une **arrivée estimée** ; `is_suspect` ne s’y applique pas. Le résumé du pipeline compte ces arrivées (« Repli GPS : N arrivée(s) »).

### Retards à chaque arrêt (V3)

Chaque fiche de course porte `stop_delays` (V3, [`plan-v3.md`](archives/plan-v3.md) ; vue d’une course, voir [Site](site.md)) : arrêts prévus dans l’ordre (`stop_ids`), horaire prévu de chacun (`scheduled_sec` : départ au premier arrêt, arrivée aux autres, en secondes depuis le minuit du jour du calendrier GTFS, au-delà de 86 400 la nuit), retard à chacun (`delay_sec`, vide si inconnu, jamais 0 par défaut) et **une seule source par course** (`source`) : `E` est en avance de 1 à 2 min sur les positions aux premiers arrêts, mélanger les sources créerait une fausse dérive.

- **`mesure`** : course suivie par GPS dont au moins un arrêt est daté par les positions (`measured_stop_delays`, `scripts/aggregation/positions.py`).
  - Arrêt intermédiaire : relevés situés comme pour le repli GPS (`locate_track` ; un relevé quelques mètres après un arrêt prend son abscisse sur le segment suivant), abscisse = début du segment + fraction × longueur. Passage = moment où l’abscisse atteint celle de l’arrêt **moins 30 m** (`STOP_APPROACH_M`), interpolé entre les deux relevés qui encadrent ce seuil s’ils sont à 3 min au plus (`MAX_GAP`).
  - Convention : **arrivée** à l’arrêt, comme l’horaire GTFS et les estimations `E` ; la marge de 30 m date un bus arrêté avant le poteau à son arrivée, pas à son redépart.
  - Relevés antérieurs au premier relevé dans le rayon de départ écartés (fin de la course précédente du véhicule). Retard entre −20 et +120 min. Arrêt sans coordonnées, jamais encadré ou hors de la partie desservie d’un trajet modifié : non daté.
  - Premier et dernier arrêts desservis (départ en cours de route compris) : départ et arrivée **mesurés** de la fiche (rayons, relais). Une arrivée estimée (`E`, fenêtre de 20 min, repli GPS) reste dans la fiche, pas dans la liste.
  - Si seuls des arrêts intermédiaires sont datés, la fiche est inchangée (extrémités estimées, `is_observed` inchangé).
- **`estimation`** : sinon, la dernière estimation `E` fraîche de chaque arrêt (`stop_delay_estimate`, `scripts/aggregation/journeys.py` : mêmes filtres que pour les extrémités, sans leurs fenêtres de 10 et 20 min), comparée à l’horaire prévu du même arrêt ; trajet modifié : rien hors de la partie desservie.
- Aucun retard connu (course prévue absente du flux, sans positions) : `stop_delays` vide.
- **Boucles** : un arrêt desservi deux fois a un rang par passage (`stop_position` : le rang dont l’horaire est le plus proche ; abscisse propre à chaque rang côté GPS).

Les fiches (`trip_journeys`), la grille et ses couleurs ne dépendent pas des retards par arrêt (test `UnchangedJourneysTests`). Journal du pipeline : « Retards par arrêt : N course(s) mesurée(s) par GPS, M estimée(s), P % des arrêts datés » (part sur les arrêts des courses qui en ont).

### Tracé d’une course (V4)

Pour la carte d’une course ([plan](archives/plan-v4.md)) ; le tracé sert à l’affichage seulement, jamais aux retards.

- **Motif** : la suite d’arrêts d’une course (`stop_ids` de `trip_stop_delays`), identifiée par `stops_key` = `md5(array_to_string(stop_ids, '|'))`, calculé à l’identique en Python et en SQL.
- **Version des tracés** : pour chaque couche WFS, l’archive en vigueur à la date de service (la dernière archivée ce jour-là ou avant, sinon la première) ; `valid_from` = jour de la plus récente d’entre elles, une couche qui change donnant une nouvelle version de tous les motifs.
- **Rapprochement** (`scripts/shape_matching.py`) : parmi les tracés WFS dont `ligne` est le nom court de la ligne de la course dans le GTFS en vigueur (`route_short_name`), celui sur lequel les arrêts se projettent au plus près et dans l’ordre (distance médiane ≤ 40 m, maximale ≤ 150 m, au plus 10 % d’arrêts hors du tracé) ; un tracé de travaux seulement si aucun tracé nominal ne convient.
- **Tronçons** : un par paire d’arrêts successifs, de la projection d’un arrêt à celle du suivant, simplifiés à 5 m (Douglas-Peucker), coordonnées au millionième de degré ; segment droit (`on_route` faux) pour un arrêt hors du tracé ou sans tracé convenable (`gid` vide).
- **Calcul** (`scripts/pattern_shapes.py`) : après le calcul journalier, sur les 7 dernières journées, seulement les motifs absents de `pattern_shapes` pour la version en vigueur ; journées passées : `make shapes-backfill`.

### Écart au tracé officiel

Pour la carte d’une course ([plan](archives/plan-deviations.md)) ; affichage seulement, aucun retard ni statistique n’en dépend. TCL ne situe ses déviations que dans le texte des alertes : seules les positions montrent le trajet suivi.

- **Courses concernées** : bus suivis par GPS dont les arrêts se rapprochent d’un tracé WFS (`trip_projection`, même rapprochement que la carte, tracés en vigueur à la date de service) ; un tram ou un train ne quitte pas ses voies.
- **Référence** : le tracé WFS, pas les segments droits entre arrêts, qui s’écartent de la voie dans les courbes entre arrêts éloignés.
- **Détection** (`detect_detours`, `scripts/aggregation/positions.py`) : sur la partie desservie, relevés postérieurs au rayon de départ ; un relevé à plus de 150 m du tracé est hors parcours ; au moins 2 relevés hors parcours consécutifs, encadrés par un relevé sur le tracé avant et un après (une suite au début ou à la fin de la trace est une attente ou un trajet vers le dépôt). Un relevé près d’une partie déjà parcourue (recul de plus de 50 m le long du tracé) n’est ni hors parcours ni repère.
- **Résultat** : `detours` de `stop_delays` (source `mesure` seulement) : `[{"from": rang, "to": rang, "points": [[lon, lat], …]}]`, du dernier arrêt avant l’écart au premier après, avec tous les relevés entre ces deux arrêts, y compris ceux encore sur le tracé (la carte remplace ces tronçons entiers par la trace), espacés d’au moins 15 m sur le tracé ; écarts dont les tronçons se touchent fusionnés ; champ absent sans écart.
- **Lecture** : un écart est une déviation, ou un tracé WFS qui ne suit pas la rue réellement empruntée : d’où le libellé « Trajet relevé par GPS, différent du tracé officiel ». Journal du pipeline : « Écarts au tracé officiel : N course(s) de bus ».

### Durée complète et indicateurs

- `effective_duration_sec` = durée GTFS prévue + `end_delay_sec` − `start_delay_sec` ; `duration_delta_sec` = durée estimée − durée prévue.
- Par créneau : `median_duration_delta_sec`, `estimated_trip_count`, et sur les retards au départ `median_delay_sec`, `p90_delay_sec`, `on_time_ratio` (à l’heure : ≤ 2 min ; stockés, pas encore affichés).
- `trip_count` = courses vues dans le flux (au moins une annonce, même théorique) ; `scheduled_trip_count` = départs prévus par le calendrier GTFS ; `observation_count` = passages dédoublonnés (diagnostic).
- Un départ prévu absent du flux a une fiche `is_observed = false` ; un créneau uniquement prévu a `trip_count = 0` et s’affiche en gris « prévu ». Une ligne absente du flux peut être suivie par GPS (cars, comme la 217) : `trip_count = 0` mais des arrivées connues ; le site la traite comme suivie (`observedTrips`).

### Passages en avance

Un véhicule qui repart d’un arrêt avant l’heure se rate même en arrivant à l’heure, ce que la ponctualité au terminus ne montre pas. Calculé à la demande par le site depuis `trip_stop_delays` (`frontend/src/lib/earlyPassages.ts`), rien de plus en base.

- **Passage en avance** : plus de 60 s avant l’horaire (précision GPS et horaires ronds à la minute) **et** encore plus de 60 s à l’arrêt suivant ; sinon le véhicule a attendu son heure.
- Courses mesurées par GPS seulement ; hors premier arrêt et deux derniers (l’avance au terminus ne gêne personne, et l’avant-dernier n’a que lui pour preuve de départ).
- **Course écartée** si une avance se rattrape de plus de 5 min entre deux arrêts : longue attente ou véhicule mal placé sur une boucle, l’heure de passage n’est pas sûre.
- Part d’une ligne donnée dès 300 passages : orange dès 5 %, rouge dès 10 %.

### Couleurs

Mêmes seuils partout :

| Couleur | Écart | Hex |
|---|---|---|
| 🔵 Bleu | < −5 min (−300 s) | `#3b82f6` |
| 🟢 Vert | entre −5 et +5 min | `#22c55e` |
| 🟠 Orange | > +5 et ≤ +15 min (900 s) | `#f97316` |
| 🔴 Rouge | > +15 min | `#ef4444` |
| ⚪ Gris | non estimable | `#94a3b8` |

- **Grille** (`arrival_status_color`, calculé par `/api/stats` avec `frontend/src/lib/delays.ts`) : médiane de `end_delay_sec`.
- **Pastille d’une journée** : part des courses arrivées à l’heure, avec ses propres seuils (voir [Site](site.md)).
- **Tableau des courses** (panneau) : `duration_delta_sec`.
- **Export JSON** (`status_color`) : médiane de `duration_delta_sec`.

## GTFS et versions

`scripts/gtfs_loader.py` lit `trips.txt`, `stop_times.txt`, `routes.txt`, `stops.txt`, `calendar.txt` et `calendar_dates.txt` : pour chaque course, premier et dernier arrêt, horaires (au-delà de 24:00 la nuit), durée, jours de circulation. `load_gtfs()` vérifie la version publiée puis lit la dernière ; `load_gtfs_file()` lit une version précise.

`scripts/gtfs_versions.py` conserve chaque version distincte publiée par TCL (empreinte SHA-256) dans `gtfs/versions/` du dossier des données (`TCL_DATA_DIR/gtfs/`, sinon `data/gtfs/`), avec un `.json` : date de première observation (`first_seen`) et période couverte (`valid_from`/`valid_to`). `gtfs/GTFS_TCL.ZIP` est une copie de la dernière. Le versionnement a commencé le 01/12/2026.

- Avec des identifiants, chaque agrégation retélécharge le GTFS et l’archive s’il a changé ; un échec conserve la version locale. `make gtfs-refresh` le fait à la demande, `make gtfs-list` liste les versions.
- Un `GTFS_TCL.ZIP` antérieur au versionnement est archivé à la première lecture (`first_seen` = date de modification).
- Une version passée obtenue par ailleurs s’archive avec `make gtfs-add GTFS_FILE=chemin.zip GTFS_FIRST_SEEN=AAAA-MM-JJ` (date de publication) sans modifier la version courante ; elle doit contenir au moins `trips.txt`, `stop_times.txt`, `routes.txt` et `calendar.txt`.
- **Version d’une date de service** : parmi celles qui la couvrent, la plus récente déjà observée ce jour-là, sinon la plus ancienne. Les dates consécutives d’une même version sont traitées ensemble ; chaque version est chargée pour ses dates puis libérée (plusieurs centaines de Mo en mémoire), seule la version courante reste chargée tout du long.
- Une date qu’aucune version ne couvre n’est pas traitée : avertissement, archives laissées en place.
- **Période couverte** = calendrier (`calendar.txt`, ajouts de `calendar_dates.txt`) **restreint à `feed_start_date` / `feed_end_date`** de `feed_info.txt`, recalculée à chaque lecture : quelques services anciens étendent le calendrier sur des semaines où la version ne prévoit presque rien (la version du 01/12/2026 commence son calendrier au 31/10, mais ne prévoit que 600 à 1 700 courses par jour en novembre, contre environ 23 000).

Les statistiques en base ne dépendent plus du GTFS : une nouvelle version ne change la base que si l’on relance le pipeline.

### Offre réduite

Un jour de grève, TCL publie un plan de transport adapté dans le GTFS du jour même : la ponctualité porte alors sur une offre déjà réduite, et les courses retirées n’apparaissent nulle part (`scripts/planned_offer.py`).

- Pour chaque date importée, le pipeline compte les courses prévues par ligne dans la version du calcul et dans la **version en vigueur 7 jours avant** (`REFERENCE_LEAD_DAYS`), qui couvre déjà la date (une publication décrit environ quatre mois), et les écrit dans `planned_offer`.
- Seuls les changements de dernière minute ressortent : vacances et week-ends sont identiques dans les deux versions, alors qu’une comparaison avec la veille ou la semaine précédente les signalerait.
- La référence doit être publiée avant la date : une version purge les jours passés. Sans version publiée 7 jours avant (début de l’historique), la référence est vide.
- Comptage par jour du calendrier GTFS (une course à 24:30 compte pour la veille dans les deux versions), en ne lisant que `trips.txt`, `routes.txt` et le calendrier.
- Un échec n’arrête pas le pipeline (avertissement). `make planned-offer PLANNED_OFFER_ARGS="--service-date-from 2026-12-01 --service-date-to 2026-12-10"` recalcule sans relancer le pipeline (`--dry-run` : résumé seul).
- Offre **réduite** au-dessous de 90 % de la référence (`REDUCED_OFFER_MAX_SHARE`, `frontend/src/lib/offer.ts`) : les ajustements ordinaires d’une version à l’autre sont de l’ordre de 1 %.

### Réduction des versions passées

`scripts/gtfs_prune.py`, `make gtfs-prune` : une version pèse 21 à 27 Mo, surtout `stop_times.txt`, et TCL en publie environ une par jour.

- Une version remplacée ne sert plus qu’à ses **dates servies** (celles où elle est retenue), avec la veille et le lendemain de chacune (rattachement au jour du calendrier le plus proche), et à ses **dates de référence** pour l’offre réduite (`reference_version`), sans lesquelles un recalcul de l’offre comparerait à une référence presque vide.
- `trips.txt` et `stop_times.txt` sont réduits aux courses dont le service circule l’un de ces jours ; les autres fichiers sont gardés tels quels, la période couverte ne change pas.
- **Garde-fous** : la version la plus récente n’est jamais réduite ; une version ne l’est qu’une fois toutes ses dates servies et de référence passées depuis 2 jours (`MIN_AGE_DAYS`) ; avant de remplacer l’archive, les courses actives et leur nombre d’horaires sont comparés jour par jour avec l’original.
- Le `.json` garde l’empreinte d’origine (`sha256` : une version republiée à l’identique n’est pas réarchivée) et décrit la réduction (`pruned` : date, empreinte et taille, courses gardées sur le total, dates servies, de référence et jours gardés).
- Simulation par défaut ; `make gtfs-prune GTFS_PRUNE_ARGS="--apply"` (sous `tcl`) remplace les archives sans retour possible (seule la base est sauvegardée, TCL ne garde pas d’historique).
- **Chaque jour**, après le calcul du matin, dans le même service (`deployment/run.sh aggregate`, jamais pendant un téléchargement) : `--apply --min-age-days 30`, marge pour constater un problème ; le passage de 12:00 ne trouve en général rien. Un échec fait échouer le service (courriel), le calcul étant déjà importé.

### Limite connue : novembre 2026

Aucune version archivée ne décrit novembre 2026 : ces journées ne sont pas recalculées, et celles en base viennent d’un GTFS très incomplet (courses sans correspondance, départs prévus manquants). La version alors en vigueur (publiée le 18/11/2026) n’existe que chez [Transitland](https://www.transit.land/data/feeds/f-u05-tcl~systral) (flux `f-u05-tcl~systral`), au téléchargement payant. Si elle devient accessible : vérifier son empreinte (`sha1sum` = `e3452df5afc10f56e1a75a2bd61fe60b2b25fd4c`), l’archiver avec `make gtfs-add GTFS_FILE=… GTFS_FIRST_SEEN=2026-11-18`, relancer le pipeline sur `--service-date-from 2026-11-20 --service-date-to 2026-11-30` et contrôler le rapprochement avec `make diagnose` (une version intermédiaire a pu exister).

## Alertes trafic

**Relevés** : la collecte relève les alertes toutes les 2 minutes (une alerte peut durer moins d’un quart d’heure), n’écrit un relevé que si son contenu a changé, et archive ces relevés (`.alerts.json`) avec les captures du jour. L’agrégation les relit avec les captures : pour chaque date de service, elle connaît les alertes **réellement publiées ce jour-là**, même retirées du flux depuis ; un recalcul retrouve donc les alertes de l’époque. Elle y ajoute le flux actuel (`scripts/alerts_loader.py`, pages de 1 000) ; s’il ne répond pas (erreur HTTP ou réseau, délai dépassé, réponse illisible), elle continue avec les seuls relevés.

**Identification** par `alert_key` : empreinte de la ligne commerciale et d’exploitation, du type d’objet, du titre et du début, préfixée par `a` (ex. `a5094b4fdd45dd922`).

- Le champ `n` de l’API n’est que le rang dans la réponse : il change au fil de la journée (voir [`api-donnees-grand-lyon.md`](api-donnees-grand-lyon.md)).
- La fin et le message, que TCL modifie sur une alerte publiée, ne font pas partie de la clé : la version la plus récente l’emporte (`AlertBook`).
- Une réponse peut être incomplète : l’agrégation fait l’union des relevés, l’absence d’une alerte dans un relevé n’est pas sa fin.
- **Anciennes alertes à identifiant numérique** (alertes terminées avant le 01/12/2026, qui n’existent que sous cette forme) : après chaque import, une telle alerte n’est retirée que si elle fait doublon (même titre, même début, mêmes lignes) avec une alerte actuelle ou une autre ancienne (celle qui finit le plus tard est gardée) ; les autres restent, aucun recalcul ne pouvant les recréer. Ces journées n’ont que les alertes encore publiées au moment du calcul ou déjà dans `service_alerts`. Les identifiants numériques d’anciens exports sont ignorés à l’import ; le frontend dédoublonne en plus par contenu (titre, cause, sévérité, période).

**Utilisation** : l’agrégation **annote les créneaux** (`has_alert`, `alert_label`) qui chevauchent une alerte de la ligne et **alimente `service_alerts`** (`extract_service_alerts`), avec le texte détaillé (`message`, espaces insécables et tabulations normalisés par `clean_alert_message` ; vide pour les plus anciennes).

**Alertes ignorées** : `typeobjet` = `network` (`IGNORED_ALERT_OBJECT_TYPES`) : l’API en a publié une copie par ligne avec un titre emprunté à une autre alerte (voir [`api-donnees-grand-lyon.md`](api-donnees-grand-lyon.md)). L’import ne faisant qu’ajouter ou mettre à jour, celles déjà en base se retirent avec `make db-sync-alerts` (voir [Base de données](exploitation.md#base-de-données)).

**Lignes et sévérité** : une alerte concerne une ligne par son code commercial (`ligne_cli`), son code d’exploitation (`ligne_com`) ou `listeobjet` quand `typeobjet` = `line` (pour `stop_point`, `listeobjet` contient des arrêts). `niveauseverite` : plus la valeur est basse, plus c’est grave (20 = perturbation). Le frontend affiche ⚠️ sur les créneaux touchés par une perturbation, ℹ️ (neutre) s’il n’y a que des informations (`typeseverite` `OTHER_EFFECT` ou `UNKNOWN_EFFECT`, `isDisruption` dans `lib/alerts.ts` ; ex. « Tarification spéciale Rhônexpress »).

**Affichage** (`frontend/src/lib/alerts.ts`) : pastille « Perturbation » (`SIGNIFICANT_DELAYS`, rouge) ou « Information » (`OTHER_EFFECT`, neutre) ; titre sans le tiret final ajouté par TCL (« Travaux de voirie -  jusqu'au 04/01/27 » → « Travaux de voirie · jusqu'au 04/01/27 ») ; cause avec une majuscule et période lisible (« Du 16/11/2026 04:30 au 01/03/2027 01:30 », « Le 02/12/2026 de 10:31 à 15:30 ») ; message coupé à trois lignes dans le popover du badge ⚠️ (complet au survol) et complet dans les panneaux.

## Coupures de collecte

Une coupure est un intervalle de plus de 5 min (`--snapshot-gap-threshold-minutes`) sans données : aucune capture entre deux captures consécutives (d’après les horodatages des noms de fichiers), ou des captures **vides alors que le GTFS prévoit des courses en circulation**. Elle est enregistrée dans `collection_gaps` avec une **cause** :

| Cause | Signification | Comment on la reconnaît |
|---|---|---|
| `collecte` | Serveur ou collecteur arrêté | Aucune tentative pendant l’intervalle |
| `api` | API Grand Lyon indisponible | Le collecteur a laissé des marqueurs `.error` |
| `flux_vide` | Flux temps réel vide alors que des courses sont prévues | Captures sans aucun passage pendant qu’au moins une course du GTFS en vigueur circule (entre son départ et son arrivée prévus, `scripts/planned_service.py`) |

- **Un incident par panne** : les intervalles qui se chevauchent ou se touchent sont fusionnés, avec la cause la plus grave (`collecte`, puis `api`, puis `flux_vide`) ; un flux vide suivi d’appels en échec forme un seul incident `api`.
- Un flux vide va de la dernière capture normale à la première suivante (non vide, ou vide sans course prévue). Sans course prévue (de 01:45 à 03:10 environ en semaine), ce n’est pas une coupure. Le flux s’éteint vers 00:50 en semaine alors que des courses circulent jusque vers 01:45 : un incident `flux_vide` est attendu presque chaque nuit.
- La pause planifiée 01:00–04:30 (Paris) est ignorée jusqu’à la date `COLLECTION_PAUSE_UNTIL`, puis tout trou de nuit est une coupure ; sans cette variable, la pause est supposée chaque nuit.
- La lecture d’une période part de la dernière capture antérieure (archives traitées comprises) : une panne commencée avant est bien enregistrée. Une coupure nouvellement détectée remplace en base celles qui la chevauchent. Le pipeline journalier enregistre les coupures **au fil des dates importées** : un traitement interrompu garde celles déjà vues.
- **Une ligne sans passage alors que les captures existent n’est pas une coupure** : ses créneaux apparaissent en gris « prévu », sans badge.
- **Audit** (y compris `processed_archives/`, dates en heure de Paris) : `make detect-gaps DETECT_GAPS_ARGS="--date-from 2026-11-28 --date-to 2026-11-28"`, `--register-in-database` pour synchroniser PostgreSQL. Pour les flux vides, l’audit lit le début de chaque capture (`nb_results`) et la version du GTFS en vigueur à chaque date (`--gtfs-dir`, jamais le GTFS courant par défaut ; une date sans version n’a pas de détection de flux vide). `--no-empty-feed` ne cherche que les trous, sans lire les captures : ne pas le combiner avec `--register-in-database`, qui remplacerait les incidents fusionnés par les seuls trous.
- Les coupures enregistrées avant le 01/12/2026 sont toutes classées `collecte` (pas de marqueurs `.error` alors).

Dans la grille, les heures touchées affichent un badge ⏸️ avec la cause (la note « statistiques incomplètes » n’apparaît qu’une fois sous la liste) et sont exclues du résumé journalier, sans changer leur couleur.
