#!/usr/bin/env python3
"""
Tronçons des motifs de course pour la carte d'une course (V4, doc/archives/plan-v4.md, étape 4).

Un motif est la suite d'arrêts d'une course (`trip_stop_delays.stop_ids`). Pour chaque
journée, les motifs pas encore calculés avec la version des tracés en vigueur ce jour-là
sont rapprochés d'un tracé du WFS (`shape_matching`), découpés en un tronçon par paire
d'arrêts, simplifiés à `SIMPLIFY_TOLERANCE_M` et écrits dans `pattern_shapes` (clé :
empreinte de la suite d'arrêts et jour de la version des tracés). Le site retrouve le motif
d'une course par la même empreinte, calculée en SQL : `md5(array_to_string(stop_ids, '|'))`.

Le tracé sert à l'affichage seulement, jamais aux mesures. Ligne du motif : nom court de la
ligne de la course dans le GTFS en vigueur à la date (`route_short_name`), celui que le
WFS emploie ; coordonnées des arrêts : ce même GTFS.

Lancé après le calcul journalier (`deployment/run.sh`, service `aggregate`), sur les
journées récentes ; `--date-from`/`--date-to` pour les journées passées (make shapes-backfill).

Usage :
    python3 scripts/pattern_shapes.py [--date-from AAAA-MM-JJ] [--date-to AAAA-MM-JJ]
"""

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.env_files import gtfs_dir, load_env_files, shapes_dir
from scripts.gtfs_loader import load_gtfs_file
from scripts.gtfs_versions import list_versions, select_version
from scripts.shape_matching import Point, cut_segments, load_shapes, match_pattern, to_lonlat, to_xy
from scripts.shapes_archive import WFS_LAYERS, version_for_date

# Écart toléré entre le tracé simplifié et le tracé du WFS : invisible à l'échelle d'une rue.
SIMPLIFY_TOLERANCE_M = 5.0
# Journées relues à chaque calcul journalier : le rattrapage en importe parfois plusieurs.
DEFAULT_RECENT_DAYS = 7
COORDINATE_DECIMALS = 6

PATTERN_SHAPES_UPSERT = """
    INSERT INTO pattern_shapes (stops_key, valid_from, line, gid, segments)
    VALUES (%s, %s, %s, %s, %s::jsonb)
    ON CONFLICT (stops_key, valid_from) DO UPDATE SET
        line = EXCLUDED.line,
        gid = EXCLUDED.gid,
        segments = EXCLUDED.segments
"""
# Un motif par empreinte : une course quelconque suffit à trouver sa ligne dans le GTFS.
PATTERNS_QUERY = """
    SELECT DISTINCT ON (md5(array_to_string(stop_ids, '|'))) trip_id, stop_ids
    FROM trip_stop_delays
    WHERE service_date = %s
"""
EXISTING_QUERY = "SELECT stops_key FROM pattern_shapes WHERE valid_from = %s"
DATES_QUERY = "SELECT DISTINCT service_date FROM trip_stop_delays WHERE service_date BETWEEN %s AND %s ORDER BY 1"


def stops_key(stop_ids: list[str]) -> str:
    """Empreinte d'une suite d'arrêts, identique au calcul SQL du site."""
    return hashlib.md5("|".join(stop_ids).encode("utf-8")).hexdigest()


def simplify(points: list[Point], tolerance: float) -> list[Point]:
    """Douglas-Peucker : retire les points à moins de `tolerance` mètres de la ligne gardée."""
    if len(points) <= 2:
        return list(points)
    (ax, ay), (bx, by) = points[0], points[-1]
    length = math.hypot(bx - ax, by - ay)

    def distance(point: Point) -> float:
        if length == 0:
            return math.hypot(point[0] - ax, point[1] - ay)
        return abs((bx - ax) * (ay - point[1]) - (ax - point[0]) * (by - ay)) / length

    index, farthest = max(((i, distance(points[i])) for i in range(1, len(points) - 1)), key=lambda item: item[1])
    if farthest <= tolerance:
        return [points[0], points[-1]]
    return simplify(points[:index + 1], tolerance)[:-1] + simplify(points[index:], tolerance)


def shapes_version(directory: Path, service_date: date) -> tuple[date | None, list[Path]]:
    """Archives des couches en vigueur à une date et jour de la version : celui de la plus
    récente d'entre elles (une couche qui change donne une nouvelle version de tout)."""
    paths = [path for layer in WFS_LAYERS if (path := version_for_date(directory, layer, service_date))]
    if not paths:
        return None, []
    day = max(path.name.rsplit("-", 2)[1] for path in paths)
    return date(int(day[:4]), int(day[4:6]), int(day[6:])), paths


def _lonlat(point: Point) -> list[float]:
    return [round(value, COORDINATE_DECIMALS) for value in to_lonlat(point)]


def pattern_row(stop_ids: list[str], line: str, stops: dict, shapes_by_line: dict, valid_from: date) -> tuple | None:
    """Ligne de `pattern_shapes` d'un motif ; None s'il a moins de deux arrêts ou un arrêt
    sans coordonnées. `gid` None : aucun tracé convenable, segments droits entre arrêts."""
    if len(stop_ids) < 2 or any("stop_lat" not in stops.get(stop_id, {}) for stop_id in stop_ids):
        return None
    points = [to_xy(stops[stop_id]["stop_lon"], stops[stop_id]["stop_lat"]) for stop_id in stop_ids]
    best = match_pattern(points, shapes_by_line.get(line, [])).best
    segments = [
        {"coordinates": [_lonlat(point) for point in simplify(segment.points, SIMPLIFY_TOLERANCE_M)],
         "on_route": segment.on_route}
        for segment in cut_segments(points, best)
    ]
    gid = None if best is None else str(best.shape.gid)
    return (stops_key(stop_ids), valid_from, line, gid, json.dumps(segments, separators=(",", ":")))


