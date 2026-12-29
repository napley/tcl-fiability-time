# Sources de données OpenData Grand Lyon

Ce document décrit le format réel des trois sources utilisées par le projet, ainsi que le tracé des lignes et les annexes SIRI Lite et NeTEx (sections 4 et 5), à partir d'échantillons récupérés le 01/12/2026 vers 15h54 (heure de Paris). Les extraits sont tronqués ; les données sont publiques (licence ouverte de la Métropole de Lyon, source : data.grandlyon.com / SYTRAL Mobilités).

Ces trois API exigent une authentification HTTP Basic (`GRANDLYON_API_USERNAME` / `GRANDLYON_API_PASSWORD`) ; sans identifiants, elles répondent `401 {"detail":"Informations d'authentification non fournies."}`. Le tracé des lignes (section 4), publié sans authentification, n'est pas encore utilisé par le code.

| Source | Jeu de données | Utilisé par |
|---|---|---|
| Prochains passages temps réel | `tcl_sytral.tclpassagearret` | `scripts/collect_tcl_passages.py`, `scripts/aggregate_tcl_passages.py` |
| Alertes trafic | `tcl_sytral.tclalertetrafic_2` | `scripts/alerts_loader.py` |
| Horaires théoriques (GTFS) | `tcl_sytral.tcltheorique/GTFS_TCL.ZIP` | `scripts/gtfs_loader.py` |
| Tracés des lignes (WFS) | `tcl_sytral.tcllignebus_2_0_0` et voisines | Non utilisé |
| Positions des véhicules, passages, perturbations (SIRI Lite) ; horaires NeTEx | Annexes du jeu « Horaires théoriques » | Non utilisé |

## Enveloppe commune (API « datapusher »)

Les deux API JSON renvoient la même enveloppe paginée :

```json
{
  "fields": ["id", "ligne", "..."],
  "layer_name": "tcl_sytral.tclpassagearret",
  "nb_results": 100,
  "next": "https://data.grandlyon.com/fr/datapusher/ws/rdata/...&start=101&maxfeatures=100",
  "table_alias": null,
  "table_href": "https://data.grandlyon.com/fr/datapusher/ws/rdata/tcl_sytral.tclpassagearret.json",
  "values": [ { "...": "..." } ]
}
```

- `nb_results` est le nombre d'éléments **de la page**, pas le total.
- `next` est présent tant qu'il reste des pages. Paramètres : `start` (1-indexé) et `maxfeatures`.
- Le paramètre `filename` ne sert qu'au nom du fichier téléchargé depuis un navigateur ; il est sans effet sur le contenu.
- `sortby=<champ>` trie les résultats.

## 1. Prochains passages — `tclpassagearret`

URL : `https://data.grandlyon.com/fr/datapusher/ws/rdata/tcl_sytral.tclpassagearret/all.json?maxfeatures=100000&start=1`

Une ligne = un passage prévu d'une course à **un** arrêt. Une même course apparaît donc une fois par arrêt restant à desservir. La taille d'un instantané suit l'offre (03/12/2026, médianes par heure) : 0 entre 01:00 et 03:00, ~3 500 à 04:00, ~37 000 aux pointes de 07:00 et 17:00 (maximum 37 941), ~27 000 en journée, ~7 600 à 22:00. La collecte utilise `maxfeatures=100000` pour tout récupérer en une page.

### Extrait

```json
[
  {"coursetheorique": "520_T1A-080AM_00402014", "delaipassage": "11 min", "direction": "Debourg",
   "gid": 27, "heurepassage": "2026-12-01 16:05:15", "id": 60080, "idtarretdestination": 46160,
   "last_update_fme": "2026-12-01 15:54:00", "ligne": "T1", "type": "E"},
  {"coursetheorique": "520_T1A-080AM_00402014", "delaipassage": "59 min", "direction": "Debourg",
   "gid": 46, "heurepassage": "2026-12-01 16:53:52", "id": 46160, "idtarretdestination": 46160,
   "last_update_fme": "2026-12-01 15:54:00", "ligne": "T1", "type": "T"},
  {"coursetheorique": "313_313A-001AD_00402008", "delaipassage": "Proche", "direction": "Terreaux Tobie Robatel",
   "gid": 26, "heurepassage": "2026-12-01 15:52:00", "id": 50223, "idtarretdestination": 50223,
   "last_update_fme": "2026-12-01 15:54:00", "ligne": "BRMC", "type": "T"},
  {"coursetheorique": "3085_1234746182", "delaipassage": "16h55", "direction": "Gare de Givors Ville",
   "gid": 65, "heurepassage": "2026-12-01 16:55:00", "id": 23679, "idtarretdestination": 23435,
   "last_update_fme": "2026-12-01 15:54:00", "ligne": "3085", "type": "T"}
]
```

### Champs

| Champ | Type | Exemple | Signification |
|---|---|---|---|
| `id` | entier | `60080` | **Identifiant de l'arrêt** où a lieu ce passage (pas un identifiant de passage). |
| `idtarretdestination` | entier | `46160` | Identifiant de l'arrêt **terminus** de la course. Quand `id == idtarretdestination`, la ligne décrit le passage au terminus. |
| `ligne` | texte | `T1`, `55`, `BRMC`, `3085` | Code de ligne. Peut différer du préfixe de `coursetheorique` (ex. `BRMC` / `313_…`). |
| `direction` | texte | `Debourg` | Libellé du terminus. |
| `coursetheorique` | texte | `520_T1A-080AM_00402014` | Identifiant de course, à rapprocher du `trip_id` GTFS. Formats hétérogènes (voir plus bas). |
| `heurepassage` | `AAAA-MM-JJ HH:MM:SS` | `2026-12-01 16:05:15` | Heure de passage **attendue** à l'arrêt, heure locale de Paris, sans fuseau. |
| `delaipassage` | texte | `11 min`, `Proche`, `16h55` | **Temps d'attente affiché** avant le passage (voir ci-dessous). |
| `type` | `E` ou `T` | `E` | `E` = estimation temps réel, `T` = horaire théorique (voir ci-dessous). |
| `last_update_fme` | `AAAA-MM-JJ HH:MM:SS` | `2026-12-01 15:54:00` | Date de génération du flux, à la minute, **identique pour toutes les lignes** de l'instantané. |
| `gid` | entier | `27` | Numéro de ligne dans la réponse ; non stable, sans intérêt métier. |

