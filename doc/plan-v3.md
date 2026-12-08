# Plan de la V3 — détail d’une course arrêt par arrêt

Ce plan est écrit pour être suivi étape par étape, sans décision d’architecture à prendre. Chaque étape est **petite, testable et commitable seule**. Ne passez à l’étape suivante que lorsque tous les critères d’acceptation de l’étape en cours sont remplis.

## 0. Avant de commencer

**À lire d’abord** : [`AGENTS.md`](../AGENTS.md) (pièges connus et règles), puis dans [`README.md`](../README.md) les sections « Calculs », « Agrégation et import », « Base de données » et « Frontend ».

**Commandes de vérification** (à lancer à la fin de chaque étape) :

```bash
make test                                   # tous les tests Python doivent passer
make frontend-check                         # lint, typecheck et build dans les conteneurs
```

**Règles à respecter dans tout le plan** :

- Langue : code commenté, messages, documentation et commits en **français**.
- Un retard se calcule **toujours** comme « heure estimée (`heurepassage` d’un passage `type` = `E`) − horaire GTFS **du même arrêt** ». `delaipassage` n’est jamais un retard. Les passages `type` = `T` (théoriques) ne servent jamais de mesure.
- Ne jamais dater un passage par sa **disparition** du flux.
- Les tests ne lisent ni `data/` ni le vrai `.env` : utilisez des dossiers temporaires et des données construites dans le test, au format réel de l’API ([`doc/api-donnees-grand-lyon.md`](api-donnees-grand-lyon.md)).
- Mettez à jour le README dans le même commit que le code qu’il décrit.
- Ne modifiez pas les calculs existants (retards au départ et à l’arrivée, statistiques horaires) : la V3 **ajoute** des données, elle ne change pas celles de la V1.

## 1. Objectif et périmètre

**Objectif** : depuis le panneau d’un créneau de la grille (ou celui d’une journée), l’utilisateur ouvre le détail d’une course observée et voit, arrêt par arrêt, l’horaire prévu, le retard estimé et le retard **pris sur chaque tronçon** (« dérive »), coloré pour repérer les points noirs.

**Définitions** :

- *Retard à l’arrêt i* : `delay[i]` = dernière heure estimée `E` fraîche à l’arrêt i − arrivée GTFS prévue à l’arrêt i (départ prévu pour le premier arrêt). `None` si aucune estimation utilisable.
- *Dérive du tronçon (i−1 → i)* : `delay[i] − delay[j]`, où j est le **dernier arrêt précédent qui a un retard connu**. Positive = temps perdu sur le tronçon ; négative = temps rattrapé.

**Hors périmètre** : modifier la grille horaire ou ses couleurs, les statistiques par arrêt agrégées sur plusieurs jours, l’authentification, la mise en production.

**Données disponibles** (vérifiées sur les captures du 01/12/2026) : environ 75 % des arrêts intermédiaires d’une course ont au moins une estimation `E` ; le GTFS TCL contient le nom et les coordonnées de chaque arrêt (`stops.txt`) mais **pas de tracé** (`shapes.txt` absent) ; une course dessert en médiane 21 arrêts (50 au plus), soit environ 460 000 passages prévus un jour de semaine.

## 2. Ce qui existe déjà (à réutiliser, ne pas réécrire)

| Élément | Où | Rôle |
|---|---|---|
| `gtfs["trip_stop_times"][trip_id]` | `scripts/gtfs_loader.py` | `(stop_ids: tuple[str], arrivals: array[int], departures: array[int])`, secondes depuis minuit du jour du calendrier GTFS (peuvent dépasser 86 400) |
| `trip_stop_schedule(gtfs, schedule)` | `scripts/aggregation/journeys.py` | Arrêts et horaires d’une course (repli sur les deux terminus si pas de détail) |
| `_stop_position(stops, stop_id, passage_seconds)` | idem | Rang d’un arrêt dans la course (gère les boucles) |
| `endpoint_estimate(...)` | idem | Modèle à suivre : filtres `type` = `T`, fraîcheur, fenêtre ±10 min autour du passage annoncé |
| `aggregate_trip_journeys(passages, gtfs)` | idem | Parcourt **toutes** les observations `E` fraîches de chaque course : c’est là qu’on accumule les retards par arrêt |
| `ENDPOINT_ESTIMATE_MAX_LEAD`, `ENDPOINT_ESTIMATE_MAX_LAG` | `scripts/aggregation/constants.py` | Fenêtre de validité d’une estimation (réutiliser telles quelles) |
| `import_rows(...)`, migrations `CREATE … IF NOT EXISTS` | `scripts/import_to_db.py` | Import transactionnel, remplacement par date/ligne |
| `frontend/src/lib/delays.ts` | frontend | Seuils et couleurs (y ajouter ceux de la dérive) |
| `frontend/src/app/api/trips/route.ts` | frontend | Modèle de route API (validation des paramètres, `pool.query` paramétré) |

