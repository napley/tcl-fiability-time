# V3 — plan d'exécution (détail d'une course arrêt par arrêt)

> **Pour l'agent qui exécute** : suivre les tâches dans l'ordre, cases `- [ ]` à cocher. Conception, définitions et décisions : [`plan-v3.md`](plan-v3.md), à lire d'abord (§ 1, 2, 6). En cas de conflit, `plan-v3.md` l'emporte.

**Objectif** : en cliquant une course, voir ses arrêts dans l'ordre avec l'horaire prévu, le retard à chaque arrêt et la dérive de chaque tronçon.

**Architecture** : l'agrégation calcule pour chaque course une liste `stop_delays` (une seule source : GPS interpolé, sinon dernière estimation `E` fraîche par arrêt) ; l'import l'écrit dans `trip_stop_delays` (tableaux alignés sur les arrêts) et remplit `stops` depuis le GTFS ; une route `/api/trips/stops` déplie la course et calcule les dérives ; le panneau affiche la vue d'une course.

**Pile** : Python 3.10+ (`unittest`, `psycopg` 3, absent en local : tests avec des faux), PostgreSQL 16, Next.js / TypeScript, tests TypeScript `node --test` (`npm test` dans `frontend/`).

**Deux livraisons** : **A** (tâches 1 à 4) se déploie seule et se recalcule depuis le 04/12/2026 ; rien de visible sur le site. **B** (tâches 5 à 7) affiche les données déjà en base.

## Contraintes globales

- Les fiches de courses (`trip_journeys`), la grille et ses couleurs restent **identiques** : la V3 ajoute des données. Un test compare les fiches avec et sans calcul par arrêt.
- Une seule source par course, jamais de mélange (`plan-v3.md`, décision 1) ; un retard inconnu reste `None`/`NULL`, jamais 0 ; rang d'un arrêt par `stop_position`, jamais `index()` (boucles).
- Horaires depuis le minuit du **jour du calendrier GTFS** de la course (au-delà de 86 400 s la nuit), jamais la date civile du passage.
- Passage GPS interpolé : seuil `STOP_APPROACH_M = 30` m avant l'arrêt, relevés encadrants à `MAX_GAP` (3 min) au plus, garde-fou `MEASURED_END_DELAY_RANGE` (−20 à +120 min).
- Estimation par arrêt : mêmes filtres que `endpoint_estimate` (passage `T` écarté, observation entre `ENDPOINT_ESTIMATE_MAX_LEAD` avant et `ENDPOINT_ESTIMATE_MAX_LAG` après le passage annoncé), la plus récente par rang.
- Rétention : tout garder. Pas de WFS des arrêts.
- Seuils de dérive : `< −60 s` bleu, `≤ 60 s` vert, `≤ 180 s` orange, au-delà rouge.
- Rien ne tourne en local : vérifier par `make test` et, dès qu'une tâche touche `frontend/`, `npx tsc --noEmit`, `npx eslint src` et `npm test` dans `frontend/` (pas de Docker, pas de serveur, pas de base). README, CHANGELOG (une ligne datée par changement visible ou de calcul) et ROADMAP dans le même commit que le code (`AGENTS.md`). Tests au format réel, sans lire `data/` ni le `.env`.

## Points d'attention pour la relecture