Aucun champ ne donne d'identifiant de véhicule.

### `delaipassage` est un temps d'attente, pas un retard

Sur l'échantillon, `delaipassage` correspond toujours à `heurepassage − instant de génération`, arrondi à la minute inférieure :

| `heurepassage` | `delaipassage` | Écart avec 15:54:00 |
|---|---|---|
| 15:56:00 | `1 min` | 2 min 00 |
| 16:05:15 | `11 min` | 11 min 15 |
| 16:24:51 | `30 min` | 30 min 51 |
| 16:27:00 | `32 min` | 33 min 00 |
| 16:53:52 | `59 min` | 59 min 52 |
| 16:55:00 | `16h55` | 61 min 00 |

Les 100 lignes sont cohérentes avec un instant de génération compris entre 15:54:00 et 15:54:16. Règles d'affichage déduites :

- passage dans moins d'une minute, ou déjà dû : `Proche` (ex. `heurepassage` 15:52:00 pour un flux de 15:54) ;
- moins de 60 min : `N min` ;
- 60 min ou plus : heure de passage `HHhMM`.

**Le retard d'un passage n'est donc pas donné par le flux.** Il faut le calculer : `heurepassage` (estimée) − heure prévue au même arrêt dans le GTFS (`stop_times.txt`).

### `type` : estimé ou théorique

`type` ne désigne pas le mode de transport : une même course mélange `E` et `T` (ligne 55, tram T1). Observations :

- toutes les lignes `T` ont une `heurepassage` à la minute ronde (`:00`) ;
- la plupart des lignes `E` ont des secondes (`16:24:51`) ;
- la ligne `3085` (car vers Givors) n'a que des `T`, avec des valeurs `HHhMM`.

**Confirmé le 01/12/2026** sur 392 captures consécutives et le GTFS : 100 % des annonces `T` sont égales à l'horaire GTFS et ne changent jamais d'une capture à l'autre ; les annonces `E` évoluent (95 % changent au terminus). `T` = horaire théorique, `E` = estimation temps réel. Un passage `T` ne porte aucune information de retard.

Couverture des estimations `E` le long du trajet : environ 65 % des courses au premier arrêt, 75 % aux arrêts intermédiaires, 65 % à l'avant-dernier arrêt, mais **13 % seulement au terminus**, qui reste presque toujours théorique.

### Fenêtre du flux : 90 min, dont deux dessertes estimées

Description officielle du jeu de données : « les horaires estimés des deux prochaines dessertes de chaque ligne commerciale pour l'ensemble des arrêts du réseau TCL et Rhônexpress », « issus des calculs en temps réel des Systèmes d'Aide à l'Exploitation (ActIV) » et associés aux identifiants de l'offre théorique (arrêt, ligne, course) ; `type` « qualifie le temps d'attente » (`E` estimé, `T` théorique).

**Vérifié le 04/12/2026** sur des captures du 03/12/2026 (05:00, 12:00, 22:30), en classant les passages de chaque couple (arrêt `id`, `ligne`) par `heurepassage` :

- **Le flux ne se limite pas à deux dessertes** : il liste tous les passages des **~90 prochaines minutes** (horizon maximal 87 à 89 min, médiane 30 à 43 min), jusqu'à 15 par arrêt et par ligne en journée. Au-delà des deux premières, ce sont des horaires théoriques `T`.
- **Ce sont les estimations qui sont limitées aux deux prochaines dessertes** : à 12:00, 80 % des passages de rang 1 et 77 % de rang 2 sont `E`, contre 16 à 17 % aux rangs suivants ; 3 980 couples sur 7 230 ont exactement deux `E`.
- **Exceptions** : les trams (T1 à T7) ont des estimations sur toute la fenêtre, ainsi que quelques lignes (cars 6025 à 6027, 68, 124, C201…).

Conséquences :

- chaque course finit par être l'une des deux prochaines dessertes à chaque arrêt : on dispose donc d'une estimation `E` juste avant son passage, celle que l'agrégation retient. Une course restée `T` alors qu'elle était la prochaine desserte n'a reçu **aucune estimation** d'ActIV (véhicule non suivi), ce n'est pas un effet de la fenêtre ;
- comme le flux publie aussi les horaires théoriques, il ne devrait **jamais être vide** quand des courses circulent ou partent dans l'heure : un flux vide dans ce cas est un arrêt de publication (cause `flux_vide`, voir README, « Coupures de collecte »). Le matin, il reprend vers 03:14 avec un départ de 04:12 (~1 h d'avance).

### Retrait des passages du flux

Un passage disparaît du flux quelques minutes **après** son heure annoncée, qu'il soit `E` ou `T` : médiane +2,4 min aux arrêts (P10 +0,5, P90 +3,9), +4,9 min au terminus (P10 +2,9, P90 +6,9). La disparition date donc ce retrait, pas le passage du véhicule : elle n'est pas utilisée pour mesurer les retards.

### Formats de `coursetheorique`

| Exemple | Remarque |
|---|---|
| `520_T1A-080AM_00402014` | Format courant : `<code exploitation>_<ligne+sens>-<service>_<suffixe>` |
| `55_55B-051AD_00301023` | Idem pour un bus |
| `313_313A-001AD_00402008` | Préfixe `313` alors que `ligne` = `BRMC` |
| `66_66B-061A_x00A3__00301016` | Segment supplémentaire et double `_` |
| `3085_1234746182` | Format numérique (cars, autre exploitant) |

Le rapprochement avec le GTFS doit tolérer ces variantes et ne pas déduire la ligne du préfixe.

## 2. Alertes trafic — `tclalertetrafic_2`

URL : `https://data.grandlyon.com/fr/datapusher/ws/rdata/tcl_sytral.tclalertetrafic_2/all.json`

Il y a **plus de 100 alertes** (identifiants `n` jusqu'à 207 dans l'échantillon, et un lien `next`). Le flux contient aussi des alertes **futures** (début en janvier 2027) et des alertes permanentes.

### Extrait

