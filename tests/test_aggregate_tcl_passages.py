import io
import json
import sys
import tarfile
import tempfile
import unittest
from array import array
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.aggregate_tcl_passages import main
from scripts.alerts_loader import alert_key
from scripts.aggregation.hourly import (
    aggregate_by_hour,
    annotate_stats_with_alerts,
    status_color_for_duration_delta,
)
from scripts.aggregation.journeys import (
    aggregate_trip_journeys,
)
from scripts.aggregation.pipeline import aggregate_and_import_by_service_date
from scripts.aggregation.reporting import (
    display_results,
    display_service_date_summary,
)
from scripts.aggregation.service_dates import (
    latest_gtfs_service_time,
    normalize_gtfs_trip_id,
    service_date_close_time,
    service_date_for_passage,
)
from scripts.aggregation.sources import (
    capture_window_for_service_dates,
    iter_snapshot_documents,
    iter_snapshots,
)
from scripts.aggregation.store import (
    deduplicate_passages,
    deduplicate_passages_on_disk,
)



# Isolation (AGENTS.md) : main() ne doit lire ni le vrai .env ni
# /etc/tcl-collect/credentials, sinon il télécharge le GTFS et les alertes depuis
# l'API réelle (tests dépendants du réseau, intermittents).
_ENV_ISOLATION = [
    patch("scripts.aggregate_tcl_passages.load_env_files", lambda *args, **kwargs: []),
    patch.dict("os.environ", {
        "GRANDLYON_API_USERNAME": "", "GRANDLYON_API_PASSWORD": "",
        "TCL_DATA_DIR": "", "COLLECTION_PAUSE_UNTIL": "",
    }),
    # Écritures faites après l'import (heure du calcul, offre prévue) : jamais vers une vraie base.
    patch("scripts.import_to_db.record_service_date_imports"),
    patch("scripts.import_to_db.import_planned_offer"),
]


def setUpModule():
    for isolation in _ENV_ISOLATION:
        isolation.start()


def tearDownModule():
    for isolation in reversed(_ENV_ISOLATION):
        isolation.stop()

