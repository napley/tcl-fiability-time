#!/usr/bin/env python3
"""
Diagnostic du flux temps réel et de la mesure des retards au départ et à l'arrivée.

Sur une période de captures, le rapport indique :

1. si `type` = `T` est bien l'horaire théorique (heure annoncée égale à l'horaire
   GTFS), contrairement aux estimations `E` ;
2. le délai entre la dernière annonce d'un passage au terminus et sa disparition
   du flux : ce délai de retrait explique pourquoi la disparition n'est pas
   utilisée comme heure d'arrivée ;
3. la couverture et la répartition des retards au départ et à l'arrivée calculés
   comme dans l'agrégation (dernière estimation E près des terminus, voir
   scripts/aggregation/journeys.py), avec la part mesurée au terminus même.

Usage :
    python3 scripts/diagnose_journeys.py --input-dir data/tcl-passages \\
        [--date-from 2026-12-02] [--date-to 2026-12-02] [--lines T1,C3,TB11] [--csv out.csv]

Sans --date-from, la veille (date UTC des captures) : dernière journée de captures complète.
"""

import argparse
import csv
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.aggregation.constants import PARIS_TIMEZONE
from scripts.aggregation.journeys import endpoint_estimate, trip_stop_schedule
from scripts.aggregation.observations import is_theoretical_passage, parse_passage_datetime
from scripts.aggregation.service_dates import calendar_service_date_for_passage, trip_schedule_for
from scripts.aggregation.sources import iter_snapshot_documents
from scripts.env_files import gtfs_dir, load_env_files, sources_dir
from scripts.gtfs_loader import load_gtfs_file
from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, list_versions, select_version

SCHEDULE_MATCH_TOLERANCE = timedelta(seconds=30)
MAX_CAPTURE_GAP = timedelta(minutes=5)


@dataclass
class TripTrack:
    line_id: str
    trip_id: str
    service_day: date
    stop_count: int
    scheduled_departure: datetime                 # heure de Paris sans fuseau
    scheduled_arrival: datetime
    terminus_sightings: dict[int, tuple[str, datetime]] = field(default_factory=dict)
    start: tuple | None = None                    # (-rang, observé à, retard, arrêt)
    end: tuple | None = None                      # (rang, observé à, retard, arrêt)


def _passage_type(passage: dict) -> str:
    return "T" if is_theoretical_passage(passage) else (str(passage.get("type", "")).strip().upper() or "?")


def collect_tracks(captures, gtfs: dict, lines: set[str] | None):
    """Lit les captures et renvoie (heures de capture Paris, suivi par course, concordance des types)."""
    capture_times: list[datetime] = []
    trips: dict[tuple[str, str, date], TripTrack] = {}
    schedule_cache: dict[tuple[str, str], dict | None] = {}
    stops_cache: dict[str, tuple] = {}
    type_matches = defaultdict(lambda: [0, 0])    # type → [annonces = horaire GTFS, annonces]

    for index, (snapshot_time, passages) in enumerate(captures):
        if snapshot_time.tzinfo is None:
            snapshot_time = snapshot_time.replace(tzinfo=timezone.utc)
        capture_times.append(snapshot_time.astimezone(PARIS_TIMEZONE).replace(tzinfo=None))
        for passage in passages:
            line_id = str(passage.get("ligne", "")).strip()
            trip_id = str(passage.get("coursetheorique", "")).strip()
            if not line_id or not trip_id or (lines and line_id not in lines):
                continue
            cache_key = (line_id, trip_id)
            if cache_key not in schedule_cache:
                schedule_cache[cache_key] = trip_schedule_for(gtfs, trip_id, line_id)
            schedule = schedule_cache[cache_key]
            announced = parse_passage_datetime(passage.get("heurepassage"))
            if not schedule or schedule.get("arrival_time_sec") is None or announced is None:
                continue
            gtfs_trip_id = schedule.get("trip_id") or trip_id
            if gtfs_trip_id not in stops_cache:
                stops_cache[gtfs_trip_id] = trip_stop_schedule(gtfs, schedule)
            stops = stops_cache[gtfs_trip_id]
            service_day = calendar_service_date_for_passage(
                announced, schedule["departure_time_sec"], schedule["arrival_time_sec"]
            )
            midnight = datetime.combine(service_day, datetime.min.time())
            key = (line_id, gtfs_trip_id, service_day)
            track = trips.get(key)
            if track is None:
                track = trips[key] = TripTrack(
                    line_id, gtfs_trip_id, service_day, len(stops[0]),
                    midnight + timedelta(seconds=schedule["departure_time_sec"]),
                    midnight + timedelta(seconds=schedule["arrival_time_sec"]),
                )

            stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
            kind = _passage_type(passage)
            if stop_id in (schedule["first_stop_id"], schedule["last_stop_id"]):
                scheduled = (
                    track.scheduled_departure if stop_id == schedule["first_stop_id"]
                    else track.scheduled_arrival
                )
                matches = type_matches[kind]
                matches[1] += 1
                matches[0] += abs(announced - scheduled) <= SCHEDULE_MATCH_TOLERANCE
            if stop_id == schedule["last_stop_id"]:
                track.terminus_sightings[index] = (kind, announced)

            estimate = endpoint_estimate(
                {**passage, "_snapshot_time": snapshot_time}, announced, schedule, stops
            )
            if estimate is None:
                continue
            position, start_delay, end_delay, observed_at = estimate
            if start_delay is not None:
                candidate = (-position, observed_at, start_delay, stop_id)
                if track.start is None or candidate[:2] > track.start[:2]:
                    track.start = candidate
            if end_delay is not None:
                candidate = (position, observed_at, end_delay, stop_id)
                if track.end is None or candidate[:2] > track.end[:2]:
                    track.end = candidate
    return capture_times, trips, dict(type_matches)


