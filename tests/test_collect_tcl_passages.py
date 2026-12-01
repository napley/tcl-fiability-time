import tarfile
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from unittest.mock import patch

from scripts.collect_tcl_passages import (
    archive_completed_days,
    collect_alerts,
    write_alerts_snapshot,
    write_failure_marker,
    write_snapshot,
)


class ArchiveCompletedDaysTests(unittest.TestCase):
    def test_archives_completed_day_and_keeps_current_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            yesterday = output_dir / "20261119T235900.000000Z.json"
            today = output_dir / "20261120T000100.000000Z.json"
            yesterday.write_bytes(b'{"values":[1]}')
            today.write_bytes(b'{"values":[2]}')

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertEqual(archives, [output_dir / "2026-11-19.tar.xz"])
            self.assertFalse(yesterday.exists())
            self.assertTrue(today.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertEqual(archive.extractfile(yesterday.name).read(), b'{"values":[1]}')

    def test_recovers_cleanup_when_archive_already_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            snapshot = output_dir / "20261119T235900.000000Z.json"
            snapshot.write_bytes(b'{"values":[1]}')

            archive_completed_days(output_dir, date(2026, 11, 20))
            snapshot.write_bytes(b'{"values":[1]}')

            self.assertEqual(archive_completed_days(output_dir, date(2026, 11, 20)), [])
            self.assertFalse(snapshot.exists())

    def test_existing_gzip_archive_is_still_recognised(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            snapshot = output_dir / "20261119T235900.000000Z.json"
            snapshot.write_bytes(b'{"values":[1]}')
            with tarfile.open(output_dir / "2026-11-19.tar.gz", "w:gz") as archive:
                archive.add(snapshot, arcname=snapshot.name)

            self.assertEqual(archive_completed_days(output_dir, date(2026, 11, 20)), [])
            self.assertFalse(snapshot.exists())
            self.assertFalse((output_dir / "2026-11-19.tar.xz").exists())

    def test_alerts_snapshots_are_archived_with_the_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            alerts = write_alerts_snapshot(
                output_dir, datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc), [{"n": 3, "titre": "Travaux"}]
            )
            self.assertEqual(alerts.name, "20261119T220000.000000Z.alerts.json")

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertFalse(alerts.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertIn(alerts.name, archive.getnames())

    def test_failed_alerts_fetch_does_not_stop_the_collection(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            with patch("scripts.collect_tcl_passages.load_alerts", side_effect=TimeoutError("lent")):
                self.assertIsNone(collect_alerts(output_dir, "u", "p"))
            with patch("scripts.collect_tcl_passages.load_alerts", return_value=[{"n": 1}]):
                path = collect_alerts(output_dir, "u", "p")
            self.assertTrue(path.name.endswith(".alerts.json"))

    def test_snapshot_write_leaves_no_partial_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            path = write_snapshot(
                output_dir, datetime(2026, 12, 1, 15, 54, tzinfo=timezone.utc), b'{"values":[]}'
            )

            self.assertEqual(path.name, "20261201T155400.000000Z.json")
            self.assertEqual(sorted(p.name for p in output_dir.iterdir()), [path.name])

    def test_failure_markers_are_archived_with_the_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            marker = write_failure_marker(
                output_dir, datetime(2026, 11, 19, 23, 0, tzinfo=timezone.utc), "HTTP 503"
            )
            write_snapshot(output_dir, datetime(2026, 11, 19, 23, 2, tzinfo=timezone.utc), b"{}")

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertFalse(marker.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertEqual(archive.extractfile(marker.name).read(), b"HTTP 503")


if __name__ == "__main__":
    unittest.main()
