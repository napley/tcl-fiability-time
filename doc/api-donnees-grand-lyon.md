# Sources de données OpenData Grand Lyon

Ce document décrit le format réel des trois sources utilisées par le projet, à partir d'échantillons récupérés le 01/12/2026 vers 15h54 (heure de Paris). Les extraits sont tronqués ; les données sont publiques (licence ouverte de la Métropole de Lyon, source : data.grandlyon.com / SYTRAL Mobilités).

Toutes les API exigent une authentification HTTP Basic (`GRANDLYON_API_USERNAME` / `GRANDLYON_API_PASSWORD`) ; sans identifiants, elles répondent `401 {"detail":"Informations d'authentification non fournies."}`.

| Source | Jeu de données | Utilisé par |
|---|---|---|
| Prochains passages temps réel | `tcl_sytral.tclpassagearret` | `scripts/collect_tcl_passages.py`, `scripts/aggregate_tcl_passages.py` |
| Alertes trafic | `tcl_sytral.tclalertetrafic_2` | `scripts/alerts_loader.py` |
| Horaires théoriques (GTFS) | `tcl_sytral.tcltheorique/GTFS_TCL.ZIP` | `scripts/gtfs_loader.py` |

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

Une ligne = un passage prévu d'une course à **un** arrêt. Une même course apparaît donc une fois par arrêt restant à desservir. Un instantané complet compte ~7 000 à 8 000 lignes ; la collecte utilise `maxfeatures=100000` pour tout récupérer en une page.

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

### Champs

| Champ | Type | Exemple | Signification |
|---|---|---|---|
| `n` | entier | `3` | Identifiant de l'alerte. Stabilité entre deux appels non vérifiée. |
| `type` | texte | `Perturbation`, `Information`, `Information ligne` | Catégorie. |
| `typeseverite` | texte | `SIGNIFICANT_DELAYS`, `OTHER_EFFECT` | Effet, au sens GTFS-RT. |
| `niveauseverite` | entier | `20`, `30`, `40` | Niveau de gravité : **plus la valeur est basse, plus c'est grave**. |
| `cause` | texte | `travaux`, `manifestation`, `événement`, `stationnement gênant` | Cause en clair. |
| `debut`, `fin` | `AAAA-MM-JJ HH:MM:SS` | `2026-11-30 21:20:00` | Période, heure locale de Paris. `2100-01-02 02:30:00` = sans fin. |
| `mode` | texte | `Bus`, `Tramway`, `Métro`, `Navette maritime/fluviale` | Mode de transport. |
| `ligne_cli` | texte | `212`, `NAVI1` | Code de ligne **commercial** (affiché aux voyageurs). |
| `ligne_com` | texte | `3081`, `7601` | Code de ligne **d'exploitation**. Diffère de `ligne_cli` pour certains cars et la navette fluviale. |
| `typeobjet` | texte | `line`, `stop_point` | Nature de l'objet visé. |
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

- **Stabilité de `n`**, clé primaire de `service_alerts` : comparer deux appels successifs.
Vérifiés le 01/12/2026 (voir plus haut) : `type` = `T` est théorique ; la disparition d'un passage ne date pas son passage réel. L'arrivée est désormais estimée par la dernière annonce `E` près du terminus (voir README, « Calculs ») ; `make diagnose` suit ces indicateurs.
