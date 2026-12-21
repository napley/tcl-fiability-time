# Plan de la V3 — détail d’une course arrêt par arrêt

Ce plan se suit étape par étape. Chaque étape est **petite, testable et commitable seule** ; ne passez à la suivante que lorsque ses critères d’acceptation sont remplis. Les décisions autrefois « à valider » ont été tranchées le 16/12/2026 (interpolation, rétention complète, seuils de dérive du plan, pas de WFS des arrêts). Plan d’exécution tâche par tâche : [`plan-v3-etapes.md`](plan-v3-etapes.md).

**V3 livrée le 16/12/2026** (livraisons A et B, étapes 1 à 6 ; étape 7 : déploiement et contrôles en production). Restent ouverts les points du § 5 : statistiques par tronçon sur plusieurs jours, arrêts sautés en milieu de ligne. Décisions prises pendant la livraison B (étape 6) : premier tronçon d’une course `mesure` affiché neutre (départ daté à la sortie du rayon de 250 m, faux rattrapage), en-tête = fiche (`trip_journeys`) et liste = `trip_stop_delays` (terminus « — » avec une mention quand ils diffèrent), course sans retards par arrêt : en-tête seul (les arrêts prévus ne sont pas en base), course dans l’URL par `date`, `hour` et `trip`.

Révisé le 08/12/2026 après la V2 : les passages aux arrêts viennent en priorité des **positions des véhicules** ; les estimations `E` sont biaisées en début de ligne (ROADMAP, étape 3 des prochaines étapes). La version précédente de ce plan, fondée sur les seules estimations, est dans l’historique Git.

## 0. Avant de commencer

**Prérequis** : V2 déployée et vérifiée sur le serveur ([`plan-v2.md`](plan-v2.md), étape 6) : fait le 11/12/2026.

**Deux livraisons** (16/12/2026) : **A** = étapes 1 à 4 (calcul, table, référentiel des arrêts), déployée puis recalculée depuis le 04/12/2026 ; **B** = étapes 5 à 7 (route, vue d’une course, documentation), construite sur des données déjà en base. Rien ne tourne en local : les « vérifications sur base locale » des critères d’acceptation se font par des tests avec une base simulée, puis sur le serveur après déploiement.

**À lire d’abord** : [`AGENTS.md`](../../AGENTS.md), puis dans [`README.md`](../../README.md) les sections « Calculs » (dont « Départ et arrivée mesurés par la position des véhicules »), « Agrégation et import », « Base de données », « Frontend » et `make compare-positions`.

**Vérification à la fin de chaque étape** :

```bash
make test
make frontend-check        # dès qu’une étape touche le frontend
```

**Règles** :

- Code commenté, messages, documentation et commits en **français** ; README mis à jour dans le même commit que le code.
- Un retard **estimé** se calcule toujours comme « heure `E` − horaire GTFS **du même arrêt** » ; `delaipassage` n’est jamais un retard ; un passage `T` ne sert jamais de mesure ; ne jamais dater un passage par sa disparition du flux.
- Tests au format réel des deux flux, sans lire `data/`, `TCL_VEHICLES_DIR` ni le vrai `.env`.
- La V3 **ajoute** des données : les fiches de courses, la grille et ses couleurs (V1, V2) restent identiques.

## 1. Objectif et périmètre

**Objectif** : en cliquant une course (panneau d’un créneau ou d’une journée), voir ses arrêts dans l’ordre avec l’horaire prévu, le retard à chaque arrêt et le retard **pris sur chaque tronçon** (« dérive »), coloré pour repérer les points noirs.

**Définitions** :

- *Retard à l’arrêt i* : heure de passage − horaire GTFS de l’arrêt i (départ prévu au premier arrêt, arrivée prévue aux autres). `None` si inconnu.
- *Dérive du tronçon (j → i)* : retard à i − retard à j, j étant le **dernier arrêt précédent au retard connu**. Positive : temps perdu ; négative : temps rattrapé.

