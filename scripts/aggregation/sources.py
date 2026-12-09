"""Recherche et lecture chronologique des instantanés (JSON et archives .tar.xz ou .tar.gz).

Les archives restent où la collecte les écrit : elles ne sont jamais déplacées
après traitement, la lecture par période n'ouvre que les jours utiles.
"""

import heapq
import io
import json
import sys
import tarfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.collection_gaps import FAILURE_MARKER_SUFFIX, parse_failure_time
from scripts.progress import with_archive_progress


ALERTS_SUFFIX = ".alerts.json"


def parse_alerts_snapshot_time(filename: str) -> datetime | None:
    """Horodatage UTC (naïf) d'un relevé d'alertes `<horodatage>.alerts.json`."""
    try:
        return datetime.strptime(Path(filename).name, f"%Y%m%dT%H%M%S.%fZ{ALERTS_SUFFIX}")
    except ValueError:
        return None


def parse_snapshot_date(filename: str) -> datetime | None:
    """Extrait la date de l'instantané depuis le nom de fichier."""
    base = Path(filename).name
    if base.endswith(".json"):
        base = base[:-5]
    for date_format in ("%Y%m%dT%H%M%S.%fZ", "%Y%m%dT%H%M%SZ"):
        try:
            return datetime.strptime(base, date_format)
        except ValueError:
            continue
    return None

def snapshot_date_in_range(
    snapshot_time: datetime | None,
    date_from: date | None,
    date_to: date | None,
) -> bool:
    """Indique si la date UTC du nom d'instantané est dans l'intervalle inclusif."""
    if snapshot_time is None:
        return False
    snapshot_date = snapshot_time.date()
    return (date_from is None or snapshot_date >= date_from) and (
        date_to is None or snapshot_date <= date_to
    )

ARCHIVE_SUFFIXES = (".tar.xz", ".tar.gz")


def iter_archive_paths(data_dir: Path) -> list[Path]:
    """Archives d'instantanés sous `data_dir`, sous-dossiers compris (xz ou gzip)."""
    return sorted(
        path for suffix in ARCHIVE_SUFFIXES for path in data_dir.rglob(f"*{suffix}")
        if "alerts_archive" not in path.relative_to(data_dir).parts
    )


def archive_day_in_range(
    archive_path: Path, date_from: date | None, date_to: date | None
) -> bool:
    """Une archive `AAAA-MM-JJ[.n].tar.xz` (ou .tar.gz) ne contient que les captures de ce jour UTC."""
    try:
        archive_day = date.fromisoformat(archive_path.name[:10])
    except ValueError:
        return True  # nom inattendu : on ne peut pas exclure l'archive sans la lire
    return (date_from is None or archive_day >= date_from) and (
        date_to is None or archive_day <= date_to
    )

def capture_window_for_service_dates(
    service_date_from: date | None, service_date_to: date | None
) -> tuple[date | None, date | None]:
    """Dates UTC des captures utiles pour des dates de service.

    Une date de service D regroupe les courses parties le jour civil D (heure de
    Paris) ; les dernières finissent après minuit et la journée reste ouverte
    jusqu'à leur arrivée plus la marge de fermeture. On lit les captures de D−1 à
    D+1 (dates UTC) : D commence à 22:00 ou 23:00 UTC la veille (prévisions jusqu'à
    90 min avant), et sa dernière course (24:46 au plus tard dans le GTFS TCL) se
    clôt vers 02:00 UTC le lendemain avec la marge de 2 h 10. Une date encore
    ouverte à la fin de la lecture est importée quand même (voir le pipeline).
    """
    return (
        service_date_from - timedelta(days=1) if service_date_from else None,
        service_date_to + timedelta(days=1) if service_date_to else None,
    )

