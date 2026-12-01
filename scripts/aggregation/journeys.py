"""Fiches de courses : retard au départ, arrivée inférée par disparition au terminus."""

from collections.abc import Iterable
from datetime import datetime, time as datetime_time, timedelta, timezone

from scripts.aggregation.constants import ARRIVAL_ANNOUNCEMENT_TOLERANCE, PARIS_TIMEZONE
from scripts.aggregation.observations import (
    is_theoretical_passage,
    parse_passage_datetime,
    terminal_observation_time,
)
from scripts.aggregation.service_dates import (
    calendar_date_for_operational_service_date,
    calendar_service_date_for_passage,
    capture_time_in_paris,
    gtfs_service_time_utc,
    normalize_gtfs_trip_id,
    operational_service_date_for_departure,
    operational_service_date_for_datetime,
    schedule_direction_id,
    service_date_for_observation,
    trip_schedule_for,
)


def _departure_delay_sec(
    passage: dict, passage_time: datetime, schedule: dict
) -> int | None:
    """Retard au départ : heure estimée au premier arrêt − départ GTFS prévu."""
    if is_theoretical_passage(passage):
        return None
    departure_time_sec = schedule.get("departure_time_sec")
    if not isinstance(departure_time_sec, int):
        return None
    calendar_date = calendar_service_date_for_passage(
        passage_time, departure_time_sec, schedule.get("arrival_time_sec")
    )
    scheduled_departure = datetime.combine(calendar_date, datetime_time.min) + timedelta(
        seconds=departure_time_sec
    )
    return round((passage_time - scheduled_departure).total_seconds())

def aggregate_trip_journeys(
    passages: Iterable[dict],
    gtfs: dict | None,
    terminal_disappearance_times: dict[tuple[str, str, str, str], datetime] | None = None,
) -> list[dict]:
    """Build per-course summaries using terminal disappearance times for arrivals."""
    journeys: dict[tuple[str, str, str, str], dict] = {}

    for passage in passages:
        trip_id = str(passage.get("coursetheorique", "")).strip()
        line_id = str(passage.get("ligne", "")).strip()
        direction_id = str(passage.get("direction", "")).strip()
        stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
        passage_time = parse_passage_datetime(passage.get("heurepassage"))
        if not trip_id or not line_id or not direction_id or passage_time is None:
            continue

        schedule = trip_schedule_for(gtfs, trip_id, line_id)
        is_start = schedule is not None and stop_id == schedule.get("first_stop_id")
        is_end = schedule is not None and stop_id == schedule.get("last_stop_id")
        departure_time_sec = schedule.get("departure_time_sec") if schedule else None
        arrival_time_sec = schedule.get("arrival_time_sec") if schedule else None
        calendar_service_date = calendar_service_date_for_passage(
            passage_time, departure_time_sec, arrival_time_sec
        )
        service_date = (
            operational_service_date_for_departure(calendar_service_date, departure_time_sec)
            if departure_time_sec is not None
            else operational_service_date_for_datetime(passage_time)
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
            "is_observed": True,
            "_start_observation": None,
        })

        if schedule is None and passage_time.hour < journey["hour_slot"]:
            journey["hour_slot"] = passage_time.hour

        # L'arrivée est déduite de la disparition au terminus (voir
        # TerminalDisappearanceTracker) ; seul le départ est lu ici.
        if not is_start:
            continue
        start_delay = _departure_delay_sec(passage, passage_time, schedule)
        observation_time = terminal_observation_time(passage)
        if start_delay is None or observation_time is None:
            continue

        # La dernière estimation fraîche avant le départ est la plus fiable.
        current_observation = journey["_start_observation"]
        if current_observation is None or observation_time > current_observation[0]:
            journey["_start_observation"] = (observation_time, start_delay)

    results = []
    for journey in journeys.values():
        schedule = trip_schedule_for(gtfs, journey["trip_id"], journey["line_id"])
        if schedule:
            start_observation = journey["_start_observation"]
            if start_observation is not None:
                journey["start_delay_sec"] = start_observation[1]

            disappearance_key = (
                journey["service_date"],
                journey["line_id"],
                journey["direction_id"],
                journey["trip_id"],
            )
            disappeared_at = (terminal_disappearance_times or {}).get(disappearance_key)
            arrival_time_sec = schedule.get("arrival_time_sec")
            if disappeared_at is not None and arrival_time_sec is not None:
                calendar_service_date = calendar_date_for_operational_service_date(
                    journey["service_date"], int(schedule["departure_time_sec"])
                )
                scheduled_arrival = gtfs_service_time_utc(
                    calendar_service_date.isoformat(), int(arrival_time_sec)
                )
                if disappeared_at.tzinfo is None:
                    disappeared_at = disappeared_at.replace(tzinfo=PARIS_TIMEZONE).astimezone(
                        timezone.utc
                    )
                journey["end_delay_sec"] = round(
                    (disappeared_at - scheduled_arrival).total_seconds()
                )

            start_delay = journey["start_delay_sec"]
            end_delay = journey["end_delay_sec"]
            planned_duration = journey["scheduled_duration_sec"]
            if start_delay is not None and end_delay is not None and planned_duration is not None:
                effective_duration = planned_duration + end_delay - start_delay
                if effective_duration >= 0:
                    journey["effective_duration_sec"] = effective_duration
                    journey["duration_delta_sec"] = effective_duration - planned_duration

        journey.pop("_start_observation")
        results.append(journey)

    return sorted(results, key=lambda journey: (
        journey["service_date"],
        journey["line_id"],
        journey["hour_slot"],
        journey["departure_time_sec"] if journey["departure_time_sec"] is not None else -1,
        journey["direction_id"],
        journey["trip_id"],
    ))