## 3. Étapes

### Étape 1 — Retard estimé à un arrêt quelconque

**Fichier** : `scripts/aggregation/journeys.py`.

1. Renommez `_stop_position` en `stop_position` (fonction publique) et mettez à jour son appel dans `endpoint_estimate`.
2. Ajoutez, juste après `endpoint_estimate` :

```python
def stop_delay_estimate(
    passage: dict,
    passage_time: datetime,
    schedule: dict,
    stops: tuple[tuple[str, ...], list[int], list[int]],
) -> tuple[int, int, datetime] | None:
    """(rang de l'arrêt, retard en secondes, heure d'observation) pour un passage estimé.

    Mêmes filtres que endpoint_estimate : passage non théorique, observation fraîche,
    observée entre ENDPOINT_ESTIMATE_MAX_LEAD avant et ENDPOINT_ESTIMATE_MAX_LAG après
    le passage annoncé. Retard = heure estimée − arrivée GTFS de l'arrêt (départ GTFS
    pour le premier arrêt).
    """
```

Implémentation : recopiez le début de `endpoint_estimate` (filtres, calcul de `midnight`, `passage_seconds`, `position`), puis `scheduled = stops[2][position] if position == 0 else stops[1][position]` et `return position, round(passage_seconds - scheduled), observed_at`.

**Tests** (`tests/test_aggregate_tcl_passages.py`, nouvelle classe `StopDelayEstimateTests`, en reprenant le jeu de données de `EndpointEstimateTests`) :

- un passage `E` frais à l’arrêt `middle` annoncé 08:24 pour 08:20 prévu → `(2, 240, …)` ;
- un passage `T` → `None` ;
- une estimation observée 30 min avant le passage → `None` ;
- au premier arrêt, l’heure de **départ** prévue est utilisée.

**Acceptation** : `make test` passe ; aucun test existant modifié.

### Étape 2 — Retards par arrêt dans les fiches de courses

**Fichier** : `scripts/aggregation/journeys.py`, fonction `aggregate_trip_journeys`.

1. Dans le dictionnaire créé par `journeys.setdefault(...)`, ajoutez `"stop_delays": None` et `"_stops": {}`.
2. Dans la boucle, après le calcul de `stops_cache[scheduled_trip_id]`, appelez `stop_delay_estimate(...)`. S’il renvoie `(position, delay, observed_at)`, conservez par rang l’observation **la plus récente** : `journey["_stops"][position] = (observed_at, delay)` si absent ou si `observed_at` est plus récent.
3. Dans la boucle finale, retirez `_stops` (`journey.pop("_stops")`) et, s’il contient au moins une valeur, remplissez :

```python
journey["stop_delays"] = {
    "stop_ids": list(stop_ids),                       # stops[0]
    "scheduled_arrival_sec": [int(value) for value in arrivals],   # stops[1]
    "delay_sec": [observed[1] if (observed := by_position.get(i)) else None for i in range(len(stop_ids))],
}
```

4. **Fichier** `scripts/aggregation/hourly.py` : les fiches des départs seulement prévus (`scheduled_journeys`) reçoivent `"stop_delays": None`, et la boucle qui recopie les champs observés dans la fiche prévue doit recopier `"stop_delays"` (même endroit que `"end_delay_stop_id"`).

**Tests** :

- une course avec des estimations à 3 arrêts sur 5 → `delay_sec` a 5 éléments dont 2 `None`, dans l’ordre des arrêts ;
- deux estimations au même arrêt → la plus récente l’emporte ;
- une course sans estimation → `stop_delays` vaut `None` ;
- un départ seulement prévu → `stop_delays` vaut `None`.