def last_capture_before(data_dir: Path, before: datetime) -> datetime | None:
    """Dernière capture antérieure à `before` (UTC naïf), archives traitées comprises.

    Sert à détecter une coupure qui a commencé avant le début d'une lecture
    partielle. Seules les archives des jours les plus proches sont ouvertes, et
    jamais celle d'un jour qui commence à `before` ou après (elle ne contient que
    des captures de ce jour UTC).
    """
    latest = max(
        (
            snapshot_time
            for path in find_snapshot_files(data_dir)
            if (snapshot_time := parse_snapshot_date(path.name)) is not None
            and snapshot_time < before
        ),
        default=None,
    )
    dated_archives = []
    for archive_path in iter_archive_paths(data_dir):
        try:
            archive_day = date.fromisoformat(archive_path.name[:10])
        except ValueError:
            continue
        if datetime.combine(archive_day, datetime.min.time()) < before:
            dated_archives.append((archive_day, archive_path))
    archive_days = dict((path, day) for day, path in dated_archives)
    candidates = [path for _, path in sorted(dated_archives, reverse=True)]
    for archive_path in with_archive_progress(candidates, "Archive précédente"):
        archive_day = archive_days[archive_path]
        if latest is not None and archive_day < latest.date():
            break
        with tarfile.open(archive_path, "r|*") as archive:
            for member in archive:
                snapshot_time = parse_snapshot_date(Path(member.name).name)
                if (
                    member.isfile()
                    and snapshot_time is not None
                    and snapshot_time < before
                    and (latest is None or snapshot_time > latest)
                ):
                    latest = snapshot_time
    return latest


def capture_dates_in_sources(data_dir: Path) -> set[date]:
    """Dates UTC des captures présentes, d'après les noms des JSON et des archives.

    Une archive au nom inattendu est parcourue pour lire les noms de ses membres.
    """
    capture_dates = {
        snapshot_time.date()
        for path in find_snapshot_files(data_dir)
        if (snapshot_time := parse_snapshot_date(path.name)) is not None
    }
    for archive_path in find_snapshot_archives(data_dir):
        try:
            capture_dates.add(date.fromisoformat(archive_path.name[:10]))
            continue
        except ValueError:
            pass
        with tarfile.open(archive_path, "r|*") as archive:
            for member in archive:
                snapshot_time = parse_snapshot_date(Path(member.name).name)
                if member.isfile() and snapshot_time is not None:
                    capture_dates.add(snapshot_time.date())
    return capture_dates


def service_dates_for_capture_dates(capture_dates: Iterable[date]) -> set[date]:
    """Dates de service qu'une capture du jour C peut alimenter : C−1 (nuit) et C."""
    return {
        service_date
        for capture_date in capture_dates
        for service_date in (capture_date - timedelta(days=1), capture_date)
    }


