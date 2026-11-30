import io
import json
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from scripts.aggregate_tcl_passages import (
    aggregate_by_hour,
    aggregate_trip_journeys,
    deduplicate_passages,
    deduplicate_passages_on_disk,
    display_results,
    iter_snapshots,
    status_color_for_duration_delta,
    main,
    move_processed_archives,
)


class ResultDisplayTests(unittest.TestCase):
    def test_summary_reports_full_journey_duration_metrics(self):
        output = io.StringIO()
        with redirect_stdout(output):
            display_results([{
                "line_id": "115",
                "direction_id": "Irigny",
                "hour_slot": 6,
                "trip_count": 3,
                "median_duration_delta_sec": -60,
                "estimated_trip_count": 2,
                "status_color": "vert",
                "has_alert": False,
            }])

        report = output.getvalue()
        self.assertIn("Écart durée", report)
        self.assertIn("−1,0 min", report)
        self.assertIn("2/3", report)
        self.assertNotIn("P90", report)
        self.assertNotIn("à l'heure", report)


class SnapshotIterationTests(unittest.TestCase):
    def test_deduplicate_keeps_the_latest_snapshot_for_a_passage(self):
        first = {
            "ligne": "31",
            "direction": "Vieux Lyon",
            "coursetheorique": "trip-1",
            "idtarretdestination": "stop-1",
            "heurepassage": "2026-11-20 08:15:00",
            "delaipassage": "2 min",
            "_snapshot_time": datetime(2026, 11, 20, 7, 55),
        }
        later = {
            **first,
            "delaipassage": "4 min",
            "_snapshot_time": datetime(2026, 11, 20, 7, 59),
        }

        passages = deduplicate_passages([first, later])

        self.assertEqual(len(passages), 1)
        self.assertEqual(passages[0]["delaipassage"], "4 min")

    def test_disk_deduplication_is_reiterable_and_keeps_latest_observation(self):
        first = {
            "ligne": "31",
            "direction": "Vieux Lyon",
            "coursetheorique": "trip-1",
            "id": "stop-1",
            "heurepassage": "2026-11-20 08:15:00",
            "delaipassage": "2 min",
            "_snapshot_time": datetime(2026, 11, 20, 7, 55),
        }
        later = {**first, "delaipassage": "4 min", "_snapshot_time": datetime(2026, 11, 20, 7, 59)}

        with tempfile.TemporaryDirectory() as temporary_directory:
            work_dir = Path(temporary_directory)
            with deduplicate_passages_on_disk([first, later], work_dir) as store:
                self.assertEqual(store.raw_passages_count, 2)
                self.assertEqual([row["delaipassage"] for row in store], ["4 min"])
                self.assertEqual([row["delaipassage"] for row in store], ["4 min"])

            self.assertEqual(list(work_dir.iterdir()), [])


    def test_journey_duration_uses_numeric_terminal_delays_before_proche(self):
        passages = [
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-24 06:00:00",
                "delaipassage": "4 min",
                "_snapshot_time": datetime(2026, 11, 24, 4, 55),
                "last_update_fme": "2026-11-24 05:54:00",
            },
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-24 06:00:00",
                "delaipassage": "Proche",
                "_snapshot_time": datetime(2026, 11, 24, 4, 57),
            },
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-24 06:35:00",
                "delaipassage": "7 min",
                "_snapshot_time": datetime(2026, 11, 24, 5, 32),
                "last_update_fme": "2026-11-24 06:31:00",
            },
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-24 06:35:00",
                "delaipassage": "Proche",
                "_snapshot_time": datetime(2026, 11, 24, 5, 34),
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 6 * 3600,
                    "arrival_time_sec": 6 * 3600 + 35 * 60,
                    "scheduled_duration_sec": 35 * 60,
                }
            }
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            with deduplicate_passages_on_disk(passages, Path(temporary_directory)) as store:
                stats, _, journeys = aggregate_by_hour(
                    store,
                    gtfs=gtfs,
                    raw_passages_count=store.raw_passages_count,
                    already_deduplicated=True,
                )

        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0]["start_delay_sec"], 4 * 60)
        self.assertEqual(journeys[0]["end_delay_sec"], 7 * 60)
        self.assertEqual(journeys[0]["duration_delta_sec"], 3 * 60)
        self.assertEqual(stats[0]["median_duration_delta_sec"], 3 * 60)

    def test_journey_with_only_proche_terminal_data_is_kept_unestimated(self):
        passages = [
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-24 06:00:00",
                "delaipassage": "Proche",
                "_snapshot_time": datetime(2026, 11, 24, 5, 57),
            },
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-24 06:35:00",
                "delaipassage": "Proche",
                "_snapshot_time": datetime(2026, 11, 24, 6, 34),
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 6 * 3600,
                    "arrival_time_sec": 6 * 3600 + 35 * 60,
                    "scheduled_duration_sec": 35 * 60,
                }
            }
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            with deduplicate_passages_on_disk(passages, Path(temporary_directory)) as store:
                stats, _, journeys = aggregate_by_hour(
                    store,
                    gtfs=gtfs,
                    raw_passages_count=store.raw_passages_count,
                    already_deduplicated=True,
                )

        self.assertEqual(len(journeys), 1)
        self.assertIsNone(journeys[0]["effective_duration_sec"])
        self.assertIsNone(journeys[0]["duration_delta_sec"])
        self.assertEqual(stats[0]["estimated_trip_count"], 0)

    def test_iter_snapshots_returns_no_passages_for_an_empty_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            self.assertEqual(list(iter_snapshots(Path(temporary_directory))), [])

    def test_iter_snapshots_yields_json_passages_in_filename_order(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            later_file = data_dir / "20261120T080200.000000Z.json"
            earlier_file = data_dir / "20261120T080000.000000Z.json"
            later_file.write_text(json.dumps({"values": [{"id": "later"}]}), encoding="utf-8")
            earlier_file.write_text(
                json.dumps({"values": [{"id": "earlier"}]}), encoding="utf-8"
            )

            snapshots = iter_snapshots(data_dir)

            self.assertTrue(hasattr(snapshots, "__next__"))
            self.assertEqual([item["id"] for item in snapshots], ["earlier", "later"])

    def test_iter_snapshots_reports_current_file_and_remaining_count(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            json_file = data_dir / "20261120T080000.000000Z.json"
            archive_path = data_dir / "2026-11-20.tar.gz"
            json_file.write_text(
                json.dumps({"values": [{"id": "json"}]}), encoding="utf-8"
            )
            archive_content = json.dumps({"values": [{"id": "archive"}]}).encode("utf-8")
            with tarfile.open(archive_path, "w:gz") as archive:
                member = tarfile.TarInfo("20261120T080200.000000Z.json")
                member.size = len(archive_content)
                archive.addfile(member, io.BytesIO(archive_content))

            output = io.StringIO()
            with redirect_stdout(output):
                snapshots = list(iter_snapshots(data_dir, {archive_path: 1}))

            self.assertEqual([snapshot["id"] for snapshot in snapshots], ["json", "archive"])
            progress = output.getvalue()
            self.assertIn(f"[1/2] En cours : {json_file}", progress)
            self.assertIn("Fichiers restants : 1", progress)
            self.assertIn(f"[2/2] En cours : {archive_path}:20261120T080200.000000Z.json", progress)
            self.assertIn("Fichiers restants : 0", progress)

    def test_iter_snapshots_filters_json_and_archive_members_by_date_range(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            (data_dir / "20261120T080000.000000Z.json").write_text(
                json.dumps({"values": [{"id": "json-match"}]}), encoding="utf-8"
            )
            (data_dir / "20261121T080000.000000Z.json").write_text(
                json.dumps({"values": [{"id": "json-other"}]}), encoding="utf-8"
            )
            archive_path = data_dir / "snapshots.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                for name, snapshot_id in (
                    ("20261120T080200.000000Z.json", "archive-match"),
                    ("20261121T080200.000000Z.json", "archive-other"),
                ):
                    content = json.dumps({"values": [{"id": snapshot_id}]}).encode("utf-8")
                    member = tarfile.TarInfo(name)
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            snapshots = list(
                iter_snapshots(
                    data_dir,
                    {archive_path: 1},
                    date_from=date(2026, 11, 20),
                    date_to=date(2026, 11, 20),
                )
            )

            self.assertEqual(
                [snapshot["id"] for snapshot in snapshots],
                ["json-match", "archive-match"],
            )

    def test_iter_snapshots_finds_nested_snapshots_and_ignores_aggregates(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            nested_dir = data_dir / "extracted"
            nested_dir.mkdir()
            (nested_dir / "20261120T080000.000000Z.json").write_text(
                json.dumps({"values": [{"id": "raw"}]}), encoding="utf-8"
            )
            (data_dir / "aggregated_tcl_passages.json").write_text(
                json.dumps({"values": [{"id": "aggregate"}]}), encoding="utf-8"
            )

            snapshots = list(iter_snapshots(data_dir))

            self.assertEqual([item["id"] for item in snapshots], ["raw"])

    def test_aggregate_by_hour_accepts_an_iterator_and_counts_raw_passages(self):
        first = {
            "ligne": "T4",
            "direction": "0",
            "coursetheorique": "trip-1",
            "idtarretdestination": "stop-1",
            "heurepassage": "2026-11-20 08:15:00",
            "delaipassage": "2 min",
        }
        second = {
            **first,
            "coursetheorique": "trip-2",
            "idtarretdestination": "stop-2",
            "heurepassage": "2026-11-20 08:25:00",
            "delaipassage": "4 min",
        }

        stats, parsing_stats, _ = aggregate_by_hour(iter([first, first.copy(), second]))

        self.assertEqual(parsing_stats["raw_passages_count"], 3)
        self.assertEqual(parsing_stats["valid_delays_count"], 2)
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]["observation_count"], 2)
        self.assertEqual(stats[0]["trip_count"], 2)

    def test_duration_delta_color_thresholds_include_early_and_missing_estimates(self):
        deltas = [-301, -300, 0, 300, 301, 900, 901, None]

        self.assertEqual(
            [status_color_for_duration_delta(delta) for delta in deltas],
            ["bleu", "vert", "vert", "vert", "orange", "orange", "rouge", "indisponible"],
        )


class TripJourneyAggregationTests(unittest.TestCase):
    def test_scheduled_departures_fill_empty_slots_only_on_active_service_dates(self):
        passages = [
            {
                "ligne": "115",
                "direction": "Bellecour",
                "coursetheorique": "observed-trip",
                "id": "stop-1",
                "heurepassage": "2026-11-23 08:10:00",
                "delaipassage": "2 min",
            },
            {
                "ligne": "115",
                "direction": "Bellecour",
                "coursetheorique": "observed-trip-tuesday",
                "id": "stop-1",
                "heurepassage": "2026-11-24 08:10:00",
                "delaipassage": "3 min",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "planned-midnight": {
                    "route_id": "route-115",
                    "service_id": "weekday",
                    "direction_id": "0",
                    "first_stop_id": "bellecour",
                    "last_stop_id": "irigny",
                    "departure_time_sec": 0,
                    "scheduled_duration_sec": 1800,
                },
                "planned-observed-slot": {
                    "route_id": "route-115",
                    "service_id": "weekday",
                    "direction_id": "0",
                    "first_stop_id": "bellecour",
                    "last_stop_id": "bellecour-destination",
                    "departure_time_sec": 8 * 3600,
                    "scheduled_duration_sec": 1800,
                },
            },
            "routes": {"route-115": {"route_short_name": "115"}},
            "stops": {
                "irigny": {"stop_name": "Irigny"},
                "bellecour-destination": {"stop_name": "Bellecour"},
            },
            "calendar": [{
                "service_id": "weekday",
                "monday": "1",
                "tuesday": "1",
                "wednesday": "1",
                "thursday": "1",
                "friday": "1",
                "saturday": "0",
                "sunday": "0",
                "start_date": "20261123",
                "end_date": "20261130",
            }],
            "calendar_dates": [{
                "service_id": "weekday",
                "date": "20261124",
                "exception_type": "2",
            }],
        }

        stats, _, _ = aggregate_by_hour(passages, gtfs=gtfs)

        monday_midnight = next(
            stat for stat in stats
            if stat["service_date"] == "2026-11-23" and stat["hour_slot"] == 0
        )
        self.assertEqual(monday_midnight["direction_id"], "Irigny")
        self.assertEqual(monday_midnight["trip_count"], 0)
        self.assertEqual(monday_midnight["observation_count"], 0)
        self.assertEqual(monday_midnight["scheduled_trip_count"], 1)
        self.assertEqual(monday_midnight["status_color"], "indisponible")

        monday_observed = next(
            stat for stat in stats
            if stat["service_date"] == "2026-11-23" and stat["hour_slot"] == 8
        )
        self.assertEqual(monday_observed["trip_count"], 1)
        self.assertEqual(monday_observed["observation_count"], 1)
        self.assertEqual(monday_observed["scheduled_trip_count"], 1)
        self.assertFalse(any(
            stat["service_date"] == "2026-11-24" and stat["hour_slot"] == 0
            for stat in stats
        ))

    def test_fallback_groups_all_observations_of_a_trip_in_one_departure_hour(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-20 08:10:00",
                "delaipassage": "2 min",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-20 09:05:00",
                "delaipassage": "4 min",
            },
        ]

        stats, parsing_stats, journeys = aggregate_by_hour(passages)

        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]["hour_slot"], 8)
        self.assertEqual(stats[0]["trip_count"], 1)
        self.assertEqual(stats[0]["observation_count"], 2)
        self.assertEqual(len(journeys), 1)
        self.assertEqual(
            parsing_stats["replacement_scopes"],
            [{"service_date": "2026-11-20", "line_id": "31"}],
        )

    def test_gtfs_overnight_observations_share_the_service_date_and_departure_hour(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-overnight",
                "id": "start",
                "heurepassage": "2026-11-20 23:30:00",
                "delaipassage": "0 min",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-overnight",
                "id": "end",
                "heurepassage": "2026-11-21 01:00:00",
                "delaipassage": "0 min",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-overnight": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 23 * 3600 + 30 * 60,
                    "arrival_time_sec": 25 * 3600,
                    "scheduled_duration_sec": 90 * 60,
                }
            },
            "trip_departure_hours": {"trip-overnight": 23},
        }

        stats, parsing_stats, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0]["service_date"], "2026-11-20")
        self.assertEqual(stats[0]["hour_slot"], 23)
        self.assertEqual(stats[0]["observation_count"], 2)
        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0]["service_date"], "2026-11-20")
        self.assertEqual(
            parsing_stats["replacement_scopes"],
            [{"service_date": "2026-11-20", "line_id": "31"}],
        )

    def test_hourly_status_uses_duration_delta_not_stop_delay(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "idtarretdestination": "end",
                "heurepassage": "2026-11-20 08:10:00",
                "delaipassage": "10 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 9),
                "last_update_fme": "2026-11-20 08:08:00",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "end",
                "idtarretdestination": "end",
                "heurepassage": "2026-11-20 08:50:00",
                "delaipassage": "10 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 49),
                "last_update_fme": "2026-11-20 08:48:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
            },
            "trip_departure_hours": {"trip-1": 8},
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual(stats[0]["median_delay_sec"], 10 * 60)
        self.assertEqual(journeys[0]["duration_delta_sec"], 0)
        self.assertEqual(stats[0]["median_duration_delta_sec"], 0)
        self.assertEqual(stats[0]["estimated_trip_count"], 1)
        self.assertEqual(stats[0]["status_color"], "vert")
    def test_calculates_effective_duration_from_terminal_delays(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "idtarretdestination": "end",
                "heurepassage": "2026-11-20 08:03:00",
                "delaipassage": "3 min",
                "_snapshot_time": datetime(2026, 11, 20, 6, 59),
                "last_update_fme": "2026-11-20 07:58:00",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "end",
                "idtarretdestination": "end",
                "heurepassage": "2026-11-20 08:48:00",
                "delaipassage": "8 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 39),
                "last_update_fme": "2026-11-20 08:38:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
            }
        }

        journeys = aggregate_trip_journeys(passages, gtfs)

        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0]["vehicle_label"], "trip-1")
        self.assertEqual(journeys[0]["departure_time_sec"], 8 * 3600)
        self.assertEqual(journeys[0]["scheduled_duration_sec"], 40 * 60)
        self.assertEqual(journeys[0]["effective_duration_sec"], 45 * 60)
        self.assertEqual(journeys[0]["duration_delta_sec"], 5 * 60)

    def test_duration_estimate_does_not_infer_delays_from_predicted_passage_times(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-20 08:05:00",
                "delaipassage": "23h34",
                "_snapshot_time": datetime(2026, 11, 20, 7, 4),
                "last_update_fme": "2026-11-20 08:03:00",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-20 08:50:00",
                "delaipassage": "",
                "_snapshot_time": datetime(2026, 11, 20, 7, 49),
                "last_update_fme": "2026-11-20 08:48:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
            }
        }

        journeys = aggregate_trip_journeys(passages, gtfs)

        self.assertIsNone(journeys[0]["effective_duration_sec"])
        self.assertIsNone(journeys[0]["duration_delta_sec"])

    def test_duration_estimate_rejects_stale_terminal_source_updates(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "2 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 0),
                "last_update_fme": "2026-11-20 07:40:00",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-20 08:40:00",
                "delaipassage": "4 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 40),
                "last_update_fme": "2026-11-20 08:39:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
            }
        }

        journeys = aggregate_trip_journeys(passages, gtfs)

        self.assertIsNone(journeys[0]["effective_duration_sec"])

    def test_duration_estimate_requires_capture_and_source_update_timestamps(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "2 min",
                "last_update_fme": "2026-11-20 07:59:00",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "end",
                "heurepassage": "2026-11-20 08:40:00",
                "delaipassage": "4 min",
                "last_update_fme": "2026-11-20 08:39:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
            }
        }

        journeys = aggregate_trip_journeys(passages, gtfs)

        self.assertIsNone(journeys[0]["effective_duration_sec"])

    def test_duration_estimate_never_combines_different_course_ids(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-start",
                "id": "start",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "2 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 0),
                "last_update_fme": "2026-11-20 07:59:00",
            },
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-end",
                "id": "end",
                "heurepassage": "2026-11-20 08:40:00",
                "delaipassage": "4 min",
                "_snapshot_time": datetime(2026, 11, 20, 7, 40),
                "last_update_fme": "2026-11-20 08:39:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                trip_id: {
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
                for trip_id in ("trip-start", "trip-end")
            }
        }

        journeys = aggregate_trip_journeys(passages, gtfs)

        self.assertEqual(len(journeys), 2)
        self.assertTrue(all(journey["effective_duration_sec"] is None for journey in journeys))

    def test_matches_encoded_source_trip_id_to_gtfs_for_stats_and_durations(self):
        source_trip_id = "115_115B-001A_x0040__00401002"
        gtfs_trip_id = "115_115B-001A@_00401002"
        passages = [
            {
                "ligne": "115",
                "direction": "Bellecour A. Poncet",
                "coursetheorique": source_trip_id,
                "id": "39334",
                "idtarretdestination": "50208",
                "heurepassage": "2026-11-24 05:55:00",
                "delaipassage": "1 min",
                "_snapshot_time": datetime(2026, 11, 24, 4, 53),
                "last_update_fme": "2026-11-24 05:52:00",
            },
            {
                "ligne": "115",
                "direction": "Bellecour A. Poncet",
                "coursetheorique": source_trip_id,
                "id": "50208",
                "idtarretdestination": "50208",
                "heurepassage": "2026-11-24 06:31:00",
                "delaipassage": "2 min",
                "_snapshot_time": datetime(2026, 11, 24, 5, 31),
                "last_update_fme": "2026-11-24 06:30:00",
            },
            {
                "ligne": "115",
                "direction": "Bellecour A. Poncet",
                "coursetheorique": source_trip_id,
                "id": "50208",
                "idtarretdestination": "50208",
                "heurepassage": "2026-11-24 06:31:00",
                "delaipassage": "Proche",
                "_snapshot_time": datetime(2026, 11, 24, 5, 33),
            },
        ]
        gtfs = {
            "trip_schedules": {
                gtfs_trip_id: {
                    "first_stop_id": "39334",
                    "last_stop_id": "50208",
                    "departure_time_sec": 5 * 3600 + 55 * 60,
                    "arrival_time_sec": 6 * 3600 + 31 * 60,
                    "scheduled_duration_sec": 36 * 60,
                }
            },
            "trip_departure_hours": {gtfs_trip_id: 5},
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual([(stat["hour_slot"], stat["trip_count"]) for stat in stats], [(5, 1)])
        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0]["scheduled_duration_sec"], 36 * 60)
        self.assertEqual(journeys[0]["effective_duration_sec"], 37 * 60)
        self.assertEqual(journeys[0]["duration_delta_sec"], 60)

    def test_prefers_vehicle_identifier_when_present(self):
        passages = [
            {
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "start",
                "idtarretdestination": "end",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "0 min",
                "vehicle_id": "BUS-17",
                "_snapshot_time": datetime(2026, 11, 20, 7, 59),
            },
        ]

        journeys = aggregate_trip_journeys(passages, None)

        self.assertEqual(journeys[0]["vehicle_label"], "BUS-17")
        self.assertEqual(journeys[0]["trip_id"], "trip-1")
        self.assertIsNone(journeys[0]["effective_duration_sec"])


