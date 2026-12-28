#!/usr/bin/env python3
"""
Tronçons déviés détectés par GPS (doc/archives/plan-deviations.md, étape 1) : mesure avant stockage.

Pour chaque date de service, applique le calcul journalier des positions
(`positions.measure_service_date`, qui appelle `detect_detours` avec les tracés WFS en
vigueur) et affiche par ligne : courses suivies par GPS, courses déviées, existence d'un tracé
de travaux (`TVX`) ; puis les tronçons les plus souvent déviés. Une déviation réelle revient au
même endroit, course après course ; une fausse déviation (tracé WFS imprécis ou ancien) revient
aussi : à juger avec les alertes du jour et la trace (`--geojson`).

GTFS : version en vigueur à chaque date (`--gtfs-dir`, défaut TCL_DATA_DIR/gtfs). Positions :
`--vehicles-dir` (défaut TCL_VEHICLES_DIR). Tracés : `--shapes-dir` (défaut TCL_DATA_DIR/shapes).

Usage :
    python3 scripts/diagnose_detours.py --date-from 2026-12-08 [--date-to 2026-12-12] [--lines 115,31]
        [--geojson deviations.geojson]
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.aggregation.positions import VehicleTracks, load_vehicle_tracks, measure_service_date
from scripts.env_files import gtfs_dir, load_env_files, shapes_dir, vehicles_dir
from scripts.gtfs_loader import load_gtfs_file
from scripts.gtfs_versions import list_versions, select_version
from scripts.shape_matching import load_shapes
from scripts.pattern_shapes import shapes_version


def works_lines(shapes_by_line: dict) -> set[str]:
    """Lignes qui ont au moins un tracé de travaux (`TVX`)."""
    return {line for line, shapes in shapes_by_line.items() if any(shape.trace_type == "TVX" for shape in shapes)}


def analyse_date(gtfs: dict, tracks: dict, service_date: date, lines: set[str] | None, shapes_by_line: dict) -> dict:
    """Bilan d'une date : courses suivies et déviées par ligne, déviations détaillées."""
    routes, schedules = gtfs.get("routes", {}), gtfs.get("trip_schedules", {})

    def line_of(trip_id: str) -> str:
        route_id = schedules.get(trip_id, {}).get("route_id")
        return str(routes.get(route_id, {}).get("route_short_name", "")).strip()

    kept = VehicleTracks(
        (trip_id, track) for trip_id, track in tracks.items() if lines is None or line_of(trip_id) in lines
    )
    kept.relays, kept.turns = getattr(tracks, "relays", {}), getattr(tracks, "turns", {})
    measured, _ = measure_service_date(kept, gtfs, service_date, shapes_by_line)
    tracked, deviated, detours = Counter(), Counter(), []
    for trip_id in kept:
        tracked[line_of(trip_id)] += 1
    for trip_id, result in measured.items():
        if result.get("detours"):
            line = line_of(trip_id)
            deviated[line] += 1
            stop_ids = gtfs["trip_stop_times"][trip_id][0]
            detours.extend((line, trip_id, stop_ids, detour) for detour in result["detours"])
    return {"tracked": tracked, "deviated": deviated, "detours": detours}


def stop_name(gtfs: dict, stop_id: str) -> str:
    return str(gtfs.get("stops", {}).get(stop_id, {}).get("stop_name") or stop_id)


