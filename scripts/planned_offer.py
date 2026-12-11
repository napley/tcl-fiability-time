#!/usr/bin/env python3
"""
Offre prévue par ligne et par date, comparée à ce qui était prévu une semaine avant.

Un jour de grève, TCL publie un plan de transport adapté dans le GTFS du jour même :
le 08/12/2026, la version du 08/12 prévoyait 15 070 courses sur 615 lignes, celle du
04/12 en prévoyait 23 056 sur 773 pour la même date. La fiabilité du jour est alors
mesurée sur une offre déjà réduite, sans que rien ne le signale. Ce module compte les
courses prévues pour chaque date :
- dans la version en vigueur ce jour-là (celle du calcul, `select_version`) ;
- dans la version en vigueur `REFERENCE_LEAD_DAYS` jours avant (référence), qui couvre
  déjà la date (chaque publication décrit environ quatre mois).
Seuls les changements de dernière minute ressortent : les vacances scolaires ou un
samedi, prévus de longue date, sont identiques dans les deux versions. Une version
purge les jours passés : la référence doit donc être publiée avant la date.

Les courses sont comptées par jour du calendrier GTFS (`calendar.txt` et
`calendar_dates.txt`) : une course de nuit à 24:30 compte pour la veille, de la même
façon dans les deux versions. Seuls trips.txt, routes.txt et le calendrier sont lus.

Usage :
    python3 scripts/planned_offer.py --service-date-from 2026-12-04 --service-date-to 2026-12-10
"""

import argparse
import sys
import zipfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

try:
    from scripts.env_files import gtfs_dir, load_env_files
    from scripts.gtfs_loader import _iter_gtfs_rows, get_active_service_ids, parse_gtfs_csv
    from scripts.gtfs_versions import GtfsVersion, list_versions, select_version
except ImportError:  # lancement direct : python3 scripts/planned_offer.py
    from env_files import gtfs_dir, load_env_files
    from gtfs_loader import _iter_gtfs_rows, get_active_service_ids, parse_gtfs_csv
    from gtfs_versions import GtfsVersion, list_versions, select_version

REFERENCE_LEAD_DAYS = 7


def reference_version(versions: list[GtfsVersion], service_date: date) -> GtfsVersion | None:
    """Version en vigueur REFERENCE_LEAD_DAYS jours avant la date, si elle couvre la date.

    None si l'historique commence trop tard (aucune version publiée assez tôt).
    """
    cutoff = service_date - timedelta(days=REFERENCE_LEAD_DAYS)
    candidates = [
        version for version in versions
        if version.first_seen <= cutoff and version.covers(service_date)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda version: (version.first_seen, version.path.name))


def planned_trips_by_line(zip_path: Path, service_dates: list[date]) -> dict[date, Counter]:
    """Courses prévues par ligne (`route_short_name`) pour chaque date, selon une version."""
    with zipfile.ZipFile(zip_path) as archive:
        lines = {
            row["route_id"]: str(row.get("route_short_name", "")).strip()
            for row in parse_gtfs_csv(archive, "routes.txt")
            if row.get("route_id")
        }
        calendar = {
            "calendar": parse_gtfs_csv(archive, "calendar.txt"),
            "calendar_dates": parse_gtfs_csv(archive, "calendar_dates.txt"),
        }
        trips_by_service: dict[str, Counter] = {}
        rows = _iter_gtfs_rows(archive, "trips.txt")
        columns = next(rows, None)
        if columns is not None and {"route_id", "service_id"} <= columns.keys():
            route_col, service_col = columns["route_id"], columns["service_id"]
            for row in rows:
                if max(route_col, service_col) >= len(row):
                    continue
                line = lines.get(row[route_col], "")
                if line:
                    trips_by_service.setdefault(row[service_col], Counter())[line] += 1

    counts = {}
    for service_date in service_dates:
        total = Counter()
        for service_id in get_active_service_ids(calendar, service_date):
            total.update(trips_by_service.get(service_id, ()))
        counts[service_date] = total
    return counts


