"""Fiches de courses : retards estimés au départ et à l'arrivée, durée complète.

Le flux ne fournit ni GPS ni événement de passage. Pour chaque course, on retient
la dernière estimation temps réel (`type` = E, observation fraîche, faite entre
`ENDPOINT_ESTIMATE_MAX_LEAD` avant et `ENDPOINT_ESTIMATE_MAX_LAG` après le passage
annoncé) :

- au départ : au premier arrêt, ou à défaut au premier arrêt qui en a une dans les
  `ENDPOINT_STOP_WINDOW` premières minutes prévues du trajet ;
- à l'arrivée : au terminus, ou à défaut au dernier arrêt qui en a une dans les
  `ARRIVAL_FALLBACK_WINDOW` dernières minutes prévues (le terminus n'a une estimation
  que pour environ une course sur huit). L'arrêt le plus proche du terminus l'emporte ;
  `end_delay_lead_sec` donne sa durée prévue jusqu'au terminus.

Retard = heure estimée − horaire GTFS de l'arrêt de mesure. La disparition d'un
passage du flux n'est pas utilisée : le flux le retire quelques minutes après
l'heure annoncée, quel que soit le passage réel du véhicule.
"""

from collections.abc import Iterable
from datetime import date, datetime, time as datetime_time

from scripts.aggregation.constants import (
    ARRIVAL_FALLBACK_WINDOW,
    ENDPOINT_ESTIMATE_MAX_LAG,
    IMPLAUSIBLE_EARLY_SEC,
    ENDPOINT_ESTIMATE_MAX_LEAD,
    ENDPOINT_STOP_WINDOW,
)
from scripts.aggregation.observations import (
    is_theoretical_passage,
    parse_passage_datetime,
    terminal_observation_time,
)
from scripts.aggregation.service_dates import (
    calendar_service_date_for_passage,
    calendar_service_date_for_trip,
    normalize_gtfs_trip_id,
    service_date_for_departure,
    service_date_for_datetime,
    schedule_direction_id,
    trip_schedule_for,
)


def trip_stop_schedule(gtfs: dict | None, schedule: dict) -> tuple[tuple[str, ...], list[int], list[int]]:
    """Arrêts de la course avec heures d'arrivée et de départ prévues (secondes).

    Sans horaires détaillés (GTFS réduit), seuls les deux terminus sont connus.
    """
    detailed = (gtfs or {}).get("trip_stop_times", {}).get(schedule.get("trip_id"))
    if detailed:
        return detailed
    return (
        (schedule["first_stop_id"], schedule["last_stop_id"]),
        [schedule["departure_time_sec"], schedule["arrival_time_sec"]],
        [schedule["departure_time_sec"], schedule["arrival_time_sec"]],
    )


def stop_delays_record(
    source: str, stops: tuple[tuple[str, ...], list[int], list[int]], delays: list[int | None],
    detours: list[dict] | None = None,
) -> dict | None:
    """Champ `stop_delays` d'une fiche : arrêts prévus, horaire prévu de chacun (arrivée, départ
    au premier arrêt) et retard (None si inconnu) ; None si aucun retard n'est connu. `detours` :
    écarts au tracé officiel (`positions.detect_detours`), champ absent s'il n'y en a pas."""
    if all(delay is None for delay in delays):
        return None
    stop_ids, arrivals, departures = stops
    record = {
        "source": source,
        "stop_ids": list(stop_ids),
        "scheduled_sec": [departures[0], *arrivals[1:]],
        "delay_sec": list(delays),
    }
    if detours:
        record["detours"] = detours
    return record


def stop_position(
    stops: tuple[tuple[str, ...], list[int], list[int]],
    stop_id: str,
    passage_seconds: float,
) -> int | None:
    """Rang de l'arrêt dans la course ; pour une boucle, le passage le plus proche de l'horaire."""
    positions = [index for index, candidate in enumerate(stops[0]) if candidate == stop_id]
    if not positions:
        return None
    return min(positions, key=lambda index: abs(stops[1][index] - passage_seconds))