class SnapshotArchiveTests(unittest.TestCase):
    def _create_archive(self, archive_path: Path, snapshot: dict) -> None:
        content = json.dumps(snapshot).encode("utf-8")
        with tarfile.open(archive_path, "w:gz") as archive:
            member = tarfile.TarInfo("20261120T080000.000000Z.json")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))

    def test_main_aggregates_archive_and_moves_it_after_success(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "2026-11-20.tar.gz"
            self._create_archive(archive_path, {"values": [{
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "stop-1",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "0 min",
            }]})
            output_path = root / "aggregate.json"

            with patch.object(sys, "argv", [
                "aggregate_tcl_passages.py",
                "--data-dir", str(data_dir),
                "--gtfs-dir", str(root / "missing-gtfs"),
                "--output", str(output_path),
            ]), redirect_stdout(io.StringIO()):
                result = main()

            self.assertEqual(result, 0)
            self.assertTrue(output_path.is_file())
            self.assertFalse(archive_path.exists())
            self.assertTrue((data_dir / "processed_archives" / archive_path.name).is_file())
            aggregate = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(aggregate["source_window"]["snapshots_count"], 1)
            self.assertEqual(aggregate["hourly_line_stats"][0]["line_id"], "31")

    def test_main_supports_separate_input_and_output_directories(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_dir = root / "incoming"
            input_dir.mkdir()
            archive_path = input_dir / "2026-11-20.tar.gz"
            self._create_archive(archive_path, {"values": [{
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "stop-1",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "0 min",
            }]})
            output_dir = root / "aggregates"
            output_path = output_dir / "aggregated_tcl_passages.json"

            with patch.object(sys, "argv", [
                "aggregate_tcl_passages.py",
                "--input-dir", str(input_dir),
                "--output-dir", str(output_dir),
                "--gtfs-dir", str(root / "missing-gtfs"),
            ]), redirect_stdout(io.StringIO()):
                result = main()

            self.assertEqual(result, 0)
            self.assertTrue(output_path.is_file())
            self.assertFalse(archive_path.exists())
            self.assertTrue((input_dir / "processed_archives" / archive_path.name).is_file())

    def test_failed_aggregation_leaves_archive_in_place(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "2026-11-20.tar.gz"
            self._create_archive(archive_path, {"values": []})

            with patch.object(sys, "argv", [
                "aggregate_tcl_passages.py",
                "--data-dir", str(data_dir),
                "--gtfs-dir", str(root / "missing-gtfs"),
                "--output", str(root / "aggregate.json"),
            ]), redirect_stdout(io.StringIO()):
                result = main()

            self.assertEqual(result, 1)
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())

    def test_line_filtered_aggregation_keeps_complete_source_archive(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "2026-11-20.tar.gz"
            self._create_archive(archive_path, {"values": [{
                "ligne": "31",
                "direction": "Vieux Lyon",
                "coursetheorique": "trip-1",
                "id": "stop-1",
                "heurepassage": "2026-11-20 08:00:00",
                "delaipassage": "0 min",
            }]})

            with patch.object(sys, "argv", [
                "aggregate_tcl_passages.py",
                "--data-dir", str(data_dir),
                "--line", "31",
                "--gtfs-dir", str(root / "missing-gtfs"),
                "--output", str(root / "aggregate.json"),
            ]), redirect_stdout(io.StringIO()):
                result = main()

            self.assertEqual(result, 0)
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())

    def test_date_range_filters_snapshots_and_keeps_source_archive(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            (data_dir / "20261121T080000.000000Z.json").write_text(
                json.dumps({"values": [{
                    "ligne": "31",
                    "direction": "Vieux Lyon",
                    "coursetheorique": "other-trip",
                    "id": "other-stop",
                    "heurepassage": "2026-11-21 08:00:00",
                    "delaipassage": "0 min",
                }]}),
                encoding="utf-8",
            )
            archive_path = data_dir / "snapshots.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                for name, service_date, trip_id in (
                    ("20261120T080000.000000Z.json", "2026-11-20", "selected-trip"),
                    ("20261121T080000.000000Z.json", "2026-11-21", "other-trip"),
                ):
                    content = json.dumps({"values": [{
                        "ligne": "31",
                        "direction": "Vieux Lyon",
                        "coursetheorique": trip_id,
                        "id": "stop-1",
                        "heurepassage": f"{service_date} 08:00:00",
                        "delaipassage": "0 min",
                    }]}).encode("utf-8")
                    member = tarfile.TarInfo(name)
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            output_path = root / "aggregate.json"
            with patch.object(sys, "argv", [
                "aggregate_tcl_passages.py",
                "--data-dir", str(data_dir),
                "--date-from", "2026-11-20",
                "--date-to", "2026-11-20",
                "--gtfs-dir", str(root / "missing-gtfs"),
                "--output", str(output_path),
            ]), redirect_stdout(io.StringIO()):
                result = main()

            self.assertEqual(result, 0)
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())
            aggregate = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(aggregate["source_window"]["snapshots_count"], 1)
            self.assertFalse(aggregate["source_window"]["is_complete_aggregation"])
            self.assertEqual(
                aggregate["source_window"]["service_dates"], ["2026-11-20"]
            )

    def test_archive_move_does_not_overwrite_existing_archive(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source_dir = root / "incoming"
            destination_dir = root / "processed_archives"
            source_dir.mkdir()
            destination_dir.mkdir()
            source = source_dir / "2026-11-20.tar.gz"
            existing = destination_dir / source.name
            source.write_bytes(b"new archive")
            existing.write_bytes(b"previous archive")

            moved = move_processed_archives([source], destination_dir)

            self.assertEqual(moved, [destination_dir / "2026-11-20.1.tar.gz"])
            self.assertFalse(source.exists())
            self.assertEqual(existing.read_bytes(), b"previous archive")
            self.assertEqual(moved[0].read_bytes(), b"new archive")


if __name__ == "__main__":
    unittest.main()