"""Dédoublonnage des passages, en mémoire ou dans un SQLite temporaire."""

import json
import os
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from scripts.aggregation.observations import is_usable_journey_observation, parse_passage_datetime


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
            existing_snapshot_time = parse_passage_datetime(by_key[key].get("_snapshot_time"))
            new_snapshot_time = parse_passage_datetime(passage.get("_snapshot_time"))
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

PASSAGE_UPSERT_SQL = """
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
"""

PASSAGE_PAYLOAD_FIELDS = (
    "ligne", "direction", "coursetheorique", "id", "idtarretdestination",
    "heurepassage", "delaipassage", "type", "last_update_fme",
)

class DailyPassageBucket:
    """Stockage SQLite temporaire qui garde la dernière observation de chaque passage.

    Avec `service_date`, tous les passages sont rangés sous cette date de service
    (pipeline journalier) ; sans, la date est celle de `heurepassage` (mode export).
    """

    def __init__(self, service_date: str | None, work_dir: Path):
        prefix = f".aggregation-{service_date}-" if service_date else ".aggregation-"
        descriptor, database_path = tempfile.mkstemp(
            prefix=prefix, suffix=".sqlite", dir=work_dir
        )
        os.close(descriptor)
        self.service_date = service_date
        self.database_path = Path(database_path)
        self.connection = sqlite3.connect(database_path)
        self.raw_passages_count = 0
        self.batch = []
        self.connection.execute("PRAGMA journal_mode = OFF")
        self.connection.execute("PRAGMA synchronous = OFF")
        self.connection.execute("PRAGMA temp_store = FILE")
        self.connection.execute("PRAGMA cache_size = -32768")
        self.connection.execute(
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

    def add(self, passage: dict) -> None:
        self.raw_passages_count += 1
        line_id = str(passage.get("ligne", "")).strip()
        direction_id = str(passage.get("direction", "")).strip()
        trip_id = str(passage.get("coursetheorique", "")).strip()
        stop_id = str(passage.get("id") or passage.get("idtarretdestination", "")).strip()
        passage_time = str(passage.get("heurepassage", "")).strip()
        snapshot_time = parse_passage_datetime(passage.get("_snapshot_time"))
        snapshot_rank = snapshot_time.isoformat(timespec="microseconds") if snapshot_time else ""
        payload = {field: passage.get(field) for field in PASSAGE_PAYLOAD_FIELDS if field in passage}
        payload["_snapshot_time"] = snapshot_rank or None
        payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        journey_payload = payload_json if is_usable_journey_observation(payload) else None
        self.batch.append((
            self.service_date or passage_time[:10],
            line_id,
            direction_id,
            trip_id,
            stop_id,
            passage_time,
            snapshot_rank,
            payload_json,
            snapshot_rank if journey_payload is not None else "",
            journey_payload,
        ))
        if len(self.batch) >= 5000:
            self.flush()

    def flush(self) -> None:
        if not self.batch:
            return
        # Pas de commit : la base est temporaire et relue sur la même connexion.
        self.connection.executemany(PASSAGE_UPSERT_SQL, self.batch)
        self.batch.clear()

    def close(self) -> None:
        self.connection.close()
        self.database_path.unlink(missing_ok=True)

@contextmanager
def deduplicate_passages_on_disk(
    snapshots: Iterable[dict],
    work_dir: Path,
    line_filter: str | None = None,
) -> Iterator[DeduplicatedPassageStore]:
    """Dédoublonne de gros volumes d'instantanés dans un SQLite temporaire."""
    work_dir.mkdir(parents=True, exist_ok=True)
    bucket = DailyPassageBucket(None, work_dir)
    raw_passages_count = 0
    try:
        for passage in snapshots:
            if not isinstance(passage, dict):
                continue
            raw_passages_count += 1
            if line_filter and str(passage.get("ligne", "")).strip() != line_filter:
                continue
            bucket.add(passage)
        bucket.flush()

        unique_count = bucket.connection.execute("SELECT count(*) FROM passages").fetchone()[0]
        print(
            f"  → {raw_passages_count} passages sources, {unique_count} uniques "
            "dans le stockage temporaire"
        )
        yield DeduplicatedPassageStore(bucket.connection, raw_passages_count)
    finally:
        bucket.close()
