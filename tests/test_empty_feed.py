import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.aggregation.pipeline import aggregate_and_import_by_service_date
from scripts.collection_gaps import (
    capture_is_empty,
    detect_collection_incidents,
    empty_feed_incidents,
    merge_incidents,
)
from scripts.import_to_db import COLLECTION_GAP_CAUSE_CHECK_MIGRATION, pending_schema_migrations
from scripts.planned_service import PlannedService, planned_service_spans

PARIS_OFFSET = timedelta(hours=1)  # décembre : Paris = UTC+1


def paris(hour, minute, second=0, day=3, month=12):
    """Horodatage UTC d'une heure de Paris (hiver 2026, Paris = UTC+1)."""
    return datetime(2026, month, day, hour, minute, second, tzinfo=timezone.utc) - PARIS_OFFSET


def schedule(departure, arrival, service_id="S"):
    return {
        "route_id": "route-tb11", "service_id": service_id,
        "departure_time_sec": departure, "arrival_time_sec": arrival,
        "scheduled_duration_sec": arrival - departure, "first_stop_id": "start", "last_stop_id": "end",
    }


# Nuit du 02 au 03/12/2026 : courses prévues jusqu'à 01:45 (heure de Paris), alors que
# le flux est vide dès 00:54 (53 courses en cours à 00:50, 32 à 01:00, la dernière à 01:45).
NIGHT_GTFS = {
    "trip_schedules": {
        "tb11-0030": schedule(30 * 60, 75 * 60),
        "c27-0100": schedule(3600, 105 * 60),
    },
    "routes": {"route-tb11": {"route_short_name": "TB11"}},
    "stops": {},
    "calendar": [],
    "calendar_dates": [{"service_id": "S", "date": "20261203", "exception_type": "1"}],
}


class PauseIsolationMixin:
    def setUp(self):
        environment = patch.dict(os.environ, {"COLLECTION_PAUSE_UNTIL": "2026-12-01"})
        environment.start()
        self.addCleanup(environment.stop)
        env_file = patch("scripts.collection_gaps.PROJECT_ENV_FILE", Path("/nonexistent/.env"))
        env_file.start()
        self.addCleanup(env_file.stop)


class PlannedServiceTests(unittest.TestCase):
    def test_spans_follow_the_calendar_and_merge_overlapping_trips(self):
        gtfs = {
            "trip_schedules": {
                "a": schedule(8 * 3600, 9 * 3600),
                "b": schedule(8 * 3600 + 1800, 10 * 3600),
                "other-day": schedule(12 * 3600, 13 * 3600, service_id="X"),
            },
            "calendar": [],
            "calendar_dates": [{"service_id": "S", "date": "20261203", "exception_type": "1"}],
        }

        self.assertEqual(
            planned_service_spans(gtfs, date(2026, 12, 3)),
            [(datetime(2026, 12, 3, 8, 0), datetime(2026, 12, 3, 10, 0))],
        )

    def test_trip_after_midnight_belongs_to_the_previous_calendar_day(self):
        gtfs = {
            "trip_schedules": {"night": schedule(24 * 3600 + 30 * 60, 25 * 3600)},  # 24:30 → 25:00
            "calendar": [],
            "calendar_dates": [{"service_id": "S", "date": "20261202", "exception_type": "1"}],
        }
        planned = PlannedService(lambda _day: gtfs)

        self.assertTrue(planned.is_running(datetime(2026, 12, 3, 0, 45)))
        self.assertFalse(planned.is_running(datetime(2026, 12, 3, 1, 15)))

    def test_unknown_without_gtfs_for_the_date(self):
        self.assertIsNone(PlannedService(lambda _day: None).is_running(datetime(2026, 12, 3, 1, 0)))


class CaptureContentTests(unittest.TestCase):
    def test_empty_capture_is_read_from_the_file_head(self):
        # Début réel d'une capture (03/12/2026 01:00 Paris).
        head = (
            b'{"fields":["id","ligne","direction","delaipassage","type","heurepassage",'
            b'"idtarretdestination","coursetheorique","gid","last_update_fme"],'
            b'"layer_name":"tcl_sytral.tclpassagearret","nb_results":0,"table_alias":null'
        )

        self.assertTrue(capture_is_empty(head))
        self.assertFalse(capture_is_empty(head.replace(b'"nb_results":0', b'"nb_results":7938')))
        self.assertTrue(capture_is_empty(b'{"values": []}'))
        self.assertIsNone(capture_is_empty(b'{"values": [{"id": 1'))


