# Plan de la V2 — départ et arrivée mesurés par la position des véhicules

Ce plan se suit étape par étape. Chaque étape est **petite, testable et commitable seule** ; ne passez à la suivante que lorsque ses critères d’acceptation sont remplis. Les décisions de calcul et d’affichage ont été validées le 08/12/2026.

## 0. Avant de commencer

**À lire d’abord** : [`AGENTS.md`](../../AGENTS.md), puis dans [`README.md`](../../README.md) les sections « Calculs », « Positions des véhicules (collecte d’essai) », « Agrégation et import », « Base de données », « Frontend » et `make compare-positions` ; dans [`ROADMAP.md`](historique-roadmap.md), la section « V2 » et l’étape 3 des prochaines étapes (constats du 08/12/2026).

**Vérification à la fin de chaque étape** :

```bash
make test
make frontend-check        # dès qu’une étape touche le frontend
```

**Règles** :

- Code commenté, messages, documentation et commits en **français** ; README mis à jour dans le même commit que le code.
- Tests au **format réel** des deux flux (passages : `doc/api-donnees-grand-lyon.md` ; positions : section 5, et `tests/test_compare_positions.py`), sans lire `data/`, `TCL_VEHICLES_DIR` ni le vrai `.env`.
- **Identifiants de course** : décoder `_x0040_` en `@` avec `normalize_gtfs_trip_id` dans les deux flux ; rapprochement GTFS par `trip_id` exact uniquement.
- **Jour** : `DataFrameRef` du flux des véhicules donne le **jour du calendrier GTFS** ; la date de service d’une fiche est la date civile du départ prévu (`service_date_for_departure`).
- Ne jamais dater un passage par sa disparition du flux, ni utiliser un passage `T` comme mesure.

## 1. Objectif et périmètre

**Constat** (ROADMAP, étape 3) : au premier arrêt, l’estimation `E` reprend l’horaire prévu jusqu’au départ ; le départ réel est 2 à 3 min plus tard en médiane (T1, T2, 115, C13), avec une grande dispersion d’une course à l’autre. Au terminus, `E` et les positions concordent. Conséquences en V1 : écart au départ sous-estimé, écart de durée gonflé d’autant.

**Objectif** : pour chaque course suivie par le flux des véhicules, **mesurer** le départ et l’arrivée par les positions GPS, et garder l’estimation `E` pour les autres. Chaque valeur indique sa **source** (`mesure` ou `estimation`).

**Effets attendus** :

- écart au départ et durée corrigés sur les lignes du flux des véhicules (trams, lignes C, bus) ;
- arrivées mesurées là où le flux n’a pas d’estimation au terminus (115, C13) : davantage de courses « suivies », couleurs plus souvent disponibles ;
- aucune ligne absente du flux des véhicules (métro, funiculaires, C1, lignes 1 à 30…) n’est modifiée.

**Hors périmètre** : passages mesurés aux arrêts intermédiaires (V3), carte (V4), affichage en direct, collecte à 30 s.

## 2. Ce qui existe déjà

| Élément | Où | Rôle |
|---|---|---|
| Collecte des positions | `scripts/collect_vehicle_positions.py`, `TCL_VEHICLES_DIR` | instantanés `.vm.json.xz`, archives `.vm.tar.xz` |
| Datation GPS | `scripts/compare_positions.py` | `gps_departure`, `gps_arrival`, `gps_passage`, `vehicle_positions`, `iter_vehicle_documents`, `distance_m` |
| Coordonnées des arrêts | `scripts/gtfs_loader.py` | `stops[stop_id]["stop_lat" / "stop_lon"]` |
| Fiches de courses | `scripts/aggregation/journeys.py` | `aggregate_trip_journeys` : départ, arrivée et durée estimés |
| Statistiques horaires | `scripts/aggregation/hourly.py` | médianes et « courses suivies » calculées à partir des fiches |
| Pipeline par date de service | `scripts/aggregation/pipeline.py` | `flush_service_date` : agrégation puis import d’une date close |
| Migrations | `scripts/import_to_db.py` | `ensure_schema`, `pending_schema_migrations` |

## 3. Décisions de calcul

