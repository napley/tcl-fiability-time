import json
import os
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.import_to_db import (
    ALERT_DELETE,
    ALERT_UPSERT,
    COLLECTION_GAP_UPSERT,
    END_DELAY_SOURCE_CHECK_MIGRATION,
    LEGACY_ALERT_DELETE,
    PLANNED_OFFER_CREATE,
    PLANNED_OFFER_DELETE,
    PLANNED_OFFER_INSERT,
    SERVICE_DATE_IMPORT_CREATE,
    SERVICE_DATE_IMPORT_UPSERT,
    TASK_RUNS_CREATE,
    SERVICE_ALERT_MESSAGE_MIGRATION,
    TRIP_JOURNEY_DELAY_SOURCE_MIGRATION,
    TRIP_JOURNEY_UPSERT,
    TRIP_STOP_DELAYS_CREATE,
    TRIP_STOP_DELAYS_DETOURS_MIGRATION,
    TRIP_STOP_DELAYS_UPSERT,
    SCHEMA_STATE_QUERY,
    STATUS_COLOR_MIGRATION,
    PATTERN_SHAPES_CREATE,
    SITE_AUDIENCE_CREATE,
    STOPS_CREATE,
    STOPS_UPSERT,
    database_config,
    ensure_frontend_role,
    ensure_schema,
    frontend_role_statements,
    import_collection_gaps,
    import_planned_offer,
    import_stops,
    stop_rows,
    record_service_date_imports,
    sync_service_alerts,
    import_rows,
    pending_schema_migrations,
    validate_collection_gaps,
    validate_data,
    validate_trip_stop_delays,
)


# État du catalogue d'une base à jour, au format de SCHEMA_STATE_QUERY.
COMPLETE_SCHEMA_STATE = [
    ("column", "hourly_line_stats.service_date"),
    ("column", "hourly_line_stats.scheduled_trip_count"),
    ("column", "trip_journeys.service_date"),
    ("column", "trip_journeys.departure_time_sec"),
    ("column", "trip_journeys.is_observed"),
    ("column", "trip_journeys.start_delay_stop_id"),
    ("column", "trip_journeys.end_delay_stop_id"),
    ("column", "trip_journeys.end_delay_lead_sec"),
    ("column", "trip_journeys.is_suspect"),
    ("column", "trip_journeys.start_delay_source"),
    ("column", "trip_journeys.end_delay_source"),
    ("column", "trip_journeys.start_delay_estimate_sec"),
    ("column", "trip_journeys.end_delay_estimate_sec"),
    ("column", "trip_journeys.route_modified"),
    ("column", "trip_journeys.served_start_offset_sec"),
    ("column", "collection_gaps.gap_start_at"),
    ("column", "collection_gaps.cause"),
    ("column", "service_alerts.alert_id"),
    ("column", "service_alerts.message"),
    ("column", "planned_offer.service_date"),
    ("column", "service_date_imports.service_date"),
    ("column", "task_runs.task"),
    ("column", "trip_stop_delays.service_date"),
    ("column", "trip_stop_delays.detours"),
    ("column", "stops.stop_id"),
    ("column", "pattern_shapes.stops_key"),
    ("column", "site_audience.day"),
    ("index", "idx_trip_journeys_lookup"),
    (
        "constraint",
        "CHECK ((status_color = ANY (ARRAY['bleu'::text, 'vert'::text, 'orange'::text, "
        "'rouge'::text, 'indisponible'::text])))",
    ),
    (
        "gap_cause_constraint",
        "CHECK ((cause = ANY (ARRAY['collecte'::text, 'api'::text, 'flux_vide'::text])))",
    ),
    (
        "end_source_constraint",
        "CHECK ((end_delay_source = ANY (ARRAY['mesure'::text, 'estimation'::text, 'repli_gps'::text])))",
    ),
]


class FakeDatabase:
    """Pilote psycopg factice : enregistre les requêtes et les commits, répond au catalogue."""

    def __init__(self, schema_state=COMPLETE_SCHEMA_STATE, existing_gaps=()):
        self.schema_state = list(schema_state)
        self.existing_gaps = list(existing_gaps)
        self.statements = []
        self.commits = []
        self.driver = SimpleNamespace(Error=Exception, connect=self.connect)

    def connect(self, **_):
        database = self

        class FakeCursor:
            last_query = None

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def execute(self, query, parameters=None):
                self.last_query = query
                database.statements.append((query, parameters))

            def executemany(self, query, rows):
                database.statements.append((query, list(rows)))

            def fetchall(self):
                if self.last_query == SCHEMA_STATE_QUERY:
                    return database.schema_state
                return database.existing_gaps

        class FakeConnection:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def cursor(self):
                return FakeCursor()

            def commit(self):
                database.commits.append(len(database.statements))

        return FakeConnection()

    def queries(self):
        return [query for query, _ in self.statements]


def sample_document():
    return {
        "generated_at": "2026-11-25T10:00:00+00:00",
        "source_window": {"service_date": "2026-11-21"},
        "hourly_line_stats": [
            {
                "service_date": "2026-11-21",
                "line_id": "T4",
                "direction_id": "0",
                "hour_slot": 8,
                "trip_count": 12,
                "observation_count": 184,
                "median_delay_sec": 145,
                "p90_delay_sec": 310,
                "on_time_ratio": 0.75,
                "status_color": "vert",
                "has_alert": True,
                "alert_label": "Travaux",
            }
        ],
        "service_alerts": [
            {
                "alert_id": "alert-1",
                "starts_at": "2026-11-21 08:00:00",
                "ends_at": "2026-11-21 09:00:00",
                "cause": "travaux",
                "title": "Travaux T4",
                "affected_lines": ["T4"],
                "severity": "SIGNIFICANT_DELAYS",
            }
        ],
        "trip_journeys": [
            {
                "service_date": "2026-11-21",
                "line_id": "T4",
                "direction_id": "0",
                "hour_slot": 8,
                "departure_time_sec": 8 * 3600 + 5 * 60,
                "trip_id": "trip-1",
                "vehicle_label": "trip-1",
                "start_stop_id": "start",
                "end_stop_id": "end",
                "scheduled_duration_sec": 2400,
                "effective_duration_sec": 2700,
                "duration_delta_sec": 300,
                "start_delay_sec": 180,
                "end_delay_sec": 480,
            }
        ],
    }