**Vérification sur données réelles** (si `data/` contient des captures et `data/GTFS_TCL.ZIP`) :

```bash
python3 scripts/aggregate_tcl_passages.py --input-dir data --date-from 2026-12-01 --date-to 2026-12-01 \
  --line T1 --gtfs-dir data --require-gtfs --output /tmp/t1.json
python3 -c "
import json; j=[x for x in json.load(open('/tmp/t1.json'))['trip_journeys'] if x.get('stop_delays')]
known=sum(d is not None for x in j for d in x['stop_delays']['delay_sec']); total=sum(len(x['stop_delays']['delay_sec']) for x in j)
print(len(j), 'courses,', f'{known/total:.0%} des arrêts avec un retard')"
```

Ordre de grandeur attendu : environ 70 % des arrêts. Un résultat proche de 0 % signale une erreur de fraîcheur ou de rang.

**Acceptation** : tests passés ; les champs existants des fiches sont inchangés (les tests existants passent sans modification).

### Étape 3 — Table `trip_stop_delays` et import

**Fichiers** : `postgres/init.sql`, `scripts/import_to_db.py`, `scripts/aggregate_tcl_passages.py`.

1. Schéma (dans `init.sql` **et** dans une constante `TRIP_STOP_DELAYS_CREATE` de `import_to_db.py`, exécutée dans `import_rows` comme les autres `CREATE … IF NOT EXISTS`) :

```sql
CREATE TABLE IF NOT EXISTS trip_stop_delays (
    service_date DATE NOT NULL,
    line_id TEXT NOT NULL,
    direction_id TEXT NOT NULL,
    hour_slot SMALLINT NOT NULL,
    trip_id TEXT NOT NULL,
    stop_ids TEXT[] NOT NULL,
    scheduled_arrival_sec INTEGER[] NOT NULL,
    delay_sec INTEGER[] NOT NULL,           -- éléments NULL : retard inconnu à cet arrêt
    PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id),
    CHECK (cardinality(stop_ids) = cardinality(scheduled_arrival_sec)),
    CHECK (cardinality(stop_ids) = cardinality(delay_sec))
);
```

Une ligne par course (et non par arrêt) : environ 22 000 lignes et 10 Mo par jour de semaine.

2. `validate_trip_stop_delays(trip_journeys_records)` dans `import_to_db.py` : pour chaque fiche dont `stop_delays` n’est pas `None`, vérifie que les trois listes ont la même longueur, que `stop_ids` sont des chaînes non vides, que les horaires sont des entiers ≥ 0 et les retards des entiers ou `None` ; renvoie des tuples `(service_date, line_id, direction_id, hour_slot, trip_id, stop_ids, scheduled_arrival_sec, delay_sec)`. Lève `ValueError` avec la position de l’erreur, comme `_validate_trip_journeys`.
3. `import_rows(..., trip_stop_delays=None)` : nouveau paramètre ; dans les **mêmes blocs** que les `DELETE FROM trip_journeys …` (remplacement par date complète et par date/ligne), ajoutez le `DELETE FROM trip_stop_delays …` correspondant ; puis insérez avec un `INSERT … ON CONFLICT (…) DO UPDATE`.
4. Appelants : la fonction interne `import_batch` de `_run_daily_import` (dans `aggregate_tcl_passages.py`) et `main()` de `import_to_db.py` calculent `validate_trip_stop_delays(journeys)` et le passent à `import_rows`.

**Tests** (`tests/test_import_to_db.py`) : validation (longueurs différentes → erreur ; `None` accepté dans `delay_sec`) ; sur le modèle de `test_collection_gaps_are_registered_with_idempotent_upsert` (curseur factice), vérifier que l’insertion et le `DELETE` par date/ligne sont exécutés.

**Vérification avec une vraie base** (facultatif mais recommandé, Docker requis) : lancer `postgres:16` jetable, appliquer `init.sql`, insérer une ligne avec des `NULL` dans `delay_sec`, la relire. Supprimez conteneur et image ensuite.

**Acceptation** : tests passés ; `make pipeline` sur des données de test importe les nouvelles lignes ; relancer le même import ne crée pas de doublon.

### Étape 4 — Référentiel des arrêts