**Hors périmètre** : statistiques par tronçon agrégées sur plusieurs jours (voir § 5), graphique espace-temps de plusieurs courses, carte (V4), courses supprimées et déviations (ROADMAP, V3, « Gestion des déviations »).

## 2. Décisions de calcul

1. **Une seule source par course** : si la course a des positions GPS (V2) et au moins un arrêt daté par elles, tous ses retards par arrêt viennent du GPS ; sinon, des estimations `E`. Jamais de mélange dans une même course : l’écart systématique entre les deux (`E` en avance de 0,7 à 2,5 min aux arrêts 2 à 6, constat du 08/12/2026) créerait une fausse dérive au changement de source. La source est enregistrée par course (`mesure` / `estimation`). Aux extrémités d’une course `mesure`, seule une valeur mesurée de la fiche est reprise (départ, arrivée directe ou par relais) ; une arrivée estimée (`E`, repli `E`, `repli_gps`) reste dans l’en-tête de la vue, pas dans la liste des arrêts (décidé le 16/12/2026).
2. **Passage GPS à un arrêt intermédiaire : interpolé** (décidé le 16/12/2026, plutôt que le relevé le plus proche). Les relevés de la course sont situés sur le parcours par `locate_track` (repli GPS) ; abscisse le long des arrêts `s` = début du segment + fraction × longueur du segment. Passage à l’arrêt k = moment où `s` atteint l’abscisse de l’arrêt moins `STOP_APPROACH_M` (30 m), interpolé linéairement entre les deux relevés situés qui encadrent ce seuil, s’ils sont à `MAX_GAP` (3 min) au plus l’un de l’autre ; sinon arrêt non daté. Convention : **arrivée** à l’arrêt, comme l’horaire GTFS d’arrivée et les estimations `E` ; la marge de 30 m évite qu’un bus arrêté quelques mètres avant le poteau soit daté à son redépart. Arrêt sans coordonnées, ou hors de la partie desservie d’un trajet modifié : non daté. Premier arrêt et terminus : valeurs mesurées de la fiche V2 (`gps_departure`, `gps_arrival`, relais). Garde-fou : retard entre −20 et +120 min (`MEASURED_END_DELAY_RANGE`). À contrôler après le recalcul : passages interpolés face aux `E` des mêmes arrêts (`make compare-positions`).
3. **Passage estimé** : dernière estimation `E` fraîche à l’arrêt (mêmes filtres que `endpoint_estimate` : fenêtre de ±10 min autour du passage annoncé).
4. **Bruit** : avec ±30 s à chaque arrêt, une dérive de moins d’une minute entre deux arrêts n’est pas significative ; seuils de couleur en conséquence (étape 6).
5. **Rétention : tout garder** (décidé le 16/12/2026) : une ligne par course, environ 22 000 lignes et 10 Mo par jour de semaine, environ 3,5 Go par an ; les statistiques par tronçon sur plusieurs semaines (§ 5) en auront besoin.

## 3. Ce qui existe déjà

| Élément | Où | Rôle |
|---|---|---|
| `gtfs["trip_stop_times"][trip_id]` | `scripts/gtfs_loader.py` | arrêts et horaires prévus (secondes depuis minuit du jour du calendrier GTFS, au-delà de 86 400 la nuit) |
| `gtfs["stops"][stop_id]` | idem | `stop_name`, `stop_lat`, `stop_lon` (coordonnées ajoutées pour la V2) |
| `trip_stop_schedule`, `_stop_position`, `endpoint_estimate` | `scripts/aggregation/journeys.py` | horaires d’une course, rang d’un arrêt (boucles comprises), filtres d’une estimation |
| `gps_passage`, `gps_departure`, `gps_arrival`, `track_points`, `measure_service_date` | `scripts/aggregation/positions.py` | datation GPS, positions d’une course |
| `flush_service_date` | `scripts/aggregation/pipeline.py` | une date de service : positions chargées (`vehicle_tracks`), agrégation, import |
| `make compare-positions` | `scripts/compare_positions.py` | contrôle des passages GPS face aux `E`, arrêt par arrêt |
| `import_rows`, `pending_schema_migrations` | `scripts/import_to_db.py` | import transactionnel, migrations |
| `TripTable`, `TripDetail`, `lib/delays.ts` | frontend | tableau des courses, détail, seuils et couleurs |

