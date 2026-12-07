import io
import os
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.collection_gaps import detect_capture_gaps, scan_capture_gaps


class CaptureGapDetectionTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("COLLECTION_PAUSE_UNTIL", None)
        env_file = patch("scripts.collection_gaps.PROJECT_ENV_FILE", Path("/nonexistent/.env"))
        env_file.start()
        self.addCleanup(env_file.stop)

    def test_switch_date_is_read_from_the_project_env_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            env_file = Path(temporary_directory) / ".env"
            env_file.write_text("POSTGRES_DB=db\nCOLLECTION_PAUSE_UNTIL=2026-12-01\n")
            captures = [
                datetime(2026, 12, 1, 23, 58, tzinfo=timezone.utc),
                datetime(2026, 12, 2, 3, 32, tzinfo=timezone.utc),
            ]
            with patch("scripts.collection_gaps.PROJECT_ENV_FILE", env_file):
                self.assertEqual(len(detect_capture_gaps(captures)), 1)

    def test_night_gaps_count_after_the_switch_to_continuous_collection(self):
        before_switch = [
            datetime(2026, 11, 30, 23, 58, tzinfo=timezone.utc),
            datetime(2026, 12, 1, 3, 32, tzinfo=timezone.utc),
        ]
        after_switch = [
            datetime(2026, 12, 1, 23, 58, tzinfo=timezone.utc),
            datetime(2026, 12, 2, 3, 32, tzinfo=timezone.utc),
        ]
        os.environ["COLLECTION_PAUSE_UNTIL"] = "2026-12-01"

        self.assertEqual(detect_capture_gaps(before_switch), [])
        gaps = detect_capture_gaps(after_switch)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["duration_seconds"], (3 * 60 + 34) * 60)

    def _causes(self, failure_minutes, gap_minutes=60):
        start = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        failures = [start + timedelta(minutes=minute) for minute in failure_minutes]
        gaps = detect_capture_gaps(
            [start, start + timedelta(minutes=gap_minutes)], timedelta(minutes=5), failures
        )
        return [
            (
                int((gap["gap_start_at"] - start).total_seconds() // 60),
                int((gap["gap_end_at"] - start).total_seconds() // 60),
                gap["cause"],
            )
            for gap in gaps
        ]

    def test_gap_without_any_attempt_is_a_collector_outage(self):
        self.assertEqual(self._causes([]), [(0, 60, "collecte")])

    def test_gap_with_regular_failed_attempts_is_an_api_outage(self):
        self.assertEqual(self._causes(range(2, 60, 2)), [(0, 60, "api")])

    def test_server_outage_followed_by_api_failures_is_split(self):
        # Serveur arrêté 40 min, puis l'API échoue jusqu'à la reprise.
        self.assertEqual(
            self._causes([40, 42, 44, 46, 48, 50, 52, 54, 56, 58]),
            [(0, 40, "collecte"), (40, 60, "api")],
        )

    def test_short_failure_tail_is_absorbed_by_the_outage(self):
        # Au redémarrage, un seul appel échoue 2 min avant la reprise.
        self.assertEqual(self._causes([58]), [(0, 60, "collecte")])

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

            with redirect_stdout(io.StringIO()) as output:
                gaps = scan_capture_gaps(
                    input_dir,
                    threshold=timedelta(minutes=5),
                    date_from=datetime(2026, 11, 28).date(),
                    date_to=datetime(2026, 11, 28).date(),
                )

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["duration_seconds"], 14981)
        # Une ligne par archive : la commande ne reste pas muette pendant la lecture.
        self.assertEqual(output.getvalue(), "  Archive 1/1 : 2026-11-28.tar.gz\n")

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