class IncidentTests(PauseIsolationMixin, unittest.TestCase):
    def test_tb11_night_is_a_single_incident(self):
        # Relevé réel du 03/12/2026 : flux vide dès 00:54, appels en échec à 01:02, 01:04,
        # 01:26, 01:28, 01:32, 01:34, 01:36 ; dernière course prévue jusqu'à 01:45.
        planned = PlannedService(lambda _day: NIGHT_GTFS)
        capture_times = [paris(0, 52), paris(0, 54), paris(0, 56), paris(0, 58), paris(1, 0, 41)]
        capture_times += [paris(1, 6, 31) + timedelta(minutes=2 * step) for step in range(10)]  # → 01:24:31
        capture_times += [paris(1, 30, 34), paris(1, 38, 31), paris(1, 40, 31), paris(1, 42, 31),
                          paris(1, 44, 31), paris(1, 46, 31), paris(1, 48, 31)]
        captures = [
            (
                capture_time,
                capture_time != paris(0, 52)
                and planned.is_running((capture_time + PARIS_OFFSET).replace(tzinfo=None)) is True,
            )
            for capture_time in capture_times
        ]
        failures = [paris(1, minute) for minute in (2, 4, 26, 28, 32, 34, 36)]

        incidents = detect_collection_incidents(captures, timedelta(minutes=5), failures)

        self.assertEqual(
            [(i["gap_start_at"], i["gap_end_at"], i["cause"]) for i in incidents],
            [(paris(0, 52), paris(1, 46, 31), "api")],
        )

    def test_empty_feed_without_planned_trips_is_not_an_incident(self):
        # 02:00 → 03:10 : aucune course prévue, flux vide normal.
        captures = [(paris(2, 0) + timedelta(minutes=2 * step), False) for step in range(36)]

        self.assertEqual(detect_collection_incidents(captures), [])

    def test_short_empty_run_is_ignored(self):
        captures = [(paris(12, 0), False), (paris(12, 2), True), (paris(12, 4), False)]

        self.assertEqual(empty_feed_incidents(captures, timedelta(minutes=5)), [])

    def test_empty_run_stops_at_the_scheduled_pause(self):
        # Avant le 01/12, la collecte s'arrêtait de 01:00 à 04:30 : le flux vide de 00:48
        # s'arrête à 01:00, pas à la reprise de 04:30.
        captures = [(paris(0, 40, day=28, month=11), False)]
        captures += [
            (paris(0, 48, day=28, month=11) + timedelta(minutes=2 * step), True) for step in range(6)
        ]
        captures += [(paris(4, 30, day=28, month=11), False)]

        incidents = empty_feed_incidents(captures, timedelta(minutes=5))

        self.assertEqual(
            [(i["gap_start_at"], i["gap_end_at"], i["cause"]) for i in incidents],
            [(paris(0, 40, day=28, month=11), paris(1, 0, day=28, month=11), "flux_vide")],
        )

    def test_touching_incidents_merge_with_the_most_severe_cause(self):
        incidents = merge_incidents([
            {"gap_start_at": paris(1, 30), "gap_end_at": paris(1, 38), "duration_seconds": 480, "cause": "api"},
            {"gap_start_at": paris(1, 24), "gap_end_at": paris(1, 30), "duration_seconds": 360, "cause": "flux_vide"},
            {"gap_start_at": paris(3, 0), "gap_end_at": paris(3, 10), "duration_seconds": 600, "cause": "collecte"},
        ])

        self.assertEqual(
            [(i["gap_start_at"], i["gap_end_at"], i["duration_seconds"], i["cause"]) for i in incidents],
            [(paris(1, 24), paris(1, 38), 840, "api"), (paris(3, 0), paris(3, 10), 600, "collecte")],
        )


class PipelineEmptyFeedTests(PauseIsolationMixin, unittest.TestCase):
    def test_daily_pipeline_records_an_empty_feed_while_trips_are_planned(self):
        gtfs = {
            "trip_schedules": {"day-trip": {**schedule(12 * 3600, 13 * 3600), "service_id": ""}},
            "routes": {"route-tb11": {"route_short_name": "TB11"}},
            "stops": {}, "calendar": [], "calendar_dates": [],
        }
        passage = {
            "ligne": "TB11", "direction": "Gare Part-Dieu", "coursetheorique": "day-trip", "id": "start",
            "heurepassage": "2026-12-03 12:00:00", "delaipassage": "0 min", "type": "E",
            "last_update_fme": "2026-12-03 11:59:00",
        }
        snapshots = [(paris(12, 0), "first", [passage])]
        snapshots += [(paris(12, 2) + timedelta(minutes=2 * step), "empty", []) for step in range(5)]
        snapshots += [(paris(12, 12), "resumed", [dict(passage, heurepassage="2026-12-03 12:12:00")])]
        persisted = []

        with tempfile.TemporaryDirectory() as temporary_directory:
            aggregate_and_import_by_service_date(
                snapshots, gtfs, Path(temporary_directory), lambda *_args, **_kwargs: None,
                gap_threshold=timedelta(minutes=5), import_gaps=persisted.extend,
            )

        self.assertEqual(
            [(gap["gap_start_at"], gap["gap_end_at"], gap["cause"]) for gap in persisted],
            [(paris(12, 0), paris(12, 12), "flux_vide")],
        )


class EmptyFeedMigrationTests(unittest.TestCase):
    def test_cause_constraint_is_widened_on_an_existing_table(self):
        old_state = [
            ("column", "collection_gaps.gap_start_at"),
            ("column", "collection_gaps.cause"),
            ("gap_cause_constraint", "CHECK ((cause = ANY (ARRAY['collecte'::text, 'api'::text])))"),
        ]

        self.assertIn(COLLECTION_GAP_CAUSE_CHECK_MIGRATION, pending_schema_migrations(old_state))


if __name__ == "__main__":
    unittest.main()