def _fresh_estimate(
    passage: dict,
    passage_time: datetime,
    schedule: dict,
    stops: tuple[tuple[str, ...], list[int], list[int]],
    calendar_date: date | None,
) -> tuple[int, float, datetime] | None:
    """(rang de l'arrêt, heure annoncée en secondes depuis le minuit du jour du calendrier
    GTFS, heure d'observation) d'une estimation `E` fraîche, observée entre
    `ENDPOINT_ESTIMATE_MAX_LEAD` avant et `ENDPOINT_ESTIMATE_MAX_LAG` après le passage annoncé."""
    if is_theoretical_passage(passage):
        return None
    observed_at = terminal_observation_time(passage)
    if (
        observed_at is None
        or observed_at < passage_time - ENDPOINT_ESTIMATE_MAX_LEAD
        or observed_at > passage_time + ENDPOINT_ESTIMATE_MAX_LAG
    ):
        return None
    if calendar_date is None:
        calendar_date = calendar_service_date_for_passage(
            passage_time, schedule["departure_time_sec"], schedule.get("arrival_time_sec")
        )
    midnight = datetime.combine(calendar_date, datetime_time.min)
    passage_seconds = (passage_time - midnight).total_seconds()
    stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
    position = stop_position(stops, stop_id, passage_seconds)
    if position is None:
        return None
    return position, passage_seconds, observed_at


def endpoint_estimate(
    passage: dict,
    passage_time: datetime,
    schedule: dict,
    stops: tuple[tuple[str, ...], list[int], list[int]],
    calendar_date: date | None = None,
) -> tuple[int, int | None, int | None, datetime] | None:
    """Estimation utilisable pour le départ ou l'arrivée de la course.

    `calendar_date` : jour du calendrier GTFS de la course, calendrier de la course
    compris (`calendar_service_date_for_trip`) ; à défaut, le jour le plus proche.
    Renvoie (rang de l'arrêt, retard au départ ou None, retard à l'arrivée ou None,
    heure d'observation), ou None si le passage ne sert à aucune des deux mesures.
    """
    fresh = _fresh_estimate(passage, passage_time, schedule, stops, calendar_date)
    if fresh is None:
        return None
    return _endpoint_delays(fresh, stops)


def _endpoint_delays(
    fresh: tuple[int, float, datetime], stops: tuple[tuple[str, ...], list[int], list[int]],
) -> tuple[int, int | None, int | None, datetime] | None:
    """Retards au départ et à l'arrivée d'une estimation fraîche (`_fresh_estimate`), selon les
    fenêtres `ENDPOINT_STOP_WINDOW` et `ARRIVAL_FALLBACK_WINDOW` ; None hors des deux."""
    position, passage_seconds, observed_at = fresh
    _, arrivals, departures = stops
    window = ENDPOINT_STOP_WINDOW.total_seconds()
    start_delay = (
        round(passage_seconds - departures[position])
        if departures[position] - departures[0] <= window and position < len(arrivals) - 1
        else None
    )
    end_delay = (
        round(passage_seconds - arrivals[position])
        if arrivals[-1] - arrivals[position] <= ARRIVAL_FALLBACK_WINDOW.total_seconds()
        and position > 0
        else None
    )
    if start_delay is None and end_delay is None:
        return None
    return position, start_delay, end_delay, observed_at


def stop_delay_estimate(
    passage: dict,
    passage_time: datetime,
    schedule: dict,
    stops: tuple[tuple[str, ...], list[int], list[int]],
    calendar_date: date | None = None,
) -> tuple[int, int, datetime] | None:
    """Retard estimé à l'arrêt du passage (V3, retards à chaque arrêt d'une course).

    Mêmes filtres que `endpoint_estimate` (passage `T` écarté, observation fraîche), sans les
    fenêtres du départ et de l'arrivée. Renvoie (rang de l'arrêt, retard en secondes = heure
    annoncée − arrivée prévue de l'arrêt, départ prévu au premier arrêt, heure d'observation),
    ou None (arrêt inconnu de la course, estimation inutilisable).
    """
    fresh = _fresh_estimate(passage, passage_time, schedule, stops, calendar_date)
    return _stop_delay(fresh, stops) if fresh is not None else None