## 4. Étapes

### Étape 1 — Passages aux arrêts d’une course

Dans `scripts/aggregation/positions.py` :

```python
def measured_stop_delays(track, stops, coordinates, calendar_day) -> list[int | None]:
    """Retard mesuré par GPS à chaque arrêt de la course (None si non daté)."""
```

Dans `scripts/aggregation/journeys.py` : rendre `_stop_position` public (`stop_position`) et ajouter `stop_delay_estimate(passage, passage_time, schedule, stops) -> (rang, retard, heure d'observation) | None`, sur le modèle de `endpoint_estimate`.

**Acceptation** : tests de `measured_stop_delays` (arrêts datés, arrêt manqué, boucle passant deux fois au même arrêt, garde-fous de la V2 au départ et au terminus) et de `stop_delay_estimate` (arrêt intermédiaire, passage `T` écarté, estimation périmée, premier arrêt comparé au départ prévu).

### Étape 2 — Retards par arrêt dans les fiches

- Estimations : dans `aggregate_trip_journeys`, garder par rang la dernière estimation fraîche (une seule par rang, pas toutes les observations).
- Mesures : dans `flush_service_date`, calculer `measured_stop_delays` pour les courses suivies **avant** de libérer `vehicle_tracks`.
- Champ `stop_delays` des fiches : `{"source", "stop_ids", "scheduled_sec", "delay_sec"}`, `None` sans aucun retard connu ; source choisie selon la décision 1.

**Acceptation** : tests (course mesurée, course estimée, course sans données, course suivie par GPS dont aucun arrêt n’est daté : repli sur les `E`) ; les autres champs des fiches sont inchangés ; sur le 04/12, part des arrêts datés par source, notée dans le README (attendu : 64 à 77 % des arrêts de T1 par GPS).

### Étape 3 — Table `trip_stop_delays` et import

```sql
CREATE TABLE IF NOT EXISTS trip_stop_delays (
    service_date DATE NOT NULL,
    line_id TEXT NOT NULL,
    direction_id TEXT NOT NULL,
    hour_slot SMALLINT NOT NULL,
    trip_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('mesure', 'estimation')),
    stop_ids TEXT[] NOT NULL,
    scheduled_sec INTEGER[] NOT NULL,
    delay_sec INTEGER[] NOT NULL,           -- éléments NULL : retard inconnu à cet arrêt
    PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id),
    CHECK (cardinality(stop_ids) = cardinality(scheduled_sec)),
    CHECK (cardinality(stop_ids) = cardinality(delay_sec))
);
```

Dans `init.sql` et en migration ; validation à l’import ; **chaque `DELETE` sur `trip_journeys` (remplacement par date ou par date et ligne) a son équivalent sur `trip_stop_delays`**.

**Acceptation** : tests de validation, de migration et des `DELETE` ; migration appliquée deux fois sur la base locale sans erreur ; un recalcul ne crée pas de doublon.

### Étape 4 — Référentiel des arrêts

**Option écartée pour l’instant** (16/12/2026, à reprendre plus tard) : compléter chaque arrêt par la couche WFS `tclarret` (même identifiant et même position que le GTFS, voir `doc/api-donnees-grand-lyon.md`, section 4) : `commune` pour distinguer des arrêts homonymes dans la liste, `pmr`, `ascenseur`, `escalator` pour des pictogrammes d’accessibilité ; chargée à chaque import, sans archive ; un échec de téléchargement laisse ces champs vides.