class ImportValidationTests(unittest.TestCase):
    def setUp(self):
        # La pause nocturne historique s'applique : pas de date de bascule 24 h/24.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("COLLECTION_PAUSE_UNTIL", None)
        env_file = patch("scripts.collection_gaps.PROJECT_ENV_FILE", Path("/nonexistent/.env"))
        env_file.start()
        self.addCleanup(env_file.stop)

    def test_collection_gap_cause_defaults_to_collector_down_and_is_validated(self):
        record = {
            "gap_start_at": "2026-11-28T14:12:00Z",
            "gap_end_at": "2026-11-28T14:30:00Z",
            "duration_seconds": 1080,
        }
        self.assertEqual(validate_collection_gaps([record])[0][3], "collecte")
        self.assertEqual(validate_collection_gaps([{**record, "cause": "api"}])[0][3], "api")
        with self.assertRaisesRegex(ValueError, "cause"):
            validate_collection_gaps([{**record, "cause": "inconnue"}])

    def test_validates_timezone_aware_collection_gap(self):
        records = [{
            "gap_start_at": "2026-11-28T14:12:04.266570Z",
            "gap_end_at": "2026-11-28T18:21:44.917776Z",
            "duration_seconds": 14981,
        }]

        normalized = validate_collection_gaps(records)

        self.assertEqual(len(normalized), 1)
        self.assertEqual(normalized[0][0].isoformat(), "2026-11-28T14:12:04.266570+00:00")
        self.assertEqual(normalized[0][1].isoformat(), "2026-11-28T18:21:44.917776+00:00")
        self.assertEqual(normalized[0][2], 14981)

    def test_rejects_naive_or_inconsistent_collection_gap(self):
        record = {
            "gap_start_at": "2026-11-28T14:12:00",
            "gap_end_at": "2026-11-28T18:21:00Z",
            "duration_seconds": 14940,
        }
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            validate_collection_gaps([record])

        record["gap_start_at"] = "2026-11-28T14:12:00Z"
        record["duration_seconds"] = 1
        with self.assertRaisesRegex(ValueError, "duration_seconds"):
            validate_collection_gaps([record])

    def test_collection_gaps_are_registered_with_idempotent_upsert(self):
        existing_gaps = []
        database = FakeDatabase(existing_gaps=existing_gaps)
        fake_driver = database.driver
        statements = database.statements
        records = [{
            "gap_start_at": "2026-11-28T14:12:04.266570Z",
            "gap_end_at": "2026-11-28T18:21:44.917776Z",
            "duration_seconds": 14981,
        }]

        with patch.dict("sys.modules", {"psycopg": fake_driver}):
            import_collection_gaps(records, {"host": "localhost"})

        self.assertEqual(statements[-1][0], COLLECTION_GAP_UPSERT)
        self.assertEqual(len(statements[-1][1]), 1)

    def test_registration_removes_previously_stored_scheduled_pause_gap(self):
        existing_gaps = [(
            datetime(2026, 11, 27, 23, 58, tzinfo=timezone.utc),
            datetime(2026, 11, 28, 3, 32, tzinfo=timezone.utc),
            "collecte",
        )]

        database = FakeDatabase(existing_gaps=existing_gaps)
        fake_driver = database.driver
        statements = database.statements
        with patch.dict("sys.modules", {"psycopg": fake_driver}):
            import_collection_gaps([], {"host": "localhost"})

        deletes = [
            (query, parameters)
            for query, parameters in statements
            if query.startswith("DELETE FROM collection_gaps")
        ]
        self.assertEqual(
            deletes,
            [(
                "DELETE FROM collection_gaps WHERE gap_start_at = %s AND gap_end_at = %s",
                existing_gaps[0][:2],
            )],
        )
        self.assertFalse(any(query == COLLECTION_GAP_UPSERT for query, _ in statements))

    def test_validates_and_normalizes_aggregator_document(self):
        stats, alerts, journeys = validate_data(sample_document())

        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0][0], date(2026, 11, 21))
        self.assertEqual(stats[0][1:4], ("T4", "0", 8))
        self.assertEqual(stats[0][-1], 0)
        self.assertEqual(stats[0][10:12], (True, "Travaux"))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "alert-1")
        self.assertEqual(alerts[0][1].isoformat(sep=" "), "2026-11-21 08:00:00")
        self.assertEqual(alerts[0][3:5], ("travaux", "Travaux T4"))
        self.assertEqual(alerts[0][5:], (["T4"], "SIGNIFICANT_DELAYS", ""))
        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0][0:5], (date(2026, 11, 21), "T4", "0", 8, "trip-1"))
        self.assertEqual(journeys[0][8:11], (2400, 2700, 300))
        self.assertEqual(journeys[0][14], 8 * 3600 + 5 * 60)
        self.assertEqual(journeys[0][15:17], (None, None))  # arrêts de mesure absents : anciens agrégats

    def test_accepts_duration_based_status_colors(self):
        for color in ("bleu", "vert", "orange", "rouge", "indisponible"):
            with self.subTest(color=color):
                document = sample_document()
                document["hourly_line_stats"][0]["status_color"] = color

                stats, _, _ = validate_data(document)

                self.assertEqual(stats[0][9], color)

    def test_validates_scheduled_trip_count_and_rejects_negative_values(self):
        document = sample_document()
        document["hourly_line_stats"][0]["scheduled_trip_count"] = 4

        stats, _, _ = validate_data(document)

        self.assertEqual(stats[0][-1], 4)

        document["hourly_line_stats"][0]["scheduled_trip_count"] = -1
        with self.assertRaisesRegex(ValueError, "scheduled_trip_count"):
            validate_data(document)

    def test_allows_missing_optional_alert_collection(self):
        document = sample_document()
        del document["service_alerts"]

        stats, alerts, journeys = validate_data(document)

        self.assertEqual(len(stats), 1)
        self.assertEqual(alerts, [])
        self.assertEqual(len(journeys), 1)

    def test_allows_missing_optional_journey_collection(self):
        document = sample_document()
        del document["trip_journeys"]

        _, _, journeys = validate_data(document)

        self.assertEqual(journeys, [])

    def test_allows_journey_without_departure_time_for_older_aggregates(self):
        document = sample_document()
        del document["trip_journeys"][0]["departure_time_sec"]

        _, _, journeys = validate_data(document)

        self.assertIsNone(journeys[0][14])
        self.assertTrue(journeys[0][13])

    def test_accepts_planned_journey_without_observation(self):
        document = sample_document()
        document["trip_journeys"][0]["is_observed"] = False

        _, _, journeys = validate_data(document)

        self.assertFalse(journeys[0][13])

    def test_rejects_non_boolean_journey_observation_state(self):
        document = sample_document()
        document["trip_journeys"][0]["is_observed"] = "no"

        with self.assertRaisesRegex(ValueError, "is_observed must be a boolean"):
            validate_data(document)

    def test_rejects_inconsistent_trip_duration_delta(self):
        document = sample_document()
        document["trip_journeys"][0]["duration_delta_sec"] = 120

        with self.assertRaisesRegex(ValueError, "duration_delta_sec"):
            validate_data(document)

    def test_rejects_negative_trip_departure_time(self):
        document = sample_document()
        document["trip_journeys"][0]["departure_time_sec"] = -1

        with self.assertRaisesRegex(ValueError, "departure_time_sec"):
            validate_data(document)

    def test_arrival_lead_is_stored_and_requires_an_arrival_delay(self):
        document = sample_document()
        journey = document["trip_journeys"][0]
        journey["end_delay_lead_sec"] = 16 * 60
        _, _, journeys = validate_data(document)
        self.assertEqual(journeys[0][-8], 16 * 60)
        self.assertIs(journeys[0][-7], False)  # is_suspect par défaut

        journey["end_delay_sec"] = None
        journey["effective_duration_sec"] = None
        journey["duration_delta_sec"] = None

        with self.assertRaisesRegex(ValueError, "end_delay_lead_sec"):
            validate_data(document)

    def test_suspect_flag_must_be_boolean(self):
        document = sample_document()
        document["trip_journeys"][0]["is_suspect"] = True
        self.assertIs(validate_data(document)[2][0][-7], True)

        document["trip_journeys"][0]["is_suspect"] = "oui"
        with self.assertRaisesRegex(ValueError, "is_suspect must be a boolean"):
            validate_data(document)

    def test_route_modification_is_stored(self):
        # Fiche sans le champ (calcul antérieur) : trajet complet.
        self.assertEqual(validate_data(sample_document())[2][0][-2:], (False, 0))
        document = sample_document()
        document["trip_journeys"][0].update(route_modified=True, served_start_offset_sec=12 * 60)
        self.assertEqual(validate_data(document)[2][0][-2:], (True, 12 * 60))

        document["trip_journeys"][0]["route_modified"] = "oui"
        with self.assertRaisesRegex(ValueError, "route_modified must be a boolean"):
            validate_data(document)
        document["trip_journeys"][0]["route_modified"] = False
        with self.assertRaisesRegex(ValueError, "served_start_offset_sec requires a modified route"):
            validate_data(document)
        document["trip_journeys"][0].update(route_modified=True, served_start_offset_sec=-60)
        with self.assertRaisesRegex(ValueError, "served_start_offset_sec"):
            validate_data(document)

    def test_delay_sources_and_estimates_are_stored(self):
        # V2 : départ mesuré par GPS, arrivée estimée ; estimation du départ gardée à côté.
        document = sample_document()
        journey = document["trip_journeys"][0]
        journey.update(start_delay_source="mesure", end_delay_source="estimation",
                       start_delay_estimate_sec=0, end_delay_estimate_sec=journey["end_delay_sec"])
        self.assertEqual(validate_data(document)[2][0][-6:-2],
                         ("mesure", "estimation", 0, journey["end_delay_sec"]))
        # Fiche sans source (export ou calcul antérieur à la V2) : colonnes nulles.
        self.assertEqual(validate_data(sample_document())[2][0][-6:-2], (None, None, None, None))

        journey["start_delay_source"] = "gps"
        with self.assertRaisesRegex(ValueError, "start_delay_source must be"):
            validate_data(document)
        journey["start_delay_source"] = "mesure"
        journey["start_delay_sec"] = None
        journey["effective_duration_sec"] = journey["duration_delta_sec"] = None
        with self.assertRaisesRegex(ValueError, "start_delay_source requires a start delay"):
            validate_data(document)

    def test_gps_fallback_source_is_accepted_for_the_arrival_only(self):
        # Repli GPS (15/12/2026) : arrivée estimée d'après la dernière position, sans estimation E.
        document = sample_document()
        journey = document["trip_journeys"][0]
        journey.update(start_delay_source="mesure", end_delay_source="repli_gps",
                       end_delay_estimate_sec=None)
        self.assertEqual(validate_data(document)[2][0][-6:-2],
                         ("mesure", "repli_gps", None, None))
        journey["start_delay_source"] = "repli_gps"
        with self.assertRaisesRegex(ValueError, "start_delay_source must be 'mesure', 'estimation' or null"):
            validate_data(document)
        journey["start_delay_source"] = "mesure"
        journey["end_delay_sec"] = None
        journey["effective_duration_sec"] = journey["duration_delta_sec"] = None
        with self.assertRaisesRegex(ValueError, "end_delay_source requires a end delay"):
            validate_data(document)

    def test_rejects_duplicate_trip_journey_keys(self):
        document = sample_document()
        document["trip_journeys"].append(document["trip_journeys"][0].copy())

        with self.assertRaisesRegex(ValueError, "duplicate trip journey key"):
            validate_data(document)

    def test_rejects_non_object_document(self):
        with self.assertRaisesRegex(ValueError, "JSON object"):
            validate_data([])

    def test_rejects_missing_statistics(self):
        document = sample_document()
        del document["hourly_line_stats"]

        with self.assertRaisesRegex(ValueError, "hourly_line_stats"):
            validate_data(document)

    def test_rejects_invalid_hour_slot(self):
        document = sample_document()
        document["hourly_line_stats"][0]["hour_slot"] = 24

        with self.assertRaisesRegex(ValueError, "hour_slot"):
            validate_data(document)

    def test_rejects_inconsistent_counts(self):
        document = sample_document()
        document["hourly_line_stats"][0]["trip_count"] = 185

        with self.assertRaisesRegex(ValueError, "trip_count"):
            validate_data(document)

    def test_rejects_duplicate_statistic_keys(self):
        document = sample_document()
        document["hourly_line_stats"].append(document["hourly_line_stats"][0].copy())

        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_data(document)

    def test_normalizes_empty_alert_periods_to_null(self):
        document = sample_document()
        document["service_alerts"][0]["starts_at"] = ""
        document["service_alerts"][0]["ends_at"] = ""

        _, alerts, _ = validate_data(document)

        self.assertIsNone(alerts[0][1])
        self.assertIsNone(alerts[0][2])

    def test_legacy_alert_cleanup_runs_after_the_alert_upsert(self):
        # Le nettoyage compare les anciennes alertes aux actuelles : celles-ci doivent être écrites.
        database = FakeDatabase()
        stats, alerts, journeys = validate_data(sample_document())
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_rows(stats, alerts, journeys, {})

        queries = database.queries()
        upsert = next(i for i, query in enumerate(queries) if "INSERT INTO service_alerts" in query)
        self.assertGreater(queries.index(LEGACY_ALERT_DELETE), upsert)

    def test_ignores_legacy_numeric_alert_ids_of_old_exports(self):
        # Exports antérieurs au 04/12/2026 : alert_id = `n`, rang instable dans la réponse.
        document = sample_document()
        legacy = document["service_alerts"][0].copy()
        legacy["alert_id"] = "167"
        document["service_alerts"].append(legacy)

        _, alerts, _ = validate_data(document)

        self.assertEqual([alert[0] for alert in alerts], ["alert-1"])

    def test_rejects_duplicate_alert_ids(self):
        document = sample_document()
        document["service_alerts"].append(document["service_alerts"][0].copy())

        with self.assertRaisesRegex(ValueError, "duplicate alert_id"):
            validate_data(document)

    def test_host_connection_uses_localhost_by_default(self):
        with patch.dict("os.environ", {"DB_HOST": ""}):
            self.assertEqual(database_config()["host"], "localhost")

    def test_complete_scope_deletes_old_stats_and_journeys_before_upsert(self):
        database = FakeDatabase()
        fake_driver = database.driver
        statements = database.statements
        stats, alerts, journeys = validate_data(sample_document())

        with patch.dict("sys.modules", {"psycopg": fake_driver}):
            import_rows(
                stats,
                alerts,
                journeys,
                {},
                replace_scope=True,
                replacement_scopes=[
                    (date(2026, 11, 20), "T4"),
                    (date(2026, 11, 21), "T4"),
                ],
            )

        deletes = [(query, parameters) for query, parameters in statements if query.lstrip().startswith("DELETE")]
        self.assertEqual(
            deletes,
            [
                ("DELETE FROM trip_journeys WHERE service_date = %s AND line_id = %s", (date(2026, 11, 20), "T4")),
                ("DELETE FROM trip_stop_delays WHERE service_date = %s AND line_id = %s", (date(2026, 11, 20), "T4")),
                ("DELETE FROM hourly_line_stats WHERE service_date = %s AND line_id = %s", (date(2026, 11, 20), "T4")),
                ("DELETE FROM trip_journeys WHERE service_date = %s AND line_id = %s", (date(2026, 11, 21), "T4")),
                ("DELETE FROM trip_stop_delays WHERE service_date = %s AND line_id = %s", (date(2026, 11, 21), "T4")),
                ("DELETE FROM hourly_line_stats WHERE service_date = %s AND line_id = %s", (date(2026, 11, 21), "T4")),
                (LEGACY_ALERT_DELETE, None),
            ],
        )

    def test_selected_service_date_deletes_all_old_line_scopes(self):
        database = FakeDatabase()
        fake_driver = database.driver
        statements = database.statements
        with patch.dict("sys.modules", {"psycopg": fake_driver}):
            import_rows(
                [],
                [],
                [],
                {},
                replace_scope=True,
                replacement_scopes=[(date(2026, 11, 20), "T4")],
                replace_service_dates=[date(2026, 11, 20)],
            )

        deletes = [(query, parameters) for query, parameters in statements if query.lstrip().startswith("DELETE")]
        self.assertEqual(
            deletes,
            [
                ("DELETE FROM trip_journeys WHERE service_date = %s", (date(2026, 11, 20),)),
                ("DELETE FROM trip_stop_delays WHERE service_date = %s", (date(2026, 11, 20),)),
                ("DELETE FROM hourly_line_stats WHERE service_date = %s", (date(2026, 11, 20),)),
                (LEGACY_ALERT_DELETE, None),
            ],
        )