```json
[
  {"cause": "travaux", "debut": "2026-11-30 21:20:00", "fin": "2026-12-16 01:30:00",
   "last_update_fme": "2026-12-01 15:50:04", "ligne_cli": "D", "ligne_com": "D", "listeobjet": "D",
   "message": "En raison de travaux de modernisation, du 30 novembre au 15 décembre, ...",
   "mode": "Métro", "n": 3, "niveauseverite": 20,
   "titre": "Travaux modernisation ligne D - Du 30/11 au 15/12",
   "type": "Perturbation", "typeobjet": "line", "typeseverite": "SIGNIFICANT_DELAYS"},
  {"cause": "modification itinéraire", "debut": "2026-09-14 05:00:00", "fin": "2026-12-18 23:59:00",
   "last_update_fme": "2026-12-01 15:50:04", "ligne_cli": "212", "ligne_com": "3081", "listeobjet": "3081",
   "mode": "Bus", "n": 191, "niveauseverite": 40, "titre": "Modification itinéraire -  du 14/09 au 18/12",
   "type": "Information ligne", "typeobjet": "line", "typeseverite": "OTHER_EFFECT"},
  {"cause": "travaux", "debut": "2025-01-20 04:30:00", "fin": "2027-01-01 01:30:00",
   "last_update_fme": "2026-12-01 15:50:04", "ligne_cli": "52", "ligne_com": "52", "listeobjet": "39996-37170",
   "mode": "Bus", "n": 66, "niveauseverite": 30, "titre": "Travaux -  20/01 au 31/12",
   "type": "Information", "typeobjet": "stop_point", "typeseverite": "OTHER_EFFECT"}
]
```

### Réponses incomplètes

**Constaté le 04/12/2026** : pendant environ 40 minutes, l'API a renvoyé 121 à 123 alertes au lieu de ~300, puis 380 (lot « Fête des Lumières » publié en même temps). Les alertes manquantes comprenaient des alertes permanentes publiées en 2025 (« Tarification spéciale Rhônexpress » depuis le 10/09/2025, « Évènements à la LDLC Arena » depuis le 03/12/2025) : il s'agissait bien d'une réponse tronquée, pas d'un retrait par TCL. La collecte garde le total annoncé (`nb_results`), refait un appel 30 s plus tard si le relevé paraît incomplet et marque `"incomplete": true` celui qui le reste (voir README, « Collecte ») ; l'agrégation faisant l'union des relevés, une alerte absente d'un relevé tronqué est retrouvée dans les autres.

### Alertes `network` incohérentes

**Constaté le 05/12/2026** : de 04:37 à 10:41 (heure de Paris), l'API a renvoyé ~1 045 à 1 090 alertes au lieu de ~390, avec `nb_results` = 1000. Les ~656 alertes en plus avaient `typeobjet` = `network`, `listeobjet` = `TCL` et une copie par ligne (644 lignes, métro, tram et bus) : cause, début et fin d'une grève (`mouvement social`, du 05/12 04:30 au 09/12 01:30), mais **titre et message d'une autre alerte**, les mêmes pour toutes les lignes d'un relevé et différents d'un relevé à l'autre (« Arrêt  Musée des Confluences reporté - », « Ne circule pas - », « Déviée deux sens - »… 48 titres). Le titre faisant partie de `alert_key`, chaque relevé créait ~656 alertes nouvelles, soit ~48 par ligne. Aucun relevé du 01/12 au 06/12 ne contient d'autre alerte `network`, et la grève a ensuite été publiée ligne par ligne (`typeobjet` = `line`, « Ne circule pas - », « Mouvement social - ») : l'agrégation ignore les alertes `network` (`IGNORED_ALERT_OBJECT_TYPES`) et `make db-sync-alerts` retire de la base celles déjà importées. Ce pic a aussi servi de référence au contrôle des relevés incomplets : la collecte limite désormais cette référence à une heure (voir README, « Collecte »).

### Champs

| Champ | Type | Exemple | Signification |
|---|---|---|---|
| `n` | entier | `3` | **Rang** de l'alerte dans la réponse, pas un identifiant stable : relevés du 02/12/2026, une même alerte de la 115 (« Déviée deux sens », 16/11/2026 → 01/03/2027) porte successivement les `n` 167 à 177 au fil de la journée. |
| `type` | texte | `Perturbation`, `Information`, `Information ligne` | Catégorie. |
| `typeseverite` | texte | `SIGNIFICANT_DELAYS`, `OTHER_EFFECT` | Effet, au sens GTFS-RT. |
| `niveauseverite` | entier | `20`, `30`, `40` | Niveau de gravité : **plus la valeur est basse, plus c'est grave**. |
| `cause` | texte | `travaux`, `manifestation`, `événement`, `stationnement gênant` | Cause en clair. |
| `debut`, `fin` | `AAAA-MM-JJ HH:MM:SS` | `2026-11-30 21:20:00` | Période, heure locale de Paris. `2100-01-02 02:30:00` = sans fin. |
| `mode` | texte | `Bus`, `Tramway`, `Métro`, `Navette maritime/fluviale` | Mode de transport. |
| `ligne_cli` | texte | `212`, `NAVI1` | Code de ligne **commercial** (affiché aux voyageurs). |
| `ligne_com` | texte | `3081`, `7601` | Code de ligne **d'exploitation**. Diffère de `ligne_cli` pour certains cars et la navette fluviale. |
| `typeobjet` | texte | `line`, `stop_point` (`network` le 05/12/2026 seulement, ignoré) | Nature de l'objet visé. |
| `listeobjet` | texte | `3081`, `39996-37170` | Objets visés : code de ligne (`line`) ou identifiants d'arrêts séparés par `-` (`stop_point`). |
| `titre` | texte | `Déviée dir. Debourg -` | Titre court. |
| `message` | texte | … | Texte long ; contient des tabulations à la place des puces. |
| `last_update_fme` | `AAAA-MM-JJ HH:MM:SS` | `2026-12-01 15:50:04` | Date de génération du flux. |

Correspondances observées :

| `type` | `niveauseverite` | `typeseverite` |
|---|---|---|
| `Perturbation` | 20 | `SIGNIFICANT_DELAYS` |
| `Information` | 30 | `OTHER_EFFECT` |
| `Information ligne` | 40 | `OTHER_EFFECT` |

Le flux des passages utilise parfois le code d'exploitation dans `ligne` (`3085`). Pour rattacher une alerte à une ligne, il faut donc comparer à la fois `ligne_cli` et `ligne_com`.

