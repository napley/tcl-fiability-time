#!/usr/bin/env python3
"""Detect interruptions between timestamped TCL collection snapshots."""

import argparse
import os
from datetime import date, datetime, time, timedelta, timezone
import sys
import tarfile
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from scripts.env_files import load_env_files, sources_dir
except ImportError:  # lancement direct : python3 scripts/collection_gaps.py
    from env_files import load_env_files, sources_dir


UTC = timezone.utc
PARIS_TIMEZONE = ZoneInfo("Europe/Paris")
SCHEDULED_PAUSE_START = time(1, 0)
SCHEDULED_PAUSE_END = time(4, 30)
# Dernière date (heure de Paris) où la collecte s'arrêtait de 01:00 à 04:30.
# Lue dans l'environnement, sinon dans le .env du projet, pour que tous les
# lancements (systemd, make) la voient. Non définie : pause supposée chaque nuit.
PAUSE_UNTIL_ENV = "COLLECTION_PAUSE_UNTIL"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Cause d'une coupure de collecte :
# - "collecte" : aucune tentative enregistrée (serveur ou collecteur arrêté) ;
# - "api" : le collecteur tournait mais ses appels à l'API échouaient
#   (marqueurs `<horodatage>.error` écrits par collect_tcl_passages.py).
CAUSE_COLLECTOR_DOWN = "collecte"
CAUSE_SOURCE_UNAVAILABLE = "api"
GAP_CAUSES = (CAUSE_COLLECTOR_DOWN, CAUSE_SOURCE_UNAVAILABLE)
FAILURE_MARKER_SUFFIX = ".error"
PROJECT_ENV_FILE = PROJECT_ROOT / ".env"


def parse_capture_time(filename: str, suffix: str = ".json") -> datetime | None:
    base = Path(filename).name
    if not base.endswith(suffix):
        return None
    base = base[:-len(suffix)]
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


def scheduled_pause_last_date() -> date | None:
    """Dernière nuit de pause planifiée, lue dans COLLECTION_PAUSE_UNTIL (AAAA-MM-JJ)."""
    value = os.environ.get(PAUSE_UNTIL_ENV, "").strip()
    if not value and PROJECT_ENV_FILE.is_file():
        for line in PROJECT_ENV_FILE.read_text(encoding="utf-8").splitlines():
            key, separator, raw_value = line.strip().partition("=")
            if separator and key.strip() == PAUSE_UNTIL_ENV:
                value = raw_value.strip().strip("\"'")
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{PAUSE_UNTIL_ENV} doit être une date AAAA-MM-JJ : {value!r}") from error


def unpaused_gap_segments(gap_start_at: datetime, gap_end_at: datetime) -> list[tuple[datetime, datetime]]:
    """Split a capture interval around the daily planned pause in Europe/Paris.

    Depuis la collecte 24 h/24, la pause ne s'applique plus après la date
    COLLECTION_PAUSE_UNTIL : un trou de nuit est alors une vraie coupure.
    """
    last_pause_date = scheduled_pause_last_date()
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
        if last_pause_date is not None and pause_date > last_pause_date:
            break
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


def parse_failure_time(filename: str) -> datetime | None:
    """Horodatage d'un marqueur d'échec d'appel à l'API (`<horodatage>.error`)."""
    return parse_capture_time(filename, FAILURE_MARKER_SUFFIX)


def classify_gap(
    gap_start_at: datetime,
    gap_end_at: datetime,
    failure_times: list[datetime],
    threshold: timedelta,
) -> list[tuple[datetime, datetime, str]]:
    """Découpe une coupure selon sa cause.

    Les marqueurs d'échec prouvent que le collecteur tentait des appels : un
    intervalle sans tentative plus long que le seuil est un arrêt du serveur ou
    du collecteur, le reste une indisponibilité de l'API. Un bout de moins que le
    seuil est rattaché au segment voisin.
    """
    attempts = [time for time in failure_times if gap_start_at < time < gap_end_at]
    boundaries = [gap_start_at, *attempts, gap_end_at]
    segments: list[list] = []
    for start, end in zip(boundaries, boundaries[1:]):
        cause = CAUSE_COLLECTOR_DOWN if end - start > threshold else CAUSE_SOURCE_UNAVAILABLE
        if segments and segments[-1][2] == cause:
            segments[-1][1] = end
        else:
            segments.append([start, end, cause])

    merged: list[list] = []
    for segment in segments:
        if merged and segment[1] - segment[0] <= threshold:
            merged[-1][1] = segment[1]
        elif merged and merged[-1][1] - merged[-1][0] <= threshold:
            merged[-1][1:] = segment[1:]
        else:
            merged.append(segment)
    result: list[list] = []
    for segment in merged:
        if result and result[-1][2] == segment[2]:
            result[-1][1] = segment[1]
        else:
            result.append(segment)
    return [tuple(segment) for segment in result]


