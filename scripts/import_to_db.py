import argparse
import json
import math
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from scripts.collection_gaps import CAUSE_COLLECTOR_DOWN, GAP_CAUSES, unpaused_gap_segments
except ImportError:
    from collection_gaps import CAUSE_COLLECTOR_DOWN, GAP_CAUSES, unpaused_gap_segments


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = PROJECT_ROOT / "data" / "aggregated_tcl_passages.json"

STAT_FIELDS = (
    "service_date",
    "line_id",
    "direction_id",
    "hour_slot",
    "trip_count",
    "observation_count",
    "median_delay_sec",
    "p90_delay_sec",
    "on_time_ratio",
    "status_color",
    "has_alert",
    "alert_label",
    "scheduled_trip_count",
)
STAT_UPSERT = """
    INSERT INTO hourly_line_stats (
        service_date, line_id, direction_id, hour_slot, trip_count,
        observation_count, median_delay_sec, p90_delay_sec, on_time_ratio,
        status_color, has_alert, alert_label, scheduled_trip_count
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (service_date, line_id, direction_id, hour_slot) DO UPDATE SET
        trip_count = EXCLUDED.trip_count,
        observation_count = EXCLUDED.observation_count,
        median_delay_sec = EXCLUDED.median_delay_sec,
        p90_delay_sec = EXCLUDED.p90_delay_sec,
        on_time_ratio = EXCLUDED.on_time_ratio,
        status_color = EXCLUDED.status_color,
        has_alert = EXCLUDED.has_alert,
        alert_label = EXCLUDED.alert_label,
        scheduled_trip_count = EXCLUDED.scheduled_trip_count
"""
# Anciennes alertes, identifiées par `n` (rang dans la réponse de l'API, pas un identifiant
# stable) : une même alerte y figure sous plusieurs `alert_id`. Les identifiants actuels
# (`alert_key`) commencent par une lettre. Après chaque import, une ancienne alerte n'est
# retirée que si elle fait doublon (même titre, même début, mêmes lignes) avec une alerte
# actuelle ou avec une autre ancienne alerte (on garde alors celle qui finit le plus tard).
# Les autres sont conservées : les alertes terminées avant le 01/12/2026 n'existent que
# sous cette forme, faute de relevés, et aucun recalcul ne peut les recréer.
LEGACY_ALERT_ID_PATTERN = re.compile(r"^[0-9]+$")
LEGACY_ALERT_DELETE = """
    DELETE FROM service_alerts AS legacy
    WHERE legacy.alert_id ~ '^[0-9]+$'
      AND EXISTS (
        SELECT 1
        FROM service_alerts AS other
        WHERE other.alert_id <> legacy.alert_id
          AND other.title = legacy.title
          AND other.starts_at IS NOT DISTINCT FROM legacy.starts_at
          AND other.affected_lines = legacy.affected_lines
          AND (
            other.alert_id !~ '^[0-9]+$'
            OR (COALESCE(other.ends_at, 'infinity'::timestamp), other.alert_id)
               > (COALESCE(legacy.ends_at, 'infinity'::timestamp), legacy.alert_id)
          )
      )
"""

ALERT_UPSERT = """
    INSERT INTO service_alerts (
        alert_id, starts_at, ends_at, cause, title, affected_lines, severity, message
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (alert_id) DO UPDATE SET
        starts_at = EXCLUDED.starts_at,
        ends_at = EXCLUDED.ends_at,
        cause = EXCLUDED.cause,
        title = EXCLUDED.title,
        affected_lines = EXCLUDED.affected_lines,
        severity = EXCLUDED.severity,
        message = EXCLUDED.message
"""
TRIP_JOURNEY_CREATE = """
    CREATE TABLE IF NOT EXISTS trip_journeys (
        service_date DATE NOT NULL,
        line_id TEXT NOT NULL CHECK (btrim(line_id) <> ''),
        direction_id TEXT NOT NULL CHECK (btrim(direction_id) <> ''),
        hour_slot SMALLINT NOT NULL CHECK (hour_slot BETWEEN 0 AND 23),
        departure_time_sec INTEGER CHECK (departure_time_sec >= 0),
        trip_id TEXT NOT NULL CHECK (btrim(trip_id) <> ''),
        vehicle_label TEXT NOT NULL CHECK (btrim(vehicle_label) <> ''),
        start_stop_id TEXT,
        end_stop_id TEXT,
        scheduled_duration_sec INTEGER CHECK (scheduled_duration_sec >= 0),
        effective_duration_sec INTEGER CHECK (effective_duration_sec >= 0),
        duration_delta_sec INTEGER,
        start_delay_sec INTEGER,
        end_delay_sec INTEGER,
        is_observed BOOLEAN NOT NULL DEFAULT TRUE,
        PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id),
        CHECK (effective_duration_sec IS NULL OR scheduled_duration_sec IS NOT NULL),
        CHECK (
            (effective_duration_sec IS NULL AND duration_delta_sec IS NULL)
            OR duration_delta_sec = effective_duration_sec - scheduled_duration_sec
        )
    )
"""
TRIP_JOURNEY_DEPARTURE_TIME_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS departure_time_sec INTEGER CHECK (departure_time_sec >= 0)
"""
TRIP_JOURNEY_OBSERVED_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS is_observed BOOLEAN NOT NULL DEFAULT TRUE
"""
# Arrêts où le retard au départ et à l'arrivée ont été estimés (terminus ou arrêt voisin).
TRIP_JOURNEY_DELAY_STOPS_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS start_delay_stop_id TEXT,
    ADD COLUMN IF NOT EXISTS end_delay_stop_id TEXT