## 3. Horaires théoriques — GTFS

URL : `https://download.data.grandlyon.com/files/rdata/tcl_sytral.tcltheorique/GTFS_TCL.ZIP` (authentification HTTP Basic, téléchargé dans `data/gtfs/`).

Fichiers lus par `scripts/gtfs_loader.py` : `trips.txt`, `stop_times.txt`, `routes.txt`, `stops.txt`, `calendar.txt`, `calendar_dates.txt`.

*À compléter avec un extrait réel* : format des `trip_id` face à `coursetheorique`, correspondance des `stop_id` avec `id` / `idtarretdestination`, horaires au-delà de `24:00:00`.

## 4. Tracés des lignes — WFS

**Pagination** (revérifié le 08/12/2026 : avec `count=2000`, les 1 744 tracés de bus arrivent en une réponse, et `startIndex` avec `sortBy=gid` pagine correctement ; `resultType=hits` donne le total sans les données) : sans `count`, le GeoServer de Grand Lyon ne renvoyait que 1 000 objets par réponse ; sans pagination, des lignes entières manquent (15, 52, 89, C5, C7, C12… d'après Lyon Pocket, `CLAUDE.md` et `coupures/README.md`). Le tracé de RX n'est dans aucune couche `tcl_sytral` : il est publié à part, dans `rx_rhonexpress.rxligne_2_0_0` (voir le tableau des couches ci-dessous).

Jeu « Réseau transport commun lyonnais » : <https://data.grandlyon.com/portail/fr/jeux-de-donnees/reseau-transport-commun-lyonnais/info>. Constaté le 02/12/2026 : service WFS GeoServer **accessible sans authentification**, réponse GeoJSON en WGS84 (longitude, latitude).

URL (bus, toutes les entités) :

```
https://data.grandlyon.com/geoserver/sytral/ows?service=WFS&version=2.0.0&request=GetFeature
  &typename=sytral:tcl_sytral.tcllignebus_2_0_0&outputFormat=application/json
```

URL du bouton GeoJSON du portail (relevée le 08/12/2026), **à utiliser pour l'archivage** : elle fixe la projection et l'ordre des tracés.

```
https://data.grandlyon.com/geoserver/sytral/ows?SERVICE=WFS&VERSION=2.0.0&request=GetFeature
  &typename=sytral:tcl_sytral.tcllignebus_2_0_0&outputFormat=application/json&SRSNAME=EPSG:4326&sortBy=gid
```

Testée le 08/12/2026 : les 1 744 tracés en une réponse (21,9 Mo), triés par `gid`. **Piège** : la réponse déclare `"crs": "urn:ogc:def:crs:EPSG::4326"`, notation qui implique normalement l'ordre latitude, longitude, mais les coordonnées sont bien en **longitude, latitude** (`[4.93198833, 45.73454117]`), comme le veut GeoJSON : ne pas inverser les axes d'après ce champ.

Même URL, en changeant `typename`, pour les autres couches (testé le 08/12/2026, coordonnées en longitude, latitude) :

| Couche | Taille | Contenu |
|---|---|---|
| `tcllignetram_2_0_0` | 0,9 Mo | 18 tracés, T1 à T7 : 14 `NOM` (« Semaine 09 - 2026 V2 ») et 4 `TVX` (« ADOF 2025 »), tracés de travaux publiés **en même temps** que les nominaux ; Rhônexpress n'y est pas |
| `tcllignemf_2_0_0` | 33 Ko | 12 tracés : métros A, B, C, D, funiculaires F1, F2 |
| `tcllignefluv` | 5 Ko | 2 tracés : NAVI1, sans `type_trace` ni `nom_version` |
| `rx_rhonexpress.rxligne_2_0_0` (`typename=sytral:rx_rhonexpress.rxligne_2_0_0`, schéma distinct) | 33 Ko | 2 tracés `RX` (Aller Part-Dieu → Saint-Exupéry, Retour), mêmes attributs que les couches TCL |

`nom_version` n'indique pas la fraîcheur d'une couche (« Semaine 09 - 2026 » pour les trams le 08/12/2026) : se fier à `last_update`. Une même ligne peut avoir un tracé nominal et un tracé de travaux : le rattachement à une course doit choisir par proximité des arrêts, pas par `type_trace`.

**Arrêts** (`typename=sytral:tcl_sytral.tclarret`, même modèle d'URL, testé le 08/12/2026 : 5,2 Mo, 9 738 points) : champs `id`, `nom`, `commune`, `insee`, `adresse`, `localise_face_a_adresse`, `desserte`, `pmr`, `ascenseur`, `escalator`, `zone`. Exemple : `{"id": 1, "nom": "24 Août", "desserte": "145:A,87:A", "pmr": true, "ascenseur": false, "escalator": false, "adresse": "9 AVENUE DU 24 AOUT 1944", "commune": "Corbas", "insee": "69273", "zone": "1"}`. 9 732 `id` sont des `stop_id` du GTFS, **à la même position** (écart médian 0,0 m, 2 arrêts à plus de 5 m, jusqu'à 498 m) : même référentiel, rien de plus que le GTFS pour la carte ni pour le rapprochement des tracés. Apports propres : commune et adresse (distinguer des arrêts homonymes), accessibilité (`pmr`, `ascenseur`, `escalator`), `desserte` (ligne et sens, `A` aller, `R` retour). Non archivée : peu changeante, sans usage dans les calculs ; option pour l'affichage de la V3 (`doc/plan-v3.md`, étape 4).

`count=<n>` limite le nombre d'entités, `propertyName=<champ1>,<champ2>` restreint les attributs ; `request=GetCapabilities` liste les couches.

| Couche (`sytral:tcl_sytral.…`) | Contenu | Entités au 02/12/2026 |
|---|---|---|
| `tcllignebus_2_0_0` | Bus (784 valeurs de `ligne`) | 1 744 |
| `tcllignetram_2_0_0` | Tramway | 18 |
| `tcllignemf_2_0_0` | Métro et funiculaire | 12 |
| `tcllignefluv` | Navette fluviale | 2 |
| `tclarret` | Arrêts (points) | 9 753 |

Les autres couches (`tclagence`, `tcldepositaire`, `tclguichet`, `tclparcrelaisst`, `tclparcrelaistr`, `tclpointrechargement`, `tclstation`) ne concernent pas les tracés.

Une entité = un tracé (variante et sens) d'une ligne, géométrie `MultiLineString`. Les quatre couches de lignes ont les mêmes attributs :

```json
{"gid": 3571, "ligne": "32", "code_ligne": "32B", "code_trace": "32B-2", "type_trace": "NOM",
 "nom_trace": "Parilly Universite Hippodrome - Mermoz - Pinel", "sens": "Retour",
 "origine": "33640", "destination": "20091",
 "nom_origine": "Parilly Univ. Hippodrome", "nom_destination": "Mermoz - Pinel",
 "famille_transport": "BUS", "couleur": "107 162 48", "couleur_hex": "#6BA230",
 "date_debut": "20190909", "date_fin": null, "code_type_ligne": "REG", "nom_type_ligne": "Régulière",
 "pmr": true, "code_tri_ligne": "  32", "nom_version": "Semaine 49 - 2026 V2",
 "last_update": "2026-12-02T01:15:00+01:00", "last_update_fme": "2026-12-02T06:07:10.227+01:00"}
```

| Champ | Remarque |
|---|---|
| `ligne` | Code de ligne commercial ; plusieurs tracés par ligne. |
| `code_ligne`, `code_trace` | Variante (`32B`) et tracé (`32B-2`). |
| `type_trace` | Bus : vide pour 880 tracés, `NOM` 740, puis `TVX`, `NOR`, `MER`, `ZI`, `EXP`, `NUI`, `MAR`, `RAH`, `AAH`, `NAV`, `SCO`, `GAR`. Signification non documentée (`NOM` = nominal et `TVX` = travaux probables). |
| `sens` | `Aller` / `Retour`. |
| `origine`, `destination` | Identifiants sous forme de texte, **pas** dans le référentiel des arrêts (voir ci-dessous) ; parfois `null`. |
| `nom_version` | Version hebdomadaire du réseau. |
| `date_debut`, `date_fin` | `AAAAMMJJ`, `date_fin` souvent `null`. |

Limites et points à vérifier :

- **Pas d'historique** : le flux ne publie que la version en vigueur (`nom_version`). Pour des dates passées, il faudrait archiver une copie, comme pour le GTFS. Le portail indique une modification le 06/12/2026 et tous les tracés portent `last_update` du 08/12/2026 : mise à jour au moins hebdomadaire. Le 08/12, `nom_version` est vide pour 888 des 1 744 tracés (« Semaine 49 - 2026 V2 » pour 699, « Semaine 49 - 2026 » pour 133) : ne pas s'en servir comme clé de version.
- **« API WS » du portail** (JSON, CSV, même jeu « Lignes de bus ») : adresse non trouvée le 08/12/2026 (`/fr/datapusher/ws/rdata/tcl_sytral.tcllignebus_2_0_0/all.json` répond « table non trouvée ») ; à relever sur la page du jeu. Le WFS suffit pour les géométries.
- **Référentiels d'arrêts** (vérifié le 02/12/2026 avec le GTFS du 01/12/2026 et une capture du flux) :
  - les 5 391 arrêts d'une capture des passages (`id`, `idtarretdestination`) sont tous des `stop_id` du GTFS et des `id` de la couche `tclarret` ; 9 752 des 9 753 arrêts de `tclarret` sont dans le GTFS ;
  - en revanche, seuls 85 des 453 identifiants `origine` / `destination` des tracés de bus sont des `stop_id` du GTFS, et aucun n'est un `parent_station`. Exemple : le tracé `32B-2` finit à `20091` « Mermoz - Pinel », alors que cet arrêt porte les `stop_id` `10185`, `10188`, `11231`, `11292` dans le GTFS. Les 85 correspondances sont probablement fortuites : ne pas joindre sur ces champs ;
  - pour rattacher une course à un tracé, filtrer sur `ligne` et `sens`, puis retenir le tracé le plus proche des coordonnées de ses arrêts (`stops.txt`). `tclarret.desserte` (ex. `80:A`) liste les lignes et sens desservis par chaque arrêt.
- **Correspondance des lignes** : vérifier `ligne` face aux codes d'exploitation du flux des passages (`3085`, `BRMC`).
- **GTFS** : `GTFS_TCL.ZIP` (version du 01/12/2026) ne contient pas de `shapes.txt` et la colonne `shape_id` de `trips.txt` est vide pour toutes les courses ; ce WFS est la seule source de tracé.

## 5. Annexes du jeu « Horaires théoriques » — SIRI Lite et NeTEx

Page : <https://data.grandlyon.com/portail/fr/jeux-de-donnees/horaires-theoriques-reseau-transports-commun-lyonnais/telechargements>. Annexes : SIRI Lite *Vehicle Monitoring*, *Estimated Timetables* et *Situation Exchange* (JSON), `NETEX_TCL.ZIP`, `OFFREDETRANSPORT_TCL.PDF`. Échantillons téléchargés depuis le portail le 02/12/2026 vers 10h15 (heure de Paris), un seul instantané par flux.

URL de Vehicle Monitoring : `https://data.grandlyon.com/siri-lite/2.0/vehicle-monitoring.json`. Authentification HTTP Basic avec les **mêmes identifiants** que les autres API (vérifié le 02/12/2026 : `200` avec, `401 Unauthorized` sans). Les URL des deux autres flux restent à relever (`estimated-timetables.json` et `situation-exchange.json` probables, non vérifiées).

Identifiants SIRI : préfixe `ActIV:` et suffixe d'origine (`:SYTRAL`, `:LOC`). Une fois ce préfixe et ce suffixe retirés, on retrouve les codes du réseau :

| Référence SIRI | Exemple | Correspondance |
|---|---|---|
| `LineRef` | `ActIV:Line::109:SYTRAL` | Code de ligne (`109`, `C20EX`, `T1`, `BRMC`, `5001`…) |
| `DatedVehicleJourneyRef` | `ActIV:VehicleJourney::109_109A-002AM_00301011:LOC` | Même format que `coursetheorique` |
| `StopPointRef`, `DestinationRef` | `ActIV:StopArea:SP:46793:SYTRAL` | `stop_id` du GTFS (597 sur 597 dans Vehicle Monitoring) |
| `VehicleRef` | `ActIV:Vehicle:Bus:3634:LOC` | Identifiant de véhicule ; `Bus` aussi pour les trams |

Les horodatages SIRI sont en **UTC** (`Z`), à la différence des champs de `tclpassagearret`.

### Vehicle Monitoring — positions des véhicules

`Siri.ServiceDelivery.VehicleMonitoringDelivery[0].VehicleActivity[]`, une entrée par véhicule en service :

```json
{"RecordedAtTime": "2026-12-02T09:15:07.8987702Z", "ValidUntilTime": "2026-12-02T09:16:07.8987702Z",
 "MonitoredVehicleJourney": {
   "LineRef": {"value": "ActIV:Line::109:SYTRAL"}, "DirectionRef": {"value": "inbound"},
   "FramedVehicleJourneyRef": {"DatedVehicleJourneyRef": "ActIV:VehicleJourney::109_109A-002AM_00301011:LOC"},
   "DestinationRef": {"value": "ActIV:StopArea:SP:43226:SYTRAL"},
   "VehicleLocation": {"Longitude": 4.868411, "Latitude": 45.82455}, "Bearing": 263,
   "Delay": "PT0S", "VehicleStatus": "IN_PROGRESS",
   "VehicleRef": {"value": "ActIV:Vehicle:Bus:3634:LOC"},
   "MonitoredCall": {"StopPointRef": {"value": "ActIV:StopArea:SP:46793:SYTRAL"}, "Order": 1,
     "AimedArrivalTime": "2026-12-02T09:20:00Z", "ActualArrivalTime": "0001-01-01T00:00:00Z",
     "ArrivalStatus": "ON_TIME", "AimedDepartureTime": "2026-12-02T09:20:00Z",
     "ActualDepartureTime": "0001-01-01T00:00:00Z", "DepartureStatus": "ON_TIME"},
   "PreviousCalls": {}, "OnwardCalls": {}}}
```

Constats sur l'instantané :

- 597 entrées, 578 véhicules distincts, 126 lignes ; chaque entrée a une course. `RecordedAtTime` s'étale sur les 4 minutes précédant la réponse.
- `Delay` (durée ISO 8601, négative en avance) : médiane +90 s, 90 % sous +335 s, de −322 s à +1 776 s ; 43 valeurs nulles.
- `VehicleStatus` : `IN_PROGRESS` 474, `AT_ORIGIN` 7, `CANCELLED` 2, absent 114. `Occupancy` : présent 38 fois (`SEATS_AVAILABLE`). `CANCELLED` ne désigne pas une course supprimée : il apparaît le plus souvent en cours de route, sur des courses qui ont roulé (36 sur 39 le 10/12/2026).
- **Véhicules en double** (repéré dans le dépôt [`Snownamida/lyon`](https://github.com/Snownamida/lyon), licence MIT, vérifié le 04/12/2026 sur l'instantané) : 18 véhicules sur 578 ont deux entrées, chacune sur une **course consécutive du même véhicule**, par exemple le bus 3634 (ligne 109) sur `109_109A-002AM_00301010` (`Delay` PT1M24S, relevé à 09:14:38) et `…00301011` (PT0S, relevé à 09:15:07). Probablement le même phénomène que les annonces incohérentes des prochains passages (course publiée sous l'identifiant d'une autre course du même véhicule). Règles de choix comparées le 04/12/2026 sur les 18 véhicules en double de l'instantané : l'**entrée la plus récente (`RecordedAtTime`) est celle de la course suivante dans 18 cas sur 18** ; `kevinbioj/gtfsrt-tcl` (`src/worker.ts`) n'a pas de règle explicite, la dernière entrée de la réponse écrase les autres (bonne course dans 12 cas sur 18 seulement) ; `Snownamida/lyon` garde le plus petit retard absolu. À confirmer sur plusieurs jours de collecte : `RecordedAtTime` ne date pas la publication d'une vague (voir plus bas), mais départage les deux entrées d'un même véhicule. Sa ponctualité (tout `Delay` non nul compte comme retard ou avance, sans tolérance) n'est pas comparable à la nôtre (±5 min).
- **Passage à la course suivante avant le terminus** (constat du 08/12/2026) : le véhicule cesse d'être publié sous sa course avant d'atteindre le terminus et réapparaît sous la course suivante. Le 08/12/2026, 2 583 des 8 297 courses suivies n'ont aucun relevé dans le rayon de 150 m du terminus ; pour 1 189 d'entre elles, le même véhicule y entre ensuite sous une autre course de la même ligne (écart entre les deux relevés : ≤ 3 min dans 563 cas, plus de 5 min dans 514). Exemple : bus 2519, course `115_115B-801AE_00301023` (vers Musée des Confluences, arrivée prévue 18:47) : dernier relevé à 18:56:40 à 497 m du poteau, republié tel quel trois minutes, puis relevé à 19:00:39 à 5 m du poteau sous `…00301024`. Exploité par l'arrivée par relais (README, section Calculs).
- **Trams absents du flux à l'approche du terminus** (constat du 29/12/2026, sur les 17 et 18/12) : position rafraîchie une fois par minute, dernier relevé souvent à 150-500 m du terminus, puis plus rien pendant 6 à 10 min, jusqu'à la course suivante de la rame. Un relevé dans le rayon de 150 m, ou un relais dans les 5 min, ne datait que 48 à 55 % des arrivées de T2, 44 à 47 % de T1, 20 % de T5 à Grange Blanche ; 86 à 99 % en complétant les derniers mètres (`approach_arrival`). Reste sans solution : T6 (point suivant) et RX vers l'aéroport (dernier relevé à 17 km).
- **T6 perdu à Roger Planchon** (constat du 29/12/2026, sur les 17 et 18/12) : les rames quittent le flux des positions près de cet arrêt, dans les deux sens. Vers Debourg, 162 courses sur 170 ont leur dernier relevé à moins de 400 m, au 2e arrêt sur 24, et la rame ne revient qu'au départ de sa course suivante, à Debourg ; vers La Doua, le dernier relevé est à 400 m avant l'arrêt en médiane, environ 4 min avant le terminus. Le flux des passages n'a pas non plus d'estimation à l'arrivée à Debourg : 11 % des arrivées y sont connues du 22 au 28/12, contre 97 % à La Doua (estimées pour la plupart). L'heure de réapparition n'est pas une arrivée : elle n'est pas utilisée.
- **Pertes simultanées de véhicules** (constat du 29/12/2026) : le 17/12 à 18:28 et le 18/12 à 17:21, tous les bus de la 220 et la plupart de ceux d'une quinzaine d'autres lignes (surtout des cars) disparaissent du flux au même instant, en pleine course. Leur arrivée ne peut pas être mesurée.
- **Demi-tour avant le terminus** (constat du 08/12/2026) : un véhicule en retard passe en route à la course suivante en sens inverse, sans aller au terminus. Bus 2522 (115) : `…00801019` vers Musée des Confluences avec 16 à 19 min de retard (`Delay`), immobile vers Gare d'Oullins (à 2 km du musée) de 18:42 à 18:46, retard remis à `PT0S`, puis `…00801020` vers Irigny dès 18:47, `MonitoredCall` à l'arrêt 6 sur 25. Bus 2012 (C13) : `…01401011` vers Grange Blanche, arrêté à 520 m du terminus, puis `…01401013` dès l'arrêt 3. Le flux des passages continue d'annoncer les arrêts non desservis (`E` « 18:56 » à Musée des Confluences pour `…020`). Le 08/12/2026, 288 courses concernées ; un changement de course dans le même sens est en revanche une erreur d'étiquette (rames 935, 930 et 830 du T2 sur trois courses consécutives). Exploité par le trajet modifié (README, section Calculs).
- **115 : pas de positions à l'approche de Bellecour** (constaté les 04, 08 et 14/12/2026) : aucune course vers Bellecour A. Poncet n'a de relevé dans le rayon du terminus (0 arrivée mesurée sur 73 le 14/12, positions à 30 s) ; le flux des passages n'y donne aussi que l'horaire théorique sur les derniers arrêts (README, « Repli jusqu'à 20 min pour l'arrivée »). Dans l'autre sens, 62 départs de Bellecour mesurés sur 72 ; 8 des 10 autres courses n'apparaissent dans le flux qu'entre 2,5 et 7,6 km après Bellecour. Exemple : course `115_115B-001A@_01001011` (départ prévu 12:42), bus 2731 absent du flux jusqu'à 13:01:30, alors à 4,4 km, et seulement `T` au premier arrêt dans le flux des passages : départ ni mesuré ni estimé, arrivée mesurée.
- **Inutilisables** : `ActualArrivalTime` / `ActualDepartureTime` jamais renseignés (`0001-01-01T00:00:00Z`), `ArrivalStatus` toujours `ON_TIME`, `PreviousCalls` / `OnwardCalls` vides.
- **Couverture partielle** : présentes des lignes numérotées de 31 à 144, `C1`, `C2`, `C5`, `C6`, `C8` à `C27`, `T1` à `T7`, `RX`, des cars (`2002`, `5001`, `6025`…) ; absents le métro et les funiculaires, ainsi que des cars (`128`, `149`, `230`, `232`, `248`, `C200`, `C201`…). Il n'y a pas de ligne `C3`, `C4`, `C7` ni `C11` dans le GTFS : la liaison Gare Saint-Paul - Laurent Bonnevay est la `TB11`, présente dans le flux.
- **Refus passagers (HTTP 401)** avec des identifiants valides : un seul le 05/12/2026 à 00:36 UTC et le 08/12/2026 à 08:32 UTC (après des erreurs réseau), 19 de suite toutes les 30 s le 15/12/2026 de 00:10 à 00:19 UTC, sans refus du flux des passages au même moment. La collecte les tolère 30 min (README, « Collecte »).

**Rythme de publication** (d'après l'application Lyon Pocket, dépôt [`solal3105/alerte-tcl`](https://github.com/solal3105/alerte-tcl), `cloudflare-worker/worker.js`, observations d'octobre 2026, à vérifier sur notre collecte) : les positions arrivent chez Grand Lyon **par vagues, environ toutes les 30 s**, à des instants irréguliers ; la position la plus récente d'une vague a déjà 0 à 25 s, une position a toujours au moins 45 s de retard. `RecordedAtTime` ne dit donc pas quand la vague a été publiée (critère de choix entre deux entrées d'un même véhicule à valider avec prudence). Notre collecte d'essai, toutes les 60 s, capte environ une vague sur deux.

**Charge** : Grand Lyon s'est plaint en octobre 2026 de la charge créée par cette application (appels de chaque utilisateur, sans cache). Notre collecte vient d'un seul serveur (~7 Mo de passages toutes les 2 min, alertes, positions toutes les 60 s) ; ne pas descendre sous ~30 s.

Intérêt : en collectant ce flux toutes les 30 à 60 s, la position d'un véhicule près d'un arrêt daterait son passage (mesure, et non estimation `E`). `Delay` donne en plus le retard calculé par l'exploitant.

### Estimated Timetables — prochains passages

`EstimatedTimetableDelivery[0].EstimatedJourneyVersionFrame[].EstimatedVehicleJourney[]` : 1 424 courses (toutes `Monitored`, aucune annulée), 26 570 passages `EstimatedCall` (`StopPointRef`, `Order`, `AimedArrivalTime`, `AimedDepartureTime`, `Cancellation`). `ExpectedArrivalTime` n'est présent que pour 46 % des passages, `ExpectedDepartureTime` pour 4 %. Aucun `VehicleRef`. Probablement la même information que `tclpassagearret` (comparaison à faire sur un même instant).

**Déviations : rien.** Relevé du 22/12/2026, 11:10, 115 déviée (alertes « Déviée deux sens », « Arrêt La Saulaie reporté ») : les 18 courses de la 115 annoncent les arrêts du GTFS, arrêts reportés compris, aucun arrêt ajouté, `Cancellation` = `false` sur les 26 681 passages du réseau. Les `EstimatedCall` d'une course ne sont pas triés par `Order` (ordre lexicographique : 1, 10, 11…, 2, 20…).

### Situation Exchange

Perturbations au format SIRI, mêmes informations que `tclalertetrafic_2` (relevé du 02/12/2026, 512 `PtSituationElement`) : période (`ValidityPeriod`), titre seul dans `Description` (« Déviée deux sens - »), ligne (`AffectedLine/LineRef`, `ActIV:Line::115:SYTRAL`), identifiant stable `SituationNumber`. **Aucun lieu** : `StopPoints` vide dans les 512 perturbations ; une déviation ne peut pas être située par ce flux.

### NeTEx — `NETEX_TCL.ZIP`

805 fichiers XML (1,47 Go décompressés) : 800 `line_<code>.xml` (un par ligne : `Route`, `ServiceJourneyPattern`, `ServiceJourney` et horaires de passage), `stop.xml`, `network.xml`, `resource.xml`, `fare.xml`, `poi.xml`.

- `stop.xml` : 9 753 `Quay` avec coordonnées (`Centroid/Location`) et adresse, mêmes identifiants que les `stop_id` du GTFS et la couche `tclarret`.
- **Aucune géométrie de parcours** : ni `LineString`, ni `ServiceLink`, ni `RouteLink` dans toute l'archive. Le NeTEx n'apporte pas de tracé ; le WFS (section 4) reste la seule source.

## 6. bus-tracker.fr (source tierce) : GTFS enrichi, GTFS-RT, historique

**Non utilisé** (décision du 08/12/2026) : les tracés de la V4 viennent du seul WFS Grand Lyon (section 4) ; cette section reste pour mémoire, et comme repère de qualité d’un tracé calculé course par course.

`https://gtfs.bus-tracker.fr/tcl.zip`, sans authentification, utilisé par le projet [`kevinbioj/gtfsrt-tcl`](https://github.com/kevinbioj/gtfsrt-tcl) (GTFS-RT TCL construit à partir des flux SIRI Lite). Examiné le 02/12/2026 (39,6 Mo) :

- même contenu que le GTFS officiel pour les courses : 170 312 `trip_id` identiques, `feed_info.txt` 01/12/2026 → 31/03/2027 ;
- en plus : `shapes.txt` (41 Mo, `shape_id` renseigné pour toutes les courses) et `attributions.txt` (« OpenStreetMap contributors » : tracés calculés sur OpenStreetMap, licence ODbL) ;
- pas d’historique : il suit la version courante du GTFS officiel. Revérifié le 08/12/2026 : version du 07/12/2026 au 06/04/2027 générée le 08/12 à 05:27 (moins d’un jour après la version officielle), 159 495 courses comme la version officielle du 07/12, `shape_id` renseigné partout ;
- **qualité des tracés** (08/12/2026, un tracé par variante des lignes T1, T4, C1, C13, 38, 86, 115, soit 40 tracés et 894 arrêts) : distance d’un arrêt à son tracé médiane 2 à 4 m, P95 4 à 15 m, 2 arrêts seulement au-delà de 50 m (70 m sur T1 et T4) ; arrêts toujours dans l’ordre le long du tracé (projection en avançant, boucles comprises) ; 100 à 370 points par tracé. Le découpage par arrêt du plan V4 est donc réaliste.

Source non officielle, non utilisée (décision du 08/12/2026).

**Flux GTFS-RT public** (vérifié le 02/12/2026, sans authentification, protobuf) : `https://gtfs.bus-tracker.fr/gtfs-rt/tcl/` (complet, ~512 Ko), `…/vehicle-positions` (~75 Ko), `…/trip-updates` (~344 Ko). Produit par `gtfsrt-tcl` à partir des flux SIRI Lite, lu par l’application [`kevinbioj/bus-tracker-2`](https://github.com/kevinbioj/bus-tracker-2) (bus-tracker.fr, licence **GPL-3.0** : s’en inspirer sans reprendre de code, sinon le projet devrait passer sous la même licence). **Non retenu comme source** : il dérive des flux SIRI Lite que nous lisons déjà et une partie de ses positions est extrapolée. bus-tracker.fr distingue trois niveaux de position : **réelle** (GPS ou odomètre transmis par l’opérateur, Vehicle Monitoring), **estimée** (heures temps réel et tracé), **théorique** (horaire seul) — mêmes catégories que nos courses estimées et « Sans temps réel ».

**Historique** (option « réseaux avec historique » du site ; schéma `apps/server/src/core/database/schema.ts`, migration `0022_register_activities.sql`) : seulement des **périodes d’activité véhicule × ligne** (table `line_activity` : véhicule, ligne, date de service, début, dernière observation ; une période est prolongée si le véhicule a été vu moins de 90 min avant). Ni positions, ni courses, ni horaires, ni retards : rien pour reconstituer une ponctualité passée (novembre 2026 compris). Base privée, visible seulement sur le site (ex. ligne C8 le 02/12/2026 : 14 véhicules, n° de parc et modèle, plages horaires).

## Écarts avec le code

Constatés le 01/12/2026 sur les échantillons ci-dessus.

Corrigés :

1. **`delaipassage` était traité comme un retard.** Le retard au départ est désormais `heurepassage` (dernière estimation fraîche au premier arrêt) moins le départ GTFS ; `median_delay_sec`, `p90_delay_sec` et `on_time_ratio` portent sur ces retards au départ. `delaipassage` ne sert plus qu'à reconnaître un passage exploitable (`parse_waiting_time`).
2. **`type` n'était pas exploité** : les passages `T` sont écartés du calcul du retard au départ.
3. **Alertes non paginées** : `load_alerts()` suit les pages de 1 000 alertes.
4. **Gravité** : le résumé retient `most_severe_level`, la valeur `niveauseverite` la plus basse.
5. **Codes de ligne des alertes** : `alert_line_ids()` combine `ligne_cli`, `ligne_com` et `listeobjet` (uniquement pour `typeobjet` = `line`).
6. **Champs véhicule** recherchés à tort : supprimés, `vehicle_label` contient l'identifiant de course.

Restent à vérifier :

- ~~**Stabilité de `n`**~~ : tranché le 04/12/2026, `n` n'est **pas** stable (voir le tableau des champs). Le pipeline identifie désormais une alerte par `alert_key` (ligne commerciale et d'exploitation, type d'objet, titre, début), unique dans chacun des 82 relevés du 02/12/2026 et stable quand TCL modifie la fin ou le message (voir README, « Alertes trafic »).
Vérifiés le 01/12/2026 (voir plus haut) : `type` = `T` est théorique ; la disparition d'un passage ne date pas son passage réel. L'arrivée est désormais estimée par la dernière annonce `E` près du terminus (voir README, « Calculs ») ; `make diagnose` suit ces indicateurs.
