#!/usr/bin/env python3
"""
Diagnostic du flux temps réel aux terminus de départ et d'arrivée.

Suit, capture après capture, le passage de chaque course au premier arrêt et au
terminus pour vérifier les hypothèses du calcul :

1. `type` = `T` signifie-t-il « horaire théorique » ? (l'heure annoncée d'un
   passage `T` est-elle égale à l'horaire GTFS, contrairement aux passages `E` ?)
2. Au terminus, l'écart à l'arrivée dépend-il du type du dernier relevé ? Un
   passage théorique qui disparaît à l'heure prévue donnerait un écart nul.
3. Au départ, combien de courses ont une estimation `E` fraîche (retard au départ
   calculable) et combien pourraient être mesurées par la disparition du passage
   au premier arrêt ? Les deux méthodes concordent-elles ?

Usage :
    python3 scripts/diagnose_journeys.py --input-dir data/tcl-passages \\
        --date-from 2026-12-02 [--date-to 2026-12-02] [--lines T1,C3,TB11] [--csv out.csv]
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

from scripts.aggregation.constants import ARRIVAL_ANNOUNCEMENT_TOLERANCE, PARIS_TIMEZONE
from scripts.aggregation.observations import (
    is_theoretical_passage,
    parse_passage_datetime,
    terminal_observation_time,
)
from scripts.aggregation.service_dates import calendar_service_date_for_passage, trip_schedule_for
from scripts.aggregation.sources import iter_snapshot_documents
from scripts.gtfs_loader import load_gtfs_file
from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, list_versions, select_version

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCHEDULE_MATCH_TOLERANCE = timedelta(seconds=30)
MAX_CAPTURE_GAP = timedelta(minutes=5)
# Une disparition pile à l'horaire donne ±1 min (milieu de deux captures espacées de 2 min).
ON_SCHEDULE_WINDOW_SEC = 90


@dataclass
class EndpointTrack:
    """Relevés d'un passage (une course à un terminus) au fil des captures."""
    scheduled_at: datetime                      # horaire GTFS, heure de Paris sans fuseau
    sightings: dict[int, tuple[str, datetime, bool]] = field(default_factory=dict)
    # index de capture → (type, heure annoncée, relevé frais)


@dataclass
class TripTracks:
    line_id: str
    trip_id: str
    service_day: date
    start: EndpointTrack
    end: EndpointTrack


def _passage_type(passage: dict) -> str:
    return "T" if is_theoretical_passage(passage) else (str(passage.get("type", "")).strip().upper() or "?")


def collect_tracks(captures, gtfs: dict, lines: set[str] | None):
    """Lit les captures et renvoie (heures de capture Paris, suivis par course)."""
    capture_times: list[datetime] = []
    trips: dict[tuple[str, str, date], TripTracks] = {}
    schedule_cache: dict[tuple[str, str], dict | None] = {}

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
            if not schedule or schedule.get("arrival_time_sec") is None:
                continue
            stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
            if stop_id == schedule["first_stop_id"]:
                endpoint = "start"
            elif stop_id == schedule["last_stop_id"]:
                endpoint = "end"
            else:
                continue
            announced = parse_passage_datetime(passage.get("heurepassage"))
            if announced is None:
                continue
            service_day = calendar_service_date_for_passage(
                announced, schedule["departure_time_sec"], schedule["arrival_time_sec"]
            )
            key = (line_id, schedule.get("trip_id") or trip_id, service_day)
            if key not in trips:
                midnight = datetime.combine(service_day, datetime.min.time())
                trips[key] = TripTracks(
                    line_id, key[1], service_day,
                    EndpointTrack(midnight + timedelta(seconds=schedule["departure_time_sec"])),
                    EndpointTrack(midnight + timedelta(seconds=schedule["arrival_time_sec"])),
                )
            track = getattr(trips[key], endpoint)
            fresh = terminal_observation_time({
                "_snapshot_time": snapshot_time, "last_update_fme": passage.get("last_update_fme"),
            }) is not None
            track.sightings[index] = (_passage_type(passage), announced, fresh)
    return capture_times, trips


