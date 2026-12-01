"""Rapprochement GTFS des courses et calcul des dates de service et horaires."""

import re
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from functools import lru_cache

from scripts.gtfs_loader import get_active_service_ids
from scripts.aggregation.constants import PARIS_TIMEZONE, SERVICE_DAY_START_SECONDS
from scripts.aggregation.observations import parse_passage_datetime


@lru_cache(maxsize=65_536)
def operational_service_date_for_departure(calendar_date: date, departure_time_sec: int) -> str:
    day_offset, departure_seconds = divmod(departure_time_sec, 86400)
    if departure_seconds < SERVICE_DAY_START_SECONDS:
        day_offset -= 1
    return date.fromordinal(calendar_date.toordinal() + day_offset).isoformat()

def calendar_date_for_operational_service_date(
    service_date: str, departure_time_sec: int
) -> date:
    day_offset, clock_seconds = divmod(departure_time_sec, 86400)
    early_departure_offset = int(clock_seconds < SERVICE_DAY_START_SECONDS)
    return date.fromisoformat(service_date) - timedelta(
        days=day_offset - early_departure_offset
    )

@lru_cache(maxsize=262_144)
def calendar_service_date_for_passage(
    passage_time: datetime,
    departure_time_sec: int | None,
    arrival_time_sec: int | None = None,
) -> date:
    if departure_time_sec is None:
        return passage_time.date()

    arrival_time_sec = (
        arrival_time_sec
        if isinstance(arrival_time_sec, int) and arrival_time_sec >= departure_time_sec
        else departure_time_sec
    )
    # Arithmétique entière (secondes depuis l'origine du calendrier) : cette
    # fonction est appelée pour chaque passage de chaque capture.
    passage_day = passage_time.toordinal()
    passage_abs = (
        passage_day * 86400
        + passage_time.hour * 3600
        + passage_time.minute * 60
        + passage_time.second
        + passage_time.microsecond / 1_000_000
    )
    approximate_day = passage_day - departure_time_sec // 86400

    best_key = None
    best_day = approximate_day
    for candidate_day in (approximate_day - 1, approximate_day, approximate_day + 1):
        scheduled_departure = candidate_day * 86400 + departure_time_sec
        scheduled_arrival = candidate_day * 86400 + arrival_time_sec
        if passage_abs < scheduled_departure:
            distance = scheduled_departure - passage_abs
        elif passage_abs > scheduled_arrival:
            distance = passage_abs - scheduled_arrival
        else:
            distance = 0
        key = (distance, abs(passage_abs - scheduled_departure), candidate_day)
        if best_key is None or key < best_key:
            best_key, best_day = key, candidate_day
    return date.fromordinal(best_day)

def operational_service_date_for_datetime(passage_time: datetime) -> str:
    passage_seconds = (
        passage_time.hour * 3600
        + passage_time.minute * 60
        + passage_time.second
    )
    return (passage_time.date() - timedelta(
        days=int(passage_seconds < SERVICE_DAY_START_SECONDS)
    )).isoformat()

def service_date_for_passage(
    passage_time: datetime,
    departure_time_sec: int | None,
    arrival_time_sec: int | None = None,
) -> str:
    if departure_time_sec is None:
        return operational_service_date_for_datetime(passage_time)

    calendar_date = calendar_service_date_for_passage(
        passage_time, departure_time_sec, arrival_time_sec
    )
    return operational_service_date_for_departure(calendar_date, departure_time_sec)

_ESCAPED_CHARACTER = re.compile(r"_x([0-9A-Fa-f]{4})_")


def normalize_gtfs_trip_id(trip_id: str) -> str:
    """Décode les caractères échappés du flux temps réel (`_x0040_` → `@`, `_x00A3_` → `£`)."""
    return _ESCAPED_CHARACTER.sub(lambda match: chr(int(match.group(1), 16)), trip_id)

