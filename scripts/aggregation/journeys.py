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
    if fresh is None:
        return None
    position, passage_seconds, observed_at = fresh
    _, arrivals, departures = stops
    scheduled = departures[0] if position == 0 else arrivals[position]
    return position, round(passage_seconds - scheduled), observed_at


def aggregate_trip_journeys(passages: Iterable[dict], gtfs: dict | None) -> list[dict]:
    """Fiches de courses : retards au départ et à l'arrivée estimés, durée complète."""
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
            "_start": None,
            "_end": None,
        })

        if schedule is None and passage_time.hour < journey["hour_slot"]:
            journey["hour_slot"] = passage_time.hour

        if schedule is None or schedule.get("arrival_time_sec") is None:
            continue
        if scheduled_trip_id not in stops_cache:
            stops_cache[scheduled_trip_id] = trip_stop_schedule(gtfs, schedule)
        estimate = endpoint_estimate(
            passage, passage_time, schedule, stops_cache[scheduled_trip_id], calendar_service_date
        )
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
        if not measure:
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