"""
# Durée prévue entre l'arrêt où l'arrivée a été estimée et le terminus (repli jusqu'à 20 min).
TRIP_JOURNEY_DELAY_LEAD_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS end_delay_lead_sec INTEGER CHECK (end_delay_lead_sec >= 0)
"""
# Annonce incohérente (avance de plus de 20 min) : fiche conservée, hors statistiques.
TRIP_JOURNEY_SUSPECT_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS is_suspect BOOLEAN NOT NULL DEFAULT FALSE
"""
# V2 : départ et arrivée mesurés par la position des véhicules ou estimés par le flux
# (source de chaque valeur), avec l'estimation gardée à côté de la mesure.
DELAY_SOURCES = ("mesure", "estimation")
# Arrivée seulement : repli GPS (15/12/2026), arrivée estimée d'après la dernière position.
END_DELAY_SOURCES = (*DELAY_SOURCES, "repli_gps")
TRIP_JOURNEY_DELAY_SOURCE_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS start_delay_source TEXT
        CHECK (start_delay_source IN ('mesure', 'estimation')),
    ADD COLUMN IF NOT EXISTS end_delay_source TEXT
        CHECK (end_delay_source IN ('mesure', 'estimation', 'repli_gps')),
    ADD COLUMN IF NOT EXISTS start_delay_estimate_sec INTEGER,
    ADD COLUMN IF NOT EXISTS end_delay_estimate_sec INTEGER
"""
# Repli GPS (15/12/2026) : source `repli_gps` admise à l'arrivée. Nom donné par PostgreSQL
# à la contrainte de colonne de TRIP_JOURNEY_DELAY_SOURCE_MIGRATION et de postgres/init.sql.
END_DELAY_SOURCE_CONSTRAINT_NAME = "trip_journeys_end_delay_source_check"
END_DELAY_SOURCE_CHECK_MIGRATION = f"""
    ALTER TABLE trip_journeys
    DROP CONSTRAINT IF EXISTS {END_DELAY_SOURCE_CONSTRAINT_NAME},
    ADD CONSTRAINT {END_DELAY_SOURCE_CONSTRAINT_NAME}
    CHECK (end_delay_source IN ('mesure', 'estimation', 'repli_gps'))
"""
# Trajet modifié (demi-tour avant le terminus ou départ en cours de route) : la fiche
# décrit la partie desservie (doc/calculs.md).
TRIP_JOURNEY_ROUTE_MODIFIED_MIGRATION = """
    ALTER TABLE trip_journeys
    ADD COLUMN IF NOT EXISTS route_modified BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS served_start_offset_sec INTEGER NOT NULL DEFAULT 0
        CHECK (served_start_offset_sec >= 0)
"""
# V3 : retards à chaque arrêt d'une course (doc/calculs.md), une ligne par fiche de
# `trip_journeys` qui en a, tableaux alignés sur les arrêts prévus ; un élément NULL de
# `delay_sec` est un retard inconnu. Une seule source par course.
STOP_DELAY_SOURCES = ("mesure", "estimation")
TRIP_STOP_DELAYS_CREATE = """
    CREATE TABLE IF NOT EXISTS trip_stop_delays (
        service_date DATE NOT NULL,
        line_id TEXT NOT NULL,
        direction_id TEXT NOT NULL,
        hour_slot SMALLINT NOT NULL,
        trip_id TEXT NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('mesure', 'estimation')),
        stop_ids TEXT[] NOT NULL,
        scheduled_sec INTEGER[] NOT NULL,
        delay_sec INTEGER[] NOT NULL,
        detours JSONB,
        PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id),
        CHECK (cardinality(stop_ids) = cardinality(scheduled_sec)),
        CHECK (cardinality(stop_ids) = cardinality(delay_sec))
    )
"""
# Écarts au tracé officiel relevés par GPS (doc/calculs.md, « Écart au tracé officiel ») :
# `[{"from": rang, "to": rang, "points": [[lon, lat], ...]}]`, NULL sans écart.
TRIP_STOP_DELAYS_DETOURS_MIGRATION = """
    ALTER TABLE trip_stop_delays
    ADD COLUMN IF NOT EXISTS detours JSONB
"""
TRIP_STOP_DELAYS_UPSERT = """
    INSERT INTO trip_stop_delays (
        service_date, line_id, direction_id, hour_slot, trip_id, source,
        stop_ids, scheduled_sec, delay_sec, detours
    ) VALUES (%s, %s, %s, %s, %s, %s, %s::text[], %s::integer[], %s::integer[], %s::jsonb)
    ON CONFLICT (service_date, line_id, direction_id, hour_slot, trip_id) DO UPDATE SET
        source = EXCLUDED.source,
        stop_ids = EXCLUDED.stop_ids,
        scheduled_sec = EXCLUDED.scheduled_sec,
        delay_sec = EXCLUDED.delay_sec,
        detours = EXCLUDED.detours
"""
# V3 : référentiel des arrêts (noms et positions des arrêts de trip_stop_delays), rempli à
# chaque import depuis le GTFS en vigueur ; un arrêt retiré du GTFS reste (anciennes courses).
STOPS_CREATE = """
    CREATE TABLE IF NOT EXISTS stops (
        stop_id TEXT PRIMARY KEY,
        stop_name TEXT NOT NULL,
        stop_lat DOUBLE PRECISION,
        stop_lon DOUBLE PRECISION,
        parent_station TEXT
    )
"""
STOPS_UPSERT = """
    INSERT INTO stops (stop_id, stop_name, stop_lat, stop_lon, parent_station)
    VALUES (%s, %s, %s, %s, %s)
    ON CONFLICT (stop_id) DO UPDATE SET
        stop_name = EXCLUDED.stop_name,
        stop_lat = EXCLUDED.stop_lat,
        stop_lon = EXCLUDED.stop_lon,
        parent_station = EXCLUDED.parent_station
"""
# V4 : tronçons d'un motif de course pour la carte, par version des tracés WFS
# (scripts/pattern_shapes.py, qui remplit la table).
PATTERN_SHAPES_CREATE = """
    CREATE TABLE IF NOT EXISTS pattern_shapes (
        stops_key TEXT NOT NULL,
        valid_from DATE NOT NULL,
        line TEXT NOT NULL,
        gid TEXT,
        segments JSONB NOT NULL,
        PRIMARY KEY (stops_key, valid_from)
    )
"""
# Mesure d'audience (doc/site.md, « Mesure d’audience ») : compteurs agrégés par jour, écrits par le
# frontend (`/api/audience`), sans donnée sur les visiteurs.
SITE_AUDIENCE_CREATE = """
    CREATE TABLE IF NOT EXISTS site_audience (
        day DATE NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('visite', 'ligne', 'journee', 'course', 'carte')),
        line_id TEXT NOT NULL DEFAULT '',
        consulted_date DATE,
        count INTEGER NOT NULL CHECK (count > 0),
        UNIQUE NULLS NOT DISTINCT (day, kind, line_id, consulted_date)
    )
"""
# Texte détaillé de l'alerte (champ `message` de l'API), affiché dans le frontend.
SERVICE_ALERT_MESSAGE_MIGRATION = """
    ALTER TABLE service_alerts
    ADD COLUMN IF NOT EXISTS message TEXT NOT NULL DEFAULT ''
"""
STATUS_COLOR_MIGRATION = """
    ALTER TABLE hourly_line_stats
    DROP CONSTRAINT IF EXISTS hourly_line_stats_status_color_check,
    ADD CONSTRAINT hourly_line_stats_status_color_check
    CHECK (status_color IN ('bleu', 'vert', 'orange', 'rouge', 'indisponible'))
"""
SCHEDULED_TRIP_COUNT_MIGRATION = """
    ALTER TABLE hourly_line_stats
    ADD COLUMN IF NOT EXISTS scheduled_trip_count INTEGER NOT NULL DEFAULT 0
    CHECK (scheduled_trip_count >= 0)
"""
TRIP_JOURNEY_INDEX = """
    CREATE INDEX IF NOT EXISTS idx_trip_journeys_lookup
    ON trip_journeys (line_id, service_date, hour_slot, direction_id)
"""
COLLECTION_GAP_CREATE = """
    CREATE TABLE IF NOT EXISTS collection_gaps (
        gap_start_at TIMESTAMPTZ NOT NULL,
        gap_end_at TIMESTAMPTZ NOT NULL,
        duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
        cause TEXT NOT NULL DEFAULT 'collecte'
            CONSTRAINT collection_gaps_cause_check CHECK (cause IN ('collecte', 'api', 'flux_vide')),
        PRIMARY KEY (gap_start_at, gap_end_at),
        CHECK (gap_end_at > gap_start_at)
    )
"""
# Offre prévue par ligne et par date (11/12/2026, scripts/planned_offer.py).
PLANNED_OFFER_CREATE = """
    CREATE TABLE IF NOT EXISTS planned_offer (
        service_date DATE NOT NULL,
        line_id TEXT NOT NULL CHECK (btrim(line_id) <> ''),
        -- Courses prévues ce jour-là par la version du GTFS du calcul, et par la version en
        -- vigueur une semaine avant (référence, NULL sans version assez ancienne) :
        -- scripts/planned_offer.py
        planned_trip_count INTEGER NOT NULL CHECK (planned_trip_count >= 0),
        reference_trip_count INTEGER CHECK (reference_trip_count >= 0),
        gtfs_first_seen DATE NOT NULL,
        reference_first_seen DATE,
        PRIMARY KEY (service_date, line_id),
        CHECK ((reference_trip_count IS NULL) = (reference_first_seen IS NULL))
    )
"""
PLANNED_OFFER_DELETE = "DELETE FROM planned_offer WHERE service_date = ANY(%s)"
PLANNED_OFFER_INSERT = """
    INSERT INTO planned_offer (
        service_date, line_id, planned_trip_count, reference_trip_count,
        gtfs_first_seen, reference_first_seen
    ) VALUES (
        %(service_date)s, %(line_id)s, %(planned_trip_count)s, %(reference_trip_count)s,
        %(gtfs_first_seen)s, %(reference_first_seen)s
    )
"""
# Dernier calcul de chaque journée (11/12/2026).
SERVICE_DATE_IMPORT_CREATE = """
    CREATE TABLE IF NOT EXISTS service_date_imports (
        -- Dernier calcul de chaque journée par le pipeline journalier et version du GTFS
        -- utilisée (NULL sans historique des versions) : encart « Les données du projet »
        service_date DATE PRIMARY KEY,
        imported_at TIMESTAMPTZ NOT NULL,
        gtfs_first_seen DATE,
        gtfs_sha256 TEXT
    )
"""
# Dernier passage de chaque tâche, pour le bloc « Statut » (scripts/task_status.py).
TASK_RUNS_CREATE = """
    CREATE TABLE IF NOT EXISTS task_runs (
        task TEXT PRIMARY KEY CHECK (task IN ('collect', 'collect-vehicles', 'aggregate')),
        last_success_at TIMESTAMPTZ,
        last_attempt_at TIMESTAMPTZ,
        last_attempt_ok BOOLEAN
    )
"""
SERVICE_DATE_IMPORT_UPSERT = """
    INSERT INTO service_date_imports (service_date, imported_at, gtfs_first_seen, gtfs_sha256)
    VALUES (%(service_date)s, %(imported_at)s, %(gtfs_first_seen)s, %(gtfs_sha256)s)
    ON CONFLICT (service_date) DO UPDATE SET
        imported_at = EXCLUDED.imported_at,
        gtfs_first_seen = EXCLUDED.gtfs_first_seen,
        gtfs_sha256 = EXCLUDED.gtfs_sha256
"""
# Bases créées avant la distinction des causes : les coupures connues sont des arrêts de collecte.
COLLECTION_GAP_CAUSE_MIGRATION = """
    ALTER TABLE collection_gaps
    ADD COLUMN IF NOT EXISTS cause TEXT NOT NULL DEFAULT 'collecte'
"""
# Cause « flux_vide » (04/12/2026) : flux temps réel vide alors que des courses sont prévues.
COLLECTION_GAP_CAUSE_CONSTRAINT_NAME = "collection_gaps_cause_check"
COLLECTION_GAP_CAUSE_CHECK_MIGRATION = f"""
    ALTER TABLE collection_gaps
    DROP CONSTRAINT IF EXISTS {COLLECTION_GAP_CAUSE_CONSTRAINT_NAME},
    ADD CONSTRAINT {COLLECTION_GAP_CAUSE_CONSTRAINT_NAME}
    CHECK (cause IN ('collecte', 'api', 'flux_vide'))
"""
# Une coupure nouvellement détectée fait foi sur toute sa durée : elle remplace
# les enregistrements qui la chevauchent (découpage ou cause différents).
COLLECTION_GAP_REPLACE_OVERLAPS = """
    DELETE FROM collection_gaps WHERE gap_start_at < %s AND gap_end_at > %s
"""
COLLECTION_GAP_UPSERT = """
    INSERT INTO collection_gaps (gap_start_at, gap_end_at, duration_seconds, cause)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (gap_start_at, gap_end_at) DO UPDATE SET
        duration_seconds = EXCLUDED.duration_seconds,
        cause = EXCLUDED.cause
"""