def find_snapshot_files(
    data_dir: Path,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[Path]:
    """Find raw passage snapshots recursively, excluding alert archives."""
    return sorted(
        path for path in data_dir.rglob("*.json")
        if "alerts_archive" not in path.relative_to(data_dir).parts
        if snapshot_date_in_range(parse_snapshot_date(path.name), date_from, date_to)
    )

def iter_alert_snapshots(data_dir: Path) -> Iterator[tuple[datetime, list[dict]]]:
    """Tous les relevés d'alertes (`.alerts.json`) sous `data_dir`, fichiers et archives.

    Lit seulement les relevés (les captures des archives sont sautées sans être
    décodées), dans un ordre quelconque : `AlertBook` départage par horodatage.
    """
    def parse(name: str, content: bytes) -> tuple[datetime, list[dict]] | None:
        captured_at = parse_alerts_snapshot_time(name)
        if captured_at is None:
            return None
        try:
            values = json.loads(content).get("values", [])
        except (json.JSONDecodeError, AttributeError) as error:
            print(f"⚠ Relevé d'alertes illisible ignoré ({name}) : {error}", file=sys.stderr)
            return None
        return captured_at, [alert for alert in values if isinstance(alert, dict)]

    for alerts_path in sorted(data_dir.rglob(f"*{ALERTS_SUFFIX}")):
        if "alerts_archive" not in alerts_path.relative_to(data_dir).parts:
            parsed = parse(alerts_path.name, alerts_path.read_bytes())
            if parsed is not None:
                yield parsed
    for archive_path in with_archive_progress(iter_archive_paths(data_dir)):
        with tarfile.open(archive_path, "r|*") as archive:
            for member in archive:
                if member.isfile() and member.name.endswith(ALERTS_SUFFIX):
                    parsed = parse(Path(member.name).name, archive.extractfile(member).read())
                    if parsed is not None:
                        yield parsed


def find_snapshot_archives(data_dir: Path) -> list[Path]:
    """Archives d'instantanés à lire, y compris un ancien sous-dossier processed_archives/."""
    return iter_archive_paths(data_dir)


def iter_snapshot_documents(
    data_dir: Path,
    date_from: date | None = None,
    date_to: date | None = None,
    on_failure_marker: Callable[[datetime], None] | None = None,
    on_alerts: Callable[[datetime, list[dict]], None] | None = None,
) -> Iterator[tuple[datetime, Path, str | None, list[dict]]]:
    """Stream snapshot documents once, ordered by their UTC capture timestamp.

    `on_failure_marker` reçoit l'horodatage de chaque marqueur d'échec d'appel à
    l'API (`.error`) rencontré dans la période, fichiers ou membres d'archives.
    `on_alerts` reçoit (horodatage UTC naïf, alertes) pour chaque relevé d'alertes
    (`.alerts.json`) de la période. Ni les uns ni les autres ne sont des captures.
    """

    def report_alerts(name: str, read_content: Callable[[], bytes]) -> None:
        if on_alerts is None:
            return
        captured_at = parse_alerts_snapshot_time(name)
        if captured_at is None or not snapshot_date_in_range(captured_at, date_from, date_to):
            return
        try:
            values = json.loads(read_content()).get("values", [])
        except (json.JSONDecodeError, AttributeError) as error:
            print(f"⚠ Relevé d'alertes illisible ignoré ({name}) : {error}", file=sys.stderr)
            return
        on_alerts(captured_at, [alert for alert in values if isinstance(alert, dict)])

    if on_alerts is not None:
        for alerts_path in sorted(data_dir.rglob(f"*{ALERTS_SUFFIX}")):
            if "alerts_archive" not in alerts_path.relative_to(data_dir).parts:
                report_alerts(alerts_path.name, alerts_path.read_bytes)

    def report_failure(name: str) -> None:
        if on_failure_marker is None:
            return
        failure_time = parse_failure_time(name)
        if failure_time is not None and snapshot_date_in_range(
            failure_time.replace(tzinfo=None), date_from, date_to
        ):
            on_failure_marker(failure_time)

    if on_failure_marker is not None:
        for marker in data_dir.rglob(f"*{FAILURE_MARKER_SUFFIX}"):
            if "alerts_archive" not in marker.relative_to(data_dir).parts:
                report_failure(marker.name)

    json_files = find_snapshot_files(data_dir, date_from, date_to)
    archive_paths = [
        archive_path
        for archive_path in find_snapshot_archives(data_dir)
        if archive_day_in_range(archive_path, date_from, date_to)
    ]
    heap = []
    sequence = 0

    for json_path in json_files:
        snapshot_time = parse_snapshot_date(json_path.name)
        heapq.heappush(heap, (snapshot_time, sequence, "json", json_path, None))
        sequence += 1

    with ExitStack() as stack:
        archive_streams = {}
        last_archive_times = {}

        def queue_next_member(archive_path: Path) -> None:
            nonlocal sequence
            archive = archive_streams[archive_path]
            member = archive.next()
            while member is not None:
                if member.name.endswith(FAILURE_MARKER_SUFFIX):
                    report_failure(Path(member.name).name)
                elif member.name.endswith(ALERTS_SUFFIX) and member.isfile():
                    report_alerts(
                        Path(member.name).name,
                        lambda member=member: archive.extractfile(member).read(),
                    )
                snapshot_time = parse_snapshot_date(Path(member.name).name)
                if member.isfile() and snapshot_date_in_range(snapshot_time, date_from, date_to):
                    last_snapshot_time = last_archive_times.get(archive_path)
                    if last_snapshot_time and snapshot_time < last_snapshot_time:
                        raise ValueError(
                            f"Les instantanés ne sont pas chronologiques dans {archive_path}; "
                            "recréez l'archive dans l'ordre des noms horodatés."
                        )
                    last_archive_times[archive_path] = snapshot_time
                    heapq.heappush(
                        heap,
                        (snapshot_time, sequence, "archive", archive_path, member),
                    )
                    sequence += 1
                    return
                member = archive.next()

        for archive_path in archive_paths:
            archive_streams[archive_path] = stack.enter_context(
                tarfile.open(archive_path, "r|*")
            )
            queue_next_member(archive_path)

        while heap:
            snapshot_time, _, source_type, source_path, member = heapq.heappop(heap)
            member_name = None if source_type == "json" else member.name
            label = str(source_path) if member_name is None else f"{source_path}:{member_name}"
            data = None
            try:
                if source_type == "json":
                    with source_path.open("r", encoding="utf-8") as source:
                        data = json.load(source)
                else:
                    snapshot_file = archive_streams[source_path].extractfile(member)
                    if snapshot_file is not None:
                        with snapshot_file:
                            data = json.loads(snapshot_file.read().decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError, OSError) as error:
                data = None
                reason = str(error)
            else:
                reason = "format inattendu"
            if isinstance(data, dict) and isinstance(data.get("values"), list):
                passages = [passage for passage in data["values"] if isinstance(passage, dict)]
                yield snapshot_time, source_path, member_name, passages
            else:
                # Capture vide ou tronquée (arrêt brutal du serveur juste après son
                # écriture) : ignorée, comme si elle manquait, plutôt que d'arrêter tout
                # le traitement. Le trou éventuel apparaît comme une coupure.
                print(f"⚠ Capture illisible ignorée ({label}) : {reason}", file=sys.stderr)

            if source_type == "archive":
                queue_next_member(source_path)

def count_archived_snapshots(
    archive_path: Path,
    date_from: date | None = None,
    date_to: date | None = None,
) -> int:
    """Compte les instantanés horodatés sans extraire l'archive."""
    with tarfile.open(archive_path, "r:*") as archive:
        return sum(
            1
            for member in archive.getmembers()
            if member.isfile()
            and snapshot_date_in_range(parse_snapshot_date(Path(member.name).name), date_from, date_to)
        )

def iter_snapshots(
    data_dir: Path,
    archive_snapshot_counts: dict[Path, int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Iterator[dict]:
    """Lit les instantanés JSON horodatés du disque et des archives (xz ou gzip)."""
    snapshots_count = 0
    json_files = find_snapshot_files(data_dir, date_from, date_to)
    archive_snapshot_counts = archive_snapshot_counts or {}
    archive_files = sorted(archive_snapshot_counts)
    total_sources = len(json_files) + sum(archive_snapshot_counts.values())

    if not total_sources:
        print(f"Aucun fichier JSON trouvé dans {data_dir}")
        return

    print(
        f"Chargement de {len(json_files)} fichiers JSON et "
        f"{sum(archive_snapshot_counts.values())} instantanés archivés depuis {data_dir}..."
    )

    file_index = 0
    for json_file in json_files:
        file_index += 1
        print(
            f"  [{file_index}/{total_sources}] En cours : {json_file} — "
            f"Fichiers restants : {total_sources - file_index}",
            flush=True,
        )
        try:
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict) or not isinstance(data.get("values"), list):
                print(f"  ⚠ Format d'instantané invalide : {json_file}")
                continue

            snapshot_time = parse_snapshot_date(json_file.name)
            for passage in data["values"]:
                if not isinstance(passage, dict):
                    continue
                passage["_snapshot_time"] = snapshot_time
                snapshots_count += 1
                yield passage

        except (json.JSONDecodeError, OSError) as e:
            print(f"  ⚠ Erreur lors de la lecture de {json_file.name}: {e}")

    for archive_path in archive_files:
        try:
            with tarfile.open(archive_path, "r:*") as archive:
                for member in archive.getmembers():
                    if not member.isfile():
                        continue
                    snapshot_time = parse_snapshot_date(Path(member.name).name)
                    if not snapshot_date_in_range(snapshot_time, date_from, date_to):
                        continue
                    file_index += 1
                    print(
                        f"  [{file_index}/{total_sources}] En cours : "
                        f"{archive_path}:{member.name} — "
                        f"Fichiers restants : {total_sources - file_index}",
                        flush=True,
                    )
                    snapshot_file = archive.extractfile(member)
                    if snapshot_file is None:
                        raise ValueError(f"Impossible de lire {member.name} dans {archive_path}")
                    try:
                        with io.TextIOWrapper(snapshot_file, encoding="utf-8") as source:
                            data = json.load(source)
                    except (json.JSONDecodeError, UnicodeDecodeError) as error:
                        print(f"  ⚠ Capture illisible ignorée ({archive_path}:{member.name}) : {error}")
                        continue
                    if not isinstance(data, dict) or not isinstance(data.get("values"), list):
                        print(f"  ⚠ Capture illisible ignorée ({archive_path}:{member.name}) : format inattendu")
                        continue
                    for passage in data["values"]:
                        if not isinstance(passage, dict):
                            continue
                        passage["_snapshot_time"] = snapshot_time
                        snapshots_count += 1
                        yield passage
        except Exception as error:
            raise ValueError(f"Erreur de lecture de l'archive {archive_path}: {error}") from error

    print(f"  → {snapshots_count} passages chargés au total")
