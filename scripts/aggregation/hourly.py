"""Statistiques horaires par ligne, sens et heure de départ GTFS."""

import statistics
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time as datetime_time

from scripts.alerts_loader import alert_key, check_alert_overlap
from scripts.gtfs_loader import get_active_service_ids
from scripts.aggregation.constants import ON_TIME_DEPARTURE_MAX_DELAY_SEC
from scripts.aggregation.journeys import (
    aggregate_trip_journeys,
    apply_measured_endpoints,
    attach_stop_delays,
)
from scripts.aggregation.observations import parse_passage_datetime, parse_waiting_time
from scripts.aggregation.service_dates import (
    gtfs_calendar_date_for_service_date,
    service_date_for_datetime,
    schedule_direction_id,
    service_date_for_trip,
    trip_schedule_for,
)
from scripts.aggregation.store import deduplicate_passages


def departure_delay_metrics(start_delays: list[int]) -> dict:
    """Médiane, P90 et part des départs à l'heure (retard ≤ 2 min)."""
    if not start_delays:
        return {"median_delay_sec": 0, "p90_delay_sec": 0, "on_time_ratio": 0}
    sorted_delays = sorted(start_delays)
    p90_index = min(int(len(sorted_delays) * 0.9), len(sorted_delays) - 1)
    on_time_count = sum(
        1 for delay in sorted_delays if delay <= ON_TIME_DEPARTURE_MAX_DELAY_SEC
    )
    return {
        "median_delay_sec": int(statistics.median(sorted_delays)),
        "p90_delay_sec": sorted_delays[p90_index],
        "on_time_ratio": round(on_time_count / len(sorted_delays), 2),
    }

def status_color_for_duration_delta(delta_sec: float | int | None) -> str:
    if delta_sec is None:
        return "indisponible"
    if delta_sec < -300:
        return "bleu"
    if delta_sec <= 300:
        return "vert"
    if delta_sec <= 900:
        return "orange"
    return "rouge"