STATUS_COLORS = ("bleu", "vert", "orange", "rouge", "indisponible")
TRIP_JOURNEY_INDEX_NAME = "idx_trip_journeys_lookup"
STATUS_COLOR_CONSTRAINT_NAME = "hourly_line_stats_status_color_check"
# État du schéma lu dans le catalogue : une simple lecture, sans verrou sur les tables.
SCHEMA_STATE_QUERY = f"""
    SELECT 'column', table_name || '.' || column_name
    FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name IN ('hourly_line_stats', 'trip_journeys', 'collection_gaps', 'service_alerts', 'planned_offer', 'service_date_imports', 'task_runs', 'trip_stop_delays', 'stops', 'pattern_shapes', 'site_audience')
    UNION ALL
    SELECT 'index', indexname
    FROM pg_indexes
    WHERE schemaname = current_schema() AND indexname = '{TRIP_JOURNEY_INDEX_NAME}'
    UNION ALL
    SELECT 'constraint', pg_get_constraintdef(oid)
    FROM pg_constraint
    WHERE conname = '{STATUS_COLOR_CONSTRAINT_NAME}'
      AND conrelid = to_regclass('hourly_line_stats')
    UNION ALL
    SELECT 'gap_cause_constraint', pg_get_constraintdef(oid)
    FROM pg_constraint
    WHERE conname = '{COLLECTION_GAP_CAUSE_CONSTRAINT_NAME}'
      AND conrelid = to_regclass('collection_gaps')
    UNION ALL
    SELECT 'end_source_constraint', pg_get_constraintdef(oid)
    FROM pg_constraint
    WHERE conname = '{END_DELAY_SOURCE_CONSTRAINT_NAME}'
      AND conrelid = to_regclass('trip_journeys')
"""