1. **Départ mesuré** : sortie d’un rayon de **250 m** autour du premier arrêt, datée au milieu des deux relevés qui l’encadrent (au plus 3 min d’écart). Le véhicule doit avoir été vu **dans** le rayon avant d’en sortir : sinon, pas de mesure. La traversée du rayon ajoute environ 30 s : valeur **gardée telle quelle et documentée** dans le README (décision du 08/12/2026), du même ordre que la précision des relevés.
2. **Arrivée mesurée** : entrée dans un rayon de **150 m** autour du terminus, même datation.
3. **Garde-fous** (un même véhicule apparaît parfois sous la course suivante, voir `doc/api-donnees-grand-lyon.md`, section 5), validés le 08/12/2026 :
   - retard au départ mesuré entre −5 min et +90 min, à l’arrivée entre −20 min et +120 min ;
   - départ mesuré antérieur à l’arrivée mesurée ;
   - hors de ces bornes, la mesure est écartée (on garde `E`) et comptée dans le résumé du pipeline.
4. **Choix par extrémité** : départ mesuré s’il existe, sinon estimé ; idem pour l’arrivée. Mélanger un départ mesuré et une arrivée estimée **au terminus** est acceptable (concordance −0,1 à +0,5 min) ; avec une arrivée estimée par repli avant le terminus, la durée garde la source `estimation`.
5. **Durée** : `durée prévue + retard à l’arrivée − retard au départ`, comme aujourd’hui, avec les valeurs retenues.
6. **Annonces incohérentes** (`is_suspect`) : la règle actuelle (avance de plus de 20 min) ne s’applique qu’aux estimations. Une course dont les deux extrémités sont mesurées n’est plus suspecte : la position ne dépend pas de l’annonce.
7. **Conserver l’estimation** à côté de la mesure (`start_delay_estimate_sec`, `end_delay_estimate_sec`) : suivi du biais dans le temps sans relancer `make compare-positions`.

## 4. Étapes

### Étape 1 — Module de mesure

Créer `scripts/aggregation/positions.py` en y déplaçant depuis `scripts/compare_positions.py` : `distance_m`, `gps_departure`, `gps_arrival`, `gps_passage`, `vehicle_positions`, `iter_vehicle_documents` (la commande de comparaison les importe ensuite de là). Ajouter :

```python
def measured_endpoints(track, stops, coordinates, calendar_day) -> dict:
    """{"start_delay_sec", "end_delay_sec"} mesurés (None si non datable ou hors garde-fous)."""
```

**Acceptation** : tests de `measured_endpoints` (départ et arrivée datés ; véhicule vu hors du rayon ; relevés espacés de plus de 3 min ; chacun des garde-fous) ; `tests/test_compare_positions.py` passe toujours ; `make compare-positions` donne les mêmes chiffres sur le 04/12.

### Étape 2 — Lecture des positions par date de service

Dans le pipeline, pour une date de service D : lire les positions des jours UTC D−1 à D+1 (archives et fichiers du jour), garder celles dont le jour du calendrier GTFS donne une date de service D, regrouper par course. Option `--vehicles-dir` (défaut `vehicles_dir()`) ; dossier absent ou vide : avertissement, aucune mesure, rien d’autre ne change. Ajouter `--vehicles-dir @VEHICLES_DIR@` à `deployment/tcl-aggregate.service` (substitution dans `install.sh`).

**Mémoire** : une journée complète compte environ 860 000 positions (600 véhicules, 1 440 relevés). Ne garder que les courses de la date traitée, et des tuples `(heure, lat, lon)` ; mesurer le pic sur une vraie journée avant de valider l’étape.

**Acceptation** : test sur un dossier temporaire avec une archive `.vm.tar.xz`, une ancienne `.vm.tar` et des fichiers du jour (course après minuit comprise) ; test du dossier absent ; durée et mémoire d’une journée réelle notées dans le README.

### Étape 3 — Fiches hybrides

`aggregate_trip_journeys(passages, gtfs, measured=None)` : `measured` associe `(trip_id, date de service)` aux mesures de l’étape 1. Nouveaux champs : `start_delay_source`, `end_delay_source` (`mesure`, `estimation` ou `None`), `start_delay_estimate_sec`, `end_delay_estimate_sec`. Une course **prévue mais absente du flux des passages** et présente dans les positions devient observée (`is_observed` vrai) avec ses mesures. `aggregate_by_hour` n’a rien à changer : il lit les champs retenus.

**Acceptation** : tests au format réel : course mesurée aux deux extrémités ; départ mesuré et arrivée estimée ; aucune mesure (fiche identique à la V1, champ par champ) ; mesure hors garde-fous écartée ; course vue seulement dans les positions ; règle `is_suspect` (point 6).

### Étape 4 — Schéma et import

Migration de `trip_journeys` :