class SchemaMigrationTests(unittest.TestCase):
    """Un ALTER TABLE verrouille la table jusqu'au commit : jamais pendant un import."""

    def test_up_to_date_schema_runs_no_migration(self):
        database = FakeDatabase()
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_rows(
                [],
                [],
                [],
                {},
                replace_scope=True,
                replacement_scopes=[(date(2026, 11, 20), "T4")],
                replace_service_dates=[date(2026, 11, 20)],
            )

        ddl = [query for query in database.queries() if query.lstrip().startswith(("ALTER", "CREATE"))]
        self.assertEqual(ddl, [])
        self.assertEqual(database.queries()[0], SCHEMA_STATE_QUERY)

    def test_alert_message_column_is_added_to_an_existing_table(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "service_alerts.message")]

        self.assertEqual(pending_schema_migrations(state), [SERVICE_ALERT_MESSAGE_MIGRATION])

    def test_delay_source_columns_are_added_once(self):
        # Base antérieure à la V2 : une seule migration pour les quatre colonnes, puis plus rien.
        v2_columns = {"start_delay_source", "end_delay_source", "start_delay_estimate_sec", "end_delay_estimate_sec"}
        state = [row for row in COMPLETE_SCHEMA_STATE
                 if not (row[0] == "column" and row[1].split(".")[-1] in v2_columns)]
        self.assertEqual(pending_schema_migrations(state), [TRIP_JOURNEY_DELAY_SOURCE_MIGRATION])
        self.assertEqual(pending_schema_migrations(COMPLETE_SCHEMA_STATE), [])

    def test_end_delay_source_constraint_admits_the_gps_fallback_once(self):
        # Base antérieure au repli GPS (15/12/2026) : contrainte nommée par PostgreSQL d'après
        # la colonne, remplacée une fois, puis plus rien.
        outdated = [row for row in COMPLETE_SCHEMA_STATE if row[0] != "end_source_constraint"] + [(
            "end_source_constraint",
            "CHECK ((end_delay_source = ANY (ARRAY['mesure'::text, 'estimation'::text])))",
        )]
        self.assertEqual(ensure_schema(FakeDatabase(schema_state=outdated).connect()),
                         [END_DELAY_SOURCE_CHECK_MIGRATION])
        self.assertEqual(ensure_schema(FakeDatabase().connect()), [])
        # Idempotente : supprime la contrainte si elle existe avant de la recréer.
        self.assertIn("DROP CONSTRAINT IF EXISTS trip_journeys_end_delay_source_check",
                      END_DELAY_SOURCE_CHECK_MIGRATION)
        self.assertIn("'repli_gps'", END_DELAY_SOURCE_CHECK_MIGRATION)
        # Le départ n'admet pas le repli GPS.
        self.assertNotIn("start_delay_source", END_DELAY_SOURCE_CHECK_MIGRATION)
        # Contrainte absente (colonne créée par une ancienne migration puis contrainte perdue) :
        # recréée aussi, après l'ajout des colonnes.
        missing = [row for row in COMPLETE_SCHEMA_STATE if row[0] != "end_source_constraint"]
        self.assertEqual(pending_schema_migrations(missing), [END_DELAY_SOURCE_CHECK_MIGRATION])
        no_sources = [row for row in missing if row != ("column", "trip_journeys.end_delay_source")]
        pending = pending_schema_migrations(no_sources)
        self.assertEqual(pending, [TRIP_JOURNEY_DELAY_SOURCE_MIGRATION, END_DELAY_SOURCE_CHECK_MIGRATION])

    def test_planned_offer_table_is_created_once(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "planned_offer.service_date")]
        self.assertEqual(pending_schema_migrations(state), [PLANNED_OFFER_CREATE])

    def test_service_date_imports_table_is_created_once(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "service_date_imports.service_date")]
        self.assertEqual(pending_schema_migrations(state), [SERVICE_DATE_IMPORT_CREATE])

    def test_task_runs_table_is_created_once(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "task_runs.task")]
        self.assertEqual(pending_schema_migrations(state), [TASK_RUNS_CREATE])
        self.assertNotIn(TASK_RUNS_CREATE, pending_schema_migrations(COMPLETE_SCHEMA_STATE))

    def test_service_date_import_keeps_the_last_calculation_of_each_date(self):
        database = FakeDatabase()
        rows = [{"service_date": "2026-12-10", "imported_at": "2026-12-11T04:41:00+00:00",
                 "gtfs_first_seen": "2026-12-10", "gtfs_sha256": "ce6dcfd2c612"}]
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            record_service_date_imports(rows, {})
        self.assertIn((SERVICE_DATE_IMPORT_UPSERT, rows), database.statements)
        self.assertIn("ON CONFLICT (service_date) DO UPDATE", SERVICE_DATE_IMPORT_UPSERT)

    def test_planned_offer_replaces_the_rows_of_its_dates(self):
        database = FakeDatabase()
        rows = [{
            "service_date": "2026-12-08", "line_id": "C13", "planned_trip_count": 243,
            "reference_trip_count": 348, "gtfs_first_seen": "2026-12-08", "reference_first_seen": "2026-12-01",
        }]
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_planned_offer(rows, [date(2026, 12, 8), date(2026, 12, 9)], {})

        queries = [query for query, _ in database.statements]
        delete = queries.index(PLANNED_OFFER_DELETE)
        self.assertEqual(database.statements[delete][1], (["2026-12-08", "2026-12-09"],))
        self.assertGreater(queries.index(PLANNED_OFFER_INSERT), delete)
        self.assertEqual(database.statements[queries.index(PLANNED_OFFER_INSERT)][1], rows)

    def test_alert_message_is_imported_and_optional_in_old_exports(self):
        document = sample_document()
        document["service_alerts"][0]["message"] = "La ligne T4 est déviée entre Jet d'eau et Lycée Lumière."
        old_alert = document["service_alerts"][0].copy()
        old_alert["alert_id"] = "alert-2"
        del old_alert["message"]
        document["service_alerts"].append(old_alert)

        _, alerts, _ = validate_data(document)

        self.assertEqual(
            [alert[7] for alert in alerts],
            ["La ligne T4 est déviée entre Jet d'eau et Lycée Lumière.", ""],
        )

    def test_missing_migration_is_committed_before_the_import(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "trip_journeys.is_observed")]
        database = FakeDatabase(schema_state=state)
        stats, alerts, journeys = validate_data(sample_document())
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_rows(stats, alerts, journeys, {}, replace_scope=True)

        queries = database.queries()
        alters = [position for position, query in enumerate(queries) if query.lstrip().startswith("ALTER")]
        first_write = next(
            position for position, query in enumerate(queries)
            if query.lstrip().startswith(("DELETE", "INSERT"))
        )
        self.assertEqual(len(alters), 1)
        self.assertIn("is_observed", queries[alters[0]])
        self.assertTrue(database.commits)
        # Le commit des migrations précède la première écriture de l'import.
        self.assertLess(alters[0], database.commits[0])
        self.assertLessEqual(database.commits[0], first_write)

    def test_status_color_constraint_is_replaced_only_when_a_color_is_missing(self):
        outdated = [row for row in COMPLETE_SCHEMA_STATE if row[0] != "constraint"] + [(
            "constraint",
            "CHECK ((status_color = ANY (ARRAY['vert'::text, 'orange'::text, 'rouge'::text])))",
        )]

        self.assertEqual(ensure_schema(FakeDatabase(schema_state=outdated).connect()), [STATUS_COLOR_MIGRATION])
        self.assertEqual(ensure_schema(FakeDatabase().connect()), [])

    def test_empty_database_creates_journey_and_gap_tables(self):
        pending = ensure_schema(FakeDatabase(schema_state=[]).connect())

        self.assertTrue(any("CREATE TABLE IF NOT EXISTS trip_journeys" in query for query in pending))
        self.assertTrue(any("CREATE TABLE IF NOT EXISTS collection_gaps" in query for query in pending))
        # hourly_line_stats est créée par postgres/init.sql : pas de migration sans elle.
        self.assertFalse(any("ALTER TABLE hourly_line_stats" in query for query in pending))

    def test_collection_gap_import_runs_no_migration_on_up_to_date_schema(self):
        database = FakeDatabase()
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_collection_gaps([], {"host": "localhost"})

        ddl = [query for query in database.queries() if query.lstrip().startswith(("ALTER", "CREATE"))]
        self.assertEqual(ddl, [])