def pending_schema_migrations(state_rows) -> list[str]:
    """Migrations encore nécessaires d'après l'état du catalogue (lignes de SCHEMA_STATE_QUERY).

    Un ALTER TABLE prend un verrou ACCESS EXCLUSIVE gardé jusqu'au commit, même
    quand il ne change rien : il bloquerait les lectures du frontend pendant tout
    l'import. On ne l'exécute donc que si le schéma n'est pas à jour.
    """
    columns = {name for kind, name in state_rows if kind == "column"}
    indexes = {name for kind, name in state_rows if kind == "index"}
    constraints = [definition for kind, definition in state_rows if kind == "constraint"]

    def has_table(table):
        return any(column.startswith(f"{table}.") for column in columns)

    pending = []
    if has_table("hourly_line_stats"):
        if "hourly_line_stats.scheduled_trip_count" not in columns:
            pending.append(SCHEDULED_TRIP_COUNT_MIGRATION)
        if not any(
            all(f"'{color}'" in definition for color in STATUS_COLORS)
            for definition in constraints
        ):
            pending.append(STATUS_COLOR_MIGRATION)
    if not has_table("trip_journeys"):
        pending.append(TRIP_JOURNEY_CREATE)
    if "trip_journeys.departure_time_sec" not in columns:
        pending.append(TRIP_JOURNEY_DEPARTURE_TIME_MIGRATION)
    if "trip_journeys.is_observed" not in columns:
        pending.append(TRIP_JOURNEY_OBSERVED_MIGRATION)
    if not {"trip_journeys.start_delay_stop_id", "trip_journeys.end_delay_stop_id"} <= columns:
        pending.append(TRIP_JOURNEY_DELAY_STOPS_MIGRATION)
    if "trip_journeys.end_delay_lead_sec" not in columns:
        pending.append(TRIP_JOURNEY_DELAY_LEAD_MIGRATION)
    if "trip_journeys.is_suspect" not in columns:
        pending.append(TRIP_JOURNEY_SUSPECT_MIGRATION)
    if not {
        "trip_journeys.start_delay_source", "trip_journeys.end_delay_source",
        "trip_journeys.start_delay_estimate_sec", "trip_journeys.end_delay_estimate_sec",
    } <= columns:
        pending.append(TRIP_JOURNEY_DELAY_SOURCE_MIGRATION)
    end_source_constraints = [
        definition for kind, definition in state_rows if kind == "end_source_constraint"
    ]
    if not any("repli_gps" in definition for definition in end_source_constraints):
        pending.append(END_DELAY_SOURCE_CHECK_MIGRATION)
    if not {"trip_journeys.route_modified", "trip_journeys.served_start_offset_sec"} <= columns:
        pending.append(TRIP_JOURNEY_ROUTE_MODIFIED_MIGRATION)
    if TRIP_JOURNEY_INDEX_NAME not in indexes:
        pending.append(TRIP_JOURNEY_INDEX)
    if not has_table("collection_gaps"):
        pending.append(COLLECTION_GAP_CREATE)
    if "collection_gaps.cause" not in columns:
        pending.append(COLLECTION_GAP_CAUSE_MIGRATION)
    gap_cause_constraints = [
        definition for kind, definition in state_rows if kind == "gap_cause_constraint"
    ]
    if not any("flux_vide" in definition for definition in gap_cause_constraints):
        pending.append(COLLECTION_GAP_CAUSE_CHECK_MIGRATION)
    if not has_table("planned_offer"):
        pending.append(PLANNED_OFFER_CREATE)
    if not has_table("service_date_imports"):
        pending.append(SERVICE_DATE_IMPORT_CREATE)
    if not has_table("task_runs"):
        pending.append(TASK_RUNS_CREATE)
    if not has_table("trip_stop_delays"):
        pending.append(TRIP_STOP_DELAYS_CREATE)
    elif "trip_stop_delays.detours" not in columns:
        pending.append(TRIP_STOP_DELAYS_DETOURS_MIGRATION)
    if not has_table("stops"):
        pending.append(STOPS_CREATE)
    if not has_table("pattern_shapes"):
        pending.append(PATTERN_SHAPES_CREATE)
    if not has_table("site_audience"):
        pending.append(SITE_AUDIENCE_CREATE)
    if has_table("service_alerts") and "service_alerts.message" not in columns:
        pending.append(SERVICE_ALERT_MESSAGE_MIGRATION)
    return pending


def ensure_schema(connection) -> list[str]:
    """Applique les migrations manquantes dans une transaction courte, validée aussitôt.

    Renvoie les migrations exécutées (liste vide si le schéma est à jour).
    """
    with connection.cursor() as cursor:
        cursor.execute(SCHEMA_STATE_QUERY)
        pending = pending_schema_migrations(cursor.fetchall())
        for statement in pending:
            cursor.execute(statement)
    connection.commit()
    return pending


def _store_collection_gaps(cursor, gaps) -> None:
    for gap_start_at, gap_end_at, _, _ in gaps:
        cursor.execute(COLLECTION_GAP_REPLACE_OVERLAPS, (gap_end_at, gap_start_at))
    cursor.executemany(COLLECTION_GAP_UPSERT, gaps)

TRIP_JOURNEY_UPSERT = """
    INSERT INTO trip_journeys (
        service_date, line_id, direction_id, hour_slot, trip_id, vehicle_label,
        start_stop_id, end_stop_id, scheduled_duration_sec, effective_duration_sec,
        duration_delta_sec, start_delay_sec, end_delay_sec, is_observed, departure_time_sec,
        start_delay_stop_id, end_delay_stop_id, end_delay_lead_sec, is_suspect,
        start_delay_source, end_delay_source, start_delay_estimate_sec, end_delay_estimate_sec,
        route_modified, served_start_offset_sec
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
              %s, %s, %s, %s, %s, %s)
    ON CONFLICT (service_date, line_id, direction_id, hour_slot, trip_id) DO UPDATE SET
        vehicle_label = EXCLUDED.vehicle_label,
        start_stop_id = EXCLUDED.start_stop_id,
        end_stop_id = EXCLUDED.end_stop_id,
        scheduled_duration_sec = EXCLUDED.scheduled_duration_sec,
        effective_duration_sec = EXCLUDED.effective_duration_sec,
        duration_delta_sec = EXCLUDED.duration_delta_sec,
        start_delay_sec = EXCLUDED.start_delay_sec,
        end_delay_sec = EXCLUDED.end_delay_sec,
        is_observed = EXCLUDED.is_observed,
        departure_time_sec = EXCLUDED.departure_time_sec,
        start_delay_stop_id = EXCLUDED.start_delay_stop_id,
        end_delay_stop_id = EXCLUDED.end_delay_stop_id,
        end_delay_lead_sec = EXCLUDED.end_delay_lead_sec,
        is_suspect = EXCLUDED.is_suspect,
        start_delay_source = EXCLUDED.start_delay_source,
        end_delay_source = EXCLUDED.end_delay_source,
        start_delay_estimate_sec = EXCLUDED.start_delay_estimate_sec,
        end_delay_estimate_sec = EXCLUDED.end_delay_estimate_sec,
        route_modified = EXCLUDED.route_modified,
        served_start_offset_sec = EXCLUDED.served_start_offset_sec
"""


def _remove_scheduled_pause_from_stored_gaps(cursor, threshold: timedelta) -> None:
    cursor.execute("SELECT gap_start_at, gap_end_at, cause FROM collection_gaps")
    for gap_start_at, gap_end_at, cause in cursor.fetchall():
        gap_start_at = gap_start_at.astimezone(timezone.utc)
        gap_end_at = gap_end_at.astimezone(timezone.utc)
        segments = unpaused_gap_segments(gap_start_at, gap_end_at)
        if segments == [(gap_start_at, gap_end_at)]:
            continue

        cursor.execute(
            "DELETE FROM collection_gaps WHERE gap_start_at = %s AND gap_end_at = %s",
            (gap_start_at, gap_end_at),
        )
        replacements = [
            (start, end, round((end - start).total_seconds()), cause)
            for start, end in segments
            if end - start > threshold
        ]
        if replacements:
            cursor.executemany(COLLECTION_GAP_UPSERT, replacements)


def _required_string(record, field, location):
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{location}.{field} must be a non-empty string")
    return value


def _required_integer(record, field, location, minimum=None, maximum=None):
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{location}.{field} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{location}.{field} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{location}.{field} must be at most {maximum}")
    return value