- **Bus arrêté juste avant le poteau** (relevés immobiles à 5–10 m avant l'arrêt, puis redépart) : daté à son arrivée, pas à son redépart (test tâche 1).
- **Boucle** qui repasse au même arrêt (premier et dernier arrêt identiques, ou arrêt intermédiaire desservi deux fois) : chaque rang a son propre passage (tests tâches 1 et 2).
- **Trajet modifié** (demi-tour avant le terminus) : arrêts au-delà du dernier desservi à `None`, jamais datés par un relevé de la course suivante (test tâche 2).
- **Course de nuit** (départ 24:50) : retards calculés sur le jour du calendrier GTFS (test tâche 1).
- **Recalcul d'une date ou d'une ligne** : les lignes de `trip_stop_delays` sont remplacées comme celles de `trip_journeys`, sans doublon ni reste (test tâche 3).

---

## Livraison A — calcul et base

### Tâche 1 : passages aux arrêts d'une course

**Fichiers** : modifier `scripts/aggregation/positions.py`, `scripts/aggregation/journeys.py` ; tests dans `tests/test_compare_positions.py` (classe `StopPassageTests`) et `tests/test_measured_journeys.py` (classe `StopEstimateTests`).

**Interfaces** (produites) :
- `positions.STOP_APPROACH_M = 30`
- `positions.measured_stop_delays(track: list[tuple[datetime, Point]], stops: tuple[tuple[str, ...], list[int], list[int]], coordinates: dict[str, Point], calendar_day: date) -> list[int | None]` : un élément par arrêt de `stops`, retard d'arrivée interpolé (`plan-v3.md`, décision 2) aux arrêts **intermédiaires** ; premier et dernier éléments toujours `None` (ils viennent de la fiche, tâche 2). S'appuie sur `locate_track` (abscisse = début du segment + fraction × longueur).
- `journeys.stop_position(stops, stop_id, passage_seconds) -> int | None` : `_stop_position` rendu public (renommer les appels existants).
- `journeys.stop_delay_estimate(passage: dict, passage_time: datetime, schedule: dict, stops, calendar_date: date | None = None) -> tuple[int, int, datetime] | None` : (rang, retard en s = heure − horaire d'arrivée prévu de l'arrêt, ou de départ au premier arrêt, heure d'observation), mêmes filtres que `endpoint_estimate`, sans les fenêtres de départ et d'arrivée.

- [x] **Étape 1 : tests qui échouent**, relevés à 30 s au format de `track_points`, arrêts réels (coordonnées d'arrêts TCL voisins de 300 à 500 m) :
  - `test_intermediate_stop_interpolated_between_bracketing_records` : relevés à 60 m avant et 40 m après le seuil → heure interpolée au prorata, retard exact à la seconde.
  - `test_bus_waiting_just_before_the_pole_is_dated_on_arrival` : trois relevés immobiles 8 m avant l'arrêt puis redépart → heure du premier relevé immobile (ou de l'interpolation qui y mène), pas celle du redépart.
  - `test_gap_longer_than_three_minutes_leaves_stop_undated` → `None`.
  - `test_stop_without_coordinates_is_undated` → `None` à son rang, les autres datés.
  - `test_loop_line_dates_each_visit_of_the_same_stop` : arrêt présent aux rangs 1 et 5 → deux heures différentes.
  - `test_endpoints_are_left_to_the_journey` : premier et dernier éléments `None`.
  - `test_night_trip_uses_gtfs_calendar_day` : départ 24:50, relevés le lendemain civil → retards de quelques minutes, pas de −24 h.
  - `test_delay_out_of_range_is_dropped` : +130 min → `None`.
  - `StopEstimateTests` : arrêt intermédiaire (retard sur l'arrivée prévue), premier arrêt (retard sur le départ prévu), passage `T` écarté, observation périmée écartée, arrêt inconnu de la course → `None`.
- [x] **Étape 2** : implémenter ; `make test` passe (aucun test existant modifié hors renommage de `_stop_position`).
- [x] **Étape 3 : commit** `feat(calculs): passages aux arrêts d'une course, GPS interpolé et estimations`.

### Tâche 2 : retards par arrêt dans les fiches

**Fichiers** : modifier `scripts/aggregation/positions.py` (`measure_service_date`), `scripts/aggregation/journeys.py` (`aggregate_trip_journeys`, `apply_measured_endpoints` ou nouvelle `attach_stop_delays`), `scripts/aggregation/pipeline.py` (ligne de résumé) ; tests dans `tests/test_measured_journeys.py`.

**Interfaces** :
- `measure_service_date` : pour chaque course suivie, `result["stop_delays"]` = `measured_stop_delays` sur **toute** la liste d'arrêts, éléments hors de la partie desservie (`served_stops`) forcés à `None` ; la course reste dans `measured` si au moins un arrêt est daté, même sans extrémité mesurée. Calculé avant la libération de `vehicle_tracks` (déjà le cas : `measure_service_date` est appelé avant `del vehicle_tracks`).
- `aggregate_trip_journeys` : garde par course la dernière estimation fraîche **par rang** (`stop_delay_estimate`), une seule valeur par rang (pas toutes les observations).
- Champ `stop_delays` de chaque fiche : `{"source": "mesure" | "estimation", "stop_ids": list[str], "scheduled_sec": list[int], "delay_sec": list[int | None]}` ou `None` sans aucun retard connu. `scheduled_sec` = horaire d'arrivée prévu, départ prévu au premier arrêt. Source `mesure` si au moins un arrêt est daté par GPS en comptant les extrémités mesurées de la fiche (`start_delay_source == "mesure"` au rang 0, `end_delay_source == "mesure"` au dernier arrêt desservi) ; sinon `estimation` si au moins un rang a une `E` ; sinon `None`. Course `mesure` : aucune valeur estimée dans la liste (`plan-v3.md`, décision 1).
- Résumé du pipeline : `  Retards par arrêt : N course(s) mesurée(s) par GPS, M estimée(s), P % des arrêts datés`.

- [x] **Étape 1 : tests qui échouent** : course mesurée (extrémités de la fiche reprises aux rangs 0 et n−1, intermédiaires interpolés) ; course estimée ; course suivie par GPS dont aucun arrêt n'est daté → source `estimation` ; course sans données → `None` ; trajet modifié → `None` après le dernier arrêt desservi ; arrivée en `repli_gps` ou repli `E` d'une course `mesure` → dernier élément `None` ; boucle ; course prévue absente du flux → `None` ; **fiches identiques** : tous les autres champs des fiches égaux avec et sans calcul par arrêt (même entrée, comparaison dictionnaire moins `stop_delays`).
- [x] **Étape 2** : implémenter ; `make test`.
- [x] **Étape 3 : commit** `feat(calculs): retards à chaque arrêt dans les fiches de courses`.

### Tâche 3 : table `trip_stop_delays` et import

**Fichiers** : modifier `postgres/init.sql`, `scripts/import_to_db.py` (création, `SCHEMA_STATE_QUERY`, `pending_schema_migrations`, validation, upsert, `DELETE`), `scripts/aggregate_tcl_passages.py` si l'appel d'import change ; tests dans `tests/test_import_to_db.py`.

Table : celle de `plan-v3.md`, étape 3, telle quelle (clé primaire `(service_date, line_id, direction_id, hour_slot, trip_id)`, mêmes colonnes que la fiche correspondante, `CHECK` de cardinalité et de source). Une ligne par fiche dont `stop_delays` n'est pas `None`, écrite dans la même transaction que `trip_journeys`.

- [x] **Étape 1 : tests qui échouent** : validation (tableaux de longueurs différentes, source inconnue, élément non entier → erreur avec l'emplacement, comme `_validate_trip_journeys`) ; migration en attente si la table manque, rien si elle existe ; **chaque `DELETE FROM trip_journeys`** (par date, par date et ligne) a son équivalent sur `trip_stop_delays`, exécuté avant les insertions ; une fiche sans `stop_delays` n'écrit rien ; upsert `ON CONFLICT` sur la clé primaire.
- [x] **Étape 2** : implémenter ; `make test`.
- [x] **Étape 3 : commit** `feat(base): table trip_stop_delays, retards par arrêt importés avec les courses`.

### Tâche 4 : référentiel des arrêts, documentation de la livraison A

**Fichiers** : modifier `scripts/gtfs_loader.py` (`parent_station`), `postgres/init.sql` et `scripts/import_to_db.py` (table `stops`, upsert), le pipeline (appel une fois par version de GTFS chargée dans l'exécution) ; README (« Calculs » : retards par arrêt et interpolation ; « Base de données » : deux tables, volumétrie environ 10 Mo par jour de semaine, conservées), CHANGELOG (rubrique Calculs, une ligne au 16/12/2026 ou au jour du commit : retards à chaque arrêt calculés, affichage à venir), ROADMAP (V3 : livraison A faite) ; tests dans `tests/test_gtfs_loader.py` et `tests/test_import_to_db.py`.

Table `stops (stop_id TEXT PRIMARY KEY, stop_name TEXT NOT NULL, stop_lat DOUBLE PRECISION, stop_lon DOUBLE PRECISION, parent_station TEXT)`, `INSERT … ON CONFLICT (stop_id) DO UPDATE`. Un échec d'écriture des arrêts est signalé dans le journal et n'arrête pas le pipeline (les retards sont importés quand même).

- [x] **Étape 1 : tests qui échouent** : `parent_station` lu (vide → `None`) ; arrêt sans coordonnées écrit avec `NULL` ; upsert idempotent (deux appels, mêmes paramètres) ; échec de la base sur `stops` → pipeline poursuivi, message dans la sortie.
- [x] **Étape 2** : implémenter, documentation comprise ; `make test`.
- [x] **Étape 3 : commit** `feat(base): référentiel des arrêts depuis le GTFS en vigueur`.

**Fin de la livraison A** (avec l'accord de l'utilisateur) : merge, push, tag du jour ; sur le serveur, après déploiement, `make pipeline-background AGGREGATE_ARGS="--service-date-from 2026-12-04 --service-date-to <veille>"` ; contrôles : ligne « Retards par arrêt » du journal, `SELECT source, count(*) FROM trip_stop_delays GROUP BY 1`, `SELECT count(*) FROM stops`, aucune fiche de `trip_journeys` modifiée (comptes par source identiques avant et après).

---

## Livraison B — affichage

### Tâche 5 : route `/api/trips/stops` et calcul des dérives

**Fichiers** : créer `frontend/src/app/api/trips/stops/route.ts`, `frontend/src/lib/tripStops.ts`, `frontend/src/lib/tripStops.test.ts` ; modifier `frontend/src/types.ts`, `frontend/src/lib/delays.ts` (seuils de dérive).

**Interfaces** :
- Route `GET /api/trips/stops?line=&date=&trip=` : validation comme `/api/trips` (400 sinon) ; `unnest(stop_ids, scheduled_sec, delay_sec) WITH ORDINALITY`, `LEFT JOIN stops` ; réponse `{ source: 'mesure' | 'estimation' | null, stops: TripStop[] }` (`source: null, stops: []` sans ligne) ; erreur 500 générique, sans détail.
- `TripStop` : `position`, `stop_id`, `stop_name` (`stop_id` à défaut), `stop_lat`, `stop_lon`, `scheduled_sec`, `delay_sec`, `drift_sec`.
- `lib/tripStops.ts` : `withDrifts(stops) -> TripStop[]` (dérive = retard − retard du dernier arrêt précédent connu ; `null` au premier connu et aux arrêts inconnus) ; `driftClass(driftSec: number | null) -> 'is-recovered' | 'is-steady' | 'is-slow' | 'is-bad' | 'is-unknown'` selon les seuils globaux ; `servedRange(stops, journey) -> { first, last }` (arrêts non desservis d'un trajet modifié, d'après `start_delay_stop_id` / `end_delay_stop_id` et `route_modified`).

- [x] **Étape 1 : tests qui échouent** (`tripStops.test.ts`) : dérives avec arrêt inconnu au milieu (la dérive suivante part du dernier connu) ; seuils aux bornes (−61, −60, 60, 61, 180, 181) ; trajet modifié côté arrivée et côté départ ; boucle (même `stop_id` à deux rangs).
- [x] **Étape 2** : implémenter ; `npm test`, `npx tsc --noEmit`, `npx eslint src`.
- [x] **Étape 3 : commit** `feat(site): route des arrêts d'une course et dérive des tronçons`.

### Tâche 6 : vue d'une course dans le panneau

**Fichiers** : créer `frontend/src/components/TripView.tsx`, `frontend/src/components/DelayCurve.tsx` ; modifier `TripTable.tsx`, `HourTrips.tsx`, `TripsPanel.tsx`, `DayPanel.tsx`, `SidePanel.tsx` (Échap à deux niveaux), `Dashboard.tsx` (paramètre `trip` de l'URL), `app/globals.css` ; `TripDetail.tsx` repris dans l'en-tête de `TripView` puis supprimé s'il ne sert plus.

Comportement : `plan-v3.md`, étape 6, en entier (navigation dans le même panneau, retour à la même position de défilement par le bouton, Échap et le retour du navigateur, `&trip=` dans l'URL et ouverture directe, en-tête, courbe SVG `aria-hidden` d'environ 60 px, thermomètre, arrêts non desservis barrés avec bandeau, course sans données, focus). Le bouton retour du navigateur passe par `history.pushState` à l'ouverture de la vue et `popstate` ; le reste de l'URL suit `Dashboard.tsx` (`replaceState`).

- [x] **Étape 1** : implémenter ; `npm test`, `npx tsc --noEmit`, `npx eslint src`.
- [x] **Étape 2 : commit** `feat(site): vue d'une course arrêt par arrêt dans le panneau`.

Contrôle visuel : en production seulement, après déploiement (rien ne tourne en local) ; liste de contrôle de `plan-v3.md`, étape 6, « Acceptation », à remettre à l'utilisateur.

### Tâche 7 : documentation de la livraison B

README (« Frontend » : vue d'une course, dérive, seuils ; route `/api/trips/stops`), CHANGELOG (rubrique Site), ROADMAP et `plan-v3.md` (V3 livrée, points ouverts restants : statistiques par tronçon, arrêts sautés en milieu de ligne). Commit `docs: V3 livrée, vue d'une course arrêt par arrêt`. *Fait le 16/12/2026.*

### Après les tâches

Relecture de toute la branche, puis, avec l'accord de l'utilisateur : merge, push, tag du jour ; contrôle visuel en production par l'utilisateur.