def planned_offer_rows(versions: list[GtfsVersion], service_dates: list[date]) -> list[dict]:
    """Lignes de la table planned_offer : une par date et par ligne prévue dans l'une des versions.

    `reference_trip_count` vaut None quand aucune version de référence n'existe ; une
    ligne absente d'une version y compte 0 course (ligne supprimée, ou navette ajoutée).
    """
    needed: dict[GtfsVersion, set[date]] = {}
    pairs = []
    for service_date in sorted(set(service_dates)):
        current = select_version(versions, service_date)
        if current is None:
            continue
        reference = reference_version(versions, service_date)
        pairs.append((service_date, current, reference))
        needed.setdefault(current, set()).add(service_date)
        if reference is not None:
            needed.setdefault(reference, set()).add(service_date)

    counts = {
        version: planned_trips_by_line(version.path, sorted(dates))
        for version, dates in needed.items()
    }
    rows = []
    for service_date, current, reference in pairs:
        planned = counts[current][service_date]
        expected = counts[reference][service_date] if reference is not None else Counter()
        for line_id in sorted(set(planned) | set(expected)):
            rows.append({
                "service_date": service_date.isoformat(),
                "line_id": line_id,
                "planned_trip_count": planned[line_id],
                "reference_trip_count": expected[line_id] if reference is not None else None,
                "gtfs_first_seen": current.first_seen.isoformat(),
                "reference_first_seen": reference.first_seen.isoformat() if reference is not None else None,
            })
    return rows


def summarize(rows: list[dict]) -> list[str]:
    """Une ligne de résumé par date : courses prévues face à la référence."""
    by_date: dict[str, list[dict]] = {}
    for row in rows:
        by_date.setdefault(row["service_date"], []).append(row)
    lines = []
    for service_date, day_rows in sorted(by_date.items()):
        planned = sum(row["planned_trip_count"] for row in day_rows)
        if day_rows[0]["reference_trip_count"] is None:
            lines.append(f"  {service_date} : {planned} courses prévues, sans référence")
            continue
        expected = sum(row["reference_trip_count"] for row in day_rows)
        removed = sum(1 for row in day_rows if row["reference_trip_count"] and not row["planned_trip_count"])
        change = f"{(planned - expected) / expected:+.0%}" if expected else "—"
        lines.append(
            f"  {service_date} : {planned} courses prévues, {expected} une semaine avant "
            f"(version du {day_rows[0]['reference_first_seen']}) : {change}, {removed} ligne(s) retirée(s)"
        )
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Offre prévue comparée à celle prévue une semaine avant.")
    parser.add_argument("--service-date-from", type=date.fromisoformat, required=True)
    parser.add_argument("--service-date-to", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--gtfs-dir", type=Path, default=None,
        help="Dossier du GTFS (défaut : TCL_DATA_DIR/gtfs, sinon data/gtfs)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Afficher sans écrire en base")
    args = parser.parse_args()
    if args.service_date_from > args.service_date_to:
        parser.error("la date de début doit précéder la date de fin")
    load_env_files()
    versions = list_versions(args.gtfs_dir or gtfs_dir(), migrate_current=False)  # lecture seule
    if not versions:
        print("❌ Aucune version du GTFS archivée.", file=sys.stderr)
        return 1
    service_dates = [
        args.service_date_from + timedelta(days=offset)
        for offset in range((args.service_date_to - args.service_date_from).days + 1)
    ]
    rows = planned_offer_rows(versions, service_dates)
    print("\n".join(summarize(rows)))
    if args.dry_run:
        return 0
    try:
        from scripts.import_to_db import database_config, import_planned_offer
    except ImportError:
        from import_to_db import database_config, import_planned_offer
    try:
        import_planned_offer(rows, service_dates, database_config())
    except RuntimeError as error:
        print(f"❌ {error}", file=sys.stderr)
        return 1
    print(f"✓ Offre prévue enregistrée : {len(rows)} lignes pour {len(service_dates)} date(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