def _stop_delay(
    fresh: tuple[int, float, datetime], stops: tuple[tuple[str, ...], list[int], list[int]],
) -> tuple[int, int, datetime]:
    """(rang, retard à l'arrêt, heure d'observation) d'une estimation fraîche (`_fresh_estimate`)."""
    position, passage_seconds, observed_at = fresh
    _, arrivals, departures = stops
    scheduled = departures[0] if position == 0 else arrivals[position]
    return position, round(passage_seconds - scheduled), observed_at


def aggregate_trip_journeys(passages: Iterable[dict], gtfs: dict | None) -> list[dict]:
    """Fiches de courses : retards au départ et à l'arrivée estimés, durée complète.

    `stop_delays` : dernière estimation fraîche de chaque arrêt (`stop_delay_estimate`, une
    valeur par rang), source `estimation`, ou None ; remplacé par les mesures GPS dans
    `attach_stop_delays`.
    """
    journeys: dict[tuple[str, str, str, str], dict] = {}
    stops_cache: dict[str, tuple] = {}

    for passage in passages:
        trip_id = str(passage.get("coursetheorique", "")).strip()
        line_id = str(passage.get("ligne", "")).strip()
        direction_id = str(passage.get("direction", "")).strip()
        stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
        passage_time = parse_passage_datetime(passage.get("heurepassage"))
        if not trip_id or not line_id or not direction_id or passage_time is None:
            continue

        schedule = trip_schedule_for(gtfs, trip_id, line_id)
        departure_time_sec = schedule.get("departure_time_sec") if schedule else None
        arrival_time_sec = schedule.get("arrival_time_sec") if schedule else None
        calendar_service_date = calendar_service_date_for_trip(passage_time, schedule, gtfs)
        service_date = (
            service_date_for_departure(calendar_service_date, departure_time_sec)
            if departure_time_sec is not None
            else service_date_for_datetime(passage_time)
        )
        scheduled_trip_id = (
            str(schedule.get("trip_id") or normalize_gtfs_trip_id(trip_id)).strip()
            if schedule else trip_id
        )
        journey_direction = (
            schedule_direction_id(gtfs, schedule) or direction_id
            if schedule else direction_id
        )
        key = (service_date, line_id, journey_direction, scheduled_trip_id)

        hour_slot = (
            (departure_time_sec // 3600) % 24
            if departure_time_sec is not None
            else passage_time.hour
        )
        scheduled_duration_sec = schedule.get("scheduled_duration_sec") if schedule else None
        journey = journeys.setdefault(key, {
            "service_date": service_date,
            "line_id": line_id,
            "direction_id": journey_direction,
            "hour_slot": hour_slot,
            "trip_id": scheduled_trip_id,
            "vehicle_label": scheduled_trip_id,
            "departure_time_sec": departure_time_sec,
            "start_stop_id": schedule.get("first_stop_id") if schedule else None,
            "end_stop_id": schedule.get("last_stop_id") if schedule else None,
            "scheduled_duration_sec": scheduled_duration_sec,
            "effective_duration_sec": None,
            "duration_delta_sec": None,
            "start_delay_sec": None,
            "end_delay_sec": None,
            "start_delay_stop_id": None,
            "end_delay_stop_id": None,
            "end_delay_lead_sec": None,
            "is_suspect": False,
            "is_observed": True,
            "stop_delays": None,
            "_start": None,
            "_end": None,
            "_stops": {},
        })

        if schedule is None and passage_time.hour < journey["hour_slot"]:
            journey["hour_slot"] = passage_time.hour

        if schedule is None or schedule.get("arrival_time_sec") is None:
            continue
        if scheduled_trip_id not in stops_cache:
            stops_cache[scheduled_trip_id] = trip_stop_schedule(gtfs, schedule)
        # Retards à chaque arrêt (V3) : dernière estimation fraîche de chaque rang.
        # Une seule lecture de l'estimation pour l'arrêt et pour les extrémités
        # (`stop_delay_estimate`, `endpoint_estimate`).
        fresh = _fresh_estimate(
            passage, passage_time, schedule, stops_cache[scheduled_trip_id], calendar_service_date
        )
        if fresh is None:
            continue
        rank, delay, observed_at = _stop_delay(fresh, stops_cache[scheduled_trip_id])
        if rank not in journey["_stops"] or observed_at >= journey["_stops"][rank][0]:
            journey["_stops"][rank] = (observed_at, delay)
        estimate = _endpoint_delays(fresh, stops_cache[scheduled_trip_id])
        if estimate is None:
            continue
        position, start_delay, end_delay, observed_at = estimate
        # Départ : l'arrêt le plus proche de l'origine, puis l'estimation la plus récente.
        if start_delay is not None:
            candidate = (-position, observed_at, start_delay, stop_id)
            if journey["_start"] is None or candidate[:2] > journey["_start"][:2]:
                journey["_start"] = candidate
        # Arrivée : l'arrêt le plus proche du terminus, puis l'estimation la plus récente.
        if end_delay is not None:
            arrivals = stops_cache[scheduled_trip_id][1]
            lead = arrivals[-1] - arrivals[position]
            candidate = (position, observed_at, end_delay, stop_id, lead)
            if journey["_end"] is None or candidate[:2] > journey["_end"][:2]:
                journey["_end"] = candidate

    results = []
    for journey in journeys.values():
        start, end = journey.pop("_start"), journey.pop("_end")
        estimated_stops = journey.pop("_stops")
        if estimated_stops:
            stops = stops_cache[journey["trip_id"]]
            journey["stop_delays"] = stop_delays_record("estimation", stops, [
                estimated_stops[rank][1] if rank in estimated_stops else None
                for rank in range(len(stops[0]))
            ])
        if start is not None:
            journey["start_delay_sec"], journey["start_delay_stop_id"] = start[2], start[3]
        if end is not None:
            journey["end_delay_sec"], journey["end_delay_stop_id"] = end[2], end[3]
            journey["end_delay_lead_sec"] = end[4]
        # Avance impossible : annonce sous l'identifiant d'une autre course (voir constants).
        journey["is_suspect"] = any(
            delay is not None and delay < IMPLAUSIBLE_EARLY_SEC
            for delay in (journey["start_delay_sec"], journey["end_delay_sec"])
        )
        if journey["scheduled_duration_sec"] is not None:
            start_delay = journey["start_delay_sec"]
            end_delay = journey["end_delay_sec"]
            planned_duration = journey["scheduled_duration_sec"]
            if start_delay is not None and end_delay is not None and planned_duration is not None:
                effective_duration = planned_duration + end_delay - start_delay
                if effective_duration >= 0:
                    journey["effective_duration_sec"] = effective_duration
                    journey["duration_delta_sec"] = effective_duration - planned_duration
        results.append(journey)

    return sorted(results, key=lambda journey: (
        journey["service_date"],
        journey["line_id"],
        journey["hour_slot"],
        journey["departure_time_sec"] if journey["departure_time_sec"] is not None else -1,
        journey["direction_id"],
        journey["trip_id"],
    ))


def _served_ranks(stops: tuple[tuple[str, ...], list[int], list[int]], measure: dict) -> tuple[int, int]:
    """Rangs du premier et du dernier arrêt desservis d'un trajet modifié, retrouvés d'après
    la mesure (`served_*_stop_id`, décalage et durée restante prévus) ; course entière à défaut."""
    stop_ids, arrivals, departures = stops
    first, last = 0, len(stop_ids) - 1
    if measure.get("served_start_stop_id") is not None:
        first = next((
            rank for rank, stop_id in enumerate(stop_ids)
            if stop_id == measure["served_start_stop_id"]
            and departures[rank] - departures[0] == measure.get("served_start_offset_sec")
        ), first)
    if measure.get("served_end_stop_id") is not None:
        last = next((
            rank for rank, stop_id in enumerate(stop_ids)
            if stop_id == measure["served_end_stop_id"]
            and arrivals[-1] - arrivals[rank] == measure.get("served_end_lead_sec")
        ), last)
    return first, last


def attach_stop_delays(
    journeys: Iterable[dict], measured: dict[tuple[str, str], dict] | None, gtfs: dict | None,
) -> None:
    """Retards à chaque arrêt des fiches (V3, `doc/archives/plan-v3.md`, décision 1), en place.

    Une seule source par course : `mesure` si la course a au moins un arrêt daté par GPS
    (`stop_delays` de la mesure, `positions.measure_service_date`), sans aucune valeur estimée ;
    sinon les estimations `E` par arrêt d'`aggregate_trip_journeys` (`estimation`), sans les
    arrêts non desservis d'un trajet modifié ; sinon None. Écarts au tracé officiel
    (`detours` de la mesure) : gardés avec la source `mesure` seulement. À appeler après
    `apply_measured_endpoints` ; ne touche à aucun autre champ.
    """
    measured = measured or {}
    schedules = (gtfs or {}).get("trip_schedules", {})
    for journey in journeys:
        journey.setdefault("stop_delays", None)
        measure = measured.get((journey["service_date"], journey["trip_id"]))
        schedule = schedules.get(journey["trip_id"])
        if not measure or schedule is None:
            continue
        stops = trip_stop_schedule(gtfs, schedule)
        gps = measure.get("stop_delays")
        if gps and len(gps) == len(stops[0]) and any(delay is not None for delay in gps):
            journey["stop_delays"] = stop_delays_record("mesure", stops, list(gps), measure.get("detours"))
            continue
        estimated = journey["stop_delays"]
        if estimated and journey.get("route_modified"):
            first, last = _served_ranks(stops, measure)
            journey["stop_delays"] = stop_delays_record("estimation", stops, [
                delay if first <= rank <= last else None
                for rank, delay in enumerate(estimated["delay_sec"])
            ])


def _has_endpoint_measure(measure: dict) -> bool:
    """Mesure qui touche la fiche : extrémité mesurée, trajet modifié ou repli GPS (une course
    dont seuls des arrêts intermédiaires sont datés n'en change aucun champ)."""
    return (
        measure.get("start_delay_sec") is not None
        or measure.get("end_delay_sec") is not None
        or measure.get("served_start_stop_id") is not None
        or measure.get("served_end_stop_id") is not None
        or bool(measure.get("gps_fallback"))
    )


def apply_measured_endpoints(journeys: Iterable[dict], measured: dict[tuple[str, str], dict] | None) -> None:
    """Départ et arrivée mesurés par la position des véhicules (V2), à la place des estimations.

    `measured[(date de service, trip_id)]` : résultat de `positions.measured_endpoints`.
    Pour chaque extrémité : la mesure si elle existe, sinon l'estimation `E` ; la source
    (`mesure`, `estimation`, ou None sans valeur) et l'estimation sont gardées à côté
    (`start_delay_estimate_sec`, `end_delay_estimate_sec`). Une course prévue mais absente
    du flux des passages devient observée si elle a une mesure. La règle des annonces
    incohérentes (`is_suspect`) ne porte que sur les estimations : la position d'un véhicule
    ne dépend pas de l'identifiant annoncé. Modifie les fiches en place.

    Trajet modifié (`served_start_stop_id`, `served_end_stop_id` de la mesure) : la fiche
    décrit la partie desservie. Le côté modifié prend la mesure à l'arrêt desservi ou rien
    (l'estimation du premier arrêt ou du terminus prévus annonce un passage qui n'a pas eu
    lieu, elle reste dans `*_delay_estimate_sec`) ; `scheduled_duration_sec` devient la durée
    prévue de la partie desservie, `served_start_offset_sec` le décalage prévu de son premier
    arrêt. `route_modified` marque la fiche.

    Repli GPS (`gps_fallback` de la mesure, `positions.gps_fallback_arrival`) : en dernier
    recours, pour une course sans arrivée mesurée ni estimation `E`, hors trajet modifié côté
    arrivée. Source `repli_gps`, compté comme une arrivée estimée ; `end_delay_stop_id` =
    arrêt suivant le dernier relevé situé, `end_delay_lead_sec` = temps prévu restant
    jusqu'au terminus, `end_delay_estimate_sec` reste None.
    """
    measured = measured or {}
    for journey in journeys:
        journey["start_delay_estimate_sec"] = journey["start_delay_sec"]
        journey["end_delay_estimate_sec"] = journey["end_delay_sec"]
        journey["start_delay_source"] = "estimation" if journey["start_delay_sec"] is not None else None
        journey["end_delay_source"] = "estimation" if journey["end_delay_sec"] is not None else None
        journey["route_modified"] = False
        journey["served_start_offset_sec"] = 0
        measure = measured.get((journey["service_date"], journey["trip_id"]))
        if not measure or not _has_endpoint_measure(measure):
            continue
        start_modified = measure.get("served_start_stop_id") is not None
        end_modified = measure.get("served_end_stop_id") is not None
        if start_modified or end_modified:
            journey["route_modified"] = True
            journey["served_start_offset_sec"] = measure["served_start_offset_sec"]
            journey["scheduled_duration_sec"] = measure["served_duration_sec"]
        if measure.get("start_delay_sec") is not None or start_modified:
            measured_start = measure.get("start_delay_sec")
            journey["start_delay_sec"] = measured_start
            journey["start_delay_source"] = "mesure" if measured_start is not None else None
            journey["start_delay_stop_id"] = measure.get("served_start_stop_id") or journey["start_stop_id"]
        if measure.get("end_delay_sec") is not None or end_modified:
            measured_end = measure.get("end_delay_sec")
            journey["end_delay_sec"] = measured_end
            journey["end_delay_source"] = "mesure" if measured_end is not None else None
            journey["end_delay_stop_id"] = measure.get("served_end_stop_id") or journey["end_stop_id"]
            journey["end_delay_lead_sec"] = (
                (measure["served_end_lead_sec"] if end_modified else 0) if measured_end is not None else None
            )
        fallback = measure.get("gps_fallback")
        if fallback and journey["end_delay_sec"] is None and not end_modified:
            journey["end_delay_sec"] = fallback["end_delay_sec"]
            journey["end_delay_source"] = "repli_gps"
            journey["end_delay_stop_id"] = fallback["stop_id"]
            journey["end_delay_lead_sec"] = fallback["lead_sec"]
        journey["is_observed"] = True
        journey["is_suspect"] = any(
            journey[f"{side}_delay_source"] == "estimation"
            and journey[f"{side}_delay_sec"] < IMPLAUSIBLE_EARLY_SEC
            for side in ("start", "end")
        )
        journey["effective_duration_sec"] = journey["duration_delta_sec"] = None
        planned = journey["scheduled_duration_sec"]
        if planned is not None and journey["start_delay_sec"] is not None and journey["end_delay_sec"] is not None:
            effective = planned + journey["end_delay_sec"] - journey["start_delay_sec"]
            if effective >= 0:
                journey["effective_duration_sec"] = effective
                journey["duration_delta_sec"] = effective - planned
