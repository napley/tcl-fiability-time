#!/usr/bin/env python3
"""
Qualité du rapprochement des courses et des tracés du WFS Grand Lyon (V4, plan, étape 2).

Pour chaque motif de course (suite distincte d'arrêts d'une ligne dans le GTFS), applique
`shape_matching.match_pattern` aux tracés WFS de la même ligne et mesure : part des motifs
et des courses rapprochés, distance des arrêts au tracé retenu, rapprochements ambigus
(second tracé presque aussi bon), tracés de travaux retenus, lignes sans aucun tracé.

Tracés : dernière archive de chaque couche dans `TCL_DATA_DIR/shapes` (`make shapes-archive`),
ou `--wfs-file` (GeoJSON, éventuellement compressé en .xz). GTFS : version en vigueur à
`--date` (défaut : aujourd'hui), ou `--gtfs-file`.

Usage :
    python3 scripts/diagnose_shapes.py [--lines T1,115] [--date 2026-12-08] [--details]
"""

import argparse
import json
import lzma
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.env_files import gtfs_dir, load_env_files, shapes_dir
from scripts.gtfs_loader import load_gtfs_file
from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, list_versions, select_version
from scripts.shape_matching import Shape, match_pattern, shape_from_feature, to_xy

# Second meilleur tracé à moins de 2 m de score et de longueur différente de plus de
# 200 m : vraie hésitation entre deux parcours. Le WFS publie souvent plusieurs tracés de
# même géométrie (attributs différents) : le choix entre eux est sans conséquence.
AMBIGUOUS_SCORE_GAP = 2.0
AMBIGUOUS_LENGTH_GAP_M = 200.0


def read_geojson(path: Path) -> dict:
    content = path.read_bytes()
    return json.loads(lzma.decompress(content) if path.suffix == ".xz" else content)


def latest_archives(directory: Path) -> list[Path]:
    """Dernière archive de chaque couche (`<couche>-<AAAAMMJJ>-<empreinte>.geojson.xz`)."""
    latest: dict[str, Path] = {}
    for path in sorted(directory.glob("*.geojson.xz")):
        layer = path.name.rsplit("-", 2)[0]
        if layer not in latest or path.name > latest[layer].name:
            latest[layer] = path
    return sorted(latest.values())


def load_shapes(paths: list[Path]) -> dict[str, list[Shape]]:
    """Tracés assemblés, par code de ligne du WFS."""
    by_line: dict[str, list[Shape]] = defaultdict(list)
    for path in paths:
        for feature in read_geojson(path).get("features", []):
            shape = shape_from_feature(feature)
            if shape is not None and shape.line:
                by_line[shape.line].append(shape)
    return by_line


def trip_patterns(gtfs: dict, lines: set[str] | None) -> dict[tuple[str, tuple[str, ...]], int]:
    """Nombre de courses par (ligne, suite d'arrêts)."""
    routes = gtfs.get("routes", {})
    patterns: Counter = Counter()
    for trip_id, schedule in gtfs["trip_schedules"].items():
        line = str(routes.get(schedule.get("route_id"), {}).get("route_short_name", "")).strip()
        stops = gtfs["trip_stop_times"].get(trip_id)
        if line and stops and (lines is None or line in lines):
            patterns[(line, tuple(stops[0]))] += 1
    return patterns


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def analyse(patterns: dict, shapes_by_line: dict[str, list[Shape]], coordinates: dict) -> dict:
    """Bilan par ligne et global du rapprochement."""
    per_line = defaultdict(lambda: Counter())
    distances = defaultdict(list)
    worst = []
    for (line, stop_ids), trips in patterns.items():
        counts = per_line[line]
        counts["motifs"] += 1
        counts["courses"] += trips
        if any(stop_id not in coordinates for stop_id in stop_ids):
            counts["sans_coordonnees"] += trips
            continue
        shapes = shapes_by_line.get(line, [])
        if not shapes:
            counts["sans_trace_ligne"] += trips
            continue
        match = match_pattern([coordinates[stop_id] for stop_id in stop_ids], shapes)
        if match.best is None:
            counts["non_rapprochees"] += trips
            worst.append((line, len(stop_ids), trips, match))
            continue
        counts["rapprochees"] += trips
        counts["motifs_rapproches"] += 1
        counts["travaux"] += trips if match.best.shape.trace_type == "TVX" else 0
        if (match.runner_up is not None
                and match.runner_up.score - match.best.score < AMBIGUOUS_SCORE_GAP
                and abs(match.runner_up.shape.length - match.best.shape.length) > AMBIGUOUS_LENGTH_GAP_M):
            counts["ambigues"] += trips
        distances[line].extend(match.best.projected)
        counts["arrets_hors_trace"] += match.best.off_route * trips
        counts["arrets"] += len(match.best.distances) * trips
    return {"per_line": per_line, "distances": distances, "worst": worst}


