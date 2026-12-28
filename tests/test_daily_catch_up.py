import argparse
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from scripts.aggregate_tcl_passages import (
    _run_catch_up,
    last_closed_service_date,
    late_observations_exit,
    main,
)

PARIS = ZoneInfo("Europe/Paris")
BUFFER = timedelta(hours=2, minutes=10)


def gtfs_with_last_arrival(arrival_time_sec: int) -> dict:
    return {
        "trip_schedules": {"night": {
            "departure_time_sec": arrival_time_sec - 3600,
            "arrival_time_sec": arrival_time_sec,
        }},
        "calendar": [],
        "calendar_dates": [],
    }


class LastClosedServiceDateTests(unittest.TestCase):
    def test_last_evening_trip_keeps_the_day_open_until_its_arrival_plus_buffer(self):
        # Dernier départ 23:30, arrivée 00:30 le lendemain.
        gtfs = gtfs_with_last_arrival(24 * 3600 + 30 * 60)

        # Date de service du 01/12 : fermeture le 02/12 à 02:40.
        self.assertEqual(
            last_closed_service_date(gtfs, BUFFER, datetime(2026, 12, 2, 2, 30, tzinfo=PARIS)),
            date(2026, 11, 30),
        )
        self.assertEqual(
            last_closed_service_date(gtfs, BUFFER, datetime(2026, 12, 2, 9, 0, tzinfo=PARIS)),
            date(2026, 12, 1),
        )


class CatchUpTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state_file = Path(directory.name) / "state.json"
        self.gtfs = gtfs_with_last_arrival(26 * 3600)
        self.now = datetime(2026, 12, 5, 9, 0, tzinfo=PARIS)

    def _args(self, record_task="aggregate"):
        return argparse.Namespace(
            record_task=record_task,
            state_file=self.state_file,
            service_date_close_buffer_hours=2.0,
            service_date_from=None,
            service_date_to=None,
        )

    def _run(self, status=0, record_task="aggregate", error=None):
        calls = []
        self.recorded = []

        def fake_daily_import(args, gtfs, username, password):
            calls.append((args.service_date_from, args.service_date_to))
            if error:
                raise error
            return status

        with patch("scripts.aggregate_tcl_passages._run_daily_import", side_effect=fake_daily_import), \
                patch("scripts.aggregate_tcl_passages.record_attempt",
                      side_effect=lambda *a, **k: self.recorded.append(("attempt",) + a)), \
                patch("scripts.aggregate_tcl_passages.record_success",
                      side_effect=lambda *a, **k: self.recorded.append(("success",) + a)):
            with redirect_stdout(io.StringIO()):
                result = _run_catch_up(self._args(record_task), self.gtfs, "u", "p", now=self.now)
        return result, calls

    def _write_state(self, service_date: str):
        self.state_file.write_text(json.dumps({"last_imported_service_date": service_date}))

    def _state(self):
        return json.loads(self.state_file.read_text())["last_imported_service_date"]

    def test_import_with_set_aside_passages_still_advances_the_state(self):
        # Code 3 : dates importées, passages tardifs écartés ; l'alerte part, l'état avance.
        self._write_state("2026-12-02")
        result, calls = self._run(status=3)
        self.assertEqual(result, 3)
        self.assertEqual(calls, [(date(2026, 12, 3), date(2026, 12, 4))])
        self.assertEqual(self._state(), "2026-12-04")

    def test_first_run_imports_only_the_last_closed_date(self):
        result, calls = self._run()

        self.assertEqual((result, calls), (0, [(date(2026, 12, 4), date(2026, 12, 4))]))
        self.assertEqual(self._state(), "2026-12-04")

    def test_catches_up_every_date_missed_since_the_last_success(self):
        self._write_state("2026-12-01")

        _, calls = self._run()

        self.assertEqual(calls, [(date(2026, 12, 2), date(2026, 12, 4))])
        self.assertEqual(self._state(), "2026-12-04")

    def test_nothing_to_do_when_up_to_date(self):
        self._write_state("2026-12-04")

        result, calls = self._run()

        self.assertEqual((result, calls), (0, []))

    def test_failure_keeps_the_state_for_the_next_run(self):
        self._write_state("2026-12-01")

        result, _ = self._run(status=1)

        self.assertEqual(result, 1)
        self.assertEqual(self._state(), "2026-12-01")

    def test_records_attempt_then_success(self):
        self._run(status=0)
        self.assertEqual(self.recorded, [("attempt", "aggregate", None), ("success", "aggregate")])

    def test_import_with_warnings_counts_as_success(self):
        self._run(status=3)
        self.assertIn(("success", "aggregate"), self.recorded)

    def test_failure_records_failed_attempt(self):
        self._run(status=1)
        self.assertIn(("attempt", "aggregate", False), self.recorded)
        self.assertNotIn(("success", "aggregate"), self.recorded)

    def test_exception_records_failure_and_reraises(self):
        with self.assertRaises(RuntimeError):
            self._run(error=RuntimeError("panne"))
        self.assertEqual(self.recorded[-1], ("attempt", "aggregate", False))

    def test_nothing_to_do_records_nothing(self):
        self._write_state("2026-12-04")
        self._run()
        self.assertEqual(self.recorded, [])

    def test_without_record_task_records_nothing(self):
        self._run(status=0, record_task=None)
        self.assertEqual(self.recorded, [])

    def test_main_records_failure_when_gtfs_missing(self):
        argv = ["aggregate_tcl_passages.py", "--daily-import", "--catch-up", "--record-task", "aggregate",
                "--output-dir", str(self.state_file.parent), "--state-file", str(self.state_file),
                "--gtfs-dir", str(self.state_file.parent)]
        recorded = []
        with patch.dict("os.environ", {"COLLECTION_PAUSE_UNTIL": ""}), \
                patch("sys.argv", argv), \
                patch("scripts.aggregate_tcl_passages.load_env_files"), \
                patch("scripts.aggregate_tcl_passages._load_run_gtfs", return_value=(None, None, None)), \
                patch("scripts.aggregate_tcl_passages.record_attempt",
                      side_effect=lambda *a, **k: recorded.append(a)), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main()
        self.assertEqual(code, 1)
        self.assertEqual(recorded, [("aggregate", False)])


class LateObservationsExitTests(unittest.TestCase):
    def test_only_estimated_passages_make_the_service_fail(self):
        self.assertEqual(late_observations_exit([]), 0)
        self.assertEqual(late_observations_exit([{"type": "T"}, {"type": "T"}]), 0)
        self.assertEqual(late_observations_exit([{"type": "T"}, {"type": "E"}]), 3)


if __name__ == "__main__":
    unittest.main()