def journey_with_stop_delays(**stop_delays):
    """Fiche de `sample_document` avec des retards par arrêt (V3), au format de l'agrégation."""
    journey = dict(sample_document()["trip_journeys"][0])
    journey["stop_delays"] = {
        "source": "mesure",
        "stop_ids": ["start", "milieu", "end"],
        "scheduled_sec": [29100, 30300, 31500],
        "delay_sec": [180, None, 480],
        **stop_delays,
    }
    return journey


class FrontendRoleTests(unittest.TestCase):
    """Rôle PostgreSQL en lecture seule du frontend (FRONTEND_DB_USER, make db-migrate)."""

    def test_new_role_gets_login_and_select_only(self):
        statements = frontend_role_statements("tcl_frontend", "s3cret", "tcluser", exists=False)
        self.assertEqual(statements[0], "CREATE ROLE tcl_frontend WITH LOGIN NOSUPERUSER NOCREATEDB "
                                        "NOCREATEROLE NOREPLICATION PASSWORD 's3cret'")
        self.assertIn("GRANT SELECT ON ALL TABLES IN SCHEMA public TO tcl_frontend", statements)
        self.assertIn("ALTER DEFAULT PRIVILEGES FOR ROLE tcluser IN SCHEMA public "
                      "GRANT SELECT ON TABLES TO tcl_frontend", statements)
        # Seule écriture : les compteurs de la mesure d'audience (doc/site.md, « Mesure d’audience »).
        self.assertIn("GRANT INSERT, UPDATE ON site_audience TO tcl_frontend", statements)
        others = [s for s in statements if "site_audience" not in s]
        self.assertFalse(any(word in s for s in others for word in ("INSERT", "UPDATE", "DELETE", "ALL PRIVILEGES")))
        self.assertFalse(any("DELETE" in s or "TRUNCATE" in s for s in statements))

    def test_existing_role_is_altered_and_password_quotes_are_doubled(self):
        statements = frontend_role_statements("tcl_frontend", "a'b", "tcluser", exists=True)
        self.assertTrue(statements[0].startswith("ALTER ROLE tcl_frontend WITH LOGIN"))
        self.assertTrue(statements[0].endswith("PASSWORD 'a''b'"))

    def test_unsafe_names_and_the_owner_are_refused(self):
        for role, owner in (('x"; DROP TABLE stops; --', "tcluser"), ("Frontend", "tcluser"),
                            ("tcl_frontend", "bad-owner"), ("tcluser", "tcluser")):
            with self.subTest(role=role, owner=owner), self.assertRaises(RuntimeError):
                frontend_role_statements(role, "pw", owner, exists=False)

    def test_role_existence_is_read_before_the_grants(self):
        executed, commits = [], []

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def execute(self, query, parameters=None):
                executed.append((query, parameters))

            def fetchone(self):
                return (1,)

        connection = SimpleNamespace(cursor=Cursor, commit=lambda: commits.append(len(executed)))
        ensure_frontend_role(connection, "tcl_frontend", "pw", owner="tcluser")
        self.assertEqual(executed[0], ("SELECT 1 FROM pg_roles WHERE rolname = %s", ("tcl_frontend",)))
        self.assertTrue(executed[1][0].startswith("ALTER ROLE tcl_frontend"))
        self.assertEqual(commits, [len(executed)])