def _optional_integer(record, field, location, minimum=None):
    value = record.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{location}.{field} must be an integer or null")
    if minimum is not None and value < minimum:
        raise ValueError(f"{location}.{field} must be at least {minimum}")
    return value


def _validate_stats(records):
    if not isinstance(records, list):
        raise ValueError("hourly_line_stats must be a list")

    normalized = []
    seen_keys = set()
    for index, record in enumerate(records):
        location = f"hourly_line_stats[{index}]"
        if not isinstance(record, dict):
            raise ValueError(f"{location} must be an object")
        missing_fields = [
            field for field in STAT_FIELDS
            if field not in record and field != "scheduled_trip_count"
        ]
        if missing_fields:
            raise ValueError(f"{location} is missing required field(s): {', '.join(missing_fields)}")

        service_date = _required_string(record, "service_date", location)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", service_date):
            raise ValueError(f"{location}.service_date must use YYYY-MM-DD format")
        try:
            parsed_date = date.fromisoformat(service_date)
        except ValueError as error:
            raise ValueError(f"{location}.service_date is not a valid date") from error

        line_id = _required_string(record, "line_id", location)
        direction_id = _required_string(record, "direction_id", location)
        hour_slot = _required_integer(record, "hour_slot", location, 0, 23)
        trip_count = _required_integer(record, "trip_count", location, 0)
        observation_count = _required_integer(record, "observation_count", location, 0)
        median_delay_sec = _required_integer(record, "median_delay_sec", location)
        p90_delay_sec = _required_integer(record, "p90_delay_sec", location)
        if trip_count > observation_count:
            raise ValueError(f"{location}.trip_count cannot exceed observation_count")
        if p90_delay_sec < median_delay_sec:
            raise ValueError(f"{location}.p90_delay_sec cannot be less than median_delay_sec")

        ratio = record.get("on_time_ratio")
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
            raise ValueError(f"{location}.on_time_ratio must be a number")
        if not math.isfinite(ratio) or not 0 <= ratio <= 1:
            raise ValueError(f"{location}.on_time_ratio must be between 0 and 1")

        status_color = _required_string(record, "status_color", location)
        if status_color not in {"bleu", "vert", "orange", "rouge", "indisponible"}:
            raise ValueError(f"{location}.status_color must be bleu, vert, orange, rouge or indisponible")
        has_alert = record.get("has_alert")
        if not isinstance(has_alert, bool):
            raise ValueError(f"{location}.has_alert must be a boolean")
        alert_label = record.get("alert_label")
        if not isinstance(alert_label, str):
            raise ValueError(f"{location}.alert_label must be a string")
        scheduled_trip_count = _required_integer(
            record, "scheduled_trip_count", location, 0
        ) if "scheduled_trip_count" in record else 0

        key = (parsed_date, line_id, direction_id, hour_slot)
        if key in seen_keys:
            raise ValueError(f"{location} has a duplicate statistic key")
        seen_keys.add(key)
        normalized.append((
            parsed_date,
            line_id,
            direction_id,
            hour_slot,
            trip_count,
            observation_count,
            median_delay_sec,
            p90_delay_sec,
            ratio,
            status_color,
            has_alert,
            alert_label,
            scheduled_trip_count,
        ))

    return normalized


def _optional_timestamp(record, field, location):
    value = record.get(field)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{location}.{field} must be a timestamp string or empty")
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError as error:
        raise ValueError(f"{location}.{field} must use YYYY-MM-DD HH:MM:SS format") from error


def _validate_alerts(alerts):
    if not isinstance(alerts, list):
        raise ValueError("service_alerts must be a list")

    normalized = []
    seen_ids = set()
    for index, alert in enumerate(alerts):
        location = f"service_alerts[{index}]"
        if not isinstance(alert, dict):
            raise ValueError(f"{location} must be an object")
        alert_id = _required_string(alert, "alert_id", location)
        if LEGACY_ALERT_ID_PATTERN.match(alert_id):
            continue  # export antérieur au 04/12/2026 : identifiant `n` instable, ignoré
        if alert_id in seen_ids:
            raise ValueError(f"{location} has a duplicate alert_id")
        seen_ids.add(alert_id)

        starts_at = _optional_timestamp(alert, "starts_at", location)
        ends_at = _optional_timestamp(alert, "ends_at", location)
        if starts_at is not None and ends_at is not None and ends_at < starts_at:
            raise ValueError(f"{location}.ends_at cannot be before starts_at")

        affected_lines = alert.get("affected_lines", [])
        if not isinstance(affected_lines, list) or any(
            not isinstance(line, str) or not line.strip() for line in affected_lines
        ):
            raise ValueError(f"{location}.affected_lines must be a list of non-empty strings")
        text_fields = []
        for field in ("cause", "title", "severity", "message"):
            value = alert.get(field, "")
            if not isinstance(value, str):
                raise ValueError(f"{location}.{field} must be a string")
            text_fields.append(value)

        cause, title, severity, message = text_fields
        normalized.append((alert_id, starts_at, ends_at, cause, title, affected_lines, severity, message))

    return normalized


def _validate_stop_delays(record, location):
    """Champ `stop_delays` d'une fiche (V3) : None, ou source et tableaux de même longueur."""
    value = record.get("stop_delays")
    if value is None:
        return None
    location = f"{location}.stop_delays"
    if not isinstance(value, dict):
        raise ValueError(f"{location} must be an object or null")
    source = value.get("source")
    if source not in STOP_DELAY_SOURCES:
        raise ValueError(
            f"{location}.source must be " + ", ".join(f"'{item}'" for item in STOP_DELAY_SOURCES)
        )
    arrays = {}
    for field in ("stop_ids", "scheduled_sec", "delay_sec"):
        items = value.get(field)
        if not isinstance(items, list) or not items:
            raise ValueError(f"{location}.{field} must be a non-empty list")
        arrays[field] = items
    if len({len(items) for items in arrays.values()}) != 1:
        raise ValueError(f"{location} arrays must have the same length")
    for index, stop_id in enumerate(arrays["stop_ids"]):
        if not isinstance(stop_id, str) or not stop_id.strip():
            raise ValueError(f"{location}.stop_ids[{index}] must be a non-empty string")
    for field, nullable in (("scheduled_sec", False), ("delay_sec", True)):
        for index, item in enumerate(arrays[field]):
            if item is None and nullable:
                continue
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError(
                    f"{location}.{field}[{index}] must be an integer" + (" or null" if nullable else "")
                )
    detours = _validate_detours(value.get("detours"), len(arrays["stop_ids"]), f"{location}.detours")
    return source, arrays["stop_ids"], arrays["scheduled_sec"], arrays["delay_sec"], detours


def _is_lonlat(point) -> bool:
    return (
        isinstance(point, list) and len(point) == 2
        and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in point)
        and abs(point[0]) <= 180 and abs(point[1]) <= 90
    )