def disappearance(track: EndpointTrack, capture_times: list[datetime]):
    """(heure de disparition, dernier relevé) si confirmée par deux captures rapprochées."""
    if not track.sightings:
        return None
    last = max(track.sightings)
    if last + 2 >= len(capture_times) or (last + 1) in track.sightings or (last + 2) in track.sightings:
        return None
    t_last, t_missing, t_confirm = capture_times[last], capture_times[last + 1], capture_times[last + 2]
    if t_missing - t_last > MAX_CAPTURE_GAP or t_confirm - t_missing > MAX_CAPTURE_GAP:
        return None
    return t_last + (t_missing - t_last) / 2, track.sightings[last]


def analyse(capture_times, trips) -> tuple[dict, list[dict]]:
    """Calcule les indicateurs globaux et une ligne de détail par course."""
    type_matches = defaultdict(lambda: [0, 0])   # type → [relevés égaux à l'horaire GTFS, relevés]
    end_delays_by_type = defaultdict(list)       # type du dernier relevé → écarts à l'arrivée (s)
    start_estimates, start_disappearances, method_gaps = [], [], []
    counts = Counter()
    rows = []

    for trip in trips.values():
        for name in ("start", "end"):
            track = getattr(trip, name)
            for passage_type, announced, _ in track.sightings.values():
                stats = type_matches[passage_type]
                stats[1] += 1
                stats[0] += abs(announced - track.scheduled_at) <= SCHEDULE_MATCH_TOLERANCE

        row = {"line_id": trip.line_id, "trip_id": trip.trip_id, "service_day": trip.service_day.isoformat()}

        # Départ
        start = trip.start
        estimate = None
        if start.sightings:
            counts["start_seen"] += 1
            fresh_estimates = [
                (index, announced) for index, (kind, announced, fresh) in start.sightings.items()
                if kind == "E" and fresh
            ]
            if fresh_estimates:
                estimate = round((max(fresh_estimates)[1] - start.scheduled_at).total_seconds())
                counts["start_estimate"] += 1
                start_estimates.append(estimate)
        departed = disappearance(start, capture_times)
        start_by_disappearance = (
            round((departed[0] - start.scheduled_at).total_seconds()) if departed else None
        )
        if start_by_disappearance is not None:
            counts["start_disappearance"] += 1
            start_disappearances.append(start_by_disappearance)
            if estimate is not None:
                method_gaps.append(abs(start_by_disappearance - estimate))
        row.update({
            "start_types": "".join(sorted({kind for kind, _, _ in start.sightings.values()})),
            "start_delay_estimate_sec": estimate,
            "start_delay_disappearance_sec": start_by_disappearance,
        })

        # Arrivée
        end = trip.end
        arrival = None
        if end.sightings:
            counts["end_seen"] += 1
            arrived = disappearance(end, capture_times)
            if arrived:
                arrived_at, (kind, announced, _) = arrived
                accepted = announced <= arrived_at + ARRIVAL_ANNOUNCEMENT_TOLERANCE
                counts["end_accepted" if accepted else "end_rejected"] += 1
                if accepted:
                    arrival = round((arrived_at - end.scheduled_at).total_seconds())
                    end_delays_by_type[kind].append(arrival)
                row["end_last_type"] = kind
        row["end_delay_sec"] = arrival
        rows.append(row)

    summary = {
        "captures": len(capture_times),
        "trips": len(trips),
        "counts": counts,
        "type_matches": dict(type_matches),
        "end_delays_by_type": dict(end_delays_by_type),
        "start_estimates": start_estimates,
        "start_disappearances": start_disappearances,
        "method_gaps": method_gaps,
    }
    return summary, rows


def _distribution(values: list[int]) -> str:
    if not values:
        return "aucune valeur"
    ordered = sorted(values)
    quantile = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]
    on_schedule = sum(abs(value) <= ON_SCHEDULE_WINDOW_SEC for value in ordered)
    return (
        f"n={len(ordered)}, médiane {statistics.median(ordered) / 60:+.1f} min, "
        f"P10 {quantile(0.1) / 60:+.1f}, P90 {quantile(0.9) / 60:+.1f}, "
        f"à ±1,5 min de l'horaire : {on_schedule / len(ordered):.0%}"
    )