Table `stops (stop_id PRIMARY KEY, stop_name, stop_lat, stop_lon, parent_station)` remplie à chaque import depuis le GTFS en vigueur (`INSERT … ON CONFLICT DO UPDATE`, environ 14 000 arrêts) ; un échec n’arrête pas le pipeline. Le chargeur GTFS lit déjà les coordonnées ; y ajouter `parent_station`.

**Acceptation** : tests (arrêt sans coordonnées, import idempotent) ; `SELECT count(*) FROM stops` égal au nombre d’arrêts du GTFS.

### Étape 5 — Route `/api/trips/stops`

Paramètres `line`, `date`, `trip` (validation comme `/api/trips`) ; dépliage des tableaux avec `unnest … WITH ORDINALITY`, jointure sur `stops` ; dérive calculée en TypeScript (dernier arrêt précédent connu) ; type `TripStop` (`position`, `stop_id`, `stop_name`, `stop_lat`, `stop_lon`, `scheduled_sec`, `delay_sec`, `drift_sec`) et `source` de la course.

**Acceptation** : `make frontend-check` ; avec des lignes de test en base locale, arrêts dans l’ordre, noms présents, dérives cohérentes.

### Étape 6 — Vue d’une course dans le panneau

Décidé le 08/12/2026 : pas de dialogue par-dessus le panneau, mais une **navigation dans le même panneau**, comme une liste qui ouvre une fiche.

**Navigation** :

- Un clic sur une course du tableau (`TripTable`, panneau d’un créneau ou heure dépliée du détail d’une journée) **remplace le contenu du panneau** par la vue de la course ; le dépliage actuel de `TripDetail` sous la ligne disparaît (un seul clic pour tout voir).
- Retour au tableau, **à la même position de défilement** : bouton « ← Courses de 08 h » (« ← Journée du 4 décembre » depuis le détail d’une journée), touche Échap (un premier appui revient au tableau, un second ferme le panneau), bouton retour du navigateur ou du téléphone.
- La course entre dans l’URL (`…&trip=<trip_id>`) : lien partageable vers une course précise ; à l’ouverture d’un tel lien, panneau du créneau ouvert directement sur la course.
- Mobile : le panneau est déjà en plein écran ; l’en-tête et la courbe restent visibles pendant le défilement de la liste.

**Contenu de la vue** (`TripView`, nouveau composant, reprend `TripDetail`) :

1. **En-tête** : « Course de 08:04 → Debourg », identifiant GTFS en petit ; départ, arrivée et trajet prévus avec leurs écarts (◉ si mesurés) ; source des retards par arrêt (« mesurée par GPS, ±30 s » ou « estimée, en avance en début de ligne »).
2. **Courbe du retard** le long de la ligne, en petit (environ 60 px, sans noms d’arrêts) : arrêts en abscisse, retard en ordonnée, ligne de référence à 0 ; une pente montante signale du temps perdu. Toucher ou survoler un point fait défiler la liste jusqu’à l’arrêt. Dessin en SVG, sans bibliothèque.
3. **Liste des arrêts** (« thermomètre ») : pour chaque arrêt, pastille colorée par le retard (seuils de la grille), nom, heure prévue, retard ; arrêt non daté : cercle vide et « — », la dérive suivante partant du dernier arrêt connu. Entre deux arrêts, trait vertical coloré par la dérive du tronçon, et la dérive en clair (« ▲ +3 min sur ce tronçon », « ▼ −2 min rattrapées ») seulement au-delà d’une minute.
4. **Trajet modifié** (↺, V2) : les arrêts avant le premier arrêt desservi et après le dernier (`start_delay_stop_id`, `end_delay_stop_id` de la fiche, décidés par les positions) sont **prévus mais non desservis** : pastille grisée, nom barré, heure prévue, sans retard ni dérive ; un bandeau à l’endroit de la coupure (« Demi-tour à Cuire : 6 arrêts non desservis »). Ce ne sont pas des arrêts « — » (non datés) : le bus n’y est pas passé. Le 10/12/2026, 4 à 5 arrêts non desservis en médiane par trajet modifié (P90 11). Ajout du 11/12/2026 ; prérequis : faux trajets modifiés corrigés le même jour (bus arrivé au terminus, étiquette changée plus loin : 15 % des cas auraient barré des arrêts desservis).
5. **Course sans aucun passage connu** (non collectée, sans temps réel) : en-tête, liste des arrêts avec les heures prévues seulement, mention « aucune donnée temps réel pour cette course ». *Livré (16/12/2026)* : en-tête seul et « aucune donnée temps réel arrêt par arrêt pour cette course », `trip_stop_delays` n’ayant pas de ligne pour une telle course ; lister ses arrêts prévus demanderait une source en base (horaires GTFS par course).