**Fichiers** : `scripts/gtfs_loader.py`, `scripts/import_to_db.py`, `postgres/init.sql`, `scripts/aggregate_tcl_passages.py`.

1. Dans `load_gtfs_file`, gardez pour chaque arrêt : `stop_name`, `stop_lat` et `stop_lon` (en `float`, `None` si vide ou invalide), `parent_station` (chaîne, `None` si vide). Ne changez pas la clé `"stop_name"` (utilisée ailleurs).
2. Table :

```sql
CREATE TABLE IF NOT EXISTS stops (
    stop_id TEXT PRIMARY KEY,
    stop_name TEXT NOT NULL,
    stop_lat DOUBLE PRECISION,
    stop_lon DOUBLE PRECISION,
    parent_station TEXT
);
```

3. `import_stops(stops: dict, config)` dans `import_to_db.py` : `CREATE TABLE IF NOT EXISTS` puis `INSERT … ON CONFLICT (stop_id) DO UPDATE` de tous les arrêts (environ 14 000) en une transaction.
4. Dans `_run_daily_import`, après le chargement du GTFS et avant le traitement des groupes : `import_stops(gtfs["stops"], database_config())`, dans un `try` qui affiche un avertissement en cas d’échec sans arrêter le pipeline.

**Tests** : chargement d’un mini-GTFS (modèle : `tests/test_gtfs_loader.py`) avec un arrêt sans coordonnées ; `import_stops` avec un curseur factice.

**Acceptation** : tests passés ; après `make pipeline`, `SELECT count(*) FROM stops` renvoie le nombre d’arrêts du GTFS.

### Étape 5 — Route API `/api/trips/stops`

**Fichier** : `frontend/src/app/api/trips/stops/route.ts` (nouveau), sur le modèle de `frontend/src/app/api/trips/route.ts`.

- Paramètres obligatoires : `line`, `date` (`YYYY-MM-DD`, même validation que la route existante), `trip`. Réponse 400 si invalides, 404 si aucune ligne.
- Requête :

```sql
SELECT s.ord - 1 AS position, s.stop_id, st.stop_name, st.stop_lat, st.stop_lon,
       d.scheduled_arrival_sec[s.ord] AS scheduled_arrival_sec,
       d.delay_sec[s.ord] AS delay_sec
FROM trip_stop_delays AS d
CROSS JOIN LATERAL unnest(d.stop_ids) WITH ORDINALITY AS s(stop_id, ord)
LEFT JOIN stops AS st ON st.stop_id = s.stop_id
WHERE d.line_id = $1 AND d.service_date = $2::date AND d.trip_id = $3
ORDER BY s.ord
```

- Calcul en TypeScript de `drift_sec` pour chaque arrêt : `delay_sec − delay_sec du dernier arrêt précédent connu`, `null` si l’un des deux manque.
- Type `TripStop` dans `frontend/src/types.ts` (`position`, `stop_id`, `stop_name: string | null`, `stop_lat`, `stop_lon`, `scheduled_arrival_sec`, `delay_sec: number | null`, `drift_sec: number | null`).

**Acceptation** : `make frontend-typecheck` et `make frontend-lint` passent ; avec une base de test, la route renvoie les arrêts dans l’ordre, `stop_name` rempli, `drift_sec` cohérent.

### Étape 6 — Affichage « thermomètre »

**Fichiers** : `frontend/src/lib/delays.ts`, `frontend/src/components/TripStopsDialog.tsx` (nouveau), `Dashboard.tsx`, `TripsPanel.tsx`, `DayPanel.tsx`, `HourTrips.tsx`, `TripTable.tsx`, `TripDetail.tsx`, `frontend/src/app/globals.css`.

Depuis le 04/12/2026, la grille n’a plus de popover : un clic sur une barre ouvre le panneau du créneau (`TripsPanel`), un clic sur une date celui de la journée (`DayPanel`). Les deux affichent le tableau des courses (`HourTrips` → `TripTable`), dont chaque ligne se déplie sur le détail d’une course (`TripDetail`).