def print_report(summary: dict) -> None:
    counts = summary["counts"]
    percent = lambda part, whole: f"{part / whole:.0%}" if whole else "—"
    print(f"{summary['captures']} captures, {summary['trips']} courses suivies\n")

    print("1. Type des passages aux terminus (hypothèse T = théorique)")
    for kind, (matching, total) in sorted(summary["type_matches"].items()):
        print(f"   type {kind} : {total} relevés, heure annoncée = horaire GTFS (±30 s) : {percent(matching, total)}")
    print("   → hypothèse confirmée si T est proche de 100 % et E nettement plus bas.\n")

    print("2. Arrivée au terminus")
    print(f"   courses vues au terminus : {counts['end_seen']}; disparition retenue : "
          f"{percent(counts['end_accepted'], counts['end_seen'])}; rejetée (encore annoncée plus tard) : "
          f"{percent(counts['end_rejected'], counts['end_seen'])}")
    for kind, delays in sorted(summary["end_delays_by_type"].items()):
        print(f"   dernier relevé {kind} : {_distribution(delays)}")
    print("   → si le dernier relevé est surtout T et presque toujours à ±1,5 min de l'horaire,\n"
          "     l'arrivée reflète l'horaire et non le bus.\n")

    print("3. Retard au départ")
    print(f"   courses vues au premier arrêt : {counts['start_seen']}")
    print(f"   avec estimation E fraîche (méthode actuelle) : "
          f"{percent(counts['start_estimate'], counts['start_seen'])} — {_distribution(summary['start_estimates'])}")
    print(f"   avec disparition au premier arrêt : "
          f"{percent(counts['start_disappearance'], counts['start_seen'])} — "
          f"{_distribution(summary['start_disappearances'])}")
    gaps = summary["method_gaps"]
    if gaps:
        print(f"   écart entre les deux méthodes : médiane {statistics.median(gaps) / 60:.1f} min (n={len(gaps)})")


def _gtfs_for(gtfs_dir: Path, gtfs_file: Path | None, day: date) -> dict | None:
    if gtfs_file:
        return load_gtfs_file(gtfs_file)
    version = select_version(list_versions(gtfs_dir), day)
    return load_gtfs_file(version.path if version else gtfs_dir / CURRENT_GTFS_FILENAME)


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnostic du flux aux terminus de départ et d'arrivée")
    parser.add_argument("--input-dir", type=Path, default=PROJECT_ROOT / "data" / "tcl-passages")
    parser.add_argument("--date-from", type=date.fromisoformat, required=True, help="Date UTC de capture (incluse)")
    parser.add_argument("--date-to", type=date.fromisoformat, help="Date UTC de capture (incluse, défaut : --date-from)")
    parser.add_argument("--lines", help="Lignes à suivre, séparées par des virgules (défaut : toutes)")
    parser.add_argument("--gtfs-dir", type=Path, default=PROJECT_ROOT / "data" / "gtfs")
    parser.add_argument("--gtfs-file", type=Path, help="Archive GTFS précise (défaut : version en vigueur)")
    parser.add_argument("--csv", type=Path, help="Écrit le détail par course dans ce fichier")
    args = parser.parse_args()
    date_to = args.date_to or args.date_from

    gtfs = _gtfs_for(args.gtfs_dir, args.gtfs_file, args.date_from)
    if not gtfs:
        print("❌ GTFS introuvable", file=sys.stderr)
        return 1
    lines = {line.strip() for line in args.lines.split(",")} if args.lines else None
    captures = (
        (snapshot_time, passages)
        for snapshot_time, _, _, passages in iter_snapshot_documents(args.input_dir, args.date_from, date_to)
    )
    capture_times, trips = collect_tracks(captures, gtfs, lines)
    summary, rows = analyse(capture_times, trips)
    print()
    print_report(summary)

    if args.csv:
        fields = ["line_id", "trip_id", "service_day", "start_types", "start_delay_estimate_sec",
                  "start_delay_disappearance_sec", "end_last_type", "end_delay_sec"]
        with args.csv.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nDétail par course : {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