def _validate_detours(value, stop_count, location):
    """Écarts au tracé d'une course (`detours`) : JSON pour la colonne, None si aucun."""
    if value is None or value == []:
        return None
    if not isinstance(value, list):
        raise ValueError(f"{location} must be a list")
    for index, detour in enumerate(value):
        bounds = [detour.get(key) for key in ("from", "to")] if isinstance(detour, dict) else [None, None]
        if not all(isinstance(rank, int) and not isinstance(rank, bool) for rank in bounds) \
                or not 0 <= bounds[0] < bounds[1] < stop_count:
            raise ValueError(f"{location}[{index}] must go from a stop to a later stop of the trip")
        points = detour.get("points")
        if not isinstance(points, list) or len(points) < 2 or not all(map(_is_lonlat, points)):
            raise ValueError(f"{location}[{index}].points must hold at least two [longitude, latitude]")
    return json.dumps(value, separators=(",", ":"))


def _validate_trip_journeys(records, stop_delay_rows=None):
    """Fiches normalisées pour TRIP_JOURNEY_UPSERT ; `stop_delay_rows` (liste) reçoit en plus
    les lignes de TRIP_STOP_DELAYS_UPSERT des fiches qui ont des retards par arrêt."""
    if not isinstance(records, list):
        raise ValueError("trip_journeys must be a list")

    normalized = []
    seen_keys = set()
    for index, record in enumerate(records):
        location = f"trip_journeys[{index}]"
        if not isinstance(record, dict):
            raise ValueError(f"{location} must be an object")

        service_date = _required_string(record, "service_date", location)
        try:
            parsed_date = date.fromisoformat(service_date)
        except ValueError as error:
            raise ValueError(f"{location}.service_date must use YYYY-MM-DD format") from error
        if parsed_date.isoformat() != service_date:
            raise ValueError(f"{location}.service_date must use YYYY-MM-DD format")

        line_id = _required_string(record, "line_id", location)
        direction_id = _required_string(record, "direction_id", location)
        hour_slot = _required_integer(record, "hour_slot", location, 0, 23)
        trip_id = _required_string(record, "trip_id", location)
        vehicle_label = _required_string(record, "vehicle_label", location)
        stop_ids = []
        delay_stop_ids = []
        for field in ("start_delay_stop_id", "end_delay_stop_id"):
            value = record.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{location}.{field} must be a non-empty string or null")
            delay_stop_ids.append(value)
        for field in ("start_stop_id", "end_stop_id"):
            value = record.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{location}.{field} must be a non-empty string or null")
            stop_ids.append(value)

        scheduled_duration_sec = _optional_integer(
            record, "scheduled_duration_sec", location, 0
        )
        effective_duration_sec = _optional_integer(
            record, "effective_duration_sec", location, 0
        )
        duration_delta_sec = _optional_integer(record, "duration_delta_sec", location)
        start_delay_sec = _optional_integer(record, "start_delay_sec", location)
        end_delay_sec = _optional_integer(record, "end_delay_sec", location)
        is_observed = record.get("is_observed", True)
        if not isinstance(is_observed, bool):
            raise ValueError(f"{location}.is_observed must be a boolean")
        is_suspect = record.get("is_suspect", False)
        if not isinstance(is_suspect, bool):
            raise ValueError(f"{location}.is_suspect must be a boolean")
        route_modified = record.get("route_modified", False)
        if not isinstance(route_modified, bool):
            raise ValueError(f"{location}.route_modified must be a boolean")
        served_start_offset_sec = _optional_integer(record, "served_start_offset_sec", location, 0) or 0
        if served_start_offset_sec and not route_modified:
            raise ValueError(f"{location}.served_start_offset_sec requires a modified route")
        departure_time_sec = _optional_integer(record, "departure_time_sec", location, 0)
        end_delay_lead_sec = _optional_integer(record, "end_delay_lead_sec", location, 0)
        sources = []
        for side, delay in (("start", start_delay_sec), ("end", end_delay_sec)):
            source = record.get(f"{side}_delay_source")
            allowed = END_DELAY_SOURCES if side == "end" else DELAY_SOURCES
            if source is not None and source not in allowed:
                raise ValueError(
                    f"{location}.{side}_delay_source must be "
                    + ", ".join(f"'{value}'" for value in allowed) + " or null"
                )
            if source is not None and delay is None:
                raise ValueError(f"{location}.{side}_delay_source requires a {side} delay")
            sources.append(source)
        delay_estimates = [
            _optional_integer(record, f"{side}_delay_estimate_sec", location) for side in ("start", "end")
        ]
        if end_delay_lead_sec is not None and end_delay_sec is None:
            raise ValueError(f"{location}.end_delay_lead_sec requires an arrival delay")
        if effective_duration_sec is None:
            if duration_delta_sec is not None:
                raise ValueError(f"{location}.duration_delta_sec requires an effective duration")
        elif scheduled_duration_sec is None or duration_delta_sec != (
            effective_duration_sec - scheduled_duration_sec
        ):
            raise ValueError(f"{location}.duration_delta_sec must match the duration difference")

        stop_delays = _validate_stop_delays(record, location)

        key = (parsed_date, line_id, direction_id, hour_slot, trip_id)
        if key in seen_keys:
            raise ValueError(f"{location} has a duplicate trip journey key")
        seen_keys.add(key)
        if stop_delays is not None and stop_delay_rows is not None:
            stop_delay_rows.append((*key, *stop_delays))
        normalized.append((
            parsed_date,
            line_id,
            direction_id,
            hour_slot,
            trip_id,
            vehicle_label,
            *stop_ids,
            scheduled_duration_sec,
            effective_duration_sec,
            duration_delta_sec,
            start_delay_sec,
            end_delay_sec,
            is_observed,
            departure_time_sec,
            *delay_stop_ids,
            end_delay_lead_sec,
            is_suspect,
            *sources,
            *delay_estimates,
            route_modified,
            served_start_offset_sec,
        ))

    return normalized


def validate_trip_stop_delays(records):
    """Lignes de `trip_stop_delays` (V3) des fiches `records` qui ont des retards par arrêt."""
    rows = []
    _validate_trip_journeys(records, rows)
    return rows


def validate_data(data):
    if not isinstance(data, dict):
        raise ValueError("The JSON document must be a JSON object")
    if "hourly_line_stats" not in data:
        raise ValueError("The JSON document is missing hourly_line_stats")
    stats = _validate_stats(data["hourly_line_stats"])
    alerts = _validate_alerts(data.get("service_alerts", []))
    trip_journeys = _validate_trip_journeys(data.get("trip_journeys", []))
    return stats, alerts, trip_journeys


def validate_collection_gaps(records):
    if not isinstance(records, list):
        raise ValueError("collection_gaps must be a list")

    normalized = []
    seen = set()
    for index, record in enumerate(records):
        location = f"collection_gaps[{index}]"
        if not isinstance(record, dict):
            raise ValueError(f"{location} must be an object")

        parsed_times = []
        for field in ("gap_start_at", "gap_end_at"):
            value = record.get(field)
            try:
                parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
                    value.replace("Z", "+00:00") if isinstance(value, str) else ""
                )
            except ValueError as error:
                raise ValueError(f"{location}.{field} must be a timezone-aware ISO datetime") from error
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError(f"{location}.{field} must be a timezone-aware ISO datetime")
            parsed_times.append(parsed.astimezone(timezone.utc))

        gap_start_at, gap_end_at = parsed_times
        if gap_end_at <= gap_start_at:
            raise ValueError(f"{location}.gap_end_at must be later than gap_start_at")
        duration_seconds = record.get("duration_seconds")
        expected_duration = round((gap_end_at - gap_start_at).total_seconds())
        if type(duration_seconds) is not int or duration_seconds != expected_duration:
            raise ValueError(f"{location}.duration_seconds must match the capture interval")

        cause = record.get("cause", CAUSE_COLLECTOR_DOWN)
        if cause not in GAP_CAUSES:
            raise ValueError(f"{location}.cause must be one of {', '.join(GAP_CAUSES)}")

        key = (gap_start_at, gap_end_at)
        if key in seen:
            raise ValueError(f"{location} duplicates a collection gap")
        seen.add(key)
        normalized.append((gap_start_at, gap_end_at, duration_seconds, cause))
    return normalized


