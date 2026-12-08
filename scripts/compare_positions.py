#!/usr/bin/env python3
"""
Compare les estimations temps réel (`E`) aux passages déduits des positions des véhicules.

Étape 4 de la V2 (ROADMAP) : avant d'utiliser les positions pour mesurer les passages,
vérifier course par course ce qu'elles disent face aux estimations du flux des passages.
Pour chaque course présente dans les deux flux, aux mêmes arrêts :

- **départ** : sortie d'un rayon de 250 m autour du premier arrêt (le véhicule attend
  souvent à l'écart du poteau ; la traversée du rayon ajoute environ 30 s) ;
- **arrêts 2 à N** : relevé le plus proche de l'arrêt, à moins de 80 m ;
- **terminus** : entrée dans un rayon de 150 m.

Chaque passage GPS est daté au milieu de l'intervalle entre deux relevés (±30 s à 60 s
d'intervalle) ; un intervalle de plus de 3 min est écarté. Le retard estimé est celui
de la dernière annonce `E` à cet arrêt (les annonces `T` sont l'horaire théorique).

Premier constat (08/12/2026, 04/12 sur T1 et 115) : au premier arrêt, `E` reprend
l'horaire prévu jusqu'au départ (+0,0 min annoncé, +2,2 et +3,7 min réels), et reste en
avance sur le passage réel aux arrêts suivants ; au terminus, les deux concordent.

Usage :
    python3 scripts/compare_positions.py [--date-from 2026-12-04] [--date-to 2026-12-04]
        [--lines T1,115] [--max-rank 6] [--csv out.csv]
"""

import argparse
import csv
import json
import lzma
import math
import re
import statistics
import sys
import tarfile
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.aggregation.constants import PARIS_TIMEZONE
from scripts.aggregation.observations import is_theoretical_passage, parse_passage_datetime
from scripts.aggregation.service_dates import calendar_service_date_for_passage, normalize_gtfs_trip_id
from scripts.aggregation.sources import iter_snapshot_documents
from scripts.env_files import gtfs_dir, load_env_files, sources_dir, vehicles_dir
from scripts.gtfs_loader import load_gtfs_file
from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, list_versions, select_version

DEPARTURE_RADIUS_M = 250
STOP_RADIUS_M = 80
TERMINUS_RADIUS_M = 150
MAX_GAP = timedelta(minutes=3)

VEHICLE_FILE = re.compile(r"(\d{8})T\d{6}\.\d+Z\.vm\.json(\.xz)?$")
VEHICLE_ARCHIVE = re.compile(r"(\d{4}-\d{2}-\d{2})\.vm\.tar(\.xz)?$")
DATA_FRAME_DAY = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})")
LINE_REF = re.compile(r"::([^:]+):")

Point = tuple[float, float]


def distance_m(a: Point, b: Point) -> float:
    """Distance approchée en mètres (projection équirectangulaire, suffisante à l'échelle d'une ville)."""
    dlat = math.radians(b[0] - a[0])
    dlon = math.radians(b[1] - a[1]) * math.cos(math.radians(a[0]))
    return 6_371_000 * math.hypot(dlat, dlon)


def _midpoint(before: datetime, after: datetime) -> datetime | None:
    return before + (after - before) / 2 if after - before <= MAX_GAP else None


def gps_departure(track: list[tuple[datetime, Point]], stop: Point) -> datetime | None:
    """Sortie du rayon de départ, après au moins un relevé à l'intérieur."""
    for index in range(1, len(track)):
        if distance_m(stop, track[index][1]) > DEPARTURE_RADIUS_M:
            if distance_m(stop, track[index - 1][1]) <= DEPARTURE_RADIUS_M:
                return _midpoint(track[index - 1][0], track[index][0])
            return None  # vu pour la première fois déjà hors du rayon
    return None