def removal_lag(track: TripTrack, capture_times: list[datetime]) -> tuple[str, float] | None:
    """(type du dernier relevé, minutes entre dernière annonce et disparition) au terminus."""
    sightings = track.terminus_sightings
    if not sightings:
        return None
    last = max(sightings)
    if last + 1 >= len(capture_times) or capture_times[last + 1] - capture_times[last] > MAX_CAPTURE_GAP:
        return None
    vanished_at = capture_times[last] + (capture_times[last + 1] - capture_times[last]) / 2
    kind, announced = sightings[last]
    return kind, (vanished_at - announced).total_seconds() / 60


def analyse(capture_times, trips, type_matches) -> tuple[dict, list[dict]]:
    counts = Counter()
    start_delays, end_delays = [], []
    lags = defaultdict(list)
    rows = []
    for track in trips.values():
        counts["trips"] += 1
        lag = removal_lag(track, capture_times)
        if lag:
            lags[lag[0]].append(lag[1])
        row = {"line_id": track.line_id, "trip_id": track.trip_id, "service_day": track.service_day.isoformat()}
        if track.start is not None:
            counts["start"] += 1
            counts["start_at_origin"] += track.start[0] == 0
            start_delays.append(track.start[2])
            row.update(start_delay_sec=track.start[2], start_stop_id=track.start[3])
        if track.end is not None:
            counts["end"] += 1
            counts["end_at_terminus"] += track.end[0] == track.stop_count - 1
            end_delays.append(track.end[2])
            row.update(end_delay_sec=track.end[2], end_stop_id=track.end[3])
        counts["duration"] += track.start is not None and track.end is not None
        rows.append(row)
    return {
        "captures": len(capture_times),
        "counts": counts,
        "type_matches": type_matches,
        "lags": dict(lags),
        "start_delays": start_delays,
        "end_delays": end_delays,
    }, rows


def _distribution(values: list[float], unit_seconds: bool = True) -> str:
    if not values:
        return "aucune valeur"
    ordered = sorted(value / 60 if unit_seconds else value for value in values)
    quantile = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]
    return (
        f"médiane {statistics.median(ordered):+.1f} min, P10 {quantile(0.1):+.1f}, "
        f"P90 {quantile(0.9):+.1f} (n={len(ordered)})"
    )