class TripStopDelaysTests(unittest.TestCase):
    """Retards à chaque arrêt (V3) : table trip_stop_delays, remplacée avec trip_journeys."""

    def test_rows_follow_the_journey_key(self):
        rows = validate_trip_stop_delays([journey_with_stop_delays()])
        self.assertEqual(rows, [(
            date(2026, 11, 21), "T4", "0", 8, "trip-1", "mesure",
            ["start", "milieu", "end"], [29100, 30300, 31500], [180, None, 480], None,
        )])

    def test_detours_are_stored_as_json(self):
        # Écart au tracé (doc/archives/plan-deviations.md) : du premier au dernier arrêt, trace GPS.
        detours = [{"from": 0, "to": 2, "points": [[4.83, 45.74], [4.835, 45.745], [4.84, 45.74]]}]
        row = validate_trip_stop_delays([journey_with_stop_delays(detours=detours)])[0]
        self.assertEqual(json.loads(row[-1]), detours)

    def test_invalid_detours_are_rejected_with_their_location(self):
        location = "trip_journeys[0].stop_delays.detours"
        points = [[4.83, 45.74], [4.84, 45.74]]
        cases = [
            ({"from": 0}, f"{location} must be a list"),
            ([{"from": 2, "to": 1, "points": points}], f"{location}[0] must go from a stop to a later stop of the trip"),
            ([{"from": 0, "to": 3, "points": points}], f"{location}[0] must go from a stop to a later stop of the trip"),
            ([{"from": True, "to": 2, "points": points}], f"{location}[0] must go from a stop to a later stop of the trip"),
            ([{"from": 0, "to": 2, "points": points[:1]}], f"{location}[0].points must hold at least two [longitude, latitude]"),
            ([{"from": 0, "to": 2, "points": [[4.83, 95.0], [4.84, 45.74]]}], f"{location}[0].points must hold at least two [longitude, latitude]"),
        ]
        for detours, message in cases:
            with self.subTest(detours=detours):
                document = sample_document()
                document["trip_journeys"] = [journey_with_stop_delays(detours=detours)]
                with self.assertRaises(ValueError) as raised:
                    validate_data(document)
                self.assertEqual(str(raised.exception), message)

    def test_detours_column_is_added_once(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "trip_stop_delays.detours")]
        self.assertEqual(pending_schema_migrations(state), [TRIP_STOP_DELAYS_DETOURS_MIGRATION])
        self.assertNotIn(TRIP_STOP_DELAYS_DETOURS_MIGRATION, pending_schema_migrations(COMPLETE_SCHEMA_STATE))
        self.assertIn("detours JSONB", TRIP_STOP_DELAYS_CREATE)
        self.assertIn("ADD COLUMN IF NOT EXISTS detours JSONB", TRIP_STOP_DELAYS_DETOURS_MIGRATION)

    def test_journey_without_stop_delays_writes_nothing(self):
        journey = journey_with_stop_delays()
        journey["stop_delays"] = None
        self.assertEqual(validate_trip_stop_delays([journey, sample_document()["trip_journeys"][0] | {
            "trip_id": "trip-2", "vehicle_label": "trip-2"}]), [])

    def test_invalid_stop_delays_are_rejected_with_their_location(self):
        cases = [
            ({"delay_sec": [180, None]}, "trip_journeys[0].stop_delays arrays must have the same length"),
            ({"source": "repli_gps"}, "trip_journeys[0].stop_delays.source must be 'mesure', 'estimation'"),
            ({"delay_sec": [180, "60", 480]}, "trip_journeys[0].stop_delays.delay_sec[1] must be an integer or null"),
            ({"delay_sec": [180, True, 480]}, "trip_journeys[0].stop_delays.delay_sec[1] must be an integer or null"),
            ({"scheduled_sec": [29100, None, 31500]}, "trip_journeys[0].stop_delays.scheduled_sec[1] must be an integer"),
            ({"stop_ids": ["start", "", "end"]}, "trip_journeys[0].stop_delays.stop_ids[1] must be a non-empty string"),
            ({"stop_ids": []}, "trip_journeys[0].stop_delays.stop_ids must be a non-empty list"),
        ]
        for change, message in cases:
            with self.subTest(change=change):
                document = sample_document()
                document["trip_journeys"] = [journey_with_stop_delays(**change)]
                with self.assertRaises(ValueError) as raised:
                    validate_data(document)
                self.assertEqual(str(raised.exception), message)
        document = sample_document()
        document["trip_journeys"][0]["stop_delays"] = [180, 480]
        with self.assertRaisesRegex(ValueError, r"trip_journeys\[0\]\.stop_delays must be an object or null"):
            validate_data(document)

    def test_table_is_created_once(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if not row[1].startswith("trip_stop_delays.")]
        self.assertEqual(pending_schema_migrations(state), [TRIP_STOP_DELAYS_CREATE])
        self.assertNotIn(TRIP_STOP_DELAYS_CREATE, pending_schema_migrations(COMPLETE_SCHEMA_STATE))
        self.assertIn("'trip_stop_delays'", SCHEMA_STATE_QUERY)
        self.assertIn("CREATE TABLE IF NOT EXISTS trip_stop_delays", TRIP_STOP_DELAYS_CREATE)

    def test_table_matches_postgres_init(self):
        init = (Path(__file__).resolve().parent.parent / "postgres" / "init.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS trip_stop_delays", init)
        for clause in ("PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id)",
                       "CHECK (source IN ('mesure', 'estimation'))",
                       "CHECK (cardinality(stop_ids) = cardinality(scheduled_sec))",
                       "CHECK (cardinality(stop_ids) = cardinality(delay_sec))",
                       "detours JSONB"):
            self.assertIn(clause, init)
            self.assertIn(clause, TRIP_STOP_DELAYS_CREATE)

    def import_statements(self, **options):
        database = FakeDatabase()
        document = sample_document()
        document["trip_journeys"] = [journey_with_stop_delays()]
        stats, alerts, journeys = validate_data(document)
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_rows(stats, alerts, journeys, {}, replace_scope=True,
                        trip_stop_delays=validate_trip_stop_delays(document["trip_journeys"]), **options)
        return database.statements

    def test_each_journey_delete_has_its_stop_delays_delete_before_the_inserts(self):
        for options, journeys_delete, stop_delays_delete, parameters in (
            ({"replace_service_dates": [date(2026, 11, 21)]},
             "DELETE FROM trip_journeys WHERE service_date = %s",
             "DELETE FROM trip_stop_delays WHERE service_date = %s", (date(2026, 11, 21),)),
            ({"replacement_scopes": [(date(2026, 11, 21), "T4")]},
             "DELETE FROM trip_journeys WHERE service_date = %s AND line_id = %s",
             "DELETE FROM trip_stop_delays WHERE service_date = %s AND line_id = %s", (date(2026, 11, 21), "T4")),
        ):
            with self.subTest(options=options):
                statements = self.import_statements(**options)
                queries = [query for query, _ in statements]
                self.assertIn((journeys_delete, parameters), statements)
                self.assertIn((stop_delays_delete, parameters), statements)
                first_insert = next(index for index, query in enumerate(queries) if "INSERT" in query)
                self.assertLess(queries.index(stop_delays_delete), first_insert)
                # Retards par arrêt écrits après les fiches, dans la même transaction.
                self.assertLess(queries.index(TRIP_JOURNEY_UPSERT), queries.index(TRIP_STOP_DELAYS_UPSERT))
                rows = dict(statements)[TRIP_STOP_DELAYS_UPSERT]
                self.assertEqual(len(rows), 1)
        # Toute suppression de fiches a son équivalent sur les retards par arrêt.
        source = (Path(__file__).resolve().parent.parent / "scripts" / "import_to_db.py").read_text(encoding="utf-8")
        self.assertEqual(source.count('"DELETE FROM trip_journeys'), source.count('"DELETE FROM trip_stop_delays'))

    def test_upsert_replaces_the_row_of_the_same_key(self):
        self.assertIn("ON CONFLICT (service_date, line_id, direction_id, hour_slot, trip_id) DO UPDATE SET",
                      TRIP_STOP_DELAYS_UPSERT)
        for column in ("source", "stop_ids", "scheduled_sec", "delay_sec"):
            self.assertIn(f"{column} = EXCLUDED.{column}", TRIP_STOP_DELAYS_UPSERT)

    def test_no_stop_delays_writes_nothing(self):
        database = FakeDatabase()
        stats, alerts, journeys = validate_data(sample_document())
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_rows(stats, alerts, journeys, {}, replace_scope=True,
                        trip_stop_delays=validate_trip_stop_delays(sample_document()["trip_journeys"]))
        self.assertNotIn(TRIP_STOP_DELAYS_UPSERT, database.queries())