def gps_passage(track: list[tuple[datetime, Point]], stop: Point) -> datetime | None:
    """Relevé le plus proche de l'arrêt, s'il en est à moins de STOP_RADIUS_M."""
    if not track:
        return None
    moment, closest = min(((t, distance_m(stop, p)) for t, p in track), key=lambda item: item[1])
    return moment if closest <= STOP_RADIUS_M else None


def gps_arrival(track: list[tuple[datetime, Point]], stop: Point) -> datetime | None:
    """Entrée dans le rayon du terminus, après au moins un relevé à l'extérieur."""
    for index in range(1, len(track)):
        if distance_m(stop, track[index][1]) <= TERMINUS_RADIUS_M:
            if distance_m(stop, track[index - 1][1]) > TERMINUS_RADIUS_M:
                return _midpoint(track[index - 1][0], track[index][0])
            return None
    return None


def vehicle_positions(document: dict) -> Iterator[tuple[str, str, date, datetime, Point]]:
    """(ligne, course GTFS, jour du calendrier GTFS, heure de Paris sans fuseau, position)."""
    try:
        deliveries = document["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"]
    except (KeyError, TypeError):
        return
    for delivery in deliveries:
        for activity in delivery.get("VehicleActivity") or []:
            journey = activity.get("MonitoredVehicleJourney") or {}
            frame = journey.get("FramedVehicleJourneyRef") or {}
            ref = str(frame.get("DatedVehicleJourneyRef", ""))
            day = DATA_FRAME_DAY.search(str((frame.get("DataFrameRef") or {}).get("value", "")))
            line = LINE_REF.search(str((journey.get("LineRef") or {}).get("value", "")))
            location = journey.get("VehicleLocation") or {}
            recorded = str(activity.get("RecordedAtTime", ""))
            if "::" not in ref or not day or not line or location.get("Latitude") is None:
                continue
            try:
                moment = datetime.fromisoformat(recorded[:19]).replace(tzinfo=timezone.utc)
                point = (float(location["Latitude"]), float(location["Longitude"]))
            except (ValueError, TypeError, KeyError):
                continue
            trip = normalize_gtfs_trip_id(ref.split("::", 1)[1].rsplit(":", 1)[0])
            yield (
                line.group(1), trip, date(*map(int, day.groups())),
                moment.astimezone(PARIS_TIMEZONE).replace(tzinfo=None), point,
            )


def iter_vehicle_documents(directory: Path, day_from: date, day_to: date) -> Iterator[dict]:
    """Instantanés des positions (archives `.vm.tar.xz`, anciennes `.vm.tar`, fichiers du jour)."""
    def in_range(day: date) -> bool:
        return day_from <= day <= day_to

    for path in sorted(directory.glob("*.vm.tar*")):
        match = VEHICLE_ARCHIVE.match(path.name)
        if not match or not in_range(date.fromisoformat(match.group(1))):
            continue
        print(f"  Positions : {path.name}", flush=True)
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                if member.isfile() and VEHICLE_FILE.search(member.name):
                    handle = archive.extractfile(member)
                    if handle is not None:
                        yield _vehicle_document(member.name, handle.read())
    for path in sorted(directory.glob("*.vm.json.xz")):
        match = VEHICLE_FILE.search(path.name)
        if match and in_range(datetime.strptime(match.group(1), "%Y%m%d").date()):
            yield _vehicle_document(path.name, path.read_bytes())


def _vehicle_document(name: str, content: bytes) -> dict:
    try:
        return json.loads(lzma.decompress(content) if name.endswith(".xz") else content)
    except (lzma.LZMAError, json.JSONDecodeError):
        print(f"⚠ Instantané illisible ignoré : {name}", file=sys.stderr)
        return {}


