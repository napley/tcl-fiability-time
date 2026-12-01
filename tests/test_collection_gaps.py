import io
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.collection_gaps import detect_capture_gaps, scan_capture_gaps


class CaptureGapDetectionTests(unittest.TestCase):
    def test_detects_only_capture_intervals_longer_than_threshold(self):
        start = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        captures = [
            start,
            start + timedelta(minutes=2),
            start + timedelta(minutes=7),
            start + timedelta(minutes=17),
            start + timedelta(minutes=17),
        ]

        gaps = detect_capture_gaps(captures, timedelta(minutes=5))

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["gap_start_at"], start + timedelta(minutes=7))
        self.assertEqual(gaps[0]["gap_end_at"], start + timedelta(minutes=17))
        self.assertEqual(gaps[0]["duration_seconds"], 600)

    def test_ignores_scheduled_daily_pause(self):
        captures = [
            datetime(2026, 11, 27, 23, 58, tzinfo=timezone.utc),
            datetime(2026, 11, 28, 3, 32, tzinfo=timezone.utc),
        ]

        self.assertEqual(detect_capture_gaps(captures), [])

    def test_splits_unexpected_gaps_around_scheduled_pause(self):
        captures = [
            datetime(2026, 11, 27, 23, 50, tzinfo=timezone.utc),
            datetime(2026, 11, 28, 3, 40, tzinfo=timezone.utc),
        ]

        gaps = detect_capture_gaps(captures)

        self.assertEqual(
            [(gap["gap_start_at"], gap["gap_end_at"], gap["duration_seconds"]) for gap in gaps],
            [
                (
                    datetime(2026, 11, 27, 23, 50, tzinfo=timezone.utc),
                    datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc),
                    600,
                ),
                (
                    datetime(2026, 11, 28, 3, 30, tzinfo=timezone.utc),
                    datetime(2026, 11, 28, 3, 40, tzinfo=timezone.utc),
                    600,
                ),
            ],
        )

    def test_ignores_gaps_entirely_inside_scheduled_pause(self):
        captures = [
            datetime(2026, 11, 28, 1, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 28, 3, 0, tzinfo=timezone.utc),
        ]

        self.assertEqual(detect_capture_gaps(captures), [])

    def test_scan_includes_already_processed_archives_and_deduplicates_snapshots(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_dir = Path(temporary_directory)
            archive_path = input_dir / "processed_archives" / "2026-11-28.tar.gz"
            archive_path.parent.mkdir()
            capture_names = (
                "20261128T141204.266570Z.json",
                "20261128T182144.917776Z.json",
            )
            with tarfile.open(archive_path, "w:gz") as archive:
                for name in capture_names:
                    member = tarfile.TarInfo(name)
                    member.size = 1
                    archive.addfile(member, io.BytesIO(b"x"))
            (input_dir / "20261128T141204.266570Z.json").write_text("{}", encoding="utf-8")

            gaps = scan_capture_gaps(
                input_dir,
                threshold=timedelta(minutes=5),
                date_from=datetime(2026, 11, 28).date(),
                date_to=datetime(2026, 11, 28).date(),
            )

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["duration_seconds"], 14981)

    def test_scan_ignores_timestamped_alert_archives(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_dir = Path(temporary_directory)
            captures = (
                "20261128T120000.000000Z.json",
                "20261128T121000.000000Z.json",
            )
            for name in captures:
                (input_dir / name).write_text("{}", encoding="utf-8")

            alerts_dir = input_dir / "alerts_archive"
            alerts_dir.mkdir()
            (alerts_dir / "20261128T120500.000000Z.json").write_text("[]", encoding="utf-8")

            gaps = scan_capture_gaps(input_dir, threshold=timedelta(minutes=5))

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["duration_seconds"], 600)


if __name__ == "__main__":
    unittest.main()