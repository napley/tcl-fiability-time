#!/usr/bin/env python3
"""
Agrége les instantanés bruts TCL en statistiques horaires et fiches de courses.

Il transforme les fichiers JSON bruts en statistiques horaires et fiches de
course prêtes pour la base de données.

Flux de transformation :
  1. Lecture récursive et dédoublonnage disque des instantanés
  2. Chargement du GTFS et classement par heure de départ théorique
  3. Calcul des statistiques horaires et des durées terminus-à-terminus
  4. Annotation facultative avec les alertes trafic
  5. Export JSON prêt pour insertion en base de données

Usage :
    python3 scripts/aggregate_tcl_passages.py [--input-dir data] [--output-dir data] [--line T4]
"""

import argparse
import io
import json
import os
import sqlite3
import statistics
import sys
import tarfile
import tempfile
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MAX_TERMINAL_UPDATE_AGE = timedelta(minutes=10)
MAX_TERMINAL_UPDATE_FUTURE_SKEW = timedelta(minutes=2)
PARIS_TIMEZONE = ZoneInfo("Europe/Paris")

# Charger les variables d'environnement depuis .env (si présent)
def _load_env() -> None:
    """Charge les variables d'environnement depuis .env à la racine du projet."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.is_file():
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip("\"'")
                if key and key not in os.environ:
                    os.environ[key] = value


_load_env()

# Import du module GTFS (optionnel)
# Quand le script est lancé directement (python3 scripts/aggregate_tcl_passages.py),
# sys.path[0] pointe vers scripts/, donc on essaie les deux formes d'import.
try:
    from scripts.gtfs_loader import get_active_service_ids, load_gtfs
except ImportError:
    try:
        from gtfs_loader import get_active_service_ids, load_gtfs
    except ImportError:
        load_gtfs = None
        get_active_service_ids = None

# Import du module Alertes (optionnel)
try:
    from scripts.alerts_loader import (
        load_alerts, get_perturbations_for_line, summarize_alerts,
        check_alert_overlap, extract_service_alerts, archive_alerts,
    )
except ImportError:
    try:
        from alerts_loader import (
            load_alerts, get_perturbations_for_line, summarize_alerts,
            check_alert_overlap, extract_service_alerts, archive_alerts,
        )
    except ImportError:
        load_alerts = None
        get_perturbations_for_line = None
        summarize_alerts = None
        check_alert_overlap = None
        extract_service_alerts = None
        archive_alerts = None


def parse_delay(delay_str: str) -> int | None:
    """
    Parse le champ `delaipassage` qui a plusieurs formats :
    - "22 min" → retard de 22 minutes (vrai retard)
    - "-1 min" → avance de 1 minute (retard négatif)
    - "0 min" → à l'heure
    - "Proche" → vaut 0 pour les statistiques historiques de ponctualité,
      mais n'est jamais utilisé pour estimer une durée complète
    - "23h34" → heure de passage, pas un retard (à ignorer)

    Retourne le délai en secondes, ou None si la valeur ne peut pas être interprétée.
    """
    if not isinstance(delay_str, str):
        return None
    delay_str = delay_str.strip()

    # Format "Proche" → véhicule au départ, pas de retard significatif
    if delay_str == "Proche":
        return 0

    # Format "X min" ou "Xmin" (peut être négatif pour les avances)
    if "min" in delay_str:
        try:
            minutes = int(delay_str.replace("min", "").strip())
            return minutes * 60
        except ValueError:
            return None

    # Format "XhYY" → heure de passage, pas un retard
    if "h" in delay_str and len(delay_str) <= 5:
        return None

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


def find_snapshot_files(
    data_dir: Path,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[Path]:
    """Find raw snapshot JSON files recursively, excluding aggregate exports."""
    return sorted(
        path for path in data_dir.rglob("*.json")
        if snapshot_date_in_range(parse_snapshot_date(path.name), date_from, date_to)
    )


def find_snapshot_archives(data_dir: Path, processed_archive_dir: Path) -> list[Path]:
    """Recherche les archives non traitées en excluant le sous-dossier d'archivage."""
    processed_archive_dir = processed_archive_dir.resolve()
    archives = []
    for path in data_dir.rglob("*.tar.gz"):
        try:
            path.resolve().relative_to(processed_archive_dir)
        except ValueError:
            archives.append(path)
    return sorted(archives)


def count_archived_snapshots(
    archive_path: Path,
    date_from: date | None = None,
    date_to: date | None = None,
) -> int:
    """Compte les instantanés horodatés sans extraire l'archive."""
    with tarfile.open(archive_path, "r:gz") as archive:
        return sum(
            1
            for member in archive.getmembers()
            if member.isfile()
            and snapshot_date_in_range(parse_snapshot_date(Path(member.name).name), date_from, date_to)
        )


def move_processed_archives(archives: Iterable[Path], destination_dir: Path) -> list[Path]:
    """Déplace les archives sans écraser un fichier existant et restaure en cas d'échec."""
    archive_paths = list(archives)
    if not archive_paths:
        return []

    destination_dir.mkdir(parents=True, exist_ok=True)
    destinations = []
    reserved = set()
    for archive_path in archive_paths:
        destination = destination_dir / archive_path.name
        suffix = ".tar.gz"
        base_name = archive_path.name[:-len(suffix)]
        counter = 1
        while destination.exists() or destination in reserved:
            destination = destination_dir / f"{base_name}.{counter}{suffix}"
            counter += 1
        destinations.append(destination)
        reserved.add(destination)

    moved = []
    try:
        for source, destination in zip(archive_paths, destinations):
            source.rename(destination)
            moved.append((source, destination))
    except OSError:
        for source, destination in reversed(moved):
            try:
                destination.rename(source)
            except OSError as rollback_error:
                print(
                    f"⚠ Impossible de restaurer {source} après l'échec du déplacement : "
                    f"{rollback_error}",
                    file=sys.stderr,
                )
        raise

    return destinations