1. Dans `delays.ts`, ajoutez des seuils **distincts** pour la dérive d’un tronçon et une fonction `driftStatus(seconds)` : `< −60` → `bleu` (temps rattrapé), `≤ 60` → `vert`, `≤ 180` → `orange`, au-delà → `rouge`, `null` → `indisponible`. Réutilisez `STATUS_COLORS`.
2. `TripStopsDialog` (composant client) : props `{ lineId, serviceDate, tripId, label, onClose }`. Il charge `/api/trips/stops` (avec `AbortController`, comme `HourTrips`), affiche une liste verticale : pour chaque arrêt, une pastille colorée par `delayStatus(delay_sec)` (avance, à l’heure, retard ; mêmes seuils que la grille V1), nom, heure prévue (`formatJourneyTime`, `lib/journeys.ts`), retard ; entre deux arrêts, un segment vertical coloré par `driftStatus(drift_sec)`. Dialogue accessible : `role="dialog"`, `aria-modal="true"`, fermeture par `Échap` et par un bouton « Fermer », rendu via `createPortal` dans `document.body`.
3. **Où placer l’état** : dans `Dashboard`, à côté de celui des panneaux (`tripsPanel`, `dayPanel`) : `const [selectedTrip, setSelectedTrip] = useState<{ lineId; serviceDate; tripId; label } | null>(null)`. Passez une prop `onOpenTripStops` à `TripsPanel` et `DayPanel`, puis à `HourTrips`, `TripTable` et `TripDetail`, et rendez `<TripStopsDialog … onClose={() => setSelectedTrip(null)} />` dans `Dashboard` quand `selectedTrip` n’est pas `null`, **par-dessus** le panneau (qui reste ouvert : fermer le dialogue ramène au tableau des courses). Échap ne doit fermer que le dialogue (le panneau écoute aussi Échap : arrêter la propagation). Les popovers des badges sont déjà désactivés quand un panneau est ouvert (`tooltipsEnabled`).
4. Dans `TripDetail`, pour une course **observée**, ajoutez un bouton « Détail par arrêt » qui appelle `onOpenTripStops(...)`.

**Acceptation** : `make frontend-check` passe ; vérification manuelle dans un navigateur avec une base de test (ouverture, fermeture au clavier, pastilles et segments colorés, arrêts sans retard affichés « — » en gris).

### Étape 7 — Documentation

- README : sections « Calculs » (retard par arrêt et dérive), « Base de données » (tables `trip_stop_delays` et `stops`), « Frontend » (route et dialogue), et volumétrie (environ 10 Mo par jour en plus).
- `ROADMAP.md` : marquer la V3 « détail par arrêt » comme livrée ; la carte reste prévue en V4.
- `AGENTS.md` : rien à changer sauf nouveau piège découvert.

### Carte : reportée en V4

La carte (tracé réel des lignes, fond plan ou satellite) est décrite dans [`ROADMAP.md`](../ROADMAP.md), section « V4 ». Les coordonnées des arrêts chargées à l’étape 4 lui serviront.

## 4. Pièges à éviter

- **Rang d’un arrêt** : une course peut passer deux fois au même arrêt (boucle) ; utilisez toujours `stop_position`, jamais `stop_ids.index(...)`.
- **Horaires après minuit** : les secondes GTFS dépassent 86 400 la nuit ; calculez toujours depuis le `midnight` du jour du calendrier GTFS (voir `endpoint_estimate`), jamais depuis la date civile du passage.
- **Premier arrêt** : comparer à l’heure de **départ** prévue, pas d’arrivée (certaines courses ont un battement au premier arrêt).
- **`None` dans les tableaux** : PostgreSQL accepte des éléments `NULL` dans `INTEGER[]` ; ne remplacez jamais un retard inconnu par 0.
- **Remplacement des périmètres** : chaque `DELETE` sur `trip_journeys` doit avoir son équivalent sur `trip_stop_delays`, sinon un recalcul laisse des courses orphelines.
- **Mémoire** : ne stockez pas toutes les observations d’une course ; une seule (la plus récente) par rang suffit.

## 5. Définition de « terminé »

- [ ] Étapes 1 à 7 commitées séparément, chacune avec ses tests.
- [ ] `make test` et `make frontend-check` passent.
- [ ] Vérification sur une journée réelle : environ 70 % des arrêts ont un retard, dérives cohérentes (pas de saut de plusieurs dizaines de minutes entre deux arrêts consécutifs).
- [ ] Les données de la V1 (grille, couleurs, retards aux terminus) sont identiques avant et après.
- [ ] README et ROADMAP à jour.
