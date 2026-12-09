import io
import os
import json
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.aggregation.pipeline import aggregate_and_import_by_service_date
from scripts.aggregation.sources import iter_snapshot_documents, last_capture_before
from scripts.collection_gaps import scan_capture_times


def write_archive(path: Path, capture_names: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as archive:
        for name in capture_names:
            content = b'{"values": []}'
            member = tarfile.TarInfo(f"{name}.json")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))


class LastCaptureBeforeTests(unittest.TestCase):
    def test_finds_the_last_capture_in_processed_archives(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            write_archive(
                data_dir / "processed_archives" / "2026-11-30.tar.gz",
                ["20261130T215800.000000Z", "20261130T220000.000000Z"],
            )
            write_archive(data_dir / "2026-12-02.tar.gz", ["20261202T070000.000000Z"])
            (data_dir / "20261203T080000.000000Z.json").write_text('{"values": []}')

            self.assertEqual(
                last_capture_before(data_dir, datetime(2026, 12, 1)),
                datetime(2026, 11, 30, 22, 0),
            )
            self.assertEqual(
                last_capture_before(data_dir, datetime(2026, 12, 4)),
                datetime(2026, 12, 3, 8, 0),
            )
            self.assertIsNone(last_capture_before(data_dir, datetime(2026, 11, 30)))

    def test_does_not_open_the_archive_of_the_day_that_starts_at_the_bound(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            write_archive(data_dir / "2026-11-30.tar.xz", ["20261130T235800.000000Z"])
            # Illisible : l'ouvrir ferait échouer la recherche.
            (data_dir / "2026-12-01.tar.xz").write_bytes(b"pas une archive")

            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    last_capture_before(data_dir, datetime(2026, 12, 1)),
                    datetime(2026, 11, 30, 23, 58),
                )

    def test_still_reads_the_archive_of_the_bound_day_after_midnight(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            write_archive(
                data_dir / "2026-12-01.tar.xz",
                ["20261201T055800.000000Z", "20261201T070000.000000Z"],
            )

            with redirect_stdout(io.StringIO()):
                self.assertEqual(
                    last_capture_before(data_dir, datetime(2026, 12, 1, 6, 0)),
                    datetime(2026, 12, 1, 5, 58),
                )


class GapAcrossReadingWindowTests(unittest.TestCase):
    def setUp(self):
        # Collecte 24 h/24 depuis le 29/11 : la panne n'est pas découpée en pauses de nuit.
        environment = patch.dict(os.environ, {"COLLECTION_PAUSE_UNTIL": "2026-11-29"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_outage_that_started_before_the_window_is_recorded(self):
        gtfs = {
            "trip_schedules": {"trip-1": {
                "route_id": "route-31", "first_stop_id": "start", "last_stop_id": "end",
                "departure_time_sec": 8 * 3600, "arrival_time_sec": 9 * 3600,
                "scheduled_duration_sec": 3600,
            }},
            "routes": {"route-31": {"route_short_name": "31"}},
            "stops": {}, "calendar": [], "calendar_dates": [],
        }
        first_capture_after_outage = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
        snapshots = [(first_capture_after_outage, "reprise", [{
            "ligne": "31", "direction": "Irigny", "coursetheorique": "trip-1",
            "id": "start", "heurepassage": "2026-12-02 08:05:00", "delaipassage": "1 min",
        }])]
        recorded = []

        with tempfile.TemporaryDirectory() as temporary_directory:
            with redirect_stdout(io.StringIO()):
                aggregate_and_import_by_service_date(
                    snapshots,
                    gtfs,
                    Path(temporary_directory),
                    lambda *args, **kwargs: None,
                    import_gaps=recorded.extend,
                    previous_capture_time=datetime(2026, 11, 30, 22, 0),
                )

        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["gap_end_at"], first_capture_after_outage)
        self.assertGreater(recorded[0]["duration_seconds"], 24 * 3600)


    def test_pipeline_classifies_gaps_with_failure_markers(self):
        start = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        snapshots = [
            (start, "avant", []),
            (start + timedelta(minutes=12), "reprise", []),
        ]
        failures = [start + timedelta(minutes=minute) for minute in (2, 4, 6, 8, 10)]
        recorded = []

        with tempfile.TemporaryDirectory() as temporary_directory:
            with redirect_stdout(io.StringIO()):
                aggregate_and_import_by_service_date(
                    snapshots,
                    {"trip_schedules": {}},
                    Path(temporary_directory),
                    lambda *args, **kwargs: None,
                    import_gaps=recorded.extend,
                    failure_times=failures,
                )

        self.assertEqual([gap["cause"] for gap in recorded], ["api"])

class FailureMarkerReadingTests(unittest.TestCase):
    def test_reports_failure_markers_from_archives_and_pending_files(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            with tarfile.open(data_dir / "2026-12-01.tar.gz", "w:gz") as archive:
                for name, content in (
                    ("20261201T100000.000000Z.json", b'{"values": []}'),
                    ("20261201T100200.000000Z.error", b"HTTP 503"),
                    ("20261201T100400.000000Z.json", b'{"values": []}'),
                ):
                    member = tarfile.TarInfo(name)
                    member.size = len(content)
                    archive.addfile(member, io.BytesIO(content))
            (data_dir / "20261202T080000.000000Z.error").write_text("Timeout")
            failures = []

            snapshots = list(iter_snapshot_documents(data_dir, on_failure_marker=failures.append))

        self.assertEqual(len(snapshots), 2)
        self.assertEqual(
            sorted(failures),
            [
                datetime(2026, 12, 1, 10, 2, tzinfo=timezone.utc),
                datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc),
            ],
        )


class ArchiveFormatTests(unittest.TestCase):
    def _archive(self, path: Path, mode: str, names: list[str]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, mode) as archive:
            for name in names:
                content = json.dumps({"values": [{"id": name}]}).encode("utf-8")
                member = tarfile.TarInfo(f"{name}.json")
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))

    def test_reads_xz_and_gzip_archives_in_place_including_processed_archives(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            self._archive(data_dir / "processed_archives" / "2026-11-19.tar.gz", "w:gz",
                          ["20261119T120000.000000Z"])
            self._archive(data_dir / "2026-11-20.tar.xz", "w:xz", ["20261120T120000.000000Z"])

            ids = [passages[0]["id"] for _, _, _, passages in iter_snapshot_documents(data_dir)]
            captures, _ = scan_capture_times(data_dir)

        self.assertEqual(ids, ["20261119T120000.000000Z", "20261120T120000.000000Z"])
        self.assertEqual(len(captures), 2)

    def test_alerts_snapshots_are_reported_but_are_not_captures(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            with tarfile.open(data_dir / "2026-11-20.tar.xz", "w:xz") as archive:
                for name, content in (
                    ("20261120T120000.000000Z.alerts.json", {"values": [{"n": 1}]}),
                    ("20261120T120000.000000Z.json", {"values": [{"id": "capture"}]}),
                ):
                    body = json.dumps(content).encode("utf-8")
                    member = tarfile.TarInfo(name)
                    member.size = len(body)
                    archive.addfile(member, io.BytesIO(body))
            (data_dir / "20261121T080000.000000Z.alerts.json").write_text('{"values": [{"n": 2}]}')
            reported = []

            documents = list(iter_snapshot_documents(
                data_dir, on_alerts=lambda captured_at, alerts: reported.append((captured_at, alerts)),
            ))
            captures, _ = scan_capture_times(data_dir)

        self.assertEqual(len(documents), 1)
        self.assertEqual(len(captures), 1)
        self.assertEqual(
            sorted((captured_at.isoformat(), alerts[0]["n"]) for captured_at, alerts in reported),
            [("2026-11-20T12:00:00", 1), ("2026-11-21T08:00:00", 2)],
        )


if __name__ == "__main__":
    unittest.main()