class StopsTests(unittest.TestCase):
    """Référentiel des arrêts (V3) : table `stops` remplie depuis le GTFS en vigueur."""

    # Arrêts au format de `gtfs_loader.load_gtfs_file` (quai, zone d'arrêt, arrêt sans coordonnées).
    GTFS = {"stops": {
        "46642": {"stop_name": "Perrache", "stop_lat": 45.7493, "stop_lon": 4.8262, "parent_station": "S1"},
        "S1": {"stop_name": "Perrache", "stop_lat": 45.7494, "stop_lon": 4.8263, "parent_station": None},
        "99999": {"stop_name": "Dépôt", "parent_station": None},
    }}

    def test_stop_without_coordinates_is_written_with_null(self):
        self.assertEqual(stop_rows(self.GTFS), [
            ("46642", "Perrache", 45.7493, 4.8262, "S1"),
            ("99999", "Dépôt", None, None, None),
            ("S1", "Perrache", 45.7494, 4.8263, None),
        ])

    def test_import_is_an_idempotent_upsert(self):
        database = FakeDatabase()
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            import_stops(stop_rows(self.GTFS), {})
            import_stops(stop_rows(self.GTFS), {})
        upserts = [rows for query, rows in database.statements if query == STOPS_UPSERT]
        self.assertEqual(len(upserts), 2)
        self.assertEqual(upserts[0], upserts[1])
        self.assertIn("ON CONFLICT (stop_id) DO UPDATE SET", STOPS_UPSERT)
        self.assertFalse(any(query.lstrip().startswith("DELETE") for query in database.queries()))

    def test_site_audience_table_is_created_once(self):
        # Mesure d'audience : compteurs agrégés par jour, sans donnée sur les visiteurs.
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "site_audience.day")]
        self.assertEqual(pending_schema_migrations(state), [SITE_AUDIENCE_CREATE])
        self.assertNotIn(SITE_AUDIENCE_CREATE, pending_schema_migrations(COMPLETE_SCHEMA_STATE))
        self.assertIn("'site_audience'", SCHEMA_STATE_QUERY)
        init = (Path(__file__).resolve().parent.parent / "postgres" / "init.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS site_audience (", init)
        for clause in ("CHECK (kind IN ('visite', 'ligne', 'journee', 'course', 'carte'))",
                       "UNIQUE NULLS NOT DISTINCT (day, kind, line_id, consulted_date)"):
            self.assertIn(clause, init)
            self.assertIn(clause, SITE_AUDIENCE_CREATE)

    def test_pattern_shapes_table_is_created_once(self):
        # V4 : tronçons des motifs de course (scripts/pattern_shapes.py).
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "pattern_shapes.stops_key")]
        self.assertEqual(pending_schema_migrations(state), [PATTERN_SHAPES_CREATE])
        self.assertNotIn(PATTERN_SHAPES_CREATE, pending_schema_migrations(COMPLETE_SCHEMA_STATE))
        self.assertIn("'pattern_shapes'", SCHEMA_STATE_QUERY)
        init = (Path(__file__).resolve().parent.parent / "postgres" / "init.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS pattern_shapes (", init)

    def test_table_is_created_once(self):
        state = [row for row in COMPLETE_SCHEMA_STATE if row != ("column", "stops.stop_id")]
        self.assertEqual(pending_schema_migrations(state), [STOPS_CREATE])
        self.assertIn("'stops'", SCHEMA_STATE_QUERY)
        init = (Path(__file__).resolve().parent.parent / "postgres" / "init.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS stops (", init)

    def test_database_failure_is_reported(self):
        database = FakeDatabase()

        def broken(**_):
            raise OSError("connexion refusée")

        database.driver.connect = broken
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            with self.assertRaisesRegex(RuntimeError, "stops import failed: connexion refusée"):
                import_stops(stop_rows(self.GTFS), {})