def compare_trip(
    stops: tuple[tuple[str, ...], list[int], list[int]],
    coordinates: dict[str, Point],
    calendar_day: date,
    announced: dict[str, datetime],
    track: list[tuple[datetime, Point]],
    max_rank: int,
) -> dict[str, tuple[int | None, int | None]]:
    """Retards (estimé, GPS) en secondes par étape : `depart`, `2`…`max_rank`, `terminus`."""
    stop_ids, arrivals, departures = stops
    midnight = datetime.combine(calendar_day, datetime.min.time())
    track = sorted(track)

    def delay(moment: datetime | None, scheduled_sec: int) -> int | None:
        return None if moment is None else round((moment - (midnight + timedelta(seconds=scheduled_sec))).total_seconds())

    steps: list[tuple[str, int, int, object]] = [("depart", 0, departures[0], gps_departure)]
    steps += [(str(rank), rank - 1, departures[rank - 1], gps_passage)
              for rank in range(2, min(max_rank, len(stop_ids) - 1) + 1)]
    steps.append(("terminus", len(stop_ids) - 1, arrivals[-1], gps_arrival))

    result = {}
    for label, index, scheduled_sec, locate in steps:
        stop_id = stop_ids[index]
        position = coordinates.get(stop_id)
        gps = delay(locate(track, position), scheduled_sec) if position else None
        estimated = delay(announced.get(stop_id), scheduled_sec)
        if gps is not None or estimated is not None:
            result[label] = (estimated, gps)
    return result


def _gtfs_for(gtfs_dir_path: Path, gtfs_file: Path | None, day: date) -> dict | None:
    if gtfs_file:
        return load_gtfs_file(gtfs_file)
    version = select_version(list_versions(gtfs_dir_path), day)
    return load_gtfs_file(version.path if version else gtfs_dir_path / CURRENT_GTFS_FILENAME)


def _quantiles(values: list[int]) -> str:
    if not values:
        return "—"
    ordered = sorted(values)
    count = len(ordered)
    return (f"médiane {statistics.median(ordered) / 60:+.1f} min, P10 {ordered[count // 10] / 60:+.1f}, "
            f"P90 {ordered[count * 9 // 10] / 60:+.1f} (n={count})")


def print_report(results: dict[str, list[dict]]) -> None:
    for line_id in sorted(results):
        trips = results[line_id]
        labels = ["depart"] + sorted({k for t in trips for k in t if k.isdigit()}, key=int) + ["terminus"]
        print(f"\nLigne {line_id} : {len(trips)} course(s) dans les deux flux")
        for label in labels:
            pairs = [t[label] for t in trips if label in t]
            both = [(e, g) for e, g in pairs if e is not None and g is not None]
            name = {"depart": "départ (arrêt 1)", "terminus": "terminus"}.get(label, f"arrêt {label}")
            print(f"  {name}")
            print(f"    estimé − prévu : {_quantiles([e for e, _ in pairs if e is not None])}")
            print(f"    GPS − prévu    : {_quantiles([g for _, g in pairs if g is not None])}")
            print(f"    estimé − GPS   : {_quantiles([e - g for e, g in both])}")


