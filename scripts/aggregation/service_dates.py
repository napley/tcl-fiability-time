"""Rapprochement GTFS des courses et calcul des dates de service et horaires.

Date de service d'une course = date civile (heure de Paris) de son départ prévu
au premier arrêt. Les horaires GTFS au-delà de 24:00 (courses de nuit rattachées
au calendrier de la veille) tombent donc sur le jour civil suivant.
"""

import re
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from functools import lru_cache

from scripts.gtfs_loader import get_active_service_ids
from scripts.aggregation.constants import PARIS_TIMEZONE
from scripts.aggregation.observations import parse_passage_datetime


@lru_cache(maxsize=65_536)
def service_date_for_departure(calendar_date: date, departure_time_sec: int) -> str:
    """Date civile du départ : jour du calendrier GTFS + jours au-delà de 24:00."""
    return date.fromordinal(calendar_date.toordinal() + departure_time_sec // 86400).isoformat()


def gtfs_calendar_date_for_service_date(service_date: str, departure_time_sec: int) -> date:
    """Jour du calendrier GTFS d'une course partant à la date civile donnée."""
    return date.fromisoformat(service_date) - timedelta(days=departure_time_sec // 86400)


def calendar_service_date_for_passage(
    passage_time: datetime,
    departure_time_sec: int | None,
    arrival_time_sec: int | None = None,
) -> date:
    """Jour du calendrier GTFS le plus proche du passage, sans consulter le calendrier."""
    if departure_time_sec is None:
        return passage_time.date()
    return _candidate_calendar_days(passage_time, departure_time_sec, arrival_time_sec)[0][0]


def _service_runs_on(gtfs: dict, service_id: str, calendar_date: date) -> bool:
    # Cache rangé dans le GTFS : une version du GTFS, un jeu de services actifs par jour.
    cache = gtfs.setdefault("_active_service_ids_by_date", {})
    if calendar_date not in cache:
        cache[calendar_date] = get_active_service_ids(gtfs, calendar_date)
    return service_id in cache[calendar_date]


def calendar_service_date_for_trip(
    passage_time: datetime,
    schedule: dict | None,
    gtfs: dict | None,
) -> date:
    """Jour du calendrier GTFS de la course : le plus proche du passage parmi ceux où elle circule.

    Une course qui ne circule pas certains jours (car 5001, course 420 de 20:14, service
    des 4, 5, 9, 10… du mois) annoncée le 09/12 à 06:30 est plus proche du 08/12 à 20:14,
    jour sans service : elle reste au 09/12. Si aucun des jours candidats n'est actif
    (calendrier absent ou incomplet), le plus proche est retenu.

    Un passage à moins de `OBVIOUS_CALENDAR_DAY_MAX_SEC` de l'horaire du jour le plus proche
    reste à ce jour, quoi qu'en dise le calendrier : les autres candidats sont alors à près
    de 24 h. Le calendrier d'une version du GTFS ne vaut pas pour les jours suivants : PL1
    `981_PL1B-003KB_00201007` (03:40), retirée les 05 et 06/12 dans le GTFS du 04/12 mais
    annoncée le 05/12, était rattachée au 04/12 à 03:40 (191 passages écartés au recalcul
    du 11/12/2026).
    """
    departure_time_sec = schedule.get("departure_time_sec") if schedule else None
    if departure_time_sec is None:
        return passage_time.date()
    arrival_time_sec = schedule.get("arrival_time_sec")
    candidates, nearest_distance = _candidate_calendar_days(
        passage_time, departure_time_sec, arrival_time_sec
    )
    if nearest_distance <= OBVIOUS_CALENDAR_DAY_MAX_SEC:
        return candidates[0]
    service_id = schedule.get("service_id")
    if gtfs and service_id and (gtfs.get("calendar") or gtfs.get("calendar_dates")):
        for candidate in candidates:
            if _service_runs_on(gtfs, service_id, candidate):
                return candidate
    return candidates[0]


# Écart au-delà duquel le calendrier départage les jours candidats (voir
# calendar_service_date_for_trip) : bien plus qu'un retard ou une annonce anticipée
# (flux d'environ 90 min), bien moins que les 18 h qui séparent alors le jour suivant.
OBVIOUS_CALENDAR_DAY_MAX_SEC = 6 * 3600


@lru_cache(maxsize=262_144)
def _candidate_calendar_days(
    passage_time: datetime,
    departure_time_sec: int,
    arrival_time_sec: int | None = None,
) -> tuple[tuple[date, date, date], float]:
    """Veille, jour et lendemain possibles du calendrier GTFS, du plus proche au plus éloigné,
    et l'écart en secondes entre le passage et la course prévue le plus proche (0 pendant la course)."""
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

    ranked = []
    for candidate_day in (approximate_day - 1, approximate_day, approximate_day + 1):
        scheduled_departure = candidate_day * 86400 + departure_time_sec
        scheduled_arrival = candidate_day * 86400 + arrival_time_sec
        if passage_abs < scheduled_departure:
            distance = scheduled_departure - passage_abs
        elif passage_abs > scheduled_arrival:
            distance = passage_abs - scheduled_arrival
        else:
            distance = 0
        ranked.append((distance, abs(passage_abs - scheduled_departure), candidate_day))
    ranked.sort()
    return tuple(date.fromordinal(candidate_day) for *_, candidate_day in ranked), ranked[0][0]

def service_date_for_datetime(passage_time: datetime) -> str:
    """Date de service sans horaire GTFS : date civile du passage."""
    return passage_time.date().isoformat()

def service_date_for_passage(
    passage_time: datetime,
    departure_time_sec: int | None,
    arrival_time_sec: int | None = None,
) -> str:
    if departure_time_sec is None:
        return service_date_for_datetime(passage_time)

    calendar_date = calendar_service_date_for_passage(
        passage_time, departure_time_sec, arrival_time_sec
    )
    return service_date_for_departure(calendar_date, departure_time_sec)


def service_date_for_trip(passage_time: datetime, schedule: dict | None, gtfs: dict | None) -> str:
    """Date de service d'un passage rapproché d'une course GTFS (calendrier de la course compris)."""
    departure_time_sec = schedule.get("departure_time_sec") if schedule else None
    if departure_time_sec is None:
        return service_date_for_datetime(passage_time)
    return service_date_for_departure(
        calendar_service_date_for_trip(passage_time, schedule, gtfs), departure_time_sec
    )

_ESCAPED_CHARACTER = re.compile(r"_x([0-9A-Fa-f]{4})_")


def normalize_gtfs_trip_id(trip_id: str) -> str:
    """Décode les caractères échappés du flux temps réel (`_x0040_` → `@`, `_x00A3_` → `£`)."""
    return _ESCAPED_CHARACTER.sub(lambda match: chr(int(match.group(1), 16)), trip_id)

def trip_schedule_for(gtfs: dict | None, trip_id: str, line_id: str) -> dict | None:
    """Horaire GTFS de la course, par trip_id exact uniquement.

    Pas de repli sur le dernier segment du trip_id (ex. 00201005) : il numérote
    une course dans chaque service et désigne des courses différentes d'un service
    à l'autre (550_T4A-174AB_02201005 observée à 05:10, 550_T4A-172AE_02201005
    prévue à 17:24).

    La ligne annoncée (`route_id` ou nom court) doit être celle de la course : les cars ont
    des numéros courts (`410`) que chaque version du GTFS réattribue, et les captures du
    lendemain matin sont lues avec le GTFS de la journée calculée.
    """
    if not gtfs:
        return None
    schedule = gtfs.get("trip_schedules", {}).get(normalize_gtfs_trip_id(trip_id))
    if schedule is None:
        return None
    route_id = schedule.get("route_id")
    route = gtfs.get("routes", {}).get(route_id)
    if route and line_id not in (route_id, str(route.get("route_short_name", "")).strip()):
        return None
    return schedule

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
    return service_date_for_trip(passage_time, trip_schedule_cache[schedule_key], gtfs)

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
            gtfs_calendar_date_for_service_date(service_date, departure_time_sec)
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