def print_report(summary: dict) -> None:
    counts = summary["counts"]
    percent = lambda part, whole: f"{part / whole:.0%}" if whole else "—"
    trips = counts["trips"]
    print(f"{summary['captures']} captures, {trips} courses suivies\n")

    print("1. Types aux terminus : part des annonces égales à l'horaire GTFS (±30 s)")
    for kind, (matching, total) in sorted(summary["type_matches"].items()):
        print(f"   {kind} : {percent(matching, total)} (n={total})")
    print("   → T proche de 100 % : horaires théoriques ; E : estimations temps réel.\n")

    print("2. Délai de retrait du flux au terminus (disparition − dernière annonce)")
    for kind, lags in sorted(summary["lags"].items()):
        print(f"   dernier relevé {kind} : {_distribution(lags, unit_seconds=False)}")
    print("   → délai régulier quel que soit le type : la disparition ne date pas l'arrivée.\n")

    print("3. Retards mesurés comme dans l'agrégation")
    print(f"   départ : {percent(counts['start'], trips)} des courses, "
          f"dont {percent(counts['start_at_origin'], counts['start'])} au premier arrêt — "
          f"{_distribution(summary['start_delays'])}")
    print(f"   arrivée : {percent(counts['end'], trips)} des courses, "
          f"dont {percent(counts['end_at_terminus'], counts['end'])} au terminus — "
          f"{_distribution(summary['end_delays'])}")
    print(f"   durée complète estimée : {percent(counts['duration'], trips)} des courses")


def _gtfs_for(gtfs_dir: Path, gtfs_file: Path | None, day: date) -> dict | None:
    if gtfs_file:
        return load_gtfs_file(gtfs_file)
    version = select_version(list_versions(gtfs_dir), day)
    return load_gtfs_file(version.path if version else gtfs_dir / CURRENT_GTFS_FILENAME)


def default_capture_date(now: datetime | None = None) -> date:
    """Veille de `now` en UTC (date des noms de captures) : dernière journée de captures complète."""
    current = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    return current.date() - timedelta(days=1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnostic du flux et des retards aux terminus")
    parser.add_argument("--input-dir", type=Path, default=None,
                        help="Captures (défaut : TCL_DATA_DIR, sinon data)")
    parser.add_argument("--date-from", type=date.fromisoformat, default=None,
                        help="Date UTC de capture (incluse, défaut : la veille)")
    parser.add_argument("--date-to", type=date.fromisoformat, help="Date UTC de capture (incluse, défaut : --date-from)")
    parser.add_argument("--lines", help="Lignes à suivre, séparées par des virgules (défaut : toutes)")
    parser.add_argument("--gtfs-dir", type=Path, default=None,
                        help="GTFS (défaut : TCL_DATA_DIR/gtfs, sinon data/gtfs)")
    parser.add_argument("--gtfs-file", type=Path, help="Archive GTFS précise (défaut : version en vigueur)")
    parser.add_argument("--csv", type=Path, help="Écrit le détail par course dans ce fichier")
    args = parser.parse_args()
    load_env_files()
    args.input_dir = args.input_dir or sources_dir()
    args.gtfs_dir = args.gtfs_dir or gtfs_dir()
    args.date_from = args.date_from or default_capture_date()
    date_to = args.date_to or args.date_from

    gtfs = _gtfs_for(args.gtfs_dir, args.gtfs_file, args.date_from)
    if not gtfs:
        print("❌ GTFS introuvable", file=sys.stderr)
        return 1
    lines = {line.strip() for line in args.lines.split(",")} if args.lines else None
    def captures():
        # Progression comme le pipeline : la lecture des archives prend plusieurs minutes.
        for count, (snapshot_time, _, _, passages) in enumerate(
            iter_snapshot_documents(args.input_dir, args.date_from, date_to), start=1
        ):
            if count == 1 or count % 100 == 0:
                print(f"  Captures lues : {count} (dernière : {snapshot_time:%Y-%m-%d %H:%M} UTC)", flush=True)
            yield snapshot_time, passages

    capture_times, trips, type_matches = collect_tracks(captures(), gtfs, lines)
    summary, rows = analyse(capture_times, trips, type_matches)
    print()
    print_report(summary)

    if args.csv:
        fields = ["line_id", "trip_id", "service_day", "start_delay_sec", "start_stop_id",
                  "end_delay_sec", "end_stop_id"]
        with args.csv.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nDétail par course : {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