class ResultDisplayTests(unittest.TestCase):
    def test_summary_reports_full_journey_duration_metrics(self):
        output = io.StringIO()
        with redirect_stdout(output):
            display_results([{
                "service_date": "2026-11-24",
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
        self.assertIn("Date de service 2026-11-24", report)
        self.assertIn("Écart durée", report)
        self.assertIn("Courses estimées/observées", report)
        self.assertIn("−1,0 min", report)
        self.assertIn("2/3", report)
        self.assertNotIn("P90", report)
        self.assertNotIn("à l'heure", report)

    def test_daily_summary_is_by_service_date_and_only_details_diagnostic_slots(self):
        stats = [
            {
                "line_id": "31", "direction_id": "Centre", "hour_slot": 8,
                "trip_count": 2, "estimated_trip_count": 2,
                "scheduled_trip_count": 2, "median_duration_delta_sec": 60,
                "status_color": "vert",
            },
            {
                "line_id": "31", "direction_id": "Centre", "hour_slot": 9,
                "trip_count": 2, "estimated_trip_count": 1,
                "scheduled_trip_count": 2, "median_duration_delta_sec": 300,
                "status_color": "orange",
            },
            {
                "line_id": "31", "direction_id": "Centre", "hour_slot": 10,
                "trip_count": 1, "estimated_trip_count": 1,
                "scheduled_trip_count": 1, "median_duration_delta_sec": 1200,
                "status_color": "rouge",
            },
            {
                "line_id": "31", "direction_id": "Centre", "hour_slot": 0,
                "trip_count": 0, "estimated_trip_count": 0,
                "scheduled_trip_count": 3, "median_duration_delta_sec": None,
                "status_color": "indisponible",
            },
        ]
        journeys = [
            {"line_id": "31", "duration_delta_sec": delta}
            for delta in (60, 300, 1200, 0)
        ]

        output = io.StringIO()
        with redirect_stdout(output):
            display_service_date_summary("2026-11-24", stats, journeys)

        report = output.getvalue()
        self.assertIn("Date de service 2026-11-24", report)
        self.assertIn("4/5", report)
        self.assertIn("+3,0 min", report)
        self.assertIn("00h", report)
        self.assertIn("09h", report)
        self.assertIn("10h", report)
        self.assertNotIn("08h", report)

        verbose_output = io.StringIO()
        with redirect_stdout(verbose_output):
            display_service_date_summary("2026-11-24", stats, journeys, verbose=True)
        self.assertIn("Détail horaire", verbose_output.getvalue())
        self.assertIn("08h", verbose_output.getvalue())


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

    def test_snapshot_documents_merge_json_and_archive_in_capture_order(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            archive_path = data_dir / "snapshots.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                for timestamp in ("20261120T080000.000000Z", "20261120T100000.000000Z"):
                    content = json.dumps({"values": [{"id": timestamp}]}).encode("utf-8")
                    member = tarfile.TarInfo(f"{timestamp}.json")
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            json_path = data_dir / "20261120T090000.000000Z.json"
            json_path.write_text(json.dumps({"values": [{"id": "json"}]}), encoding="utf-8")

            snapshots = list(iter_snapshot_documents(data_dir))

        self.assertEqual(
            [passages[0]["id"] for _, _, _, passages in snapshots],
            ["20261120T080000.000000Z", "json", "20261120T100000.000000Z"],
        )

    def test_snapshot_documents_skip_daily_archives_outside_the_capture_window(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            # Contenu invalide : l'archive ne doit même pas être ouverte.
            (data_dir / "2026-11-10.tar.gz").write_bytes(b"not a tar archive")
            with tarfile.open(data_dir / "2026-11-20.tar.gz", "w:gz") as archive:
                content = json.dumps({"values": [{"id": "kept"}]}).encode("utf-8")
                member = tarfile.TarInfo("20261120T080000.000000Z.json")
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))

            snapshots = list(
                iter_snapshot_documents(data_dir, date(2026, 11, 19), date(2026, 11, 22))
            )

        self.assertEqual([passages[0]["id"] for _, _, _, passages in snapshots], ["kept"])

    def test_empty_or_truncated_captures_are_skipped_with_a_warning(self):
        # 02/12/2026 : capture de 07:52 UTC vide après un arrêt brutal du serveur.
        passage = {"ligne": "115", "coursetheorique": "115_115B-001A_x0040__00701012", "id": 39334,
                   "heurepassage": "2026-12-02 08:55:00", "type": "E", "delaipassage": "3 min"}
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            (data_dir / "20261202T075021.100000Z.json").write_text(
                json.dumps({"values": [passage]}), encoding="utf-8")
            (data_dir / "20261202T075221.620986Z.json").write_bytes(b"")
            with tarfile.open(data_dir / "2026-12-01.tar.xz", "w:xz") as archive:
                for name, content in (
                    ("20261201T230000.000000Z.json", b'{"values": [{"id": 1'),  # tronqué
                    ("20261201T230200.000000Z.json", json.dumps({"values": [passage]}).encode()),
                ):
                    member = tarfile.TarInfo(name)
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            warnings = io.StringIO()
            with redirect_stderr(warnings):
                snapshots = list(iter_snapshot_documents(data_dir))

        self.assertEqual(
            [snapshot_time.strftime("%H%M") for snapshot_time, *_ in snapshots], ["2302", "0750"]
        )
        self.assertIn("20261202T075221.620986Z.json", warnings.getvalue())
        self.assertIn("20261201T230000.000000Z.json", warnings.getvalue())

    def test_gtfs_folder_inside_the_data_dir_is_not_read_as_captures(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            (data_dir / "20261202T080000.000000Z.json").write_text(
                json.dumps({"values": [{"id": "capture"}]}), encoding="utf-8")
            versions = data_dir / "gtfs" / "versions"
            versions.mkdir(parents=True)
            (versions / "GTFS_TCL-20261201-e1f67d21d4f7.json").write_text(
                json.dumps({"sha256": "e1f67d21d4f7", "first_seen": "2026-12-01"}), encoding="utf-8")
            (versions / "GTFS_TCL-20261201-e1f67d21d4f7.zip").write_bytes(b"PK")

            snapshots = list(iter_snapshot_documents(data_dir))

        self.assertEqual([passages for *_, passages in snapshots], [[{"id": "capture"}]])

    def test_capture_window_covers_the_day_before_and_the_day_after(self):
        self.assertEqual(
            capture_window_for_service_dates(date(2026, 11, 20), date(2026, 11, 21)),
            (date(2026, 11, 19), date(2026, 11, 22)),
        )
        self.assertEqual(capture_window_for_service_dates(None, None), (None, None))

    def test_capture_window_reaches_the_close_of_the_last_course(self):
        # Dernière course du GTFS TCL : 24:46 ; marge de fermeture par défaut 2 h 10.
        # Hiver (UTC+1) et été (UTC+2) : la date se clôt avant la fin de D+1 (UTC).
        for service_date in (date(2026, 12, 8), date(2026, 7, 8)):
            _, capture_to = capture_window_for_service_dates(service_date, service_date)
            close = service_date_close_time(
                service_date.isoformat(), 24 * 3600 + 46 * 60, timedelta(hours=2, minutes=10)
            )
            self.assertLess(
                close.astimezone(timezone.utc).replace(tzinfo=None),
                datetime.combine(capture_to + timedelta(days=1), datetime.min.time()),
            )

    def test_snapshot_documents_ignore_timestamped_alert_archives(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            snapshot_path = data_dir / "20261120T080000.000000Z.json"
            snapshot_path.write_text(
                json.dumps({"values": [{"id": "snapshot"}]}),
                encoding="utf-8",
            )
            alerts_dir = data_dir / "alerts_archive"
            alerts_dir.mkdir()
            alert_path = alerts_dir / "20261120T090000.000000Z.json"
            alert_path.write_text(json.dumps([{"n": "alert-1"}]), encoding="utf-8")

            snapshots = list(iter_snapshot_documents(data_dir))

        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0][3], [{"id": "snapshot"}])

    def test_daily_import_flushes_gtfs_service_dates_and_keeps_latest_observation(self):
        overnight_schedule = {  # départ 23:00 le 20, arrivée 00:00 le 21
            "route_id": "route-31",
            "departure_time_sec": 23 * 3600,
            "arrival_time_sec": 24 * 3600,
            "scheduled_duration_sec": 3600,
            "first_stop_id": "start",
            "last_stop_id": "end",
        }
        day_schedule = {
            "route_id": "route-31",
            "departure_time_sec": 8 * 3600,
            "arrival_time_sec": 9 * 3600,
            "scheduled_duration_sec": 3600,
            "first_stop_id": "start",
            "last_stop_id": "end",
        }
        gtfs = {
            "trip_schedules": {"night-trip": overnight_schedule, "day-trip": day_schedule},
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {},
            "calendar": [],
            "calendar_dates": [],
        }

        def passage(trip_id, time, delay, source_update):
            return {
                "ligne": "31",
                "direction": "Irigny",
                "coursetheorique": trip_id,
                "id": "start",
                "heurepassage": time,
                "delaipassage": delay,
                "type": "E",
                "last_update_fme": source_update,
            }

        snapshots = [
            (
                datetime(2026, 11, 20, 21, 55, tzinfo=timezone.utc),
                "first",
                [passage("night-trip", "2026-11-20 23:02:00", "7 min", "2026-11-20 22:55:00")],
            ),
            (
                datetime(2026, 11, 20, 22, 3, tzinfo=timezone.utc),
                "last-night-update",
                [passage("night-trip", "2026-11-20 23:04:00", "1 min", "2026-11-20 23:03:00")],
            ),
            (
                datetime(2026, 11, 21, 2, 0, tzinfo=timezone.utc),
                "day-service",
                [passage("day-trip", "2026-11-21 08:05:00", "1 min", "2026-11-21 03:00:00")],
            ),
        ]
        imported = []

        with tempfile.TemporaryDirectory() as temporary_directory:
            tracks_requested, shapes_requested = [], []
            result = aggregate_and_import_by_service_date(
                snapshots,
                gtfs,
                Path(temporary_directory),
                lambda stats, alerts, journeys, scopes: imported.append(
                    (stats, alerts, journeys, scopes)
                ),
                close_buffer=timedelta(minutes=10),
                # Une course inconnue du GTFS : des positions, sans mesure.
                vehicle_tracks_for=lambda service_day: tracks_requested.append(service_day) or {"inconnue": array("d")},
                shapes_for=lambda service_day: shapes_requested.append(service_day) or {},
            )
            self.assertEqual(list(Path(temporary_directory).iterdir()), [])
            # Positions des véhicules lues une fois par date de service importée (V2), tracés
            # en vigueur aussi (écarts au tracé officiel).
            self.assertEqual(tracks_requested, [date(2026, 11, 20), date(2026, 11, 21)])
            self.assertEqual(shapes_requested, tracks_requested)

        self.assertEqual(result["service_dates"], ["2026-11-20", "2026-11-21"])
        self.assertEqual(len(imported), 2)
        night_stats = imported[0][0]
        self.assertEqual({stat["service_date"] for stat in night_stats}, {"2026-11-20"})
        self.assertEqual(night_stats[0]["median_delay_sec"], 4 * 60)
        self.assertEqual(imported[0][3], [(date(2026, 11, 20), "31")])
        self.assertEqual({stat["service_date"] for stat in imported[1][0]}, {"2026-11-21"})

    def test_daily_import_can_select_one_gtfs_service_date(self):
        gtfs = {
            "trip_schedules": {
                "night-trip": {  # départ 22:30 le 20
                    "route_id": "route-31",
                    "departure_time_sec": 22 * 3600 + 30 * 60,
                    "arrival_time_sec": 23 * 3600 + 30 * 60,
                    "scheduled_duration_sec": 3600,
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                },
                "day-trip": {
                    "route_id": "route-31",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 9 * 3600,
                    "scheduled_duration_sec": 3600,
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                },
            },
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {},
            "calendar": [],
            "calendar_dates": [],
        }

        def passage(trip_id, time):
            return {
                "ligne": "31",
                "direction": "Irigny",
                "coursetheorique": trip_id,
                "id": "start",
                "heurepassage": time,
                "delaipassage": "2 min",
            }

        snapshots = [
            (
                datetime(2026, 11, 20, 20, 0, tzinfo=timezone.utc),
                "night-service",
                [passage("night-trip", "2026-11-20 22:35:00")],
            ),
            (
                datetime(2026, 11, 21, 2, 0, tzinfo=timezone.utc),
                "next-service-date",
                [passage("day-trip", "2026-11-21 08:05:00")],
            ),
        ]
        imported = []

        with tempfile.TemporaryDirectory() as temporary_directory:
            result = aggregate_and_import_by_service_date(
                snapshots,
                gtfs,
                Path(temporary_directory),
                lambda stats, alerts, journeys, scopes, **kwargs: imported.append(
                    (stats, alerts, journeys, scopes, kwargs)
                ),
                close_buffer=timedelta(minutes=10),
                service_date_filter=date(2026, 11, 20),
            )

        self.assertEqual(result["service_dates"], ["2026-11-20"])
        self.assertEqual(len(imported), 1)
        self.assertEqual(
            {stat["service_date"] for stat in imported[0][0]},
            {"2026-11-20"},
        )
        self.assertEqual(imported[0][3], [(date(2026, 11, 20), "31")])
        self.assertTrue(imported[0][4]["replace_full_service_date"])

    def test_daily_import_sets_aside_data_for_a_service_date_after_it_was_flushed(self):
        gtfs = {
            "trip_schedules": {
                "night-trip": {
                    "route_id": "route-31",
                    "departure_time_sec": 25 * 3600,
                    "arrival_time_sec": 26 * 3600,
                    "scheduled_duration_sec": 3600,
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                }
            },
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {},
            "calendar": [],
            "calendar_dates": [],
        }
        passage = {
            "ligne": "31",
            "direction": "Irigny",
            "coursetheorique": "night-trip",
            "id": "start",
            "heurepassage": "2026-11-21 01:05:00",
            "delaipassage": "2 min",
        }
        snapshots = [
            (datetime(2026, 11, 21, 1, 15, tzinfo=timezone.utc), "first", [passage]),
            (datetime(2026, 11, 21, 1, 16, tzinfo=timezone.utc), "late", [passage]),
        ]
        imported = []

        snapshots.append((datetime(2026, 11, 21, 1, 18, tzinfo=timezone.utc), "late-again", [passage]))

        with tempfile.TemporaryDirectory() as temporary_directory:
            with redirect_stdout(io.StringIO()) as output:
                result = aggregate_and_import_by_service_date(
                    snapshots,
                    gtfs,
                    Path(temporary_directory),
                    lambda *batch: imported.append(batch),
                    close_buffer=timedelta(minutes=10),
                )

        # La date est importée une fois ; le passage tardif est écarté sans arrêter l'import
        # (09-10/12/2026 : un seul passage anormal a bloqué l'import deux jours de suite).
        self.assertEqual(len(imported), 1)
        self.assertEqual(result["service_dates"], ["2026-11-21"])
        self.assertEqual(result["late_observations"], [{
            "service_date": "2026-11-21",
            "line_id": "31",
            "trip_id": "night-trip",
            "stop_id": "start",
            "heurepassage": "2026-11-21 01:05:00",
            "type": "",
            "first_capture": "2026-11-21T02:16+01:00",
            "captures": 2,
        }])
        self.assertEqual(output.getvalue().count("capturé après l'import de cette date, écarté"), 1)

    def test_capture_gaps_are_persisted_with_each_imported_date_before_a_later_failure(self):
        gtfs = {
            "trip_schedules": {
                "night-trip": {
                    "route_id": "route-31", "departure_time_sec": 23 * 3600, "arrival_time_sec": 24 * 3600,
                    "scheduled_duration_sec": 3600, "first_stop_id": "start", "last_stop_id": "end",
                },
                "day-trip": {
                    "route_id": "route-31", "departure_time_sec": 8 * 3600, "arrival_time_sec": 9 * 3600,
                    "scheduled_duration_sec": 3600, "first_stop_id": "start", "last_stop_id": "end",
                },
            },
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {}, "calendar": [], "calendar_dates": [],
        }

        def passage(trip_id, time, source_update):
            return {
                "ligne": "31", "direction": "Irigny", "coursetheorique": trip_id, "id": "start",
                "heurepassage": time, "delaipassage": "2 min", "type": "E", "last_update_fme": source_update,
            }

        snapshots = [
            (datetime(2026, 11, 20, 21, 55, tzinfo=timezone.utc), "first",
             [passage("night-trip", "2026-11-20 23:02:00", "2026-11-20 22:55:00")]),
            # Coupure de 8 min (serveur arrêté), puis reprise.
            (datetime(2026, 11, 20, 22, 3, tzinfo=timezone.utc), "resumed",
             [passage("night-trip", "2026-11-20 23:04:00", "2026-11-20 23:03:00")]),
            (datetime(2026, 11, 21, 2, 0, tzinfo=timezone.utc), "day-service",
             [passage("day-trip", "2026-11-21 08:05:00", "2026-11-21 03:00:00")]),
        ]
        persisted = []

        def import_batch(stats, *_):
            if stats[0]["service_date"] == "2026-11-21":
                raise RuntimeError("PostgreSQL import failed")

        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaises(RuntimeError):
                aggregate_and_import_by_service_date(
                    snapshots, gtfs, Path(temporary_directory), import_batch,
                    close_buffer=timedelta(minutes=10),
                    gap_threshold=timedelta(minutes=5),
                    import_gaps=persisted.extend,
                )

        # Le 20/11 a été importé : ses coupures sont enregistrées malgré l'échec du 21/11.
        # Les deux coupures (21:55 → 22:03, puis 22:03 → début de la pause) se touchent :
        # elles forment un seul incident.
        self.assertIn(
            (datetime(2026, 11, 20, 21, 55, tzinfo=timezone.utc), datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)),
            [(gap["gap_start_at"], gap["gap_end_at"]) for gap in persisted],
        )

    def test_daily_import_reports_and_persists_capture_gaps_after_all_batches(self):
        imported_gaps = []
        snapshots = [
            (datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc), "first", []),
            (datetime(2026, 11, 28, 12, 12, tzinfo=timezone.utc), "resumed", []),
        ]

        with tempfile.TemporaryDirectory() as temporary_directory:
            result = aggregate_and_import_by_service_date(
                snapshots,
                {"trip_schedules": {}},
                Path(temporary_directory),
                lambda *_: None,
                gap_threshold=timedelta(minutes=5),
                import_gaps=imported_gaps.extend,
            )

        self.assertEqual(len(result["collection_gaps"]), 1)
        self.assertEqual(imported_gaps, result["collection_gaps"])
        self.assertEqual(imported_gaps[0]["duration_seconds"], 720)
        self.assertEqual(imported_gaps[0]["gap_start_at"], snapshots[0][0])
        self.assertEqual(imported_gaps[0]["gap_end_at"], snapshots[1][0])


    def test_journey_duration_uses_estimated_departure_time(self):
        passages = [
            {
                "ligne": "115",
                "direction": "Irigny Hauts de Selettes",
                "coursetheorique": "trip-1",
                "id": "start",
                "heurepassage": "2026-11-24 06:04:00",
                "delaipassage": "9 min",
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
                "heurepassage": "2026-11-24 06:42:00",
                "delaipassage": "5 min",
                "_snapshot_time": datetime(2026, 11, 24, 5, 37),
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
    def test_alert_matching_uses_the_service_date_and_hour(self):
        stats = [{
            "service_date": "2026-11-28",
            "line_id": "TB11",
            "hour_slot": 1,
            "has_alert": False,
            "alert_label": "",
        }]

        with patch("scripts.aggregation.hourly.check_alert_overlap", return_value=[]) as check:
            annotate_stats_with_alerts(stats, [])

        self.assertEqual(check.call_args.args[1:4], ("2026-11-28", "TB11", 1))

    def test_alert_label_keeps_distinct_alerts_sharing_a_rank_n(self):
        # `n` est le rang de l'alerte dans la réponse : deux alertes de la 115 relevées à
        # des heures différentes peuvent avoir le même `n` (relevés du 02/12/2026).
        common = {
            "n": 167, "ligne_cli": "115", "ligne_com": "115", "typeobjet": "line",
            "listeobjet": "115", "fin": "2027-02-16 01:30:00", "typeseverite": "SIGNIFICANT_DELAYS",
        }
        alerts = [
            {**common, "titre": "Déviée deux sens -", "debut": "2026-11-16 04:30:00"},
            {**common, "titre": "Arrêt La Saulaie reporté -", "debut": "2026-11-16 18:33:00"},
        ]
        stats = [{
            "service_date": "2026-12-02", "line_id": "115", "hour_slot": 8,
            "has_alert": False, "alert_label": "",
        }]

        annotate_stats_with_alerts(stats, alerts)

        self.assertTrue(stats[0]["has_alert"])
        self.assertEqual(stats[0]["alert_label"], "Déviée deux sens -, Arrêt La Saulaie reporté -")

    def test_service_date_is_the_civil_date_of_the_scheduled_departure(self):
        self.assertEqual(
            service_date_for_passage(datetime(2026, 11, 27, 23, 50), 23 * 3600 + 50 * 60),
            "2026-11-27",
        )
        self.assertEqual(
            service_date_for_passage(datetime(2026, 11, 28, 0, 30), 30 * 60),
            "2026-11-28",
        )
        # Horaire GTFS 25:00 du calendrier du 27 : départ le 28 à 01:00.
        self.assertEqual(
            service_date_for_passage(datetime(2026, 11, 28, 1, 5), 25 * 3600),
            "2026-11-28",
        )

    def test_last_departure_of_the_day_keeps_it_open_after_midnight(self):
        gtfs = {
            "trip_schedules": {
                # Départ 23:40 le 27, arrivée 00:25 le 28.
                "late-evening": {"service_id": "friday", "departure_time_sec": 23 * 3600 + 40 * 60,
                                 "arrival_time_sec": 24 * 3600 + 25 * 60},
                # Horaire GTFS 25:00 du calendrier du 27 : appartient au 28.
                "night": {"service_id": "friday", "departure_time_sec": 25 * 3600,
                          "arrival_time_sec": 25 * 3600 + 30 * 60},
            },
            "calendar": [],
            "calendar_dates": [{"service_id": "friday", "date": "20261127", "exception_type": "1"}],
        }

        latest_arrival = latest_gtfs_service_time(gtfs, "2026-11-27")
        close_time = service_date_close_time("2026-11-27", latest_arrival, timedelta())

        self.assertEqual(latest_arrival, 24 * 3600 + 25 * 60)
        self.assertEqual(close_time, datetime(2026, 11, 28, 0, 25, tzinfo=close_time.tzinfo))
        self.assertEqual(latest_gtfs_service_time(gtfs, "2026-11-28"), 3600 + 30 * 60)

    def test_night_departures_belong_to_their_civil_departure_date(self):
        passages = [
            {
                "ligne": "TB11",
                "direction": "Terminus",
                "coursetheorique": "tb11-night-trip",
                "id": "start",
                "heurepassage": "2026-11-28 01:05:00",
                "delaipassage": "Proche",
            },
            {
                "ligne": "TB11",
                "direction": "Terminus",
                "coursetheorique": "tb11-night-trip",
                "id": "end",
                "heurepassage": "2026-11-28 01:35:00",
                "delaipassage": "2 min",
                "type": "E",
                "_snapshot_time": datetime(2026, 11, 28, 0, 33, tzinfo=timezone.utc),
                "last_update_fme": "2026-11-28 01:33:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                "tb11-night-trip": {
                    "trip_id": "tb11-night-trip",
                    "route_id": "route-tb11",
                    "service_id": "saturday",
                    "direction_id": "0",
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": 3600,
                    "arrival_time_sec": 5400,
                    "scheduled_duration_sec": 1800,
                }
            },
            "routes": {"route-tb11": {"route_short_name": "TB11"}},
            "stops": {"end": {"stop_name": "Terminus"}},
            "calendar": [],
            "calendar_dates": [{
                "service_id": "saturday",
                "date": "20261128",
                "exception_type": "1",
            }],
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual(len(stats), 1)
        self.assertEqual(
            (stats[0]["service_date"], stats[0]["hour_slot"], stats[0]["scheduled_trip_count"]),
            ("2026-11-28", 1, 1),
        )
        self.assertEqual(journeys[0]["service_date"], "2026-11-28")
        self.assertEqual(journeys[0]["departure_time_sec"], 3600)
        self.assertEqual(journeys[0]["end_delay_sec"], 300)

    def test_midnight_departure_remains_an_observed_service_hour(self):
        passages = [{
            "ligne": "115",
            "direction": "Irigny Hauts de Selettes",
            "coursetheorique": "midnight-trip",
            "id": "bellecour",
            "heurepassage": "2026-11-28 00:01:00",
            "delaipassage": "Proche",
        }]
        gtfs = {
            "trip_schedules": {
                "midnight-trip": {
                    "trip_id": "midnight-trip",
                    "route_id": "route-115",
                    "service_id": "saturday",
                    "direction_id": "0",
                    "first_stop_id": "bellecour",
                    "last_stop_id": "irigny",
                    "departure_time_sec": 0,
                    "arrival_time_sec": 30 * 60,
                    "scheduled_duration_sec": 30 * 60,
                }
            },
            "routes": {"route-115": {"route_short_name": "115"}},
            "stops": {"irigny": {"stop_name": "Irigny Hauts de Selettes"}},
            "calendar": [{
                "service_id": "saturday",
                "monday": "0",
                "tuesday": "0",
                "wednesday": "0",
                "thursday": "0",
                "friday": "0",
                "saturday": "1",
                "sunday": "0",
                "start_date": "20261128",
                "end_date": "20261128",
            }],
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual(len(stats), 1)
        self.assertEqual(
            (stats[0]["service_date"], stats[0]["hour_slot"], stats[0]["trip_count"]),
            ("2026-11-28", 0, 1),
        )
        self.assertEqual(stats[0]["scheduled_trip_count"], 1)
        self.assertEqual(len(journeys), 1)
        self.assertTrue(journeys[0]["is_observed"])
        self.assertEqual(journeys[0]["departure_time_sec"], 0)
        self.assertEqual(journeys[0]["service_date"], "2026-11-28")

    def test_suspect_journeys_are_excluded_from_slot_statistics(self):
        def estimate(trip_id, stop_id, announced, observed):
            observed_at = datetime.strptime(f"2026-12-01 {observed}", "%Y-%m-%d %H:%M")
            return {
                "ligne": "31", "direction": "Gare de Vaise-G.Collomb", "coursetheorique": trip_id,
                "id": stop_id, "heurepassage": f"2026-12-01 {announced}:00", "type": "E",
                "delaipassage": "1 min",
                "_snapshot_time": (observed_at - timedelta(hours=1)).replace(tzinfo=timezone.utc),
                "last_update_fme": observed_at.strftime("%Y-%m-%d %H:%M:00"),
            }

        passages = [
            # Course normale de 17:30 : +2 min au départ, +4 min à l'arrivée.
            estimate("31_31B-024AT_00301023", "528", "17:32", "17:31"),
            estimate("31_31B-024AT_00301023", "1953", "17:53", "17:52"),
            # Course de 17:38 annoncée à 16:07 (identifiant d'une autre course).
            estimate("31_31B-024AT_00702008", "528", "16:07", "16:06"),
            estimate("31_31B-024AT_00702008", "1953", "16:25", "16:24"),
        ]
        gtfs = {
            "trip_schedules": {
                trip_id: {
                    "trip_id": trip_id, "route_id": "31", "service_id": "31B-024AT-31B",
                    "direction_id": "1", "first_stop_id": "528", "last_stop_id": "1953",
                    "departure_time_sec": departure, "arrival_time_sec": departure + 19 * 60,
                    "scheduled_duration_sec": 19 * 60,
                }
                for trip_id, departure in (
                    ("31_31B-024AT_00301023", 17 * 3600 + 30 * 60),
                    ("31_31B-024AT_00702008", 17 * 3600 + 38 * 60),
                )
            },
            "routes": {"31": {"route_short_name": "31"}},
            "stops": {"1953": {"stop_name": "Gare de Vaise-G.Collomb"}},
            "calendar": [{
                "service_id": "31B-024AT-31B", "monday": "1", "tuesday": "1", "wednesday": "1",
                "thursday": "1", "friday": "1", "saturday": "0", "sunday": "0",
                "start_date": "20261130", "end_date": "20261224",
            }],
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        by_trip = {journey["trip_id"]: journey for journey in journeys}
        self.assertTrue(by_trip["31_31B-024AT_00702008"]["is_suspect"])
        self.assertEqual(by_trip["31_31B-024AT_00702008"]["start_delay_sec"], -91 * 60)
        self.assertFalse(by_trip["31_31B-024AT_00301023"]["is_suspect"])
        slot = next(stat for stat in stats if stat["hour_slot"] == 17)
        self.assertEqual(slot["estimated_trip_count"], 1)
        self.assertEqual(slot["median_duration_delta_sec"], 2 * 60)
        self.assertEqual(slot["median_delay_sec"], 2 * 60)

    def test_scheduled_journeys_include_observed_and_unobserved_departures(self):
        passages = [
            {
                "ligne": "115",
                "direction": "Gare Part-Dieu V.Merle",
                "coursetheorique": "observed-trip",
                "id": "start",
                "heurepassage": "2026-11-28 16:05:00",
                "delaipassage": "1 min",
                "_snapshot_time": datetime(2026, 11, 28, 15, 5, tzinfo=timezone.utc),
                "last_update_fme": "2026-11-28 16:04:00",
            },
            {
                "ligne": "115",
                "direction": "Gare Part-Dieu V.Merle",
                "coursetheorique": "observed-trip",
                "id": "end",
                "heurepassage": "2026-11-28 16:38:00",
                "delaipassage": "3 min",
                "_snapshot_time": datetime(2026, 11, 28, 15, 35, tzinfo=timezone.utc),
                "last_update_fme": "2026-11-28 16:34:00",
            },
        ]
        gtfs = {
            "trip_schedules": {
                trip_id: {
                    "trip_id": trip_id,
                    "route_id": "route-115",
                    "service_id": "saturday",
                    "direction_id": "0",
                    "first_stop_id": "start",
                    "last_stop_id": "end",
                    "departure_time_sec": departure_time,
                    "arrival_time_sec": departure_time + 30 * 60,
                    "scheduled_duration_sec": 30 * 60,
                }
                for trip_id, departure_time in (
                    ("observed-trip", 16 * 3600 + 5 * 60),
                    ("unobserved-trip", 16 * 3600 + 35 * 60),
                )
            },
            "routes": {"route-115": {"route_short_name": "115"}},
            "stops": {"end": {"stop_name": "Gare Part-Dieu V.Merle"}},
            "calendar": [{
                "service_id": "saturday",
                "monday": "0",
                "tuesday": "0",
                "wednesday": "0",
                "thursday": "0",
                "friday": "0",
                "saturday": "1",
                "sunday": "0",
                "start_date": "20261128",
                "end_date": "20261128",
            }],
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual(stats[0]["scheduled_trip_count"], 2)
        self.assertEqual(stats[0]["trip_count"], 1)
        self.assertEqual(len(journeys), 2)
        by_trip_id = {journey["trip_id"]: journey for journey in journeys}
        self.assertTrue(by_trip_id["observed-trip"]["is_observed"])
        self.assertEqual(by_trip_id["observed-trip"]["end_delay_sec"], 3 * 60)
        self.assertEqual(by_trip_id["observed-trip"]["end_delay_stop_id"], "end")
        self.assertIsNone(by_trip_id["unobserved-trip"]["end_delay_stop_id"])
        self.assertFalse(by_trip_id["unobserved-trip"]["is_observed"])
        self.assertEqual(by_trip_id["unobserved-trip"]["departure_time_sec"], 16 * 3600 + 35 * 60)
        self.assertIsNone(by_trip_id["unobserved-trip"]["effective_duration_sec"])

    def test_complete_service_date_lists_planned_trips_of_lines_never_seen(self):
        # Nuit du 28 au 29/11/2026 : la ligne Pleine Lune roulait pendant l'ancienne
        # pause de collecte (01:00–04:30) ; aucune de ses courses n'est dans le flux.
        passages = [{
            "ligne": "115", "direction": "Bellecour A. Poncet",
            "coursetheorique": "115_115B-0016_x0040__00601018", "id": "39334",
            "heurepassage": "2026-11-29 08:10:00", "type": "E", "delaipassage": "2 min",
            "_snapshot_time": datetime(2026, 11, 29, 7, 5, tzinfo=timezone.utc),
            "last_update_fme": "2026-11-29 08:05:00",
        }]
        # Le 29/11/2026 est un dimanche : services de la nuit du samedi au dimanche.
        saturday = {
            "service_id": "saturday", "monday": "0", "tuesday": "0", "wednesday": "0",
            "thursday": "0", "friday": "0", "saturday": "0", "sunday": "1",
            "start_date": "20261128", "end_date": "20261129",
        }
        gtfs = {
            "trip_schedules": {
                "115_115B-0016@_00601018": {
                    "trip_id": "115_115B-0016@_00601018", "route_id": "115", "service_id": "saturday",
                    "direction_id": "1", "first_stop_id": "39334", "last_stop_id": "50208",
                    "departure_time_sec": 8 * 3600 + 5 * 60, "arrival_time_sec": 8 * 3600 + 50 * 60,
                    "scheduled_duration_sec": 45 * 60,
                },
                "PL1_PL1A-001AS_00101001": {
                    "trip_id": "PL1_PL1A-001AS_00101001", "route_id": "PL1", "service_id": "saturday",
                    "direction_id": "0", "first_stop_id": "cite", "last_stop_id": "parilly",
                    "departure_time_sec": 2 * 3600 + 15 * 60, "arrival_time_sec": 2 * 3600 + 55 * 60,
                    "scheduled_duration_sec": 40 * 60,
                },
            },
            "routes": {"115": {"route_short_name": "115"}, "PL1": {"route_short_name": "PL1"}},
            "stops": {"50208": {"stop_name": "Bellecour A. Poncet"},
                      "parilly": {"stop_name": "Parilly Univ. Hippodrome"}},
            "calendar": [saturday],
        }

        stats, parsing_stats, journeys = aggregate_by_hour(
            passages, gtfs=gtfs, complete_service_dates=["2026-11-29"]
        )

        planned = [journey for journey in journeys if journey["line_id"] == "PL1"]
        self.assertEqual(len(planned), 1)
        self.assertFalse(planned[0]["is_observed"])
        self.assertEqual(planned[0]["hour_slot"], 2)
        pl1_stats = [stat for stat in stats if stat["line_id"] == "PL1"]
        self.assertEqual([(stat["hour_slot"], stat["scheduled_trip_count"], stat["trip_count"])
                          for stat in pl1_stats], [(2, 1, 0)])
        self.assertIn(
            {"service_date": "2026-11-29", "line_id": "PL1"}, parsing_stats["replacement_scopes"]
        )

        # Export (date non déclarée complète) : seules les lignes observées.
        _, _, export_journeys = aggregate_by_hour(passages, gtfs=gtfs)
        self.assertEqual({journey["line_id"] for journey in export_journeys}, {"115"})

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

        # Le départ de 00:00 appartient à son jour civil : présent le lundi 23,
        # absent le mardi 24 dont le service est supprimé par calendar_dates.
        monday_night = next(
            stat for stat in stats
            if stat["service_date"] == "2026-11-23" and stat["hour_slot"] == 0
        )
        self.assertEqual((monday_night["trip_count"], monday_night["scheduled_trip_count"]), (0, 1))
        self.assertFalse(any(
            stat["service_date"] == "2026-11-24" and stat["hour_slot"] == 0
            for stat in stats
        ))

        monday_observed = next(
            stat for stat in stats
            if stat["service_date"] == "2026-11-23" and stat["hour_slot"] == 8
        )
        self.assertEqual(monday_observed["trip_count"], 1)
        self.assertEqual(monday_observed["observation_count"], 1)
        self.assertEqual(monday_observed["scheduled_trip_count"], 1)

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
                "_snapshot_time": datetime(2026, 11, 20, 7, 43),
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

    def test_duration_requires_a_real_time_arrival_estimate(self):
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
                "heurepassage": "2026-11-20 08:40:00",
                "delaipassage": "",
                "type": "T",  # horaire théorique : pas une estimation d'arrivée
                "_snapshot_time": datetime(2026, 11, 20, 7, 39),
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

    def test_arrival_estimate_rejects_fresh_but_distant_terminal_predictions(self):
        passages = [{
            "ligne": "31",
            "direction": "Vieux Lyon",
            "coursetheorique": "trip-1",
            "id": "end",
            "heurepassage": "2026-11-20 08:40:00",
            "delaipassage": "20 min",
            "_snapshot_time": datetime(2026, 11, 20, 7, 0),
            "last_update_fme": "2026-11-20 07:59:00",
        }]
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

        self.assertIsNone(journeys[0]["end_delay_sec"])
        self.assertIsNone(journeys[0]["effective_duration_sec"])

    def test_arrival_estimate_rejects_predictions_long_after_their_arrival_time(self):
        passages = [{
            "ligne": "31",
            "direction": "Vieux Lyon",
            "coursetheorique": "trip-1",
            "id": "end",
            "heurepassage": "2026-11-20 08:40:00",
            "delaipassage": "0 min",
            "_snapshot_time": datetime(2026, 11, 20, 8, 0),
            "last_update_fme": "2026-11-20 08:59:00",
        }]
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

        self.assertIsNone(journeys[0]["end_delay_sec"])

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
                "heurepassage": "2026-11-24 05:56:00",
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
                "heurepassage": "2026-11-24 06:32:00",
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
        }

        stats, _, journeys = aggregate_by_hour(passages, gtfs=gtfs)

        self.assertEqual([(stat["hour_slot"], stat["trip_count"]) for stat in stats], [(5, 1)])
        self.assertEqual(len(journeys), 1)
        self.assertEqual(journeys[0]["scheduled_duration_sec"], 36 * 60)
        self.assertEqual(journeys[0]["end_delay_sec"], 60)
        self.assertEqual(journeys[0]["effective_duration_sec"], 36 * 60)
        self.assertEqual(journeys[0]["duration_delta_sec"], 0)

    def _single_trip_gtfs(self):
        return {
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

    def _start_passage(self, **overrides):
        passage = {
            "ligne": "31",
            "direction": "Vieux Lyon",
            "coursetheorique": "trip-1",
            "id": "start",
            "idtarretdestination": "end",
            "heurepassage": "2026-11-20 08:03:00",
            "delaipassage": "11 min",
            "type": "E",
            "_snapshot_time": datetime(2026, 11, 20, 6, 55),
            "last_update_fme": "2026-11-20 07:55:00",
        }
        passage.update(overrides)
        return passage

    def test_start_delay_compares_estimated_time_to_gtfs_not_waiting_time(self):
        # `delaipassage` (11 min) est le temps d'attente affiché, pas le retard.
        journeys = aggregate_trip_journeys([self._start_passage()], self._single_trip_gtfs())

        self.assertEqual(journeys[0]["start_delay_sec"], 3 * 60)
        self.assertEqual(journeys[0]["vehicle_label"], "trip-1")

    def test_start_delay_accepts_proche_and_clock_waiting_times(self):
        for waiting_time in ("Proche", "23h34"):
            with self.subTest(waiting_time=waiting_time):
                journeys = aggregate_trip_journeys(
                    [self._start_passage(delaipassage=waiting_time)],
                    self._single_trip_gtfs(),
                )
                self.assertEqual(journeys[0]["start_delay_sec"], 3 * 60)

    def test_start_delay_can_be_early(self):
        journeys = aggregate_trip_journeys(
            [self._start_passage(heurepassage="2026-11-20 07:59:00")],
            self._single_trip_gtfs(),
        )

        self.assertEqual(journeys[0]["start_delay_sec"], -60)

    def test_start_delay_ignores_theoretical_passages(self):
        journeys = aggregate_trip_journeys(
            [self._start_passage(type="T")], self._single_trip_gtfs()
        )

        self.assertIsNone(journeys[0]["start_delay_sec"])

    def test_start_delay_keeps_the_latest_fresh_estimate(self):
        passages = [
            self._start_passage(),
            self._start_passage(
                heurepassage="2026-11-20 08:05:00",
                _snapshot_time=datetime(2026, 11, 20, 7, 2),
                last_update_fme="2026-11-20 08:02:00",
            ),
        ]

        journeys = aggregate_trip_journeys(passages, self._single_trip_gtfs())

        self.assertEqual(journeys[0]["start_delay_sec"], 5 * 60)

    def test_hourly_delay_metrics_use_departure_delays(self):
        stats, _, _ = aggregate_by_hour(
            [self._start_passage()], gtfs=self._single_trip_gtfs()
        )

        self.assertEqual(stats[0]["median_delay_sec"], 3 * 60)
        self.assertEqual(stats[0]["p90_delay_sec"], 3 * 60)
        self.assertEqual(stats[0]["on_time_ratio"], 0)


class GtfsTripIdTests(unittest.TestCase):
    def test_decodes_escaped_characters_from_the_realtime_feed(self):
        # Formes relevées le 01/12/2026 dans `coursetheorique`.
        self.assertEqual(
            normalize_gtfs_trip_id("115_115B-001A_x0040__00401002"), "115_115B-001A@_00401002"
        )
        self.assertEqual(
            normalize_gtfs_trip_id("66_66B-061A_x00A3__00301016"), "66_66B-061A£_00301016"
        )
        self.assertEqual(normalize_gtfs_trip_id("3085_1234746182"), "3085_1234746182")


class EndpointEstimateTests(unittest.TestCase):
    """Retards au départ et à l'arrivée : dernière estimation E près des terminus."""

    def setUp(self):
        # Course 08:00 → 08:40 (Paris) : origine, 3 arrêts, terminus.
        self.gtfs = {
            "trip_schedules": {
                "trip-1": {
                    "trip_id": "trip-1", "route_id": "route-31", "direction_id": "0",
                    "first_stop_id": "start", "last_stop_id": "end",
                    "departure_time_sec": 8 * 3600, "arrival_time_sec": 8 * 3600 + 40 * 60,
                    "scheduled_duration_sec": 40 * 60,
                }
            },
            "trip_stop_times": {
                "trip-1": (
                    ("start", "second", "middle", "penultimate", "end"),
                    [8 * 3600, 8 * 3600 + 5 * 60, 8 * 3600 + 20 * 60, 8 * 3600 + 35 * 60, 8 * 3600 + 40 * 60],
                    [8 * 3600, 8 * 3600 + 5 * 60, 8 * 3600 + 20 * 60, 8 * 3600 + 35 * 60, 8 * 3600 + 40 * 60],
                )
            },
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {"end": {"stop_name": "Vieux Lyon"}},
            "calendar": [],
            "calendar_dates": [],
        }

    def _estimate(self, stop_id, announced, observed, kind="E"):
        """Estimation au format du flux ; heures de Paris (UTC+1 en novembre)."""
        observed_at = datetime.strptime(f"2026-11-20 {observed}", "%Y-%m-%d %H:%M")
        return {
            "ligne": "31", "direction": "Vieux Lyon", "coursetheorique": "trip-1",
            "id": stop_id, "heurepassage": f"2026-11-20 {announced}:00", "type": kind,
            "_snapshot_time": (observed_at - timedelta(hours=1)).replace(tzinfo=timezone.utc),
            "last_update_fme": observed_at.strftime("%Y-%m-%d %H:%M:00"),
        }

    def _journey(self, *passages):
        return aggregate_trip_journeys(list(passages), self.gtfs)[0]

    def test_terminus_estimate_gives_the_arrival_delay(self):
        journey = self._journey(
            self._estimate("start", "08:02", "08:01"),
            self._estimate("end", "08:46", "08:44"),
        )

        self.assertEqual((journey["end_delay_sec"], journey["end_delay_stop_id"]), (6 * 60, "end"))
        self.assertEqual(journey["end_delay_lead_sec"], 0)
        self.assertEqual((journey["start_delay_sec"], journey["start_delay_stop_id"]), (2 * 60, "start"))
        self.assertEqual(journey["duration_delta_sec"], 4 * 60)

    def test_arrival_falls_back_to_the_last_stop_near_the_terminus(self):
        # Le terminus n'a que l'horaire théorique : on mesure à l'avant-dernier arrêt.
        journey = self._journey(
            self._estimate("middle", "08:24", "08:23"),
            self._estimate("penultimate", "08:38", "08:37"),
            self._estimate("end", "08:40", "08:38", kind="T"),
        )

        self.assertEqual((journey["end_delay_sec"], journey["end_delay_stop_id"]), (3 * 60, "penultimate"))
        # L'arrêt le plus proche du terminus l'emporte sur l'estimation à 20 min.
        self.assertEqual(journey["end_delay_lead_sec"], 5 * 60)

    def test_arrival_falls_back_to_an_estimate_up_to_20_minutes_before_the_terminus(self):
        # Comme la 115 vers Bellecour : derniers arrêts sans temps réel (T seulement).
        journey = self._journey(
            self._estimate("middle", "08:24", "08:23"),
            self._estimate("penultimate", "08:35", "08:34", kind="T"),
            self._estimate("end", "08:40", "08:38", kind="T"),
        )

        self.assertEqual(
            (journey["end_delay_sec"], journey["end_delay_stop_id"], journey["end_delay_lead_sec"]),
            (4 * 60, "middle", 20 * 60),
        )

    def test_estimates_more_than_20_minutes_before_the_terminus_are_not_arrival_delays(self):
        # 35 min avant le terminus : trop loin pour représenter l'arrivée.
        journey = self._journey(self._estimate("second", "08:07", "08:06"))

        self.assertIsNone(journey["end_delay_sec"])
        self.assertIsNone(journey["end_delay_lead_sec"])

    def test_implausible_advance_is_kept_but_flagged(self):
        # Cas réel du 01/12/2026 (31_31B-024AT_00702008, prévue 17:38, annoncée 16:07) :
        # transposé sur la course de test, 91 min d'avance au départ et à l'arrivée.
        journey = self._journey(
            self._estimate("start", "06:29", "06:28"),
            self._estimate("end", "07:09", "07:08"),
        )

        self.assertEqual(journey["start_delay_sec"], -91 * 60)
        self.assertTrue(journey["is_suspect"])

    def test_small_advance_is_not_suspect(self):
        journey = self._journey(self._estimate("end", "08:36", "08:35"))
        self.assertFalse(journey["is_suspect"])

    def test_early_arrival_is_measured(self):
        journey = self._journey(self._estimate("end", "08:36", "08:35"))

        self.assertEqual(journey["end_delay_sec"], -4 * 60)

    def test_departure_falls_back_to_the_first_stop_with_an_estimate(self):
        journey = self._journey(
            self._estimate("start", "08:00", "07:59", kind="T"),
            self._estimate("second", "08:07", "08:06"),
        )

        self.assertEqual((journey["start_delay_sec"], journey["start_delay_stop_id"]), (2 * 60, "second"))

    def test_estimates_made_long_before_the_passage_are_ignored(self):
        # Annonce faite 30 min avant : trop tôt pour dater l'arrivée.
        journey = self._journey(self._estimate("end", "08:41", "08:11"))

        self.assertIsNone(journey["end_delay_sec"])

    def test_the_latest_estimate_at_the_same_stop_wins(self):
        journey = self._journey(
            self._estimate("end", "08:43", "08:36"),
            self._estimate("end", "08:45", "08:42"),
        )

        self.assertEqual(journey["end_delay_sec"], 5 * 60)


class SnapshotArchiveTests(unittest.TestCase):
    def _create_archive(self, archive_path: Path, snapshot: dict) -> None:
        content = json.dumps(snapshot).encode("utf-8")
        with tarfile.open(archive_path, "w:gz") as archive:
            member = tarfile.TarInfo("20261120T080000.000000Z.json")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))

    def _daily_gtfs(self):
        return {
            "trip_schedules": {
                "trip-1": {
                    "route_id": "route-31",
                    "first_stop_id": "stop-1",
                    "last_stop_id": "stop-2",
                    "departure_time_sec": 8 * 3600,
                    "arrival_time_sec": 9 * 3600,
                    "scheduled_duration_sec": 3600,
                }
            },
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {},
            "calendar": [],
            "calendar_dates": [],
        }

    def _create_daily_snapshot_archive(self, archive_path: Path) -> None:
        self._create_archive(archive_path, {"values": [{
            "ligne": "31",
            "direction": "Vieux Lyon",
            "coursetheorique": "trip-1",
            "id": "stop-1",
            "heurepassage": "2026-11-20 08:00:00",
            "delaipassage": "0 min",
        }]})

    def _daily_main_patches(self):
        return (
            patch.object(sys, "argv"),
            patch.dict("os.environ", {
                "GRANDLYON_API_USERNAME": "test-user",
                "GRANDLYON_API_PASSWORD": "test-password",
            }),
            patch("scripts.aggregate_tcl_passages.load_gtfs", return_value=self._daily_gtfs()),
            patch("scripts.aggregate_tcl_passages.load_alerts", return_value=None),
            patch("scripts.import_to_db.database_config", return_value={"host": "localhost"}),
            patch("scripts.import_to_db.import_rows"),
        )

    def test_daily_main_uses_the_gtfs_version_in_force_for_each_service_date(self):
        from tests.test_gtfs_versions import write_gtfs
        from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, register_version

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir, gtfs_dir = root / "data", root / "gtfs"
            data_dir.mkdir()
            gtfs_dir.mkdir()
            november, _ = register_version(
                gtfs_dir, write_gtfs(root / "nov.zip", "20261101", "20261130"), date(2026, 11, 1)
            )
            december, _ = register_version(
                gtfs_dir, write_gtfs(root / "dec.zip", "20261201", "20261231"), date(2026, 11, 28)
            )
            (gtfs_dir / CURRENT_GTFS_FILENAME).write_bytes(december.path.read_bytes())
            for day, capture in (("2026-11-20", "20261120T070000.000000Z"),
                                 ("2026-12-02", "20261202T070000.000000Z")):
                content = json.dumps({"values": [{
                    "ligne": "31", "direction": "Vieux Lyon", "coursetheorique": "trip-1",
                    "id": "stop-1", "heurepassage": f"{day} 08:00:00", "delaipassage": "0 min",
                }]}).encode("utf-8")
                with tarfile.open(data_dir / f"{day}.tar.gz", "w:gz") as archive:
                    member = tarfile.TarInfo(f"{capture}.json")
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            november_gtfs = self._daily_gtfs()
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = (
                self._daily_main_patches()
            )
            with (
                argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch,
                import_patch as import_rows,
                patch("scripts.import_to_db.import_collection_gaps"),
                patch(
                    "scripts.aggregate_tcl_passages.load_gtfs_file", return_value=november_gtfs
                ) as load_version,
                patch("scripts.import_to_db.import_planned_offer") as import_offer,
                patch("scripts.import_to_db.record_service_date_imports") as record_runs,
                patch("scripts.import_to_db.import_stops") as import_stops,
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(gtfs_dir),
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    result = main()

            self.assertEqual(result, 0, output.getvalue())
            load_version.assert_called_once_with(november.path)
            imported_scopes = sorted(
                scope
                for call in import_rows.call_args_list
                for scope in call.kwargs["replacement_scopes"]
            )
            self.assertEqual(
                imported_scopes, [(date(2026, 11, 20), "31"), (date(2026, 12, 2), "31")]
            )
            # Les archives ne sont jamais déplacées.
            self.assertEqual(len(list(data_dir.glob("*.tar.gz"))), 2)
            # Offre prévue enregistrée pour les dates importées (calcul : tests/test_planned_offer.py ;
            # ces GTFS de test n'ont pas de courses).
            _, offer_dates, _ = import_offer.call_args.args
            self.assertEqual(offer_dates, [date(2026, 11, 20), date(2026, 12, 2)])
            self.assertIn("Offre prévue", output.getvalue())
            # Heure du calcul et version du GTFS de chaque journée.
            runs = record_runs.call_args.args[0]
            self.assertEqual(
                [(run["service_date"], run["gtfs_first_seen"], run["gtfs_sha256"]) for run in runs],
                [("2026-11-20", "2026-11-01", november.sha256), ("2026-12-02", "2026-11-28", december.sha256)],
            )
            self.assertEqual(len({run["imported_at"] for run in runs}), 1)
            # Référentiel des arrêts : une fois par version du GTFS chargée (V3).
            self.assertEqual(import_stops.call_count, 2)

    def test_daily_main_keeps_one_past_gtfs_version_in_memory_at_a_time(self):
        # Une version occupe environ 285 Mo : un recalcul de 17 jours chargeait 17 versions
        # avant de commencer (constat du 17/12/2026). Chacune se charge au moment de son
        # groupe de dates, la précédente est libérée.
        import gc
        import weakref
        from tests.test_gtfs_versions import write_gtfs
        from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, register_version

        class LoadedGtfs(dict):  # un dict ordinaire n'accepte pas de référence faible
            pass

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir, gtfs_dir = root / "data", root / "gtfs"
            data_dir.mkdir()
            gtfs_dir.mkdir()
            november, _ = register_version(
                gtfs_dir, write_gtfs(root / "nov.zip", "20261101", "20261130"), date(2026, 11, 1)
            )
            december, _ = register_version(
                gtfs_dir, write_gtfs(root / "dec.zip", "20261201", "20261231"), date(2026, 11, 28)
            )
            january, _ = register_version(
                gtfs_dir, write_gtfs(root / "jan.zip", "20270101", "20270131"), date(2026, 12, 28)
            )
            (gtfs_dir / CURRENT_GTFS_FILENAME).write_bytes(january.path.read_bytes())
            for day, capture in (("2026-11-20", "20261120T070000.000000Z"),
                                 ("2026-12-02", "20261202T070000.000000Z")):
                content = json.dumps({"values": [{
                    "ligne": "31", "direction": "Vieux Lyon", "coursetheorique": "trip-1",
                    "id": "stop-1", "heurepassage": f"{day} 08:00:00", "delaipassage": "0 min",
                }]}).encode("utf-8")
                with tarfile.open(data_dir / f"{day}.tar.gz", "w:gz") as archive:
                    member = tarfile.TarInfo(f"{capture}.json")
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            loaded: list[weakref.ref] = []
            previous_alive: list[bool] = []

            def load_version(path):
                gc.collect()
                previous_alive.extend(reference() is not None for reference in loaded)
                version = LoadedGtfs(self._daily_gtfs())
                loaded.append(weakref.ref(version))
                return version

            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = (
                self._daily_main_patches()
            )
            with (
                argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch,
                patch("scripts.import_to_db.import_collection_gaps"),
                patch("scripts.aggregate_tcl_passages.load_gtfs_file", side_effect=load_version) as loader,
                patch("scripts.import_to_db.import_planned_offer"),
                patch("scripts.import_to_db.record_service_date_imports"),
                patch("scripts.import_to_db.import_stops") as import_stops,
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(gtfs_dir),
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    result = main()

            self.assertEqual(result, 0, output.getvalue())
            self.assertEqual([call.args[0] for call in loader.call_args_list], [november.path, december.path])
            # Novembre libéré avant le chargement de décembre.
            self.assertEqual(previous_alive, [False])
            self.assertEqual(import_stops.call_count, 2)

    def test_daily_main_uses_alerts_archived_by_the_collection(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archived_alert = {
                "n": 42, "type": "Perturbation", "ligne_cli": "31", "ligne_com": "31",
                "typeobjet": "line", "listeobjet": "31", "titre": "Déviation terminée depuis",
                "debut": "2026-11-20 07:00:00", "fin": "2026-11-20 09:30:00",
                "cause": "travaux", "typeseverite": "SIGNIFICANT_DELAYS",
            }
            with tarfile.open(data_dir / "2026-11-20.tar.xz", "w:xz") as archive:
                for name, content in (
                    ("20261120T070000.000000Z.alerts.json", {"values": [archived_alert]}),
                    ("20261120T080000.000000Z.json", {"values": [{
                        "ligne": "31", "direction": "Vieux Lyon", "coursetheorique": "trip-1",
                        "id": "stop-1", "heurepassage": "2026-11-20 08:00:00", "delaipassage": "0 min",
                    }]}),
                ):
                    body = json.dumps(content).encode("utf-8")
                    member = tarfile.TarInfo(name)
                    member.size = len(body)
                    archive.addfile(member, io.BytesIO(body))
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = (
                self._daily_main_patches()
            )
            with (
                argv_patch, env_patch, gtfs_patch,
                alerts_patch,  # flux actuel vide : l'alerte n'existe plus que dans le relevé
                config_patch, import_patch as import_rows,
                patch("scripts.import_to_db.import_collection_gaps"),
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py", "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"), "--daily-import",
                    "--gtfs-dir", str(root / "gtfs"),
                ]
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main(), 0)

            stats, alerts = import_rows.call_args.args[0], import_rows.call_args.args[1]
            self.assertEqual([alert[0] for alert in alerts], [alert_key(archived_alert)])
            self.assertTrue(any(stat[10] for stat in stats))  # has_alert sur le créneau de 08:00

    def _sync_alerts_main(self, data_dir, *extra_args):
        with (
            patch.object(sys, "argv", ["aggregate_tcl_passages.py", "--input-dir", str(data_dir),
                                       "--sync-alerts", *extra_args]),
            patch("scripts.aggregate_tcl_passages.load_env_files"),
            patch.dict("os.environ", {"GRANDLYON_API_USERNAME": "", "GRANDLYON_API_PASSWORD": ""}),
            patch("scripts.aggregate_tcl_passages.load_gtfs") as load_gtfs,
            patch("scripts.import_to_db.database_config", return_value={"host": "localhost"}),
            patch("scripts.import_to_db.sync_service_alerts", return_value=([], [])) as sync,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()),
        ):
            result = main()
        load_gtfs.assert_not_called()
        self.output = output.getvalue()
        return result, sync

    def test_sync_alerts_rebuilds_alerts_from_every_snapshot_without_network_copies(self):
        # 05/12/2026 : copie `network` d'une grève sur chaque ligne, titre d'une autre alerte.
        line_alert = {
            "n": 3, "type": "Perturbation", "ligne_cli": "60", "ligne_com": "60", "typeobjet": "line",
            "listeobjet": "60", "titre": "Ne circule pas -", "cause": "mouvement social",
            "debut": "2026-12-06 04:30:00", "fin": "2026-12-07 01:30:00",
            "typeseverite": "SIGNIFICANT_DELAYS", "message": "Mouvement social.",
        }
        network_copy = {
            **line_alert, "n": 1, "typeobjet": "network", "listeobjet": "TCL",
            "titre": "Terminus Saxe - Préfecture -", "debut": "2026-12-05 04:30:00",
            "fin": "2026-12-09 01:30:00",
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            with tarfile.open(data_dir / "2026-12-05.tar.xz", "w:xz") as archive:
                for name, content in (
                    ("20261205T040000.000000Z.json", {"values": []}),
                    ("20261205T040100.000000Z.alerts.json", {"values": [network_copy], "nb_results": 1}),
                ):
                    body = json.dumps(content).encode("utf-8")
                    member = tarfile.TarInfo(name)
                    member.size = len(body)
                    archive.addfile(member, io.BytesIO(body))
            (data_dir / "20261206T100000.000000Z.alerts.json").write_text(
                json.dumps({"values": [line_alert], "nb_results": 1, "incomplete": True})
            )

            preview, sync = self._sync_alerts_main(data_dir)
            applied, sync_applied = self._sync_alerts_main(data_dir, "--apply")

        self.assertEqual((preview, applied), (0, 0))
        alerts = sync.call_args.args[0]
        self.assertEqual([alert["alert_id"] for alert in alerts], [alert_key(line_alert)])
        self.assertEqual(sync.call_args.kwargs["covered_from"], datetime(2026, 12, 5))
        self.assertFalse(sync.call_args.kwargs["apply"])
        self.assertTrue(sync_applied.call_args.kwargs["apply"])
        self.assertIn("Archive 1/1 : 2026-12-05.tar.xz", self.output)  # progression affichée

    def test_sync_alerts_without_snapshots_changes_nothing(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            result, sync = self._sync_alerts_main(Path(temporary_directory), "--apply")

        self.assertEqual(result, 1)
        sync.assert_not_called()

    def test_main_aggregates_archive_and_keeps_it_in_place(self):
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
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())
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
            self.assertTrue(archive_path.is_file())
            self.assertFalse((input_dir / "processed_archives").exists())

    def test_daily_main_imports_and_keeps_source_archive(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "2026-11-20.tar.gz"
            self._create_daily_snapshot_archive(archive_path)
            patches = self._daily_main_patches()
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = patches
            with (
                argv_patch,
                env_patch,
                gtfs_patch,
                alerts_patch,
                config_patch,
                import_patch as import_rows,
                patch("scripts.import_to_db.import_collection_gaps"),
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(root / "gtfs"),
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    result = main()

            self.assertEqual(result, 0)
            self.assertIn("Date de service 2026-11-20", output.getvalue())
            self.assertIn("Courses estimées/observées", output.getvalue())
            self.assertEqual(output.getvalue().count("Instantanés lus :"), 1)
            self.assertEqual(import_rows.call_count, 1)
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())

    def test_daily_main_continues_when_the_stops_cannot_be_stored(self):
        # Référentiel des arrêts (V3) : un échec de la base est signalé, les courses et leurs
        # retards par arrêt sont importés quand même.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._create_daily_snapshot_archive(data_dir / "2026-11-20.tar.gz")
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = (
                self._daily_main_patches()
            )
            failure = RuntimeError("PostgreSQL stops import failed: connexion refusée")
            with (
                argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch,
                import_patch as import_rows,
                patch("scripts.import_to_db.import_collection_gaps"),
                patch("scripts.import_to_db.import_stops", side_effect=failure) as import_stops,
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(root / "gtfs"),
                ]
                output, errors = io.StringIO(), io.StringIO()
                with redirect_stdout(output), redirect_stderr(errors):
                    result = main()

            self.assertEqual(result, 0, errors.getvalue())
            self.assertEqual(import_stops.call_count, 1)
            self.assertEqual(import_rows.call_count, 1)
            self.assertIn("Référentiel des arrêts non enregistré : PostgreSQL stops import failed",
                          errors.getvalue())
            self.assertIn("trip_stop_delays", import_rows.call_args.kwargs)

    def test_daily_main_filters_service_date_and_keeps_source_archive(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "2026-11-20.tar.gz"
            self._create_daily_snapshot_archive(archive_path)
            patches = self._daily_main_patches()
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = patches
            with (
                argv_patch,
                env_patch,
                gtfs_patch,
                alerts_patch,
                config_patch,
                import_patch as import_rows,
                patch("scripts.import_to_db.import_collection_gaps"),
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(root / "gtfs"),
                    "--service-date", "2026-11-20",
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    result = main()

            self.assertEqual(result, 0)
            self.assertIn("Filtre : date de service GTFS 2026-11-20", output.getvalue())
            self.assertEqual(import_rows.call_count, 1)
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())

    def test_daily_main_filters_inclusive_service_date_range(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "service-dates.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                for day in (19, 20, 21, 22):
                    service_date = f"2026-11-{day:02d}"
                    passage = {
                        "ligne": "31",
                        "direction": "Vieux Lyon",
                        "coursetheorique": "trip-1",
                        "id": "stop-1",
                        "heurepassage": f"{service_date} 08:00:00",
                        "delaipassage": "0 min",
                    }
                    content = json.dumps({"values": [passage]}).encode("utf-8")
                    member = tarfile.TarInfo(
                        f"202611{day:02d}T070000.000000Z.json"
                    )
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))

            patches = self._daily_main_patches()
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = patches
            with (
                argv_patch,
                env_patch,
                gtfs_patch,
                alerts_patch,
                config_patch,
                import_patch as import_rows,
                patch("scripts.import_to_db.import_collection_gaps"),
            ):
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(root / "gtfs"),
                    "--service-date-from", "2026-11-20",
                    "--service-date-to", "2026-11-21",
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    result = main()

            self.assertEqual(result, 0)
            self.assertIn("Filtre : dates de service GTFS 2026-11-20 → 2026-11-21", output.getvalue())
            self.assertIn("Date de service 2026-11-20", output.getvalue())
            self.assertIn("Date de service 2026-11-21", output.getvalue())
            self.assertNotIn("Date de service 2026-11-19", output.getvalue())
            self.assertNotIn("Date de service 2026-11-22", output.getvalue())
            self.assertEqual(import_rows.call_count, 2)
            self.assertEqual(
                [call.kwargs["replace_service_dates"] for call in import_rows.call_args_list],
                [[date(2026, 11, 20)], [date(2026, 11, 21)]],
            )
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())

    def test_service_date_option_requires_daily_import(self):
        with patch.object(sys, "argv", [
            "aggregate_tcl_passages.py",
            "--service-date", "2026-11-20",
        ]), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                main()

        self.assertEqual(error.exception.code, 2)

    def test_service_date_range_requires_daily_import(self):
        with patch.object(sys, "argv", [
            "aggregate_tcl_passages.py",
            "--service-date-from", "2026-11-20",
        ]), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                main()

        self.assertEqual(error.exception.code, 2)

    def test_daily_main_preserves_source_archive_when_database_import_fails(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            data_dir = root / "data"
            data_dir.mkdir()
            archive_path = data_dir / "2026-11-20.tar.gz"
            self._create_daily_snapshot_archive(archive_path)
            patches = self._daily_main_patches()
            argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch = patches
            with argv_patch, env_patch, gtfs_patch, alerts_patch, config_patch, import_patch as import_rows:
                import_rows.side_effect = RuntimeError("database unavailable")
                sys.argv = [
                    "aggregate_tcl_passages.py",
                    "--input-dir", str(data_dir),
                    "--output", str(root / "daily.json"),
                    "--daily-import",
                    "--gtfs-dir", str(root / "gtfs"),
                ]
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    result = main()

            self.assertEqual(result, 1)
            self.assertTrue(archive_path.is_file())
            self.assertFalse((data_dir / "processed_archives").exists())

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


if __name__ == "__main__":
    unittest.main()