```sql
ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS start_delay_source TEXT CHECK (start_delay_source IN ('mesure', 'estimation')),
    ADD COLUMN IF NOT EXISTS end_delay_source TEXT CHECK (end_delay_source IN ('mesure', 'estimation')),
    ADD COLUMN IF NOT EXISTS start_delay_estimate_sec INTEGER,
    ADD COLUMN IF NOT EXISTS end_delay_estimate_sec INTEGER;
```

Même définition dans `postgres/init.sql`, migration dans `pending_schema_migrations`, colonnes ajoutées à l’import. Les fiches déjà en base gardent des sources `NULL` (= estimation, calcul V1) jusqu’au recalcul.

**Acceptation** : tests de migration (schéma ancien → nouveau, puis rien à faire) et d’import des nouvelles colonnes ; `make db-migrate` sur une base locale.

### Étape 5 — Frontend

- `/api/trips` renvoie les sources ; types dans `frontend/src/types.ts`.
- Tableau des courses : écart mesuré suivi d’un pictogramme **◉**, « mesuré par GPS » au survol ; rien pour l’écart estimé (décision du 08/12/2026) ; légende des états mise à jour.
- `TripDetail` : « Départ mesuré par GPS » / « Départ estimé (flux temps réel) », et de même pour l’arrivée.
- « Comment lire ces chiffres » : un point sur les mesures GPS et le biais des départs estimés.

**Acceptation** : `make frontend-check` ; contrôle visuel d’une course mesurée, d’une course estimée et d’une course mixte, sur ordinateur et sur mobile.

### Étape 6 — Documentation, déploiement et recalcul

- README : sections « Calculs » (source des retards, règles du point 3), « Positions des véhicules » (la collecte n’est plus un essai), « Base de données » (nouvelles colonnes) ; `AGENTS.md` : réviser le piège « Aucun identifiant de véhicule » ; ROADMAP : V2 étapes 3 et 4.
- Serveur : `make update`, puis recalcul des dates depuis le **04/12/2026** (début de la collecte des positions) avec `make pipeline` ; contrôle par `make compare-positions` et `make diagnose`.

**Acceptation** : sur une journée recalculée, la médiane de l’écart au départ des lignes mesurées n’est plus nulle et la part de courses « suivies » de la 115 et de la C13 augmente ; aucune ligne hors du flux des véhicules ne change (comparaison avant / après par requête SQL).

## 4 bis. Compléments du 09/12/2026

Constatés sur le 08/12/2026, faits et documentés dans le README (« Calculs ») :

- **Arrivée par relais** : le flux des véhicules passe parfois à la course suivante avant que le véhicule atteigne le rayon du terminus. Si la trace d’une course n’y entre jamais, l’arrivée se date sur les relevés du même véhicule (`VehicleRef`) sous une autre course de la même ligne, dans les 30 min (`relayed_arrival`).
- **Écart de 5 min** entre relevés pour dater une arrivée (`MAX_ARRIVAL_GAP`), 3 min pour le départ et `compare_positions` : erreur au plus de la moitié de l’écart (simulation : P90 120 s entre 4 et 5 min).
- **Trajet modifié** : demi-tour avant le terminus et départ en cours de route (`detect_turns` : même véhicule, même ligne, sens inverse, au plus 2 min et 300 m entre les relevés, à plus de 500 m des terminus). Départ et arrivée mesurés aux arrêts desservis, sans reprendre l’estimation d’un arrêt non desservi ; colonnes `route_modified`, `served_start_offset_sec` ; la course compte dans les statistiques, sa durée est celle de la partie desservie ; marque ↺ dans le frontend.
- Bilan du 08/12/2026 : arrivées mesurées 5 588 → 6 369 sur 8 297 courses suivies, 128 départs mesurés en plus, 288 trajets modifiés, aucun départ perdu. À valider sur une journée normale (ROADMAP, étape 10).

## 5. Points ouverts

- Rythme des positions : 60 s donne ±30 s ; passer à 30 s doublerait la précision (et le volume, environ 10 Mo par jour en archive). Passé à 30 s le 09/12/2026 (ROADMAP, étape 10) : la datation des arrivées (jusqu’à 5 min entre relevés), les relais et la détection des demi-tours (2 min) en dépendent.
- Lignes partiellement suivies (une partie des véhicules seulement) : la source par course suffit-elle, ou faut-il l’indiquer au niveau du créneau ?
- Courses supprimées (`VehicleStatus` = `CANCELLED`) : relèvent de la V3, point « Courses supprimées ».