class SyncServiceAlertsTests(unittest.TestCase):
    ALERT = {
        "alert_id": "a5094b4fdd45dd922", "starts_at": "2026-11-16 04:30:00",
        "ends_at": "2027-03-01 01:30:00", "cause": "travaux", "title": "Déviée deux sens -",
        "affected_lines": ["115"], "severity": "SIGNIFICANT_DELAYS", "message": "",
    }
    # En base : l'alerte encore justifiée et une copie `network` du 05/12/2026.
    STORED = [("a5094b4fdd45dd922", "Déviée deux sens -"), ("a0003153e75418022", "Ne circule pas -")]

    def _sync(self, apply):
        database = FakeDatabase(existing_gaps=self.STORED)  # lignes renvoyées par la lecture
        with patch.dict("sys.modules", {"psycopg": database.driver}):
            result = sync_service_alerts(
                [self.ALERT], {"host": "localhost"}, datetime(2026, 12, 1), apply=apply,
            )
        return database, result

    def test_preview_changes_nothing(self):
        database, (added, obsolete) = self._sync(apply=False)

        self.assertEqual(added, [])
        self.assertEqual(obsolete, [("a0003153e75418022", "Ne circule pas -")])
        self.assertEqual(len(database.statements), 1)  # la seule lecture
        self.assertEqual(database.statements[0][1], (datetime(2026, 12, 1),))

    def test_apply_upserts_and_deletes_unjustified_alerts(self):
        database, _ = self._sync(apply=True)
        queries = database.queries()

        upsert = next(params for query, params in database.statements if query == ALERT_UPSERT)
        self.assertEqual([row[0] for row in upsert], ["a5094b4fdd45dd922"])
        delete = next(params for query, params in database.statements if query == ALERT_DELETE)
        self.assertEqual(delete, (["a0003153e75418022"],))
        self.assertIn(LEGACY_ALERT_DELETE, queries)


if __name__ == "__main__":
    unittest.main()