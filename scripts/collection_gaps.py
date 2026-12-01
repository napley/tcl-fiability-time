#!/usr/bin/env python3
"""Detect interruptions between timestamped TCL collection snapshots."""

import argparse
from datetime import date, datetime, time, timedelta, timezone
import sys
import tarfile
from pathlib import Path
from zoneinfo import ZoneInfo


UTC = timezone.utc
PARIS_TIMEZONE = ZoneInfo("Europe/Paris")
SCHEDULED_PAUSE_START = time(1, 0)
SCHEDULED_PAUSE_END = time(4, 30)
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def parse_capture_time(filename: str) -> datetime | None:
    base = Path(filename).name
    if base.endswith(".json"):
        base = base[:-5]
    for date_format in ("%Y%m%dT%H%M%S.%fZ", "%Y%m%dT%H%M%SZ"):
        try:
            return datetime.strptime(base, date_format).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def unpaused_gap_segments(gap_start_at: datetime, gap_end_at: datetime) -> list[tuple[datetime, datetime]]:
    """Split a capture interval around the daily planned pause in Europe/Paris."""
    gap_start_at = _as_utc(gap_start_at)
    gap_end_at = _as_utc(gap_end_at)
    if gap_end_at <= gap_start_at:
        return []

    local_start = gap_start_at.astimezone(PARIS_TIMEZONE)
    local_end = gap_end_at.astimezone(PARIS_TIMEZONE)
    pause_date = local_start.date()
    unpaused_segments = []
    segment_start = gap_start_at

    while pause_date <= local_end.date():
        pause_start = datetime.combine(
            pause_date, SCHEDULED_PAUSE_START
        ).replace(tzinfo=PARIS_TIMEZONE).astimezone(UTC)
        pause_end = datetime.combine(
            pause_date, SCHEDULED_PAUSE_END
        ).replace(tzinfo=PARIS_TIMEZONE).astimezone(UTC)

        if pause_end > segment_start and pause_start < gap_end_at:
            if pause_start > segment_start:
                unpaused_segments.append((segment_start, min(pause_start, gap_end_at)))
            segment_start = max(segment_start, pause_end)
            if segment_start >= gap_end_at:
                break

        pause_date += timedelta(days=1)

    if segment_start < gap_end_at:
        unpaused_segments.append((segment_start, gap_end_at))
    return unpaused_segments


def detect_capture_gaps(
    capture_times,
    threshold: timedelta = timedelta(minutes=5),
) -> list[dict]:
    """Return unexpected intervals between captures, excluding the daily pause."""
    if threshold <= timedelta(0):
        raise ValueError("Le seuil de détection doit être supérieur à zéro")

    ordered_times = sorted({_as_utc(capture_time) for capture_time in capture_times})
    gaps = []
    for previous, following in zip(ordered_times, ordered_times[1:]):
        for gap_start_at, gap_end_at in unpaused_gap_segments(previous, following):
            duration = gap_end_at - gap_start_at
            if duration <= threshold:
                continue
            gaps.append({
                "gap_start_at": gap_start_at,
                "gap_end_at": gap_end_at,
                "duration_seconds": round(duration.total_seconds()),
            })
    return gaps


def _capture_time_in_range(capture_time: datetime, date_from: date | None, date_to: date | None) -> bool:
    capture_date = capture_time.astimezone(PARIS_TIMEZONE).date()
    return (date_from is None or capture_date >= date_from) and (
        date_to is None or capture_date <= date_to
    )


def scan_capture_times(input_dir: Path) -> list[datetime]:
    """Read capture timestamps from JSON filenames and archive member names."""
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Le dossier source n'existe pas : {input_dir}")

    capture_times = set()
    for json_path in input_dir.rglob("*.json"):
        if "alerts_archive" in json_path.relative_to(input_dir).parts:
            continue
        capture_time = parse_capture_time(json_path.name)
        if capture_time is not None:
            capture_times.add(capture_time)

    for archive_path in input_dir.rglob("*.tar.gz"):
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                capture_time = parse_capture_time(member.name)
                if capture_time is not None:
                    capture_times.add(capture_time)

    return sorted(capture_times)


def scan_capture_gaps(
    input_dir: Path,
    threshold: timedelta = timedelta(minutes=5),
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """Scan all source files, including processed archives, for capture gaps."""
    capture_times = scan_capture_times(input_dir)
    return [
        gap for gap in detect_capture_gaps(capture_times, threshold)
        if _capture_time_in_range(gap["gap_start_at"], date_from, date_to)
        or _capture_time_in_range(gap["gap_end_at"], date_from, date_to)
    ]


def _format_local_time(value: datetime) -> str:
    return value.astimezone(PARIS_TIMEZONE).strftime("%d/%m %H:%M:%S")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Repère les longues interruptions entre deux captures TCL consécutives"
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=PROJECT_ROOT / "data",
        help="Répertoire à scanner, y compris les archives traitées (défaut : data)",
    )
    parser.add_argument("--date-from", type=date.fromisoformat, help="Première date locale (Europe/Paris) incluse")
    parser.add_argument("--date-to", type=date.fromisoformat, help="Dernière date locale (Europe/Paris) incluse")
    parser.add_argument(
        "--threshold-minutes",
        type=float,
        default=5,
        help="Seuil strict en minutes; un intervalle égal au seuil n'est pas signalé (défaut : 5)",
    )
    parser.add_argument(
        "--register-in-database",
        action="store_true",
        help="Enregistre les coupures détectées dans PostgreSQL pour les afficher dans la grille",
    )
    args = parser.parse_args()
    if args.date_from and args.date_to and args.date_from > args.date_to:
        parser.error("--date-from doit être antérieure ou égale à --date-to")
    if args.threshold_minutes <= 0:
        parser.error("--threshold-minutes doit être supérieur à zéro")

    try:
        gaps = scan_capture_gaps(
            args.input_dir,
            timedelta(minutes=args.threshold_minutes),
            args.date_from,
            args.date_to,
        )
        if not gaps:
            print("Aucune interruption de collecte détectée.")
        else:
            print(f"{len(gaps)} interruption(s) détectée(s) (seuil : {args.threshold_minutes:g} min) :")
            for gap in gaps:
                print(
                    f"  {_format_local_time(gap['gap_start_at'])} → "
                    f"{_format_local_time(gap['gap_end_at'])} "
                    f"({gap['duration_seconds'] / 60:.1f} min)"
                )

        if args.register_in_database:
            try:
                from scripts.import_to_db import database_config, import_collection_gaps
            except ImportError:
                from import_to_db import database_config, import_collection_gaps
            import_collection_gaps(
                gaps,
                database_config(),
                threshold=timedelta(minutes=args.threshold_minutes),
            )
            print("Coupures enregistrées dans PostgreSQL.")
        elif gaps:
            print("Pour les afficher dans la grille, relancez avec --register-in-database.")
    except (OSError, ValueError, tarfile.TarError, RuntimeError) as error:
        print(f"Échec de l'analyse des coupures : {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())