def aggregate_by_hour(
    snapshots: Iterable[dict],
    line_filter: str | None = None,
    gtfs: dict | None = None,
    raw_passages_count: int | None = None,
    already_deduplicated: bool = False,
    complete_service_dates: Iterable[str] | None = None,
    measured_endpoints: dict[tuple[str, str], dict] | None = None,
) -> tuple[list[dict], dict, list[dict]]:
    """
    Agrège les passages par (ligne, direction, heure de départ théorique).

    Toutes les observations d'une course sont regroupées dans son créneau de départ
    GTFS. Sans correspondance GTFS, l'heure de la première observation est utilisée
    comme approximation, une seule fois par course.

    `measured_endpoints[(date de service, trip_id)]` : départ et arrivée mesurés par la
    position des véhicules (V2, voir journeys.apply_measured_endpoints).

    Retourne les statistiques horaires, les compteurs de parsing et les fiches par course.
    """
    print("\nDédoublonnage des passages :")
    if already_deduplicated:
        deduplicated = snapshots
        if raw_passages_count is None:
            raw_passages_count = getattr(snapshots, "raw_passages_count", 0)
        journey_observations = (
            snapshots.iter_journey_observations()
            if hasattr(snapshots, "iter_journey_observations")
            else deduplicated
        )
    else:
        raw_passages_count = 0
        source_passages = []

        def counted_snapshots() -> Iterator[dict]:
            nonlocal raw_passages_count
            for passage in snapshots:
                raw_passages_count += 1
                source_passages.append(passage)
                yield passage

        deduplicated = deduplicate_passages(counted_snapshots())
        journey_observations = source_passages

    raw_passages_count = raw_passages_count or 0
    assignments = {}
    trip_schedule_cache = {}
    gtfs_matched_courses = set()
    fallback_courses = set()
    source_scopes = set()
    for passage in deduplicated:
        line_id = str(passage.get("ligne", "")).strip()
        direction_id = str(passage.get("direction", "")).strip()
        trip_id = str(passage.get("coursetheorique", "")).strip()
        passage_time = parse_passage_datetime(passage.get("heurepassage"))
        if (line_filter and line_id != line_filter) or not line_id or not passage_time:
            continue

        raw_service_date = passage_time.date().isoformat()
        civil_service_date = service_date_for_datetime(passage_time)
        if not direction_id or not trip_id:
            source_scopes.add((civil_service_date, line_id))
            continue
        course_key = (raw_service_date, line_id, direction_id, trip_id)
        schedule_key = (line_id, trip_id)
        if schedule_key not in trip_schedule_cache:
            trip_schedule_cache[schedule_key] = trip_schedule_for(gtfs, trip_id, line_id)
        schedule = trip_schedule_cache[schedule_key]
        departure_time_sec = schedule.get("departure_time_sec") if schedule else None

        if departure_time_sec is not None:
            service_date = service_date_for_trip(passage_time, schedule, gtfs)
            assignments[course_key] = {
                "service_date": service_date,
                "hour_slot": (departure_time_sec // 3600) % 24,
                "schedule": schedule,
            }
            source_scopes.add((service_date, line_id))
            gtfs_matched_courses.add(course_key)
        else:
            current = assignments.get(course_key)
            if current is None or passage_time < current["first_observation"]:
                assignments[course_key] = {
                    "service_date": civil_service_date,
                    "hour_slot": passage_time.hour,
                    "schedule": None,
                    "first_observation": passage_time,
                }
            source_scopes.add((assignments[course_key]["service_date"], line_id))
            fallback_courses.add(course_key)

    if gtfs is not None:
        print(
            f"  ✓ Correspondances GTFS : {len(gtfs_matched_courses)} courses; "
            f"{len(fallback_courses)} sans correspondance"
        )

    groups = defaultdict(list)
    parsed_count = 0
    skipped_count = 0
    gtfs_mapped_count = 0
    fallback_count = 0

    for passage in deduplicated:
        line_id = str(passage.get("ligne", "")).strip()
        direction = str(passage.get("direction", "")).strip()
        if (line_filter and line_id != line_filter) or not line_id or not direction:
            continue

        if parse_waiting_time(passage.get("delaipassage")) is None:
            skipped_count += 1
            continue
        parsed_count += 1

        trip_id = str(passage.get("coursetheorique", "")).strip()
        passage_time = parse_passage_datetime(passage.get("heurepassage"))
        if passage_time is None:
            continue

        course_key = (passage_time.date().isoformat(), line_id, direction, trip_id)
        assignment = assignments.get(course_key)
        if assignment is None:
            service_date = service_date_for_datetime(passage_time)
            hour_slot = passage_time.hour
            fallback_count += 1
        else:
            service_date = assignment["service_date"]
            hour_slot = assignment["hour_slot"]
            if assignment["schedule"] is not None:
                gtfs_mapped_count += 1
            else:
                fallback_count += 1

        key = (service_date, line_id, direction, hour_slot)
        groups[key].append(trip_id)

    print(f"\nPassages (après dédoublonnage) :")
    print(f"  ✓ {parsed_count} passages exploitables")
    print(f"  ⚠ {skipped_count} ignorés (attente affichée en heure 'XhYY' ou invalide)")
    print(
        f"  📊 Classement : {gtfs_mapped_count} observations via GTFS, "
        f"{fallback_count} via l'heure de première observation"
    )

    stats_list = []
    for (date_str, line_id, direction, hour_slot), trip_ids_seen in sorted(groups.items()):
        if not trip_ids_seen:
            continue

        trip_ids = {trip_id for trip_id in trip_ids_seen if trip_id}
        stat = {
            "service_date": date_str,
            "line_id": line_id,
            "direction_id": direction,
            "hour_slot": hour_slot,
            "trip_count": len(trip_ids),
            "scheduled_trip_count": 0,
            "observation_count": len(trip_ids_seen),
            # Retards au départ, renseignés après le calcul des courses.
            "median_delay_sec": 0,
            "p90_delay_sec": 0,
            "on_time_ratio": 0,
            "status_color": "indisponible",
            "has_alert": False,
            "alert_label": "",
        }
        stats_list.append(stat)

    scheduled_counts = defaultdict(int)
    scheduled_journeys = {}
    if gtfs:
        # Courses prévues, affichées en « prévu » si elles n'ont pas été vues :
        # - dates complètes (pipeline journalier, une date close à la fois) : toutes les
        #   lignes, y compris celles dont aucune course n'a été vue ce jour-là (ligne de
        #   nuit pendant l'ancienne pause de collecte, ligne sans temps réel…) ;
        # - sinon (export) : seulement les lignes observées à cette date, car une date en
        #   bordure de la période lue n'a que quelques observations et serait remplacée.
        complete_dates = set(complete_service_dates or ())
        scoped_dates_by_line = defaultdict(set)
        for service_date, line_id in source_scopes:
            scoped_dates_by_line[line_id].add(service_date)
        active_services_by_date = {}
        for trip_id, schedule in gtfs.get("trip_schedules", {}).items():
            route = gtfs.get("routes", {}).get(schedule.get("route_id"), {})
            line_id = str(route.get("route_short_name", "")).strip()
            service_id = schedule.get("service_id")
            if not line_id or not service_id or (line_filter and line_id != line_filter):
                continue
            service_dates = complete_dates | scoped_dates_by_line.get(line_id, set())
            if not service_dates:
                continue
            departure_time_sec = schedule.get("departure_time_sec")
            if not isinstance(departure_time_sec, int) or departure_time_sec < 0:
                continue
            direction = schedule_direction_id(gtfs, schedule)
            if not direction:
                continue
            hour_slot = (departure_time_sec // 3600) % 24
            for service_date in service_dates:
                calendar_date = gtfs_calendar_date_for_service_date(
                    service_date, departure_time_sec
                )
                calendar_date_key = calendar_date.isoformat()
                if calendar_date_key not in active_services_by_date:
                    active_services_by_date[calendar_date_key] = get_active_service_ids(
                        gtfs, calendar_date
                    )
                if service_id not in active_services_by_date[calendar_date_key]:
                    continue
                scheduled_counts[(service_date, line_id, direction, hour_slot)] += 1
                # La ligne entre dans le périmètre remplacé, même sans observation.
                source_scopes.add((service_date, line_id))
                scheduled_journeys[(service_date, line_id, trip_id)] = {
                    "service_date": service_date,
                    "line_id": line_id,
                    "direction_id": direction,
                    "hour_slot": hour_slot,
                    "trip_id": trip_id,
                    "vehicle_label": trip_id,
                    "departure_time_sec": departure_time_sec,
                    "start_stop_id": schedule.get("first_stop_id"),
                    "end_stop_id": schedule.get("last_stop_id"),
                    "scheduled_duration_sec": schedule.get("scheduled_duration_sec"),
                    "effective_duration_sec": None,
                    "duration_delta_sec": None,
                    "start_delay_sec": None,
                    "end_delay_sec": None,
                    "start_delay_stop_id": None,
                    "end_delay_stop_id": None,
                    "end_delay_lead_sec": None,
                    "is_suspect": False,
                    "is_observed": False,
                    "stop_delays": None,
                }

    stats_by_key = {
        (stat["service_date"], stat["line_id"], stat["direction_id"], stat["hour_slot"]): stat
        for stat in stats_list
    }
    for (service_date, line_id, direction, hour_slot), scheduled_trip_count in sorted(
        scheduled_counts.items()
    ):
        key = (service_date, line_id, direction, hour_slot)
        stat = stats_by_key.get(key)
        if stat is None:
            stat = {
                "service_date": service_date,
                "line_id": line_id,
                "direction_id": direction,
                "hour_slot": hour_slot,
                "trip_count": 0,
                "scheduled_trip_count": 0,
                "observation_count": 0,
                "median_delay_sec": 0,
                "p90_delay_sec": 0,
                "on_time_ratio": 0,
                "status_color": "indisponible",
                "has_alert": False,
                "alert_label": "",
            }
            stats_by_key[key] = stat
            stats_list.append(stat)
        stat["scheduled_trip_count"] += scheduled_trip_count

    parsing_stats = {
        "raw_passages_count": raw_passages_count,
        "valid_delays_count": parsed_count,
        "ignored_passages_count": skipped_count,
        "scheduled_trip_count": sum(scheduled_counts.values()),
        "gtfs_matched_course_count": len(gtfs_matched_courses),
        "fallback_course_count": len(fallback_courses),
        "replacement_scopes": [
            {"service_date": service_date, "line_id": line_id}
            for service_date, line_id in sorted(source_scopes)
        ],
    }

    journey_passages = (
        passage for passage in journey_observations
        if (not line_filter or passage.get("ligne", "") == line_filter)
        and str(passage.get("ligne", "")).strip()
        and str(passage.get("direction", "")).strip()
    )
    trip_journeys = aggregate_trip_journeys(journey_passages, gtfs)
    trip_journeys_by_key = dict(scheduled_journeys)
    for journey in trip_journeys:
        key = (journey["service_date"], journey["line_id"], journey["trip_id"])
        scheduled_journey = trip_journeys_by_key.get(key)
        if scheduled_journey is None:
            trip_journeys_by_key[key] = journey
            continue
        for field in (
            "vehicle_label",
            "effective_duration_sec",
            "duration_delta_sec",
            "start_delay_sec",
            "end_delay_sec",
            "start_delay_stop_id",
            "end_delay_stop_id",
            "end_delay_lead_sec",
            "is_suspect",
            "stop_delays",
        ):
            scheduled_journey[field] = journey[field]
        scheduled_journey["is_observed"] = True
    apply_measured_endpoints(trip_journeys_by_key.values(), measured_endpoints)
    attach_stop_delays(trip_journeys_by_key.values(), measured_endpoints, gtfs)
    trip_journeys = sorted(trip_journeys_by_key.values(), key=lambda journey: (
        journey["service_date"],
        journey["line_id"],
        journey["hour_slot"],
        journey["departure_time_sec"] if journey["departure_time_sec"] is not None else -1,
        journey["direction_id"],
        journey["trip_id"],
    ))
    duration_deltas_by_stat = defaultdict(list)
    start_delays_by_stat = defaultdict(list)
    for journey in trip_journeys:
        if journey.get("is_suspect"):
            continue  # annonce incohérente : conservée dans la fiche, hors statistiques
        key = (
            journey["service_date"],
            journey["line_id"],
            journey["direction_id"],
            journey["hour_slot"],
        )
        if journey["duration_delta_sec"] is not None:
            duration_deltas_by_stat[key].append(journey["duration_delta_sec"])
        if journey["start_delay_sec"] is not None:
            start_delays_by_stat[key].append(journey["start_delay_sec"])

    for stat in stats_list:
        key = (stat["service_date"], stat["line_id"], stat["direction_id"], stat["hour_slot"])
        stat.update(departure_delay_metrics(start_delays_by_stat.get(key, [])))
        duration_deltas = duration_deltas_by_stat.get(key, [])
        median_duration_delta = statistics.median(duration_deltas) if duration_deltas else None
        stat["median_duration_delta_sec"] = median_duration_delta
        stat["estimated_trip_count"] = len(duration_deltas)
        stat["status_color"] = status_color_for_duration_delta(median_duration_delta)
    stats_list.sort(key=lambda stat: (
        stat["service_date"],
        stat["line_id"],
        stat["direction_id"],
        stat["hour_slot"],
    ))
    parsing_stats["trip_journey_count"] = len(trip_journeys)
    parsing_stats["estimated_trip_journey_count"] = sum(
        journey["duration_delta_sec"] is not None for journey in trip_journeys
    )
    parsing_stats["journeys_missing_terminal_observation"] = sum(
        journey["scheduled_duration_sec"] is not None
        and journey["duration_delta_sec"] is None
        for journey in trip_journeys
    )
    return stats_list, parsing_stats, trip_journeys

def annotate_stats_with_alerts(
    stats_list: list[dict],
    alerts: list[dict],
    reference_date: datetime | None = None,
) -> None:
    """
    Enrichit chaque créneau horaire avec has_alert et alert_label.

    Pour chaque ligne de stats, vérifie si une alerte active chevauche
    le créneau (date, ligne, heure). Si oui, pose has_alert=True et
    alert_label avec le titre de l'alerte (ou les deux premiers titres
    s'il y a plusieurs alertes).

    Modifie stats_list en place.
    """
    for stat in stats_list:
        service_date = date.fromisoformat(stat["service_date"])
        hour_slot = stat["hour_slot"]
        overlapping = check_alert_overlap(
            alerts,
            service_date.isoformat(),
            stat["line_id"],
            hour_slot,
            reference_date or datetime.combine(service_date, datetime_time(hour_slot)),
        )
        overlapping = list({alert_key(alert) or id(alert): alert for alert in overlapping}.values())

        if overlapping:
            stat["has_alert"] = True
            titles = [a.get("titre", "") for a in overlapping if a.get("titre")]
            if len(titles) == 1:
                stat["alert_label"] = titles[0]
            elif titles:
                stat["alert_label"] = ", ".join(titles[:2])
            else:
                stat["alert_label"] = f"{len(overlapping)} alerte(s) active(s)"