def _read_env_file(path):
    values = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _env_setting(file_env, name, fallback=None):
    return os.environ.get(name) or file_env.get(name) or fallback


def database_config():
    file_env = _read_env_file(PROJECT_ROOT / ".env")

    def setting(name, fallback=None):
        return _env_setting(file_env, name, fallback)

    # DB_HOST in the root .env is often set to the Compose-only hostname "db".
    # A host-run importer must use localhost unless explicitly overridden in its process environment.
    host = os.environ.get("DB_HOST") or "localhost"
    return {
        "host": host,
        "port": int(setting("DB_PORT", "5432")),
        "dbname": setting("DB_NAME") or setting("POSTGRES_DB", "tclfiability"),
        "user": setting("DB_USER") or setting("POSTGRES_USER", "tcluser"),
        "password": setting("DB_PASSWORD") or setting("POSTGRES_PASSWORD", "tclpass"),
    }


def import_rows(
    stats,
    alerts,
    trip_journeys,
    config,
    replace_scope=False,
    replacement_scopes=None,
    collection_gaps=None,
    replace_service_dates=None,
    trip_stop_delays=None,
):
    """Importe un lot en une transaction. `trip_stop_delays` : lignes de
    `validate_trip_stop_delays`, remplacées avec les fiches de leur périmètre."""
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error

    try:
        with psycopg.connect(**config) as connection:
            ensure_schema(connection)
            with connection.cursor() as cursor:
                if collection_gaps is not None:
                    _remove_scheduled_pause_from_stored_gaps(
                        cursor, timedelta(minutes=5)
                    )
                if replace_scope:
                    if replace_service_dates is not None:
                        for service_date in sorted(set(replace_service_dates)):
                            cursor.execute(
                                "DELETE FROM trip_journeys WHERE service_date = %s",
                                (service_date,),
                            )
                            cursor.execute(
                                "DELETE FROM trip_stop_delays WHERE service_date = %s",
                                (service_date,),
                            )
                            cursor.execute(
                                "DELETE FROM hourly_line_stats WHERE service_date = %s",
                                (service_date,),
                            )
                    else:
                        scopes = replacement_scopes
                        if scopes is None:
                            scopes = {(row[0], row[1]) for row in stats}
                        for service_date, line_id in sorted(scopes):
                            cursor.execute(
                                "DELETE FROM trip_journeys WHERE service_date = %s AND line_id = %s",
                                (service_date, line_id),
                            )
                            cursor.execute(
                                "DELETE FROM trip_stop_delays WHERE service_date = %s AND line_id = %s",
                                (service_date, line_id),
                            )
                            cursor.execute(
                                "DELETE FROM hourly_line_stats WHERE service_date = %s AND line_id = %s",
                                (service_date, line_id),
                            )
                if stats:
                    cursor.executemany(STAT_UPSERT, stats)
                if alerts:
                    cursor.executemany(ALERT_UPSERT, alerts)
                cursor.execute(LEGACY_ALERT_DELETE)  # après l'upsert : doublons des alertes actuelles
                if trip_journeys:
                    cursor.executemany(TRIP_JOURNEY_UPSERT, trip_journeys)
                if trip_stop_delays:
                    cursor.executemany(TRIP_STOP_DELAYS_UPSERT, trip_stop_delays)
                if collection_gaps:
                    _store_collection_gaps(cursor, collection_gaps)
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL import failed: {error}") from error


def import_collection_gaps(records, config, threshold=timedelta(minutes=5)):
    normalized = validate_collection_gaps(records)

    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error

    try:
        with psycopg.connect(**config) as connection:
            ensure_schema(connection)
            with connection.cursor() as cursor:
                _remove_scheduled_pause_from_stored_gaps(cursor, threshold)
                if normalized:
                    _store_collection_gaps(cursor, normalized)
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL collection-gap import failed: {error}") from error

def record_service_date_imports(rows, config):
    """Enregistre l'heure du calcul et la version du GTFS de chaque journée importée."""
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error
    try:
        with psycopg.connect(**config) as connection:
            ensure_schema(connection)
            with connection.cursor() as cursor:
                if rows:
                    cursor.executemany(SERVICE_DATE_IMPORT_UPSERT, rows)
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL service-date import record failed: {error}") from error


def stop_rows(gtfs: dict) -> list[tuple]:
    """Lignes de la table `stops` d'après les arrêts du GTFS (coordonnées NULL si absentes)."""
    return [
        (
            stop_id,
            stop.get("stop_name") or "",
            stop.get("stop_lat"),
            stop.get("stop_lon"),
            stop.get("parent_station") or None,
        )
        for stop_id, stop in sorted((gtfs or {}).get("stops", {}).items())
    ]


def import_stops(rows, config):
    """Met à jour le référentiel des arrêts (`stop_rows`), en une transaction ; idempotent."""
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error
    try:
        with psycopg.connect(**config) as connection:
            ensure_schema(connection)
            with connection.cursor() as cursor:
                if rows:
                    cursor.executemany(STOPS_UPSERT, rows)
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL stops import failed: {error}") from error


def import_planned_offer(rows, service_dates, config):
    """Remplace l'offre prévue des dates données (scripts/planned_offer.py), en une transaction."""
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error
    try:
        with psycopg.connect(**config) as connection:
            ensure_schema(connection)
            with connection.cursor() as cursor:
                cursor.execute(PLANNED_OFFER_DELETE, ([str(day) for day in service_dates],))
                if rows:
                    cursor.executemany(PLANNED_OFFER_INSERT, rows)
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL planned-offer import failed: {error}") from error


# Alertes actuelles (`alert_key`, pas les anciens identifiants numériques) que les relevés
# doivent justifier : celles qui ne sont pas terminées avant le premier relevé.
SYNCED_ALERTS_QUERY = """
    SELECT alert_id, title
    FROM service_alerts
    WHERE alert_id !~ '^[0-9]+$'
      AND (ends_at IS NULL OR ends_at >= %s)
"""
ALERT_DELETE = "DELETE FROM service_alerts WHERE alert_id = ANY(%s)"