def trip_schedule_for(gtfs: dict | None, trip_id: str, line_id: str) -> dict | None:
    if not gtfs:
        return None
    schedules = gtfs.get("trip_schedules", {})
    gtfs_trip_id = normalize_gtfs_trip_id(trip_id)
    if gtfs_trip_id in schedules:
        return schedules[gtfs_trip_id]

    suffix = gtfs_trip_id.split("_")[-1]
    suffix_index = gtfs.get("trip_schedule_suffix_index", {})
    candidates = []
    for route_id, suffixes in suffix_index.items():
        route_name = gtfs.get("routes", {}).get(route_id, {}).get("route_short_name", "")
        if route_name != line_id:
            continue
        direction_schedules = suffixes.get(suffix, {})
        candidates.extend(direction_schedules.values())

    unique_schedules = {
        (
            candidate.get("first_stop_id"),
            candidate.get("last_stop_id"),
            candidate.get("departure_time_sec"),
            candidate.get("arrival_time_sec"),
        ): candidate
        for candidate in candidates
    }
    return next(iter(unique_schedules.values())) if len(unique_schedules) == 1 else None

def schedule_direction_id(gtfs: dict, schedule: dict) -> str:
    terminal = gtfs.get("stops", {}).get(schedule.get("last_stop_id"), {})
    return (
        str(terminal.get("stop_name", "")).strip()
        or str(schedule.get("direction_id", "")).strip()
    )

def service_date_for_observation(
    passage: dict,
    gtfs: dict,
    trip_schedule_cache: dict[tuple[str, str], dict | None],
) -> str | None:
    passage_time = parse_passage_datetime(passage.get("heurepassage"))
    line_id = str(passage.get("ligne", "")).strip()
    if passage_time is None or not line_id:
        return None

    trip_id = str(passage.get("coursetheorique", "")).strip()
    schedule_key = (line_id, trip_id)
    if schedule_key not in trip_schedule_cache:
        trip_schedule_cache[schedule_key] = trip_schedule_for(gtfs, trip_id, line_id)
    schedule = trip_schedule_cache[schedule_key]
    departure_time_sec = schedule.get("departure_time_sec") if schedule else None
    return service_date_for_passage(
        passage_time,
        departure_time_sec,
        schedule.get("arrival_time_sec") if schedule else None,
    )

def latest_gtfs_service_time(gtfs: dict, service_date: str | None = None) -> int:
    service_times = []
    operating_midnight = (
        datetime.combine(date.fromisoformat(service_date), datetime_time.min)
        if service_date
        else None
    )
    active_services_by_date = {}
    calendar_defined = bool(gtfs.get("calendar") or gtfs.get("calendar_dates"))
    for schedule in gtfs.get("trip_schedules", {}).values():
        departure_time_sec = schedule.get("departure_time_sec")
        if not isinstance(departure_time_sec, int) or departure_time_sec < 0:
            continue

        calendar_date = (
            calendar_date_for_operational_service_date(service_date, departure_time_sec)
            if service_date
            else None
        )
        if calendar_date is not None:
            calendar_date_key = calendar_date.isoformat()
            if calendar_date_key not in active_services_by_date:
                active_services_by_date[calendar_date_key] = get_active_service_ids(
                    gtfs, calendar_date
                )
            if calendar_defined and schedule.get("service_id") not in active_services_by_date[
                calendar_date_key
            ]:
                continue

        service_time = schedule.get("arrival_time_sec")
        if not isinstance(service_time, int):
            service_time = departure_time_sec
        if service_time < 0:
            continue
        if operating_midnight is None:
            service_times.append(service_time)
        else:
            service_midnight = datetime.combine(calendar_date, datetime_time.min)
            service_times.append(
                int((service_midnight + timedelta(seconds=service_time) - operating_midnight)
                    .total_seconds())
            )
    if not service_times:
        raise ValueError("Le GTFS ne contient aucun horaire exploitable pour fermer les lots journaliers")
    return max(service_times)

def service_date_close_time(service_date: str, latest_service_time: int, close_buffer: timedelta):
    local_midnight = datetime.combine(
        date.fromisoformat(service_date), datetime_time.min, tzinfo=PARIS_TIMEZONE
    )
    return local_midnight + timedelta(seconds=latest_service_time) + close_buffer

def capture_time_in_paris(snapshot_time: datetime) -> datetime:
    if snapshot_time.tzinfo is None:
        snapshot_time = snapshot_time.replace(tzinfo=timezone.utc)
    return snapshot_time.astimezone(PARIS_TIMEZONE)

def gtfs_service_time_utc(service_date: str, time_seconds: int) -> datetime:
    local_midnight = datetime.combine(
        date.fromisoformat(service_date), datetime_time.min, tzinfo=PARIS_TIMEZONE
    )
    return (local_midnight + timedelta(seconds=time_seconds)).astimezone(timezone.utc)