class TerminalDisappearanceTracker:
    """Infer terminal arrival when an endpoint passage disappears between captures.

    Une disparition est retenue si :
    - elle survient entre deux captures rapprochées (`max_snapshot_gap`) et se
      confirme à la capture suivante ;
    - le dernier horaire annoncé pour ce passage au terminus était au plus
      `ARRIVAL_ANNOUNCEMENT_TOLERANCE` après la disparition. Un bus en avance
      (annoncé et disparu avant l'horaire GTFS) est donc compté ; un passage
      encore attendu bien plus tard (course supprimée, trou du flux) ne l'est pas.
    L'arrivée retenue est le milieu entre la dernière capture où le passage
    était présent et la première où il ne l'est plus.
    """

    def __init__(
        self,
        gtfs: dict,
        max_snapshot_gap: timedelta,
        line_filter: str | None = None,
        service_date_filter: str | None = None,
        service_date_from_filter: str | None = None,
        service_date_to_filter: str | None = None,
    ):
        self.gtfs = gtfs
        self.max_snapshot_gap = max_snapshot_gap
        self.line_filter = line_filter
        self.service_date_filter = service_date_filter
        self.service_date_from_filter = service_date_from_filter
        self.service_date_to_filter = service_date_to_filter
        self.previous_snapshot_time: datetime | None = None
        # clé → (dernière capture où le passage était présent, dernier horaire annoncé)
        self.last_seen: dict[tuple[str, str, str, str], tuple[datetime, datetime]] = {}
        self.pending_disappearances: dict[
            tuple[str, str, str, str], tuple[datetime, datetime]
        ] = {}
        self.disappearance_times: dict[tuple[str, str, str, str], datetime] = {}
        self.trip_schedule_cache: dict[tuple[str, str], dict | None] = {}

    def _terminal_sightings(self, passages: list[dict]) -> dict[tuple[str, str, str, str], datetime]:
        sightings = {}
        for passage in passages:
            if not isinstance(passage, dict):
                continue
            line_id = str(passage.get("ligne", "")).strip()
            trip_id = str(passage.get("coursetheorique", "")).strip()
            stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
            if not trip_id or not line_id or (self.line_filter and line_id != self.line_filter):
                continue

            schedule_key = (line_id, trip_id)
            if schedule_key not in self.trip_schedule_cache:
                self.trip_schedule_cache[schedule_key] = trip_schedule_for(
                    self.gtfs, trip_id, line_id
                )
            schedule = self.trip_schedule_cache[schedule_key]
            if (
                schedule is None
                or schedule.get("arrival_time_sec") is None
                or not schedule.get("last_stop_id")
                or schedule.get("first_stop_id") == schedule.get("last_stop_id")
                or stop_id != schedule.get("last_stop_id")
            ):
                continue

            service_date = service_date_for_observation(
                passage, self.gtfs, self.trip_schedule_cache
            )
            if service_date is None or not self._matches_service_date(service_date):
                continue
            passage_time = parse_passage_datetime(passage.get("heurepassage"))
            if passage_time is None:
                continue
            direction_id = schedule_direction_id(self.gtfs, schedule) or str(
                passage.get("direction", "")
            ).strip()
            scheduled_trip_id = str(
                schedule.get("trip_id") or normalize_gtfs_trip_id(trip_id)
            ).strip()
            key = (service_date, line_id, direction_id, scheduled_trip_id)
            # heurepassage : heure de Paris sans fuseau.
            sightings[key] = passage_time.replace(tzinfo=PARIS_TIMEZONE).astimezone(timezone.utc)
        return sightings

    def _matches_service_date(self, service_date: str) -> bool:
        if self.service_date_filter and service_date != self.service_date_filter:
            return False
        if self.service_date_from_filter and service_date < self.service_date_from_filter:
            return False
        if self.service_date_to_filter and service_date > self.service_date_to_filter:
            return False
        return True

    def observe_snapshot(self, snapshot_time: datetime, passages: list[dict]) -> None:
        capture_time = capture_time_in_paris(snapshot_time).astimezone(timezone.utc)
        sightings = self._terminal_sightings(passages)
        capture_gap = (
            capture_time - self.previous_snapshot_time
            if self.previous_snapshot_time is not None
            else None
        )

        for key, (first_missing_at, last_seen_at) in list(
            self.pending_disappearances.items()
        ):
            if key in sightings:
                self.pending_disappearances.pop(key, None)
                continue
            if (
                capture_gap is not None
                and timedelta(0) < capture_gap <= self.max_snapshot_gap
                and timedelta(0) < capture_time - first_missing_at <= self.max_snapshot_gap
                and timedelta(0) < first_missing_at - last_seen_at <= self.max_snapshot_gap
            ):
                self.disappearance_times[key] = last_seen_at + (
                    first_missing_at - last_seen_at
                ) / 2
            else:
                self.last_seen.pop(key, None)
            self.pending_disappearances.pop(key, None)

        for key, (last_seen_at, announced_arrival) in list(self.last_seen.items()):
            if key in sightings or key in self.pending_disappearances or key in self.disappearance_times:
                continue
            if (
                capture_gap is not None
                and timedelta(0) < capture_gap <= self.max_snapshot_gap
                and timedelta(0) < capture_time - last_seen_at <= self.max_snapshot_gap
                and announced_arrival <= capture_time + ARRIVAL_ANNOUNCEMENT_TOLERANCE
            ):
                self.pending_disappearances[key] = (capture_time, last_seen_at)
            else:
                self.last_seen.pop(key, None)

        for key, announced_arrival in sightings.items():
            if key not in self.disappearance_times:
                self.last_seen[key] = (capture_time, announced_arrival)

        self.previous_snapshot_time = capture_time
