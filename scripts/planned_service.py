"""Périodes où le GTFS prévoit au moins une course en circulation.

Sert à reconnaître une capture vide anormale : le flux temps réel ne publie aucun
passage alors que des courses devraient circuler (nuit du 02 au 03/12/2026 : flux vide
dès 00:54, alors que 32 courses étaient prévues à 01:00 et la dernière vers 01:45).
"""

from bisect import bisect_right
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

try:
    from scripts.gtfs_loader import get_active_service_ids
except ImportError:  # lancement direct depuis scripts/
    from gtfs_loader import get_active_service_ids


def planned_service_spans(gtfs: dict, calendar_date: date) -> list[tuple[datetime, datetime]]:
    """Périodes (heure de Paris, sans fuseau) où circule au moins une course du calendrier
    `calendar_date`, du départ prévu au premier arrêt à l'arrivée prévue au dernier.

    Un horaire GTFS au-delà de 24:00 tombe le lendemain (course de nuit du calendrier de la veille).
    """
    calendar_defined = bool(gtfs.get("calendar") or gtfs.get("calendar_dates"))
    active_services = get_active_service_ids(gtfs, calendar_date) if calendar_defined else None
    midnight = datetime.combine(calendar_date, time.min)
    intervals = []
    for schedule in gtfs.get("trip_schedules", {}).values():
        if active_services is not None and schedule.get("service_id") not in active_services:
            continue
        departure = schedule.get("departure_time_sec")
        arrival = schedule.get("arrival_time_sec")
        if not isinstance(departure, int) or not isinstance(arrival, int) or arrival < departure:
            continue
        intervals.append(
            (midnight + timedelta(seconds=departure), midnight + timedelta(seconds=arrival))
        )

    spans: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals):
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return spans


class PlannedService:
    """Dit si au moins une course prévue circule à un instant donné (heure de Paris).

    `gtfs_for_date` renvoie le GTFS en vigueur pour une date de calendrier, ou None si
    aucune version ne la couvre : la réponse est alors inconnue (None).
    """

    def __init__(self, gtfs_for_date: Callable[[date], dict | None]) -> None:
        self._gtfs_for_date = gtfs_for_date
        self._spans: dict[date, tuple[list[datetime], list[tuple[datetime, datetime]]] | None] = {}

    def _spans_for(self, calendar_date: date):
        if calendar_date not in self._spans:
            gtfs = self._gtfs_for_date(calendar_date)
            if gtfs is None:
                self._spans[calendar_date] = None
            else:
                spans = planned_service_spans(gtfs, calendar_date)
                self._spans[calendar_date] = ([start for start, _ in spans], spans)
        return self._spans[calendar_date]

    def is_running(self, local_time: datetime) -> bool | None:
        """True si une course prévue circule à `local_time` (heure de Paris, sans fuseau)."""
        local_time = local_time.replace(tzinfo=None)
        unknown = False
        # Calendrier du jour, et celui de la veille pour les courses après minuit (25:00…).
        for calendar_date in (local_time.date(), local_time.date() - timedelta(days=1)):
            entry = self._spans_for(calendar_date)
            if entry is None:
                unknown = True
                continue
            starts, spans = entry
            index = bisect_right(starts, local_time) - 1
            if index >= 0 and spans[index][1] >= local_time:
                return True
        return None if unknown else False