def rows_for_date(patterns, existing: set[str], gtfs: dict, shapes_by_line: dict, valid_from: date):
    """Lignes à écrire pour les motifs `(trip_id, stop_ids)` d'une journée, et le bilan."""
    counts: Counter = Counter()
    rows, seen = [], set()
    routes, schedules = gtfs.get("routes", {}), gtfs.get("trip_schedules", {})
    for trip_id, stop_ids in patterns:
        key = stops_key(list(stop_ids))
        if key in seen:
            continue
        seen.add(key)
        if key in existing:
            counts["deja_calcules"] += 1
            continue
        schedule = schedules.get(trip_id)
        line = str(routes.get(schedule.get("route_id"), {}).get("route_short_name", "")).strip() if schedule else ""
        if not line:
            counts["hors_gtfs"] += 1
            continue
        row = pattern_row(list(stop_ids), line, gtfs.get("stops", {}), shapes_by_line, valid_from)
        if row is None:
            counts["sans_coordonnees"] += 1
            continue
        counts["motifs"] += 1
        counts["segments_droits"] += row[3] is None
        rows.append(row)
    return rows, counts


def run(connection, date_from: date, date_to: date, gtfs_directory: Path, shapes_directory: Path) -> int:
    """Calcule les motifs manquants des journées de la plage ; renvoie le nombre de lignes écrites."""
    versions = list_versions(gtfs_directory, migrate_current=False)
    gtfs_cache: dict[Path, dict | None] = {}
    shapes_cache: dict[date, dict] = {}
    written = 0
    with connection.cursor() as cursor:
        cursor.execute(DATES_QUERY, (date_from, date_to))
        service_dates = [row[0] for row in cursor.fetchall()]
    for service_date in service_dates:
        valid_from, paths = shapes_version(shapes_directory, service_date)
        version = select_version(versions, service_date)
        if valid_from is None or version is None:
            print(f"⚠ {service_date} : {'aucune archive de tracés' if valid_from is None else 'aucun GTFS'}, ignorée")
            continue
        with connection.cursor() as cursor:
            cursor.execute(PATTERNS_QUERY, (service_date,))
            patterns = cursor.fetchall()
            cursor.execute(EXISTING_QUERY, (valid_from,))
            existing = {row[0] for row in cursor.fetchall()}
        if all(stops_key(list(stop_ids)) in existing for _, stop_ids in patterns):
            print(f"✓ {service_date} : {len(patterns)} motif(s), tous déjà calculés (tracés du {valid_from})")
            continue
        if version.path not in gtfs_cache:
            gtfs_cache[version.path] = load_gtfs_file(version.path)
        if valid_from not in shapes_cache:
            shapes_cache[valid_from] = load_shapes(paths)
        gtfs = gtfs_cache[version.path]
        if not gtfs:
            print(f"⚠ {service_date} : GTFS illisible, ignorée")
            continue
        rows, counts = rows_for_date(patterns, existing, gtfs, shapes_cache[valid_from], valid_from)
        with connection.cursor() as cursor:
            if rows:
                cursor.executemany(PATTERN_SHAPES_UPSERT, rows)
        connection.commit()
        written += len(rows)
        print(f"✓ {service_date} : {counts['motifs']} motif(s) calculé(s) (tracés du {valid_from}), "
              f"dont {counts['segments_droits']} en segments droits ; {counts['deja_calcules']} déjà calculé(s), "
              f"{counts['hors_gtfs']} hors GTFS, {counts['sans_coordonnees']} sans coordonnées")
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Tronçons des motifs de course pour la carte (V4).")
    parser.add_argument("--date-from", type=date.fromisoformat, help=f"Défaut : il y a {DEFAULT_RECENT_DAYS} jours")
    parser.add_argument("--date-to", type=date.fromisoformat, help="Défaut : aujourd'hui")
    parser.add_argument("--gtfs-dir", type=Path, default=None, help="GTFS (défaut : TCL_DATA_DIR/gtfs)")
    parser.add_argument("--shapes-dir", type=Path, default=None, help="Archives des tracés (défaut : TCL_DATA_DIR/shapes)")
    args = parser.parse_args()
    load_env_files()
    date_to = args.date_to or date.today()
    date_from = args.date_from or date_to - timedelta(days=DEFAULT_RECENT_DAYS)
    if date_from > date_to:
        print("❌ La date de début doit précéder la date de fin", file=sys.stderr)
        return 2

    from scripts.import_to_db import database_config, ensure_schema
    try:
        import psycopg
    except ImportError:
        print("❌ Pilote PostgreSQL manquant : python3 -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    try:
        with psycopg.connect(**database_config()) as connection:
            ensure_schema(connection)
            written = run(connection, date_from, date_to, args.gtfs_dir or gtfs_dir(), args.shapes_dir or shapes_dir())
    except (psycopg.Error, OSError) as error:
        print(f"❌ Tracés des motifs : {type(error).__name__} : {error}", file=sys.stderr)
        return 1
    print(f"Tracés des motifs : {written} ligne(s) écrite(s) du {date_from} au {date_to}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
