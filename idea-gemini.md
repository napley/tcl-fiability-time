Oui, il existe une méthode simple et très fiable pour déterminer l'heure d'arrivée réelle au terminus en combinant tes relevés de passages (`TripUpdates` ou ton JSON TCL toutes les 2 minutes) et, si tu les as, les positions GPS (`VehiclePositions`).

Comme le bus disparaît souvent du flux temps réel juste au moment où il franchit son terminus (sa mission s'arrête ou il bascule sur la course retour), l'algorithme fonctionne par **priorité décroissante** sur les traces de la course (`trip_id`) :

### 1. Les 3 niveaux de détection (du plus précis au plus courant)

1. **Niveau 1 — L'arrivée explicite dans `TripUpdates` (GTFS-RT)**
* Dans le flux `TripUpdates`, regarde la dernière mise à jour reçue pour le dernier `stop_sequence` de la course (`stop_id` du terminus d'arrivée).
* Si l'événement est passé (ou que le timestamp de collecte $t_{\text{collecte}}$ a dépassé l'heure d'arrivée annoncée `arrival.time`), tu prends directement `arrival.time` (ou `arrival.delay` + heure théorique).


2. **Niveau 2 — La « disparition » du terminus dans les prochains passages (ton JSON actuel)**
* Avec un poll toutes les 2 minutes sur les prochains passages au terminus :
* À **18h10**, le flux annonce le bus au terminus à **18h13** (`delaipassage = "3 min"`).
* À **18h12**, il l'annonce à **18h13** (`"1 min"` ou `"Proche"`).
* À **18h14**, **la course n'apparaît plus** au terminus : le bus est arrivé entre 18h12 et 18h14.


* **La règle** : tu prends **la dernière heure d'arrivée estimée** enregistrée au terminus avant sa disparition (`18h13`). C'est précis à ±1 minute près et ça ne demande aucun capteur supplémentaire.


3. **Niveau 3 — L'interpolation depuis l'avant-dernier arrêt (si le terminus n'est jamais publié)**
* Sur certains réseaux, les API « prochains passages » n'affichent pas le terminus d'arrivée (car personne n'y monte).
* Dans ce cas, tu prends le **dernier arrêt desservi avant le terminus** (ex. `stop_sequence = N - 1`), tu récupères son retard constaté au passage $\Delta_{\text{avant-dernier}}$, et tu l'appliques au terminus :

$$t_{\text{arrivée, terminus}} = t_{\text{théorique, terminus}} + \Delta_{\text{avant-dernier}}$$


* Comme le dernier tronçon entre l'avant-dernier arrêt et le terminus fait généralement 1 à 3 minutes, l'approximation est très fidèle.



*(Bonus si tu utilises `VehiclePositions`)* : tu peux aussi repérer le moment où le véhicule entre dans un **rayon de 50 à 80 mètres** autour des coordonnées `(stop_lat, stop_lon)` du terminus d'arrivée (issus de `stops.txt`), puis prendre le premier timestamp d'entrée dans cette zone.

---

### 2. Exemple de logique Python pour ton batch nocturne

Voici comment structurer cette fonction par `trip_id` :

```python
def estimate_terminus_arrival(trip_observations, gtfs_trip_stops, max_stop_seq):
    """
    trip_observations : liste triée chronologiquement des relevés d'une course (trip_id)
    gtfs_trip_stops   : dict {stop_sequence: {"stop_id": ..., "planned_arrival_ts": ...}}
    max_stop_seq      : dernier stop_sequence de la course (terminus d'arrivée)
    """
    terminus_info = gtfs_trip_stops[max_stop_seq]
    terminus_id = terminus_info["stop_id"]
    planned_terminus_ts = terminus_info["planned_arrival_ts"]

    # 1. Chercher les observations directes au terminus d'arrivée
    terminus_obs = [o for o in trip_observations if o["stop_id"] == terminus_id]
    if terminus_obs:
        # On garde la dernière estimation connue juste avant que la course disparaisse du flux
        last_obs = terminus_obs[-1]
        actual_ts = last_obs["estimated_arrival_ts"]  # ou planned_terminus_ts + last_obs["delay_sec"]
        return {
            "actual_arrival_ts": actual_ts,
            "delay_sec": actual_ts - planned_terminus_ts,
            "method": "terminus_direct",
            "coverage_ratio": 1.0,
        }

    # 2. Fallback : prendre le dernier arrêt réellement observé sur la course
    # (exclut les courses coupées trop tôt via coverage_ratio)
    valid_obs = [o for o in trip_observations if o.get("stop_sequence") is not None]
    if not valid_obs:
        return None

    last_stop_obs = max(valid_obs, key=lambda o: o["stop_sequence"])
    last_seq = last_stop_obs["stop_sequence"]
    coverage = last_seq / max_stop_seq

    # Si le bus s'est arrêté à moins de 70 % du parcours, c'est probablement un service partiel / dévié
    if coverage < 0.70:
        return {
            "actual_arrival_ts": None,
            "delay_sec": last_stop_obs["delay_sec"],
            "method": "partial_trip",
            "coverage_ratio": round(coverage, 2),
        }

    # Sinon on projette le retard du dernier arrêt connu jusqu'au terminus
    projected_delay = last_stop_obs["delay_sec"]
    return {
        "actual_arrival_ts": planned_terminus_ts + projected_delay,
        "delay_sec": projected_delay,
        "method": "projected_from_last_stop",
        "coverage_ratio": round(coverage, 2),
    }

```

### 3. Les 3 garde-fous indispensables pour éviter les faux positifs

* **Le `coverage_ratio` (taux de parcours observé)** : si un bus disparaît à la moitié de sa ligne (`coverage < 0.70`), ne lui invente pas une arrivée au terminus : classe-le en `partial_trip` (course raccourcie/coupée) et croise avec tes `service_alerts`.
* **Les terminus en boucle / même `stop_id` départ et arrivée** : certaines lignes circulaires ou en boucle ont le même `stop_id` au départ et à l'arrivée. Filtre toujours par **`stop_sequence`** (issue de `stop_times.txt`) et pas uniquement par `stop_id`, sinon tu risques de confondre l'heure de départ avec l'heure d'arrivée.
* **L'heure de coupure de collecte (`snapshot_ts`)** : vérifie que le dernier relevé retenu au terminus a bien été capturé proche du passage (ex. `estimated_arrival_ts - snapshot_ts <= 5 min`), pour éviter de valider une prédiction faite 45 minutes plus tôt si la collecte s'est interrompue entre-temps.