def print_report(result: dict, details: bool) -> None:
    per_line, distances = result["per_line"], result["distances"]
    total = sum((counts for counts in per_line.values()), Counter())
    all_distances = [d for values in distances.values() for d in values]

    def share(part: int, whole: int) -> str:
        return f"{part / whole:.0%}" if whole else "—"

    print(f"\n{len(per_line)} ligne(s), {total['motifs']} motifs de course, {total['courses']} courses")
    print(f"  rapprochées d'un tracé WFS : {share(total['rapprochees'], total['courses'])} des courses "
          f"({total['motifs_rapproches']} motifs)")
    print(f"  ligne sans aucun tracé WFS : {share(total['sans_trace_ligne'], total['courses'])} ; "
          f"tracés trop éloignés ou dans le désordre : {share(total['non_rapprochees'], total['courses'])} ; "
          f"arrêts sans coordonnées : {share(total['sans_coordonnees'], total['courses'])}")
    if all_distances:
        print(f"  distance arrêt → tracé retenu : médiane {statistics.median(all_distances):.0f} m, "
              f"P95 {_percentile(all_distances, 0.95):.0f} m, max {max(all_distances):.0f} m")
    print(f"  arrêts hors du tracé retenu (reliés par un segment droit) : "
          f"{share(total['arrets_hors_trace'], total['arrets'])} des arrêts desservis")
    print(f"  rapprochements ambigus : {share(total['ambigues'], total['rapprochees'])} des courses rapprochées ; "
          f"tracé de travaux retenu : {share(total['travaux'], total['rapprochees'])}")
    missing = sorted(line for line, counts in per_line.items() if counts["sans_trace_ligne"] == counts["courses"])
    if missing:
        print(f"  lignes sans tracé WFS ({len(missing)}) : {' '.join(missing[:40])}{' …' if len(missing) > 40 else ''}")
    school = [line for line in per_line if line.startswith("JD")]
    if school:
        counts = sum((per_line[line] for line in school), Counter())
        print(f"  dont lignes scolaires JD ({len(school)}) : {share(counts['rapprochees'], counts['courses'])} "
              f"de {counts['courses']} courses ; lignes régulières : "
              f"{share(total['rapprochees'] - counts['rapprochees'], total['courses'] - counts['courses'])} "
              f"de {total['courses'] - counts['courses']} courses")
    lines = sorted(per_line) if details else sorted(
        (line for line, counts in per_line.items()
         if counts["courses"] and counts["sans_trace_ligne"] < counts["courses"] and not line.startswith("JD")),
        key=lambda line: (per_line[line]["rapprochees"] / per_line[line]["courses"], -per_line[line]["courses"]))[:15]
    print("\nPar ligne" + ("" if details else " (les 15 lignes régulières les moins bien rapprochées ; --details pour toutes)") + " :")
    for line in lines:
        counts, values = per_line[line], distances.get(line, [])
        distance = f"médiane {statistics.median(values):.0f} m, max {max(values):.0f} m" if values else "—"
        print(f"  {line} : {share(counts['rapprochees'], counts['courses'])} de {counts['courses']} courses "
              f"({counts['motifs_rapproches']}/{counts['motifs']} motifs) ; {distance} ; "
              f"ambiguës {counts['ambigues']}, travaux {counts['travaux']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Qualité du rapprochement des courses et des tracés WFS")
    parser.add_argument("--lines", help="Lignes, séparées par des virgules (défaut : toutes)")
    parser.add_argument("--date", type=date.fromisoformat, default=None, help="Date du GTFS en vigueur (défaut : aujourd'hui)")
    parser.add_argument("--gtfs-dir", type=Path, default=None, help="GTFS (défaut : TCL_DATA_DIR/gtfs)")
    parser.add_argument("--gtfs-file", type=Path, help="Archive GTFS précise")
    parser.add_argument("--shapes-dir", type=Path, default=None, help="Archives WFS (défaut : TCL_DATA_DIR/shapes)")
    parser.add_argument("--wfs-file", type=Path, action="append", help="Couche WFS précise (répétable)")
    parser.add_argument("--details", action="store_true", help="Bilan de toutes les lignes")
    args = parser.parse_args()
    load_env_files()

    if args.gtfs_file:
        gtfs = load_gtfs_file(args.gtfs_file)
    else:
        directory = args.gtfs_dir or gtfs_dir()
        version = select_version(list_versions(directory, migrate_current=False), args.date or date.today())
        gtfs = load_gtfs_file(version.path if version else directory / CURRENT_GTFS_FILENAME)
    if not gtfs:
        print("❌ GTFS introuvable", file=sys.stderr)
        return 1
    wfs_files = args.wfs_file or latest_archives(args.shapes_dir or shapes_dir())
    if not wfs_files:
        print("❌ Aucune archive de tracés : lancez make shapes-archive", file=sys.stderr)
        return 1
    print("Tracés : " + ", ".join(path.name for path in wfs_files))

    coordinates = {stop_id: to_xy(stop["stop_lon"], stop["stop_lat"])
                   for stop_id, stop in gtfs["stops"].items() if "stop_lat" in stop}
    lines = {line.strip() for line in args.lines.split(",")} if args.lines else None
    result = analyse(trip_patterns(gtfs, lines), load_shapes(wfs_files), coordinates)
    print_report(result, args.details)
    return 0


if __name__ == "__main__":
    sys.exit(main())