**Seuils de dérive** dans `lib/delays.ts`, distincts de ceux des retards (validés le 16/12/2026, à ajuster sur les données réelles) : `< −60 s` bleu (rattrapé), `≤ 60 s` vert (dans le bruit de mesure), `≤ 180 s` orange, au-delà rouge.

**Accessibilité** : la liste est l’alternative textuelle de la courbe (courbe `aria-hidden`) ; focus placé sur le titre de la vue à l’ouverture, rendu à la ligne de la course au retour.

**Acceptation** : `make frontend-check` ; contrôle visuel sur ordinateur et mobile depuis les deux panneaux (course mesurée, course estimée, course sans données, arrêt non daté) ; retour à la même position par le bouton, Échap et le retour du navigateur ; lien partagé ouvrant la bonne course.

**Plus tard** : toutes les courses d’un créneau superposées dans un graphique espace-temps (temps en abscisse, arrêts en ordonnée, « graphique de Marey »), pour voir les tronçons lents communs à plusieurs courses et les rattrapages ; à rapprocher des statistiques par tronçon (§ 5).

### Étape 7 — Documentation et déploiement

README (calculs, base, frontend, volumétrie), ROADMAP (V3 livrée), puis sur le serveur `make update` et `make pipeline-background` depuis le 04/12/2026.

**Acceptation** : sur une journée recalculée, pas de saut de plusieurs dizaines de minutes entre deux arrêts consécutifs ; grille et fiches de courses identiques avant et après (comparaison SQL).

## 5. Points ouverts

Restent ouverts après la livraison de la V3 (16/12/2026) :

- **Statistiques par tronçon sur plusieurs jours** : une dérive isolée est bruitée (±30 s par arrêt) ; la médiane d’un tronçon sur plusieurs semaines, par créneau horaire, désignerait les vrais points noirs. Candidate pour une V3.1.
- ~~**Relevé à 30 s**~~ : fait le 09/12/2026 (précision d’un passage ±15 s au lieu de ±30 s).
- **Arrêts sautés en milieu de ligne, déviations** : un arrêt jamais approché à moins de 80 m reste « — » ; le distinguer d’un relevé manquant demandera le tracé (V4), ou peut-être, avec des relevés à 30 s, une trace qui passe loin de l’arrêt entre deux relevés rapprochés (à mesurer avant de l’afficher comme « non desservi »). Les extrémités non desservies d’un trajet modifié sont traitées à l’étape 6.

## 6. Pièges à éviter

- **Rang d’un arrêt** : une course peut passer deux fois au même arrêt ; toujours `stop_position`, jamais `stop_ids.index(...)`.
- **Horaires après minuit** : calculer depuis le minuit du jour du calendrier GTFS, jamais depuis la date civile du passage.
- **Premier arrêt** : comparer à l’heure de **départ** prévue.
- **`None` dans les tableaux** : ne jamais remplacer un retard inconnu par 0.
- **Mélange de sources** : voir la décision 1.
