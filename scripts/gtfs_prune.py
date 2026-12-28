#!/usr/bin/env python3
"""
Réduction des versions passées du GTFS (doc/calculs.md, « Réduction des versions passées »).

Une version par jour est archivée (21 à 27 Mo, environ 9 Go par an) et chaque journée se
recalcule avec la version de son propre jour (`gtfs_versions.select_version`). Une version
remplacée ne sert plus qu'à :
- ses **dates servies** (celles pour lesquelles `select_version` la retient), avec la veille
  et le lendemain de chacune : un passage est rattaché au jour du calendrier le plus proche
  parmi les trois (`calendar_service_date_for_trip`) ;
- ses **dates de référence** pour l'offre réduite (`planned_offer.reference_version` : la
  version publiée au moins 7 jours avant une date sert de référence à cette date) ; sans
  elles, un recalcul de l'offre comparerait l'offre du jour à une référence presque vide.

Elle est réduite aux courses dont le service circule l'un de ces jours : `trips.txt` et
`stop_times.txt` filtrés, les autres fichiers (calendrier, arrêts, lignes, `feed_info.txt`)
gardés tels quels, donc la période couverte (`coverage`) ne change pas. Les métadonnées
gardent l'empreinte de l'archive d'origine (`sha256` : une version republiée à l'identique
n'est pas réarchivée) et décrivent la réduction (`pruned`).

Garde-fous : la version la plus récente n'est jamais réduite ; une version ne l'est que si
toutes ses dates servies et de référence sont passées depuis `MIN_AGE_DAYS` jours (importées
par le pipeline journalier) ; avant de remplacer l'archive, le nombre de courses actives et
leurs horaires sont comparés jour par jour entre l'original et la version réduite.

Usage :
    python3 scripts/gtfs_prune.py [--gtfs-dir data/gtfs]           # simulation
    python3 scripts/gtfs_prune.py --apply [--min-age-days 30] [--gtfs-dir data/gtfs]

Service quotidien : après le calcul du matin (`deployment/run.sh aggregate`), avec un mois
de marge (versions complètes gardées 30 jours après leur dernière date utile).
"""

import argparse
import csv
import io
import json
import os
import sys
import tempfile
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    from scripts.env_files import gtfs_dir, load_env_files
    from scripts.gtfs_loader import get_active_service_ids, parse_gtfs_csv
    from scripts.gtfs_versions import GtfsVersion, file_sha256, list_versions, select_version
    from scripts.planned_offer import reference_version
except ImportError:  # lancement direct : python3 scripts/gtfs_prune.py
    from env_files import gtfs_dir, load_env_files
    from gtfs_loader import get_active_service_ids, parse_gtfs_csv
    from gtfs_versions import GtfsVersion, file_sha256, list_versions, select_version
    from planned_offer import reference_version

# Dates servies et de référence passées depuis au moins ce nombre de jours : le pipeline
# journalier importe la veille ; un jour de marge pour un import en retard.
MIN_AGE_DAYS = 2
FILTERED_FILES = ("trips.txt", "stop_times.txt")


def served_dates(versions: list[GtfsVersion], version: GtfsVersion) -> list[date]:
    """Dates de service pour lesquelles `select_version` retient cette version."""
    if version.valid_from is None or version.valid_to is None:
        return []
    days = (version.valid_to - version.valid_from).days + 1
    candidates = (version.valid_from + timedelta(days=offset) for offset in range(days))
    return [day for day in candidates if select_version(versions, day) == version]


def reference_dates(versions: list[GtfsVersion], version: GtfsVersion) -> list[date]:
    """Dates dont l'offre prévue est comparée à cette version (`reference_version`)."""
    if version.valid_from is None or version.valid_to is None:
        return []
    days = (version.valid_to - version.valid_from).days + 1
    candidates = (version.valid_from + timedelta(days=offset) for offset in range(days))
    return [day for day in candidates if reference_version(versions, day) == version]