def detect_capture_gaps(
    capture_times,
    threshold: timedelta = timedelta(minutes=5),
    failure_times=(),
) -> list[dict]:
    """Return unexpected intervals between captures, excluding the daily pause.

    Chaque coupure porte sa cause (`collecte` ou `api`), déduite des marqueurs
    d'échec `failure_times` du collecteur.
    """
    if threshold <= timedelta(0):
        raise ValueError("Le seuil de détection doit être supérieur à zéro")

    ordered_times = sorted({_as_utc(capture_time) for capture_time in capture_times})
    ordered_failures = sorted({_as_utc(failure_time) for failure_time in failure_times})
    gaps = []
    for previous, following in zip(ordered_times, ordered_times[1:]):
        for gap_start_at, gap_end_at in unpaused_gap_segments(previous, following):
            if gap_end_at - gap_start_at <= threshold:
                continue
            for start, end, cause in classify_gap(
                gap_start_at, gap_end_at, ordered_failures, threshold
            ):
                gaps.append({
                    "gap_start_at": start,
                    "gap_end_at": end,
                    "duration_seconds": round((end - start).total_seconds()),
                    "cause": cause,
                })
    return gaps


def _capture_time_in_range(capture_time: datetime, date_from: date | None, date_to: date | None) -> bool:
    capture_date = capture_time.astimezone(PARIS_TIMEZONE).date()
    return (date_from is None or capture_date >= date_from) and (
        date_to is None or capture_date <= date_to
    )


def scan_capture_times(input_dir: Path) -> tuple[list[datetime], list[datetime]]:
    """Horodatages des captures et des marqueurs d'échec (fichiers et membres d'archives)."""
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Le dossier source n'existe pas : {input_dir}")

    capture_times, failure_times = set(), set()

    def record(name: str) -> None:
        if (capture_time := parse_capture_time(name)) is not None:
            capture_times.add(capture_time)
        elif (failure_time := parse_failure_time(name)) is not None:
            failure_times.add(failure_time)

    for path in input_dir.rglob("*"):
        if path.suffix in (".json", FAILURE_MARKER_SUFFIX) and path.is_file():
            if "alerts_archive" not in path.relative_to(input_dir).parts:
                record(path.name)

    archive_paths = sorted({*input_dir.rglob("*.tar.xz"), *input_dir.rglob("*.tar.gz")})
    for archive_path in archive_paths:
        with tarfile.open(archive_path, "r:*") as archive:
            for member in archive:
                if member.isfile():
                    record(member.name)

    return sorted(capture_times), sorted(failure_times)


def scan_capture_gaps(
    input_dir: Path,
    threshold: timedelta = timedelta(minutes=5),
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """Scan all source files, including processed archives, for capture gaps."""
    capture_times, failure_times = scan_capture_times(input_dir)
    return [
        gap for gap in detect_capture_gaps(capture_times, threshold, failure_times)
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
        default=None,
        help="Répertoire à scanner, y compris les archives traitées (défaut : TCL_DATA_DIR, sinon data)",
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
    load_env_files()
    args.input_dir = args.input_dir or sources_dir()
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
                cause = (
                    "API indisponible" if gap["cause"] == CAUSE_SOURCE_UNAVAILABLE
                    else "serveur ou collecteur arrêté"
                )
                print(
                    f"  {_format_local_time(gap['gap_start_at'])} → "
                    f"{_format_local_time(gap['gap_end_at'])} "
                    f"({gap['duration_seconds'] / 60:.1f} min, {cause})"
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