def main() -> int:
    parser = argparse.ArgumentParser(description="Tronçons déviés détectés par GPS (mesure avant stockage)")
    parser.add_argument("--date-from", type=date.fromisoformat, required=True, help="Première date de service")
    parser.add_argument("--date-to", type=date.fromisoformat, help="Dernière date de service (défaut : --date-from)")
    parser.add_argument("--lines", help="Lignes, séparées par des virgules (défaut : toutes)")
    parser.add_argument("--vehicles-dir", type=Path, default=None, help="Positions (défaut : TCL_VEHICLES_DIR)")
    parser.add_argument("--gtfs-dir", type=Path, default=None, help="GTFS (défaut : TCL_DATA_DIR/gtfs)")
    parser.add_argument("--shapes-dir", type=Path, default=None, help="Archives WFS (défaut : TCL_DATA_DIR/shapes)")
    parser.add_argument("--top", type=int, default=30, help="Lignes et tronçons affichés (défaut : 30)")
    parser.add_argument("--geojson", type=Path, help="Écrit les déviations (traces GPS) en GeoJSON")
    args = parser.parse_args()
    load_env_files()
    day_from, day_to = args.date_from, args.date_to or args.date_from
    lines = {line.strip() for line in args.lines.split(",")} if args.lines else None
    gtfs_directory = args.gtfs_dir or gtfs_dir()
    versions = list_versions(gtfs_directory, migrate_current=False)
    vehicles = args.vehicles_dir or vehicles_dir()
    shapes_directory = args.shapes_dir or shapes_dir()

    tracked, deviated, works = Counter(), Counter(), set()
    sections: Counter = Counter()
    section_days: dict[tuple, set] = defaultdict(set)
    features = []
    loaded: tuple[Path, dict] | None = None
    loaded_shapes: tuple[date, dict] | None = None
    day = day_from
    while day <= day_to:
        version = select_version(versions, day)
        if version is None:
            print(f"❌ {day} : aucun GTFS en vigueur dans {gtfs_directory}", file=sys.stderr)
            return 1
        if loaded is None or loaded[0] != version.path:
            loaded = (version.path, load_gtfs_file(version.path))
        gtfs = loaded[1]
        valid_from, paths = shapes_version(shapes_directory, day)
        if not paths:
            print(f"❌ {day} : aucune archive de tracés dans {shapes_directory}", file=sys.stderr)
            return 1
        if loaded_shapes is None or loaded_shapes[0] != valid_from:
            loaded_shapes = (valid_from, load_shapes(paths))
        shapes_by_line = loaded_shapes[1]
        tracks = load_vehicle_tracks(vehicles, day, gtfs)
        result = analyse_date(gtfs, tracks, day, lines, shapes_by_line)
        day_works = works_lines(shapes_by_line)
        works |= day_works
        tracked.update(result["tracked"])
        deviated.update(result["deviated"])
        for line, trip_id, stop_ids, detour in result["detours"]:
            key = (line, stop_name(gtfs, stop_ids[detour["from"]]), stop_name(gtfs, stop_ids[detour["to"]]))
            sections[key] += 1
            section_days[key].add(day)
            features.append({
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": detour["points"]},
                "properties": {"date": day.isoformat(), "ligne": line, "course": trip_id,
                               "de": key[1], "a": key[2], "travaux_wfs": line in day_works},
            })
        print(f"  {day} ({version.path.name}) : {sum(result['tracked'].values())} course(s) suivie(s), "
              f"{sum(result['deviated'].values())} déviée(s)", flush=True)
        day += timedelta(days=1)

    total_tracked, total_deviated = sum(tracked.values()), sum(deviated.values())
    share = (lambda part, whole: f"{part / whole:.1%}" if whole else "—")
    print(f"\n{total_deviated} course(s) déviée(s) sur {total_tracked} suivie(s) par GPS "
          f"({share(total_deviated, total_tracked)})")
    for label, subset in (("avec tracé de travaux WFS", works), ("sans tracé de travaux WFS", None)):
        keys = [line for line in tracked if (line in works) == (subset is not None)]
        part, whole = sum(deviated[line] for line in keys), sum(tracked[line] for line in keys)
        print(f"  lignes {label} ({len(keys)}) : {part} sur {whole} ({share(part, whole)})")

    print(f"\nLignes les plus déviées (part des courses suivies, au plus {args.top}) :")
    ranked = sorted((line for line in deviated if deviated[line]),
                    key=lambda line: (-deviated[line] / tracked[line], -deviated[line]))
    for line in ranked[:args.top]:
        print(f"  {line:6} {deviated[line]:5} / {tracked[line]:5} ({share(deviated[line], tracked[line]):>6})"
              f"{'  tracé de travaux WFS' if line in works else ''}")

    print(f"\nTronçons les plus souvent déviés (au plus {args.top}) :")
    for (line, start, end), count in sections.most_common(args.top):
        days = len(section_days[(line, start, end)])
        print(f"  {line:6} {start} → {end} : {count} course(s), {days} jour(s)")

    if args.geojson:
        args.geojson.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False))
        print(f"\nGeoJSON : {args.geojson} ({len(features)} déviation(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