def needed_days(served: list[date], references: list[date]) -> set[date]:
    """Jours du calendrier dont les courses sont gardées."""
    days = set(references)
    for day in served:
        days.update((day - timedelta(days=1), day, day + timedelta(days=1)))
    return days


def _calendar(archive: zipfile.ZipFile) -> dict:
    names = set(archive.namelist())
    return {
        "calendar": parse_gtfs_csv(archive, "calendar.txt") if "calendar.txt" in names else [],
        "calendar_dates": parse_gtfs_csv(archive, "calendar_dates.txt") if "calendar_dates.txt" in names else [],
    }


def _rows(archive: zipfile.ZipFile, name: str):
    """(en-tête, lignes) d'un fichier CSV, lu en flux."""
    source = io.TextIOWrapper(archive.open(name), encoding="utf-8-sig", newline="")
    reader = csv.reader(source)
    return next(reader, []), reader


def active_trips(zip_path: Path, days: list[date]) -> dict[date, Counter]:
    """Pour chaque jour, courses actives et nombre d'horaires de chacune (contrôle)."""
    with zipfile.ZipFile(zip_path) as archive:
        calendar = _calendar(archive)
        header, rows = _rows(archive, "trips.txt")
        trip_col, service_col = header.index("trip_id"), header.index("service_id")
        service_of = {row[trip_col]: row[service_col] for row in rows if len(row) > max(trip_col, service_col)}
        header, rows = _rows(archive, "stop_times.txt")
        trip_col = header.index("trip_id")
        stop_times = Counter(row[trip_col] for row in rows if len(row) > trip_col)
    result = {}
    for day in days:
        services = get_active_service_ids(calendar, day)
        result[day] = Counter({
            trip_id: stop_times[trip_id] for trip_id, service in service_of.items() if service in services
        })
    return result


def write_pruned(source_path: Path, destination: Path, days: set[date]) -> tuple[int, int]:
    """Écrit la version réduite ; renvoie (courses gardées, courses d'origine)."""
    with zipfile.ZipFile(source_path) as source:
        calendar = _calendar(source)
        services: set[str] = set()
        for day in days:
            services |= get_active_service_ids(calendar, day)
        kept: set[str] = set()
        total = 0
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as target:
            for info in source.infolist():
                if info.filename not in FILTERED_FILES:
                    target.writestr(info, source.read(info.filename), compress_type=zipfile.ZIP_DEFLATED,
                                    compresslevel=9)
            for name in FILTERED_FILES:  # trips.txt d'abord : il décide des courses gardées
                header, rows = _rows(source, name)
                trip_col = header.index("trip_id")
                service_col = header.index("service_id") if name == "trips.txt" else None
                buffer = io.StringIO()
                writer = csv.writer(buffer, lineterminator="\r\n")
                writer.writerow(header)
                with target.open(name, "w", force_zip64=True) as handle:
                    text = io.TextIOWrapper(handle, encoding="utf-8", newline="")
                    text.write(buffer.getvalue())
                    for row in rows:
                        if len(row) <= trip_col:
                            continue
                        if service_col is not None:
                            total += 1
                            if len(row) <= service_col or row[service_col] not in services:
                                continue
                            kept.add(row[trip_col])
                        elif row[trip_col] not in kept:
                            continue
                        buffer.seek(0)
                        buffer.truncate()
                        writer.writerow(row)
                        text.write(buffer.getvalue())
                    text.flush()
                    text.detach()
    return len(kept), total


def prune_plan(versions: list[GtfsVersion], today: date, min_age_days: int = MIN_AGE_DAYS) -> list[dict]:
    """Versions à réduire, avec leurs jours gardés ; la plus récente n'est jamais réduite.

    `min_age_days` : âge minimal de la dernière date servie ou de référence (au moins
    `MIN_AGE_DAYS`) ; le service quotidien garde ainsi un mois de versions complètes.
    """
    plan = []
    limit = today - timedelta(days=max(min_age_days, MIN_AGE_DAYS))
    for version in versions[:-1]:
        metadata = json.loads(version.path.with_suffix(".json").read_text(encoding="utf-8"))
        if metadata.get("pruned"):
            continue
        served = served_dates(versions, version)
        references = reference_dates(versions, version)
        dates = served + references
        if not dates or max(dates) > limit:
            continue
        plan.append({"version": version, "served": served, "references": references,
                     "days": needed_days(served, references)})
    return plan