def default_day(now: datetime | None = None) -> date:
    """Veille, heure de Paris (journée de service terminée)."""
    current = now.astimezone(PARIS_TIMEZONE) if now else datetime.now(PARIS_TIMEZONE)
    return current.date() - timedelta(days=1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Estimations E face aux passages déduits des positions des véhicules")
    parser.add_argument("--date-from", type=date.fromisoformat, default=None,
                        help="Premier jour du calendrier GTFS (défaut : la veille, heure de Paris)")
    parser.add_argument("--date-to", type=date.fromisoformat, help="Dernier jour (défaut : --date-from)")
    parser.add_argument("--lines", help="Lignes, séparées par des virgules (défaut : toutes)")
    parser.add_argument("--max-rank", type=int, default=6, help="Dernier rang d'arrêt comparé après le départ (défaut : 6)")
    parser.add_argument("--input-dir", type=Path, default=None, help="Captures des passages (défaut : TCL_DATA_DIR)")
    parser.add_argument("--vehicles-dir", type=Path, default=None, help="Positions (défaut : TCL_VEHICLES_DIR)")
    parser.add_argument("--gtfs-dir", type=Path, default=None, help="GTFS (défaut : TCL_DATA_DIR/gtfs)")
    parser.add_argument("--gtfs-file", type=Path, help="Archive GTFS précise (défaut : version en vigueur)")
    parser.add_argument("--csv", type=Path, help="Écrit le détail par course et par étape")
    args = parser.parse_args()
    if args.max_rank < 2:
        parser.error("--max-rank doit valoir au moins 2")
    load_env_files()
    day_from = args.date_from or default_day()
    day_to = args.date_to or day_from
    lines = {line.strip() for line in args.lines.split(",")} if args.lines else None

    gtfs = _gtfs_for(args.gtfs_dir or gtfs_dir(), args.gtfs_file, day_from)
    if not gtfs:
        print("❌ GTFS introuvable", file=sys.stderr)
        return 1
    coordinates = {stop_id: (stop["stop_lat"], stop["stop_lon"])
                   for stop_id, stop in gtfs["stops"].items() if "stop_lat" in stop}

    # Positions d'abord : seules les courses suivies par le flux des véhicules sont gardées.
    tracks: dict[tuple[str, date], dict[datetime, Point]] = defaultdict(dict)
    trip_lines: dict[str, str] = {}
    for document in iter_vehicle_documents(args.vehicles_dir or vehicles_dir(), day_from - timedelta(days=1),
                                           day_to + timedelta(days=1)):
        for line_id, trip_id, calendar_day, moment, point in vehicle_positions(document):
            if day_from <= calendar_day <= day_to and (lines is None or line_id in lines) \
                    and trip_id in gtfs["trip_stop_times"]:
                tracks[(trip_id, calendar_day)][moment] = point
                trip_lines[trip_id] = line_id
    print(f"  Courses vues dans les positions : {len(tracks)}")

    announced: dict[tuple[str, date], dict[str, tuple[datetime, datetime]]] = defaultdict(dict)
    for count, (snapshot_time, _, _, passages) in enumerate(iter_snapshot_documents(
            args.input_dir or sources_dir(), day_from, day_to + timedelta(days=1)), start=1):
        if count % 100 == 0:
            print(f"  Captures lues : {count} (dernière : {snapshot_time:%Y-%m-%d %H:%M} UTC)", flush=True)
        for passage in passages:
            trip_id = normalize_gtfs_trip_id(str(passage.get("coursetheorique", "")).strip())
            if trip_id not in trip_lines or is_theoretical_passage(passage):
                continue
            moment = parse_passage_datetime(passage.get("heurepassage"))
            schedule = gtfs["trip_schedules"].get(trip_id)
            if moment is None or schedule is None:
                continue
            calendar_day = calendar_service_date_for_passage(
                moment, schedule["departure_time_sec"], schedule["arrival_time_sec"])
            stop_id = str(passage.get("id", "")).strip()
            previous = announced[(trip_id, calendar_day)].get(stop_id)
            if previous is None or snapshot_time >= previous[0]:
                announced[(trip_id, calendar_day)][stop_id] = (snapshot_time, moment)

    results: dict[str, list[dict]] = defaultdict(list)
    rows = []
    for (trip_id, calendar_day), track in tracks.items():
        latest = {stop: moment for stop, (_, moment) in announced.get((trip_id, calendar_day), {}).items()}
        comparison = compare_trip(gtfs["trip_stop_times"][trip_id], coordinates, calendar_day, latest,
                                  list(track.items()), args.max_rank)
        if comparison:
            results[trip_lines[trip_id]].append(comparison)
            rows += [{"line_id": trip_lines[trip_id], "trip_id": trip_id, "calendar_day": calendar_day,
                      "step": step, "estimated_delay_sec": e, "gps_delay_sec": g}
                     for step, (e, g) in comparison.items()]

    print_report(results)
    if args.csv:
        with args.csv.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=["line_id", "trip_id", "calendar_day", "step",
                                                       "estimated_delay_sec", "gps_delay_sec"])
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nDétail par course : {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