def sync_service_alerts(alerts, config, covered_from: datetime, apply: bool = False):
    """Aligne `service_alerts` sur les alertes recalculées depuis les relevés.

    Met à jour ou ajoute `alerts` et supprime les alertes à `alert_key` absentes de
    `alerts`, sauf celles terminées avant `covered_from` (premier relevé) : les relevés
    ne les couvrent pas. Les anciennes alertes à identifiant numérique ne sont pas
    touchées, hormis leurs doublons (LEGACY_ALERT_DELETE). Sans `apply`, ne modifie rien.

    Renvoie (identifiants à ajouter, [(identifiant, titre)] à supprimer).
    """
    normalized = _validate_alerts(alerts)
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error
    try:
        with psycopg.connect(**config) as connection:
            if apply:
                ensure_schema(connection)
            with connection.cursor() as cursor:
                cursor.execute(SYNCED_ALERTS_QUERY, (covered_from,))
                stored = {alert_id: title for alert_id, title in cursor.fetchall()}
                kept_ids = {row[0] for row in normalized}
                added = sorted(kept_ids - set(stored))
                obsolete = sorted((alert_id, stored[alert_id]) for alert_id in set(stored) - kept_ids)
                if apply:
                    if normalized:
                        cursor.executemany(ALERT_UPSERT, normalized)
                    if obsolete:
                        cursor.execute(ALERT_DELETE, ([alert_id for alert_id, _ in obsolete],))
                    cursor.execute(LEGACY_ALERT_DELETE)
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL alert sync failed: {error}") from error
    return added, obsolete


ROLE_NAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def frontend_role_settings():
    """(rôle, mot de passe) du frontend en lecture seule, ou None (FRONTEND_DB_USER vide)."""
    file_env = _read_env_file(PROJECT_ROOT / ".env")
    role = _env_setting(file_env, "FRONTEND_DB_USER")
    if not role:
        return None
    password = _env_setting(file_env, "FRONTEND_DB_PASSWORD")
    if not password:
        raise RuntimeError("FRONTEND_DB_USER est défini sans FRONTEND_DB_PASSWORD.")
    return role, password


def frontend_role_statements(role, password, owner, exists):
    """Requêtes qui donnent au frontend un rôle en lecture seule sur les tables du schéma public.

    Les noms ne sont pas des paramètres possibles en SQL : ils sont limités à [a-z0-9_] ;
    le mot de passe est une chaîne SQL littérale (apostrophes doublées).
    """
    for name in (role, owner):
        if not ROLE_NAME_PATTERN.match(name):
            raise RuntimeError(f"Nom de rôle PostgreSQL refusé (attendu : [a-z_][a-z0-9_]*) : {name!r}")
    if role == owner:
        raise RuntimeError("FRONTEND_DB_USER doit différer du propriétaire de la base (POSTGRES_USER).")
    if "\0" in password:
        raise RuntimeError("Mot de passe du rôle du frontend invalide.")
    literal = "'" + password.replace("'", "''") + "'"
    return [
        f"{'ALTER' if exists else 'CREATE'} ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB "
        f"NOCREATEROLE NOREPLICATION PASSWORD {literal}",
        f"GRANT USAGE ON SCHEMA public TO {role}",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role}",
        # Tables créées plus tard par les migrations (propriétaire : owner).
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public GRANT SELECT ON TABLES TO {role}",
        # Seule écriture : les compteurs de la mesure d'audience (table créée par ensure_schema,
        # appelé avant).
        f"GRANT INSERT, UPDATE ON site_audience TO {role}",
    ]


def ensure_frontend_role(connection, role, password, owner) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        exists = cursor.fetchone() is not None
        for statement in frontend_role_statements(role, password, owner, exists):
            cursor.execute(statement)
    connection.commit()


def migrate_schema(config, frontend_role=None) -> list[str]:
    """Applique seulement les migrations manquantes (make db-migrate, make update).

    Avec frontend_role (rôle, mot de passe), crée ou met à jour le rôle en lecture seule du frontend.
    """
    try:
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "PostgreSQL driver missing; install dependencies with "
            "`python3 -m pip install -r requirements.txt`"
        ) from error
    try:
        with psycopg.connect(**config) as connection:
            applied = ensure_schema(connection)
            if frontend_role:
                ensure_frontend_role(connection, *frontend_role, owner=config["user"])
            return applied
    except (psycopg.Error, OSError) as error:
        raise RuntimeError(f"PostgreSQL migration failed: {error}") from error


def main():
    parser = argparse.ArgumentParser(description="Import aggregated JSON data into PostgreSQL")
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_FILE,
        help="Path to the JSON file to import (default: data/aggregated_tcl_passages.json)",
    )
    replace_group = parser.add_mutually_exclusive_group()
    replace_group.add_argument(
        "--replace-scope",
        dest="replace_scope",
        action="store_true",
        default=None,
        help="Replace statistics and journeys for each imported date/line scope",
    )
    replace_group.add_argument(
        "--keep-existing-scope",
        dest="replace_scope",
        action="store_false",
        help="Keep rows not present in the JSON, even for complete aggregation exports",
    )
    parser.add_argument(
        "--migrate-only",
        action="store_true",
        help="Apply missing schema migrations and exit (no import)",
    )
    args = parser.parse_args()

    if args.migrate_only:
        try:
            frontend_role = frontend_role_settings()
            applied = migrate_schema(database_config(), frontend_role)
        except RuntimeError as error:
            print(f"Migration failed: {error}", file=sys.stderr)
            return 1
        print(f"Schéma à jour : {len(applied)} migration(s) appliquée(s).")
        if frontend_role:
            print(f"Rôle du frontend {frontend_role[0]} : lecture seule sur les tables.")
        return 0

    try:
        with args.file.open("r", encoding="utf-8") as f:
            data = json.load(f)
        stats, alerts, trip_journeys = validate_data(data)
        trip_stop_delays = validate_trip_stop_delays(data.get("trip_journeys", []))
        collection_gaps = validate_collection_gaps(data.get("collection_gaps", []))
        source_window = data.get("source_window", {})
        if not isinstance(source_window, dict):
            raise ValueError("source_window must be an object when provided")
        replace_scope = args.replace_scope
        if replace_scope is None:
            replace_scope = source_window.get("is_complete_aggregation") is True
        raw_replacement_scopes = source_window.get("replacement_scopes")
        replacement_scopes = None
        if raw_replacement_scopes is not None:
            if not isinstance(raw_replacement_scopes, list):
                raise ValueError("source_window.replacement_scopes must be a list")
            replacement_scopes = set()
            for scope in raw_replacement_scopes:
                if not isinstance(scope, dict):
                    raise ValueError("replacement scopes must be JSON objects")
                service_date = scope.get("service_date")
                line_id = scope.get("line_id")
                if not isinstance(service_date, str) or not isinstance(line_id, str) or not line_id.strip():
                    raise ValueError("replacement scopes require service_date and line_id")
                replacement_scopes.add((date.fromisoformat(service_date), line_id.strip()))
        import_rows(
            stats,
            alerts,
            trip_journeys,
            database_config(),
            replace_scope=replace_scope,
            replacement_scopes=replacement_scopes,
            collection_gaps=collection_gaps,
            trip_stop_delays=trip_stop_delays,
        )
    except (OSError, json.JSONDecodeError, ValueError, RuntimeError) as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1

    print(
        f"Imported {len(stats)} hourly statistics, {len(alerts)} service alerts and "
        f"{len(trip_journeys)} trip journeys and "
        f"{len(collection_gaps)} collection gaps from {args.file}"
    )
    if replace_scope:
        print("Replaced existing statistics and journeys in the imported date/line scopes")
    return 0

if __name__ == '__main__':
    sys.exit(main())