def iter_snapshots(
    data_dir: Path,
    archive_snapshot_counts: dict[Path, int] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Iterator[dict]:
    """Lit les instantanés JSON horodatés du disque et des archives tar.gz."""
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
            with tarfile.open(archive_path, "r:gz") as archive:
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
                    with io.TextIOWrapper(snapshot_file, encoding="utf-8") as source:
                        data = json.load(source)
                    if not isinstance(data, dict) or not isinstance(data.get("values"), list):
                        raise ValueError(f"Format d'instantané invalide : {archive_path}:{member.name}")
                    for passage in data["values"]:
                        if not isinstance(passage, dict):
                            continue
                        passage["_snapshot_time"] = snapshot_time
                        snapshots_count += 1
                        yield passage
        except Exception as error:
            raise ValueError(f"Erreur de lecture de l'archive {archive_path}: {error}") from error

    print(f"  → {snapshots_count} passages chargés au total")


def deduplicate_passages(snapshots: Iterable[dict]) -> list[dict]:
    """
    Dédoublonne les passages par (date, ligne, direction, trip_id, stop_id, heurepassage).

    Comme la collecte poll toutes les 2 minutes, un même passage (course + arrêt)
    apparaît dans plusieurs instantanés successifs. On garde le dernier relevé
    pour chaque combinaison unique, car c'est le plus proche du passage effectif.

    La clé de dédoublonnage naturelle est :
    (date_exploitation, line_id, direction_id, trip_id, stop_id, heurepassage_theorique)

    Retourne la liste des passages dédoublonnés.
    """
    # Regrouper par clé complète et garder le dernier relevé
    by_key: dict[tuple[str, str, str, str, str, str], dict] = {}

    for passage in snapshots:
        line_id = passage.get("ligne", "")
        direction_id = passage.get("direction", "")
        trip_id = passage.get("coursetheorique", "")
        stop_id = str(passage.get("id") or passage.get("idtarretdestination", ""))
        heurepassage = passage.get("heurepassage", "")

        # Extraire la date depuis heurepassage
        date_str = heurepassage[:10] if len(heurepassage) >= 10 else ""

        key = (date_str, line_id, direction_id, trip_id, stop_id, heurepassage)

        # Garder le dernier relevé (le plus récent)
        if key not in by_key:
            by_key[key] = passage
        else:
            # Conserver la dernière observation du passage, pas le même horaire estimé.
            existing_time = by_key[key].get("heurepassage", "")
            new_time = passage.get("heurepassage", "")
            existing_snapshot_time = _parse_passage_datetime(by_key[key].get("_snapshot_time"))
            new_snapshot_time = _parse_passage_datetime(passage.get("_snapshot_time"))
            if new_snapshot_time and (not existing_snapshot_time or new_snapshot_time > existing_snapshot_time):
                by_key[key] = passage
            elif new_snapshot_time is None and existing_snapshot_time is None and new_time > existing_time:
                by_key[key] = passage

    deduplicated = list(by_key.values())
    print(f"  → {len(deduplicated)} passages uniques après dédoublonnage")
    return deduplicated


class DeduplicatedPassageStore:
    def __init__(self, connection: sqlite3.Connection, raw_passages_count: int):
        self.connection = connection
        self.raw_passages_count = raw_passages_count

    def __iter__(self) -> Iterator[dict]:
        cursor = self.connection.execute(
            "SELECT payload FROM passages ORDER BY service_date, line_id, direction_id, trip_id, passage_time, stop_id"
        )
        for (payload,) in cursor:
            yield json.loads(payload)

    def iter_journey_observations(self) -> Iterator[dict]:
        cursor = self.connection.execute(
            "SELECT payload, journey_payload FROM passages "
            "ORDER BY service_date, line_id, direction_id, trip_id, passage_time, stop_id"
        )
        for payload, journey_payload in cursor:
            yield json.loads(payload)
            if journey_payload is not None and journey_payload != payload:
                yield json.loads(journey_payload)


@contextmanager
def deduplicate_passages_on_disk(
    snapshots: Iterable[dict],
    work_dir: Path,
    line_filter: str | None = None,
) -> Iterator[DeduplicatedPassageStore]:
    """Deduplicate large snapshot collections using a temporary SQLite index."""
    work_dir.mkdir(parents=True, exist_ok=True)
    descriptor, database_path = tempfile.mkstemp(
        prefix=".aggregation-", suffix=".sqlite", dir=work_dir
    )
    os.close(descriptor)
    connection = sqlite3.connect(database_path)
    raw_passages_count = 0
    batch = []
    payload_fields = (
        "ligne", "direction", "coursetheorique", "id", "idtarretdestination",
        "heurepassage", "delaipassage", "last_update_fme", "vehicle_id",
        "vehicleid", "idvehicule", "numvehicule", "vehicule",
    )

    try:
        connection.execute("PRAGMA journal_mode = OFF")
        connection.execute("PRAGMA synchronous = OFF")
        connection.execute("PRAGMA temp_store = FILE")
        connection.execute("PRAGMA cache_size = -32768")
        connection.execute(
            """
            CREATE TABLE passages (
                service_date TEXT NOT NULL,
                line_id TEXT NOT NULL,
                direction_id TEXT NOT NULL,
                trip_id TEXT NOT NULL,
                stop_id TEXT NOT NULL,
                passage_time TEXT NOT NULL,
                snapshot_time TEXT NOT NULL,
                payload TEXT NOT NULL,
                journey_snapshot_time TEXT NOT NULL,
                journey_payload TEXT,
                PRIMARY KEY (service_date, line_id, direction_id, trip_id, stop_id, passage_time)
            ) WITHOUT ROWID
            """
        )

        for passage in snapshots:
            if not isinstance(passage, dict):
                continue
            raw_passages_count += 1
            line_id = str(passage.get("ligne", "")).strip()
            if line_filter and line_id != line_filter:
                continue

            direction_id = str(passage.get("direction", "")).strip()
            trip_id = str(passage.get("coursetheorique", "")).strip()
            stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
            passage_time = str(passage.get("heurepassage", "")).strip()
            service_date = passage_time[:10]
            snapshot_time = _parse_passage_datetime(passage.get("_snapshot_time"))
            snapshot_rank = snapshot_time.isoformat(timespec="microseconds") if snapshot_time else ""
            payload = {field: passage.get(field) for field in payload_fields if field in passage}
            payload["_snapshot_time"] = snapshot_rank or None
            journey_payload = None if not _is_usable_journey_observation(payload) else json.dumps(
                payload, ensure_ascii=False, separators=(",", ":")
            )
            batch.append((
                service_date,
                line_id,
                direction_id,
                trip_id,
                stop_id,
                passage_time,
                snapshot_rank,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                snapshot_rank if journey_payload is not None else "",
                journey_payload,
            ))

            if len(batch) >= 5000:
                connection.executemany(
                    """
                    INSERT INTO passages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (service_date, line_id, direction_id, trip_id, stop_id, passage_time)
                    DO UPDATE SET
                        snapshot_time = CASE
                            WHEN excluded.snapshot_time > passages.snapshot_time
                            THEN excluded.snapshot_time ELSE passages.snapshot_time
                        END,
                        payload = CASE
                            WHEN excluded.snapshot_time > passages.snapshot_time
                            THEN excluded.payload ELSE passages.payload
                        END,
                        journey_snapshot_time = CASE
                            WHEN excluded.journey_payload IS NOT NULL
                                AND excluded.journey_snapshot_time > passages.journey_snapshot_time
                            THEN excluded.journey_snapshot_time ELSE passages.journey_snapshot_time
                        END,
                        journey_payload = CASE
                            WHEN excluded.journey_payload IS NOT NULL
                                AND excluded.journey_snapshot_time > passages.journey_snapshot_time
                            THEN excluded.journey_payload ELSE passages.journey_payload
                        END
                    """,
                    batch,
                )
                connection.commit()
                batch.clear()

        if batch:
            connection.executemany(
                """
                INSERT INTO passages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (service_date, line_id, direction_id, trip_id, stop_id, passage_time)
                DO UPDATE SET
                    snapshot_time = CASE
                        WHEN excluded.snapshot_time > passages.snapshot_time
                        THEN excluded.snapshot_time ELSE passages.snapshot_time
                    END,
                    payload = CASE
                        WHEN excluded.snapshot_time > passages.snapshot_time
                        THEN excluded.payload ELSE passages.payload
                    END,
                    journey_snapshot_time = CASE
                        WHEN excluded.journey_payload IS NOT NULL
                            AND excluded.journey_snapshot_time > passages.journey_snapshot_time
                        THEN excluded.journey_snapshot_time ELSE passages.journey_snapshot_time
                    END,
                    journey_payload = CASE
                        WHEN excluded.journey_payload IS NOT NULL
                            AND excluded.journey_snapshot_time > passages.journey_snapshot_time
                        THEN excluded.journey_payload ELSE passages.journey_payload
                    END
                """,
                batch,
            )
            connection.commit()

        unique_count = connection.execute("SELECT count(*) FROM passages").fetchone()[0]
        print(
            f"  → {raw_passages_count} passages sources, {unique_count} uniques "
            "dans le stockage temporaire"
        )
        yield DeduplicatedPassageStore(connection, raw_passages_count)
    finally:
        connection.close()
        Path(database_path).unlink(missing_ok=True)


def _parse_passage_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def _parse_datetime_with_timezone(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _terminal_observation_time(passage: dict) -> datetime | None:
    """Return the capture time when the source update is known to be fresh."""
    snapshot_time = _parse_datetime_with_timezone(passage.get("_snapshot_time"))
    source_update = _parse_datetime_with_timezone(passage.get("last_update_fme"))
    if snapshot_time is None or source_update is None:
        return None

    # Snapshot names are UTC (`...Z`); naive source update values are local TCL time.
    if snapshot_time.tzinfo is None:
        snapshot_time = snapshot_time.replace(tzinfo=timezone.utc)
    snapshot_local = snapshot_time.astimezone(PARIS_TIMEZONE)
    if source_update.tzinfo is None:
        source_update = source_update.replace(tzinfo=PARIS_TIMEZONE)
    else:
        source_update = source_update.astimezone(PARIS_TIMEZONE)

    update_age = snapshot_local - source_update
    if update_age < -MAX_TERMINAL_UPDATE_FUTURE_SKEW or update_age > MAX_TERMINAL_UPDATE_AGE:
        return None
    return snapshot_local.replace(tzinfo=None)


def _is_usable_journey_observation(passage: dict) -> bool:
    delay_text = passage.get("delaipassage")
    return (
        isinstance(delay_text, str)
        and delay_text.strip().casefold() != "proche"
        and parse_delay(delay_text) is not None
        and _terminal_observation_time(passage) is not None
    )


def _service_date_for_passage(passage_time: datetime, departure_time_sec: int | None) -> str:
    day_offset = departure_time_sec // 86400 if departure_time_sec is not None else 0
    if departure_time_sec is not None:
        passage_seconds = (
            passage_time.hour * 3600
            + passage_time.minute * 60
            + passage_time.second
        )
        if passage_seconds < departure_time_sec % 86400:
            day_offset += 1
    return (passage_time.date() - timedelta(days=day_offset)).isoformat()


def _normalize_gtfs_trip_id(trip_id: str) -> str:
    return trip_id.replace("_x0040__", "@_")


def status_color_for_duration_delta(delta_sec: float | int | None) -> str:
    if delta_sec is None:
        return "indisponible"
    if delta_sec < -300:
        return "bleu"
    if delta_sec <= 300:
        return "vert"
    if delta_sec <= 900:
        return "orange"
    return "rouge"


def _trip_schedule_for(gtfs: dict | None, trip_id: str, line_id: str) -> dict | None:
    if not gtfs:
        return None
    schedules = gtfs.get("trip_schedules", {})
    gtfs_trip_id = _normalize_gtfs_trip_id(trip_id)
    if gtfs_trip_id in schedules:
        return schedules[gtfs_trip_id]

    suffix = gtfs_trip_id.split("_")[-1]
    suffix_index = gtfs.get("trip_schedule_suffix_index", {})
    candidates = []
    for route_id, suffixes in suffix_index.items():
        route_name = gtfs.get("routes", {}).get(route_id, {}).get("route_short_name", "")
        if route_name != line_id:
            continue
        direction_schedules = suffixes.get(suffix, {})
        candidates.extend(direction_schedules.values())

    unique_schedules = {
        (
            candidate.get("first_stop_id"),
            candidate.get("last_stop_id"),
            candidate.get("departure_time_sec"),
            candidate.get("arrival_time_sec"),
        ): candidate
        for candidate in candidates
    }
    return next(iter(unique_schedules.values())) if len(unique_schedules) == 1 else None


def _vehicle_label(passage: dict, trip_id: str) -> str:
    for field in ("vehicle_id", "vehicleid", "idvehicule", "numvehicule", "vehicule"):
        value = passage.get(field)
        if value is not None and str(value).strip():
            return str(value).strip()
    return trip_id


def _passage_delay_sec(passage: dict) -> int | None:
    delay_text = str(passage.get("delaipassage", "")).strip()
    if delay_text.casefold() == "proche":
        return None
    return parse_delay(delay_text)


def aggregate_trip_journeys(passages: Iterable[dict], gtfs: dict | None) -> list[dict]:
    """Build per-course end-to-end duration summaries when both terminal observations exist."""
    journeys: dict[tuple[str, str, str, str], dict] = {}

    for passage in passages:
        trip_id = str(passage.get("coursetheorique", "")).strip()
        line_id = str(passage.get("ligne", "")).strip()
        direction_id = str(passage.get("direction", "")).strip()
        stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
        passage_time = _parse_passage_datetime(passage.get("heurepassage"))
        if not trip_id or not line_id or not direction_id or passage_time is None:
            continue

        schedule = _trip_schedule_for(gtfs, trip_id, line_id)
        is_start = schedule is not None and stop_id == schedule.get("first_stop_id")
        is_end = schedule is not None and stop_id == schedule.get("last_stop_id")
        departure_time_sec = schedule.get("departure_time_sec") if schedule else None
        service_date = _service_date_for_passage(passage_time, departure_time_sec)
        key = (service_date, line_id, direction_id, trip_id)

        hour_slot = (
            (departure_time_sec // 3600) % 24
            if departure_time_sec is not None
            else passage_time.hour
        )
        scheduled_duration_sec = schedule.get("scheduled_duration_sec") if schedule else None
        journey = journeys.setdefault(key, {
            "service_date": service_date,
            "line_id": line_id,
            "direction_id": direction_id,
            "hour_slot": hour_slot,
            "trip_id": trip_id,
            "vehicle_label": _vehicle_label(passage, trip_id),
            "departure_time_sec": departure_time_sec,
            "start_stop_id": schedule.get("first_stop_id") if schedule else None,
            "end_stop_id": schedule.get("last_stop_id") if schedule else None,
            "scheduled_duration_sec": scheduled_duration_sec,
            "effective_duration_sec": None,
            "duration_delta_sec": None,
            "start_delay_sec": None,
            "end_delay_sec": None,
            "_start_observation": None,
            "_end_observation": None,
        })

        observed_vehicle = _vehicle_label(passage, "")
        if observed_vehicle:
            journey["vehicle_label"] = observed_vehicle
        if schedule is None and passage_time.hour < journey["hour_slot"]:
            journey["hour_slot"] = passage_time.hour

        if not is_start and not is_end:
            continue

        endpoint = "start" if is_start else "end"
        endpoint_delay = _passage_delay_sec(passage)
        observation_time = _terminal_observation_time(passage)
        if endpoint_delay is None or observation_time is None:
            continue

        current_observation = journey[f"_{endpoint}_observation"]
        if current_observation is None or observation_time > current_observation[0]:
            journey[f"_{endpoint}_observation"] = (observation_time, endpoint_delay)

    results = []
    for journey in journeys.values():
        schedule = _trip_schedule_for(gtfs, journey["trip_id"], journey["line_id"])
        if schedule:
            for endpoint in ("start", "end"):
                observation = journey[f"_{endpoint}_observation"]
                if observation is not None:
                    journey[f"{endpoint}_delay_sec"] = observation[1]

            start_delay = journey["start_delay_sec"]
            end_delay = journey["end_delay_sec"]
            planned_duration = journey["scheduled_duration_sec"]
            if start_delay is not None and end_delay is not None and planned_duration is not None:
                effective_duration = planned_duration + end_delay - start_delay
                if effective_duration >= 0:
                    journey["effective_duration_sec"] = effective_duration
                    journey["duration_delta_sec"] = effective_duration - planned_duration

        journey.pop("_start_observation")
        journey.pop("_end_observation")
        results.append(journey)

    return sorted(results, key=lambda journey: (
        journey["service_date"],
        journey["line_id"],
        journey["direction_id"],
        journey["hour_slot"],
        journey["trip_id"],
    ))


def aggregate_by_hour(
    snapshots: Iterable[dict],
    line_filter: str | None = None,
    gtfs: dict | None = None,
    raw_passages_count: int | None = None,
    already_deduplicated: bool = False,
) -> tuple[list[dict], dict, list[dict]]:
    """
    Agrège les passages par (ligne, direction, heure de départ théorique).

    Toutes les observations d'une course sont regroupées dans son créneau de départ
    GTFS. Sans correspondance GTFS, l'heure de la première observation est utilisée
    comme approximation, une seule fois par course.

    Retourne les statistiques horaires, les compteurs de parsing et les fiches par course.
    """
    print("\nDédoublonnage des passages :")
    if already_deduplicated:
        deduplicated = snapshots
        if raw_passages_count is None:
            raw_passages_count = getattr(snapshots, "raw_passages_count", 0)
        journey_observations = (
            snapshots.iter_journey_observations()
            if hasattr(snapshots, "iter_journey_observations")
            else deduplicated
        )
    else:
        raw_passages_count = 0
        source_passages = []

        def counted_snapshots() -> Iterator[dict]:
            nonlocal raw_passages_count
            for passage in snapshots:
                raw_passages_count += 1
                source_passages.append(passage)
                yield passage

        deduplicated = deduplicate_passages(counted_snapshots())
        journey_observations = source_passages

    raw_passages_count = raw_passages_count or 0
    assignments = {}
    trip_schedule_cache = {}
    gtfs_matched_courses = set()
    fallback_courses = set()
    source_scopes = set()
    for passage in deduplicated:
        line_id = str(passage.get("ligne", "")).strip()
        direction_id = str(passage.get("direction", "")).strip()
        trip_id = str(passage.get("coursetheorique", "")).strip()
        passage_time = _parse_passage_datetime(passage.get("heurepassage"))
        if (line_filter and line_id != line_filter) or not line_id or not passage_time:
            continue

        raw_service_date = passage_time.date().isoformat()
        if not direction_id or not trip_id:
            source_scopes.add((raw_service_date, line_id))
            continue
        course_key = (raw_service_date, line_id, direction_id, trip_id)
        schedule_key = (line_id, trip_id)
        if schedule_key not in trip_schedule_cache:
            trip_schedule_cache[schedule_key] = _trip_schedule_for(gtfs, trip_id, line_id)
        schedule = trip_schedule_cache[schedule_key]
        departure_time_sec = schedule.get("departure_time_sec") if schedule else None

        if departure_time_sec is not None:
            service_date = _service_date_for_passage(passage_time, departure_time_sec)
            assignments[course_key] = {
                "service_date": service_date,
                "hour_slot": (departure_time_sec // 3600) % 24,
                "schedule": schedule,
            }
            source_scopes.add((service_date, line_id))
            gtfs_matched_courses.add(course_key)
        else:
            current = assignments.get(course_key)
            if current is None or passage_time < current["first_observation"]:
                assignments[course_key] = {
                    "service_date": raw_service_date,
                    "hour_slot": passage_time.hour,
                    "schedule": None,
                    "first_observation": passage_time,
                }
            source_scopes.add((assignments[course_key]["service_date"], line_id))
            fallback_courses.add(course_key)

    if gtfs is not None:
        print(
            f"  ✓ Correspondances GTFS : {len(gtfs_matched_courses)} courses; "
            f"{len(fallback_courses)} sans correspondance"
        )

    groups = defaultdict(list)
    parsed_count = 0
    skipped_count = 0
    proche_count = 0
    gtfs_mapped_count = 0
    fallback_count = 0

    for passage in deduplicated:
        line_id = str(passage.get("ligne", "")).strip()
        direction = str(passage.get("direction", "")).strip()
        if (line_filter and line_id != line_filter) or not line_id or not direction:
            continue

        delay_str = passage.get("delaipassage", "")
        if not isinstance(delay_str, str):
            delay_str = ""
        delay_sec = parse_delay(delay_str)
        if delay_sec is None:
            skipped_count += 1
            continue

        if delay_str.strip() == "Proche":
            proche_count += 1
        parsed_count += 1

        trip_id = str(passage.get("coursetheorique", "")).strip()
        passage_time = _parse_passage_datetime(passage.get("heurepassage"))
        if passage_time is None:
            continue

        course_key = (passage_time.date().isoformat(), line_id, direction, trip_id)
        assignment = assignments.get(course_key)
        if assignment is None:
            service_date = passage_time.date().isoformat()
            hour_slot = passage_time.hour
            fallback_count += 1
        else:
            service_date = assignment["service_date"]
            hour_slot = assignment["hour_slot"]
            if assignment["schedule"] is not None:
                gtfs_mapped_count += 1
            else:
                fallback_count += 1

        key = (service_date, line_id, direction, hour_slot)
        groups[key].append((delay_sec, trip_id))

    print(f"\nParsing des retards (après dédoublonnage) :")
    print(f"  ✓ {parsed_count} retards valides")
    print(f"  ⚠ {skipped_count} ignorés (format 'XhYY' = heure de passage)")
    if proche_count:
        print(
            f"  ℹ {proche_count} marqués 'Proche' "
            "(0 min pour les statistiques de ponctualité uniquement)"
        )
    print(
        f"  📊 Classement : {gtfs_mapped_count} observations via GTFS, "
        f"{fallback_count} via l'heure de première observation"
    )

    stats_list = []
    counted_trip_keys = set()
    for (date_str, line_id, direction, hour_slot), observations in sorted(groups.items()):
        if not observations:
            continue

        delays = [obs[0] for obs in observations]
        trip_ids = {str(obs[1]).strip() for obs in observations if str(obs[1]).strip()}
        counted_trip_keys.update(
            (date_str, line_id, direction, hour_slot, trip_id) for trip_id in trip_ids
        )
        median_delay = int(statistics.median(delays))
        sorted_delays = sorted(delays)
        p90_index = int(len(sorted_delays) * 0.9)
        p90_delay = sorted_delays[min(p90_index, len(sorted_delays) - 1)]
        on_time_count = sum(1 for d in delays if d <= 120)
        on_time_ratio = round(on_time_count / len(delays), 2)

        stat = {
            "service_date": date_str,
            "line_id": line_id,
            "direction_id": direction,
            "hour_slot": hour_slot,
            "trip_count": len(trip_ids),
            "scheduled_trip_count": 0,
            "observation_count": len(delays),
            "median_delay_sec": median_delay,
            "p90_delay_sec": p90_delay,
            "on_time_ratio": on_time_ratio,
            "status_color": "indisponible",
            "has_alert": False,
            "alert_label": "",
        }
        stats_list.append(stat)

    scheduled_counts = defaultdict(int)
    if gtfs and get_active_service_ids is not None:
        scoped_dates_by_line = defaultdict(set)
        for service_date, line_id in source_scopes:
            scoped_dates_by_line[line_id].add(service_date)
        active_services_by_date = {
            service_date: get_active_service_ids(gtfs, service_date)
            for service_dates in scoped_dates_by_line.values()
            for service_date in service_dates
        }
        for schedule in gtfs.get("trip_schedules", {}).values():
            route = gtfs.get("routes", {}).get(schedule.get("route_id"), {})
            line_id = str(route.get("route_short_name", "")).strip()
            service_dates = scoped_dates_by_line.get(line_id)
            service_id = schedule.get("service_id")
            if not service_dates or not service_id:
                continue
            departure_time_sec = schedule.get("departure_time_sec")
            if not isinstance(departure_time_sec, int) or departure_time_sec < 0:
                continue
            terminal = gtfs.get("stops", {}).get(schedule.get("last_stop_id"), {})
            direction = str(terminal.get("stop_name", "")).strip()
            if not direction:
                direction = str(schedule.get("direction_id", "")).strip()
            if not direction:
                continue
            hour_slot = (departure_time_sec // 3600) % 24
            for service_date in service_dates:
                if service_id in active_services_by_date[service_date]:
                    scheduled_counts[(service_date, line_id, direction, hour_slot)] += 1

    stats_by_key = {
        (stat["service_date"], stat["line_id"], stat["direction_id"], stat["hour_slot"]): stat
        for stat in stats_list
    }
    for (service_date, line_id, direction, hour_slot), scheduled_trip_count in sorted(
        scheduled_counts.items()
    ):
        key = (service_date, line_id, direction, hour_slot)
        stat = stats_by_key.get(key)
        if stat is None:
            stat = {
                "service_date": service_date,
                "line_id": line_id,
                "direction_id": direction,
                "hour_slot": hour_slot,
                "trip_count": 0,
                "scheduled_trip_count": 0,
                "observation_count": 0,
                "median_delay_sec": 0,
                "p90_delay_sec": 0,
                "on_time_ratio": 0,
                "status_color": "indisponible",
                "has_alert": False,
                "alert_label": "",
            }
            stats_by_key[key] = stat
            stats_list.append(stat)
        stat["scheduled_trip_count"] += scheduled_trip_count

    parsing_stats = {
        "raw_passages_count": raw_passages_count,
        "valid_delays_count": parsed_count,
        "ignored_passages_count": skipped_count,
        "scheduled_trip_count": sum(scheduled_counts.values()),
        "gtfs_matched_course_count": len(gtfs_matched_courses),
        "fallback_course_count": len(fallback_courses),
        "replacement_scopes": [
            {"service_date": service_date, "line_id": line_id}
            for service_date, line_id in sorted(source_scopes)
        ],
    }

    journey_passages = (
        passage for passage in journey_observations
        if (not line_filter or passage.get("ligne", "") == line_filter)
        and str(passage.get("ligne", "")).strip()
        and str(passage.get("direction", "")).strip()
    )
    trip_journeys = aggregate_trip_journeys(journey_passages, gtfs)
    trip_journeys = [
        journey for journey in trip_journeys
        if (
            journey["service_date"],
            journey["line_id"],
            journey["direction_id"],
            journey["hour_slot"],
            journey["trip_id"],
        ) in counted_trip_keys
    ]
    duration_deltas_by_stat = defaultdict(list)
    for journey in trip_journeys:
        if journey["duration_delta_sec"] is not None:
            key = (
                journey["service_date"],
                journey["line_id"],
                journey["direction_id"],
                journey["hour_slot"],
            )
            duration_deltas_by_stat[key].append(journey["duration_delta_sec"])

    for stat in stats_list:
        key = (stat["service_date"], stat["line_id"], stat["direction_id"], stat["hour_slot"])
        duration_deltas = duration_deltas_by_stat.get(key, [])
        median_duration_delta = statistics.median(duration_deltas) if duration_deltas else None
        stat["median_duration_delta_sec"] = median_duration_delta
        stat["estimated_trip_count"] = len(duration_deltas)
        stat["status_color"] = status_color_for_duration_delta(median_duration_delta)
    stats_list.sort(key=lambda stat: (
        stat["service_date"],
        stat["line_id"],
        stat["direction_id"],
        stat["hour_slot"],
    ))
    parsing_stats["trip_journey_count"] = len(trip_journeys)
    parsing_stats["estimated_trip_journey_count"] = sum(
        journey["duration_delta_sec"] is not None for journey in trip_journeys
    )
    parsing_stats["journeys_missing_terminal_observation"] = sum(
        journey["scheduled_duration_sec"] is not None
        and journey["duration_delta_sec"] is None
        for journey in trip_journeys
    )
    return stats_list, parsing_stats, trip_journeys


def annotate_stats_with_alerts(
    stats_list: list[dict],
    alerts: list[dict],
    reference_date: datetime | None = None,
) -> None:
    """
    Enrichit chaque créneau horaire avec has_alert et alert_label.

    Pour chaque ligne de stats, vérifie si une alerte active chevauche
    le créneau (date, ligne, heure). Si oui, pose has_alert=True et
    alert_label avec le titre de l'alerte (ou les deux premiers titres
    s'il y a plusieurs alertes).

    Modifie stats_list en place.
    """
    if check_alert_overlap is None:
        return

    for stat in stats_list:
        stat_reference_date = reference_date
        if stat_reference_date is None:
            stat_reference_date = datetime.strptime(
                f"{stat['service_date']} {stat['hour_slot']:02d}:00:00",
                "%Y-%m-%d %H:%M:%S",
            )
        overlapping = check_alert_overlap(
            alerts,
            stat["service_date"],
            stat["line_id"],
            stat["hour_slot"],
            stat_reference_date,
        )

        if overlapping:
            stat["has_alert"] = True
            titles = [a.get("titre", "") for a in overlapping if a.get("titre")]
            if len(titles) == 1:
                stat["alert_label"] = titles[0]
            elif titles:
                stat["alert_label"] = ", ".join(titles[:2])
            else:
                stat["alert_label"] = f"{len(overlapping)} alerte(s) active(s)"


def display_results(stats_list: list[dict], alerts: list[dict] | None = None) -> None:
    """Affiche les résultats agrégés en console, avec les alertes actives si disponibles."""

    if not stats_list:
        print("\nAucune donnée à afficher.")
        return

    # Regrouper par ligne pour l'affichage
    by_line = defaultdict(list)
    for stat in stats_list:
        by_line[stat["line_id"]].append(stat)

    print(f"\n{'='*70}")
    print(f"RÉSULTATS AGRÉGÉS — {len(stats_list)} créneaux horaires")
    if alerts and summarize_alerts is not None:
        summary = summarize_alerts(alerts)
        print(f"(avec {summary['active_count']} alertes actives sur le réseau)")
    print(f"{'='*70}\n")

    for line_id in sorted(by_line.keys()):
        line_stats = by_line[line_id]

        # Afficher les alertes pour cette ligne
        if alerts and get_perturbations_for_line is not None:
            perturbations = get_perturbations_for_line(alerts, line_id)
            if perturbations:
                print(f"⚠️  Ligne {line_id} : {len(perturbations)} perturbation(s) active(s)")
                for p in perturbations[:3]:
                    print(f"   • {p.get('titre', '')}")
                    cause = p.get('cause', '')
                    if cause:
                        print(f"     Cause : {cause}")
                print()

        # Trouver les directions uniques
        directions = set(s["direction_id"] for s in line_stats)

        for direction in sorted(directions):
            dir_stats = [s for s in line_stats if s["direction_id"] == direction]

            print(f"📍 Ligne {line_id} — {direction}")
            header = "   {:<8} {:<14} {:<20} {}".format(
                "Heure", "Écart durée", "Estimées/observées", "Couleur"
            )
            print(header)
            print(f"   {'-'*60}")

            for stat in sorted(dir_stats, key=lambda x: x["hour_slot"]):
                hour = f"{stat['hour_slot']:02d}h"
                duration_delta = stat.get("median_duration_delta_sec")
                duration_delta_label = "—" if duration_delta is None else (
                    f"{duration_delta / 60:+.1f}".replace(".", ",").replace("-", "−") + " min"
                )
                journey_coverage = f"{stat.get('estimated_trip_count', 0)}/{stat['trip_count']}"

                emoji = {"vert": "🟢", "orange": "🟠", "rouge": "🔴"}.get(stat['status_color'], "⚪")
                alert_marker = " ⚠️" if stat.get('has_alert') else ""

                print(
                    f"   {hour:<8} {duration_delta_label:<14} {journey_coverage:<20} "
                    f"{emoji} {stat['status_color']}{alert_marker}"
                )

            print()


def export_json(
    stats_list: list[dict],
    output_path: Path,
    source_window: dict,
    service_alerts: list[dict] | None = None,
    trip_journeys: list[dict] | None = None,
) -> None:
    """
    Exporte les résultats agrégés en JSON avec métadonnées.

    Le format JSON suit la structure proposée pour UPSERT PostgreSQL :
    - generated_at : horodatage de génération
    - source_window : métadonnées sur les données sources
    - service_alerts : alertes légères pour la table service_alerts
    - hourly_line_stats : tableau des statistiques horaires (avec has_alert, alert_label)
    - trip_journeys : comparaison des durées prévues et estimées par course

    La clé unique (service_date, line_id, direction_id, hour_slot) permet
    un ON CONFLICT ... DO UPDATE propre en PostgreSQL.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    export_data = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        "source_window": source_window,
    }

    if service_alerts:
        export_data["service_alerts"] = service_alerts

    export_data["hourly_line_stats"] = stats_list
    export_data["trip_journeys"] = trip_journeys or []

    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            json.dump(export_data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary_path, output_path)
    except Exception:
        Path(temporary_path).unlink(missing_ok=True)
        raise

    print(f"✅ Données exportées dans {output_path} ({len(stats_list)} lignes)")
    print(f"   → Prêtes pour UPSERT dans la table `hourly_line_stats`")
    if service_alerts:
        print(f"   → {len(service_alerts)} alerte(s) dans `service_alerts`")
    if trip_journeys:
        measured_journeys = sum(
            journey["effective_duration_sec"] is not None for journey in trip_journeys
        )
        print(
            f"   → {len(trip_journeys)} courses dans `trip_journeys`, "
            f"dont {measured_journeys} avec une durée estimée"
        )


def main():
    parser = argparse.ArgumentParser(
        description="Agrège les instantanés bruts TCL en statistiques horaires"
    )
    parser.add_argument(
        "--input-dir",
        "--data-dir",
        dest="input_dir",
        type=Path,
        default=PROJECT_ROOT / "data",
        help=(
            "Répertoire source des instantanés JSON et archives .tar.gz "
            "(alias historique: --data-dir; défaut: data)"
        ),
    )
    parser.add_argument(
        "--line",
        type=str,
        default=None,
        help="Filtrer par ligne (ex: T4, C3). Par défaut: toutes les lignes.",
    )
    parser.add_argument(
        "--date-from",
        type=date.fromisoformat,
        default=None,
        help="Première date d'instantané incluse (format YYYY-MM-DD)",
    )
    parser.add_argument(
        "--date-to",
        type=date.fromisoformat,
        default=None,
        help="Dernière date d'instantané incluse (format YYYY-MM-DD)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data",
        help="Répertoire de sortie de l'agrégat JSON (défaut: data)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Chemin complet du fichier JSON; remplace --output-dir/nom de fichier par défaut",
    )
    parser.add_argument(
        "--gtfs-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "gtfs",
        help="Répertoire du GTFS statique (défaut: data/gtfs)",
    )
    parser.add_argument(
        "--require-gtfs",
        action="store_true",
        help="Interrompt le traitement si le GTFS n'est pas disponible",
    )
    parser.add_argument(
        "--gtfs-username",
        type=str,
        default=None,
        help="Identifiant Grand Lyon pour télécharger le GTFS (ou GRANDLYON_API_USERNAME)",
    )
    parser.add_argument(
        "--gtfs-password",
        type=str,
        default=None,
        help="Mot de passe Grand Lyon pour télécharger le GTFS (ou GRANDLYON_API_PASSWORD)",
    )

    args = parser.parse_args()
    if args.date_from and args.date_to and args.date_from > args.date_to:
        parser.error("--date-from doit être antérieure ou égale à --date-to")
    args.output = args.output or args.output_dir / "aggregated_tcl_passages.json"
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"❌ Impossible de créer le répertoire de sortie {args.output.parent}: {error}", file=sys.stderr)
        return 1

    print("="*70)
    print("AGRÉGATION DES DONNÉES TCL")
    print("="*70)
    print()

    # Étape 0 : Charger le GTFS statique (optionnel)
    gtfs = None
    print(f"ÉTAPE 0 : Chargement du GTFS statique depuis {args.gtfs_dir}")
    gtfs_username = args.gtfs_username or os.environ.get("GRANDLYON_API_USERNAME")
    gtfs_password = args.gtfs_password or os.environ.get("GRANDLYON_API_PASSWORD")
    existing_gtfs = args.gtfs_dir / "GTFS_TCL.ZIP"

    if load_gtfs is not None:
        if gtfs_username and gtfs_password:
            gtfs = load_gtfs(
                gtfs_dir=args.gtfs_dir,
                username=gtfs_username,
                password=gtfs_password,
            )
            if gtfs:
                print("  ✓ GTFS chargé — classement par heure de départ théorique")
        elif existing_gtfs.exists():
            print(f"  Chargement du GTFS déjà téléchargé depuis {args.gtfs_dir}...")
            gtfs = load_gtfs(gtfs_dir=args.gtfs_dir)
            if gtfs:
                print("  ✓ GTFS chargé — classement par heure de départ théorique")
        else:
            print("  ⚠ GTFS non disponible (pas d'identifiants Grand Lyon)")
            print("    → Classement approximatif par première observation de chaque course")
            print("    → Pour le GTFS, passez --gtfs-username / --gtfs-password")
    else:
        print("  ⚠ Module GTFS non disponible (scripts/gtfs_loader.py manquant)")
    if args.require_gtfs and not gtfs:
        print("❌ GTFS requis mais indisponible; aucun agrégat n'a été écrit.", file=sys.stderr)
        return 1
    print()

    # Étape 1: Charger les données brutes
    print("ÉTAPE 1 : Chargement des instantanés bruts")
    print(f"   Répertoire d'entrée : {args.input_dir}")
    print(f"   Répertoire de sortie : {args.output.parent}")
    if args.date_from or args.date_to:
        print(
            "   Intervalle des instantanés : "
            f"{args.date_from or 'début'} → {args.date_to or 'fin'}"
        )
    processed_archive_dir = args.input_dir / "processed_archives"
    try:
        json_files = find_snapshot_files(args.input_dir, args.date_from, args.date_to)
        archive_snapshot_counts = {}
        for archive_path in find_snapshot_archives(args.input_dir, processed_archive_dir):
            snapshot_count = count_archived_snapshots(
                archive_path, args.date_from, args.date_to
            )
            if snapshot_count:
                archive_snapshot_counts[archive_path] = snapshot_count
            else:
                print(
                    f"  ⚠ Aucun instantané correspondant à l'intervalle dans {archive_path}; "
                    "archive conservée"
                )
    except (OSError, tarfile.TarError, EOFError) as error:
        print(f"❌ Impossible de lire les archives de données : {error}", file=sys.stderr)
        return 1

    if not json_files and not archive_snapshot_counts:
        print("❌ Aucune donnée chargée. Vérifiez --input-dir et l'intervalle de dates.")
        return 1
    # Étape 2: Agrégation
    print("\nÉTAPE 2 : Agrégation par créneau horaire")
    if args.line:
        print(f"   Filtre : ligne {args.line}")
    if args.date_from or args.date_to:
        print(
            "   Filtre : dates d'instantané "
            f"{args.date_from or 'début'} → {args.date_to or 'fin'}"
        )
    aggregation_started = time.perf_counter()
    try:
        with deduplicate_passages_on_disk(
            iter_snapshots(
                args.input_dir,
                archive_snapshot_counts,
                args.date_from,
                args.date_to,
            ),
            args.output.parent,
            line_filter=args.line,
        ) as deduplicated:
            stats_list, parsing_stats, trip_journeys = aggregate_by_hour(
                deduplicated,
                args.line,
                gtfs=gtfs,
                raw_passages_count=deduplicated.raw_passages_count,
                already_deduplicated=True,
            )
    except (OSError, ValueError, tarfile.TarError, EOFError) as error:
        print(f"❌ L'agrégation a échoué; les archives sont conservées : {error}", file=sys.stderr)
        return 1
    aggregation_elapsed_sec = round(time.perf_counter() - aggregation_started, 3)
    if not parsing_stats["raw_passages_count"] or not stats_list:
        print("❌ Aucune statistique exploitable; le fichier de sortie est conservé.", file=sys.stderr)
        return 1

    replacement_scopes = parsing_stats["replacement_scopes"]
    service_dates = sorted(
        {stat["service_date"] for stat in stats_list}
        | {scope["service_date"] for scope in replacement_scopes}
    )
    service_date = service_dates[-1]
    source_window = {
        "service_date": service_date,
        "service_date_start": service_dates[0],
        "service_date_end": service_dates[-1],
        "service_dates": service_dates,
        "line_ids": sorted(
            {stat["line_id"] for stat in stats_list}
            | {scope["line_id"] for scope in replacement_scopes}
        ),
        "replacement_scopes": replacement_scopes,
        "line_filter": args.line,
        "date_from": args.date_from.isoformat() if args.date_from else None,
        "date_to": args.date_to.isoformat() if args.date_to else None,
        "is_complete_aggregation": args.date_from is None and args.date_to is None,
        "gtfs_available": bool(gtfs),
        "hour_assignment": "gtfs_departure" if gtfs else "first_observation_fallback",
        "aggregation_elapsed_sec": aggregation_elapsed_sec,
        "snapshots_count": len(json_files) + sum(archive_snapshot_counts.values()),
        "raw_passages_count": parsing_stats["raw_passages_count"],
        "valid_delays_count": parsing_stats["valid_delays_count"],
        "ignored_passages_count": parsing_stats["ignored_passages_count"],
        "gtfs_matched_course_count": parsing_stats["gtfs_matched_course_count"],
        "fallback_course_count": parsing_stats["fallback_course_count"],
        "trip_journey_count": parsing_stats["trip_journey_count"],
        "estimated_trip_journey_count": parsing_stats["estimated_trip_journey_count"],
        "journeys_missing_terminal_observation": parsing_stats[
            "journeys_missing_terminal_observation"
        ],
    }

    # Étape 3 : Charger les alertes (optionnel)
    alerts = None
    print("\nÉTAPE 3 : Chargement des alertes trafic (optionnel)")
    if load_alerts is not None and gtfs_username and gtfs_password:
        alerts = load_alerts(username=gtfs_username, password=gtfs_password)
        if alerts and summarize_alerts is not None:
            summary = summarize_alerts(alerts)
            print(f"  ✓ {summary['active_count']} alertes actives")
            # Afficher les alertes pour les lignes analysées
            if args.line:
                lines_to_check = [args.line]
            else:
                lines_to_check = list(set(s["line_id"] for s in stats_list))
            for line_id in lines_to_check:
                perturbations = get_perturbations_for_line(alerts, line_id)
                if perturbations:
                    print(f"  ⚠ {line_id} : {len(perturbations)} perturbation(s)")
                    for p in perturbations[:2]:
                        print(f"     • {p.get('titre', '')}")
    else:
        print("  ⚠ Alertes non disponibles (identifiants ou module manquant)")
    print()

    # Étape 4 : Annoter les créneaux avec les alertes
    print("\nÉTAPE 4 : Annotation des créneaux avec les alertes")
    if alerts and annotate_stats_with_alerts is not None:
        annotate_stats_with_alerts(stats_list, alerts)
        alert_count = sum(1 for s in stats_list if s.get("has_alert"))
        print(f"  ✓ {alert_count} créneau(x) marqué(s) avec des alertes")
    else:
        print("  ⚠ Alertes non disponibles")
    print()

    # Étape 5: Affichage
    print("ÉTAPE 5 : Affichage des résultats")
    display_results(stats_list, alerts)

    # Étape 6 : Extraire les service_alerts pour le JSON
    service_alerts_list: list[dict] = []
    if alerts and extract_service_alerts is not None and service_dates:
        unique_alerts = {}
        for alert_date in service_dates:
            reference_date = datetime.strptime(alert_date, "%Y-%m-%d")
            for alert in extract_service_alerts(alerts, alert_date, reference_date):
                unique_alerts[alert["alert_id"]] = alert
        service_alerts_list = list(unique_alerts.values())
        print(f"\nÉTAPE 6 : {len(service_alerts_list)} alerte(s) pour service_alerts")
    else:
        print("\nÉTAPE 6 : Aucune alerte extraite pour service_alerts")

    # Étape 7 : Archiver les alertes
    if alerts and archive_alerts is not None:
        alerts_dir = PROJECT_ROOT / "data" / "alerts_archive"
        try:
            archive_path = archive_alerts(alerts, alerts_dir)
            print(f"  ✓ Alertes archivées dans {archive_path}")
        except Exception as e:
            print(f"  ⚠ Erreur lors de l'archivage : {e}")

    # Étape 8: Export
    print("\nÉTAPE 7 : Export JSON")
    export_json(stats_list, args.output, source_window, service_alerts_list, trip_journeys)

    if archive_snapshot_counts:
        if args.line or args.date_from is not None or args.date_to is not None:
            active_filters = []
            if args.line:
                active_filters.append("--line")
            if args.date_from is not None or args.date_to is not None:
                active_filters.append("--date-from/--date-to")
            print(
                "⚠ Archives conservées dans le répertoire source : les filtres "
                f"{' et '.join(active_filters)} ne traitent qu'une partie des données."
            )
        else:
            try:
                moved_archives = move_processed_archives(
                    archive_snapshot_counts,
                    processed_archive_dir,
                )
                print(f"✓ {len(moved_archives)} archive(s) déplacée(s) dans {processed_archive_dir}")
            except OSError as error:
                print(
                    f"❌ L'agrégat est écrit, mais les archives n'ont pas pu être déplacées : {error}",
                    file=sys.stderr,
                )
                return 1

    print("\n" + "="*70)
    print("Flux de transformation résumé :")
    print("="*70)
    print()
    print("  [GTFS statique TCL]")
    print("       │  - trips.txt : trip_id → route_id, direction_id")
    print("       │  - stop_times.txt : heure de départ au premier arrêt")
    print("       │  - routes.txt : normalisation des IDs de lignes")
    print("       ▼")
    print("  [Fichiers JSON bruts]")
    print("       │")
    print("       ▼")
    print("  [Dédoublonnage par (date, ligne, direction, course, arrêt, heure)]")
    print("       │  - Un même passage apparaît dans plusieurs instantanés")
    print("       │  - On garde le dernier relevé par clé complète")
    print("       ▼")
    print("  [Parsing des retards]")
    print("       │  - '22 min'  → 1320 sec")
    print("       │  - '-1 min'  → -60 sec (avance)")
    print("       │  - 'Proche'  → 0 sec (véhicule au départ)")
    print("       │  - '23h34'   → ignoré (heure de passage)")
    print("       ▼")
    if gtfs:
        print("  [Classement par heure de départ théorique (GTFS)]")
        print("       │  ✓ Chaque course classée à son heure de départ au terminus")
        print("       │  ✓ Évite l'effet 'boule de neige' des retards cumulés")
        print("       │  ✓ trip_count stable basé sur les courses distinctes")
    else:
        print("  [Classement de secours par première observation]")
        print("       │  ⚠ Approximation : le créneau ne remplace pas l'horaire GTFS")
        print("       │  → Passez --gtfs-username / --gtfs-password pour le GTFS")
    print("       ▼")
    print("  [Calcul des statistiques]")
    print("       │  - trip_count : courses distinctes (largeur de la pyramide)")
    print("       │  - observation_count : mesures réelles (fiabilité des stats)")
    print("       │  - médiane, p90, ratio à l'heure (≤ 2 min)")
    print("       │  - Couleur : vert (≤ 5 min), orange (> 5–15 min), rouge (> 15 min)")
    print("       ▼")
    print("  [JSON agrégé avec métadonnées]")
    print("       │  - generated_at, source_window, hourly_line_stats, trip_journeys")
    print("       │  → Prêt pour UPSERT PostgreSQL (ON CONFLICT DO UPDATE)")
    print("       ▼")
    print("  [Tables hourly_line_stats et trip_journeys]")
    print(f"  Durée lecture/dédoublonnage/agrégation : {aggregation_elapsed_sec:.1f} s")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