def prune_version(item: dict, apply: bool, today: date) -> dict:
    """Réduit une version (dans un fichier temporaire) et la contrôle ; remplace l'archive si `apply`."""
    version: GtfsVersion = item["version"]
    days = sorted(item["days"])
    descriptor, temporary = tempfile.mkstemp(prefix=f".{version.path.name}.", suffix=".tmp", dir=version.path.parent)
    os.close(descriptor)
    temporary_path = Path(temporary)
    try:
        kept, total = write_pruned(version.path, temporary_path, item["days"])
        with zipfile.ZipFile(temporary_path) as archive:
            if archive.testzip() is not None:
                raise ValueError("archive réduite corrompue")
        if active_trips(version.path, days) != active_trips(temporary_path, days):
            raise ValueError("courses actives différentes après réduction")
        result = {"kept": kept, "total": total, "before": version.path.stat().st_size,
                  "after": temporary_path.stat().st_size}
        if apply:
            metadata_path = version.path.with_suffix(".json")
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["pruned"] = {
                "date": today.isoformat(),
                "sha256": file_sha256(temporary_path),
                "original_size": result["before"],
                "kept_trips": kept,
                "original_trips": total,
                "served_dates": [item["served"][0].isoformat(), item["served"][-1].isoformat()]
                if item["served"] else None,
                "reference_dates": [item["references"][0].isoformat(), item["references"][-1].isoformat()]
                if item["references"] else None,
                "kept_days": [days[0].isoformat(), days[-1].isoformat()],
            }
            temporary_path.replace(version.path)
            metadata_temporary = metadata_path.with_name(f".{metadata_path.name}.tmp")
            metadata_temporary.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            metadata_temporary.replace(metadata_path)
        return result
    finally:
        temporary_path.unlink(missing_ok=True)


def _span(days: list[date]) -> str:
    return f"{days[0]:%d/%m} → {days[-1]:%d/%m}" if days else "aucune"


def main() -> int:
    parser = argparse.ArgumentParser(description="Réduit les versions passées du GTFS (simulation par défaut).")
    parser.add_argument("--apply", action="store_true", help="Remplace les archives (sinon simulation)")
    parser.add_argument("--gtfs-dir", type=Path, default=None,
                        help="Dossier du GTFS (défaut : TCL_DATA_DIR/gtfs, sinon data/gtfs)")
    parser.add_argument("--min-age-days", type=int, default=MIN_AGE_DAYS,
                        help=f"Âge minimal des dernières dates servies ou de référence (défaut et minimum : {MIN_AGE_DAYS})")
    parser.add_argument("--today", type=date.fromisoformat, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    load_env_files()
    directory = args.gtfs_dir or gtfs_dir()
    today = args.today or datetime.now().date()
    versions = list_versions(directory, migrate_current=False)
    plan = prune_plan(versions, today, args.min_age_days)
    if not plan:
        print("Aucune version à réduire.")
        return 0
    saved = 0
    failures = 0
    for item in plan:
        version = item["version"]
        try:
            result = prune_version(item, args.apply, today)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
            failures += 1
            print(f"❌ {version.path.name} : {error}", file=sys.stderr)
            continue
        saved += result["before"] - result["after"]
        print(
            f"{'✓' if args.apply else '·'} {version.path.name} : dates servies {_span(item['served'])}, "
            f"de référence {_span(item['references'])} ; {result['kept']} courses sur {result['total']}, "
            f"{result['before'] / 1e6:.1f} → {result['after'] / 1e6:.1f} Mo"
        )
    print(f"{'Gain' if args.apply else 'Gain prévu'} : {saved / 1e6:.0f} Mo"
          + ("" if args.apply else " (simulation ; --apply pour remplacer les archives)"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
