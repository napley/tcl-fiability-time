import io
import sys
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from scripts import task_status
from scripts.task_status import ThrottledSuccess, record_attempt, record_success

AT = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


class OperationalError(Exception):
    pass


class UndefinedTable(Exception):
    pass


def driver(connect):
    """Faux module psycopg (le pilote n'est pas installé dans l'environnement de test)."""
    return {"psycopg": SimpleNamespace(
        connect=connect, OperationalError=OperationalError,
        errors=SimpleNamespace(UndefinedTable=UndefinedTable),
    )}


def fake_connect(execute_error=None):
    """Faux psycopg.connect : renvoie (connect, curseur) pour inspecter les requêtes."""
    cursor = MagicMock()
    if execute_error:
        cursor.execute.side_effect = execute_error
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.cursor.return_value.__enter__.return_value = cursor
    return MagicMock(return_value=connection), cursor


class TaskStatusTest(unittest.TestCase):
    def setUp(self):
        task_status._last_warning = None

    def test_success_upserts_success_and_attempt(self):
        connect, cursor = fake_connect()
        with patch.dict(sys.modules, driver(connect)):
            self.assertTrue(record_success("collect", AT, {}))
        query, params = cursor.execute.call_args.args
        self.assertIn("ON CONFLICT (task)", query)
        self.assertEqual(params, ("collect", AT, AT, True))

    def test_attempt_started_records_null_result(self):
        connect, cursor = fake_connect()
        with patch.dict(sys.modules, driver(connect)):
            self.assertTrue(record_attempt("aggregate", None, AT, {}))
        query, params = cursor.execute.call_args.args
        self.assertEqual(params, ("aggregate", AT, None))
        self.assertNotIn("last_success_at", query.split("DO UPDATE")[1])

    def test_database_down_returns_false_without_raising(self):
        connect = MagicMock(side_effect=OperationalError("down"))
        with patch.dict(sys.modules, driver(connect)), redirect_stderr(io.StringIO()):
            self.assertFalse(record_success("collect", AT, {}))

    def test_missing_table_returns_false(self):
        connect, _ = fake_connect(UndefinedTable("absente"))
        with patch.dict(sys.modules, driver(connect)), redirect_stderr(io.StringIO()):
            self.assertFalse(record_success("collect", AT, {}))

    def test_missing_driver_returns_false(self):
        with patch.dict(sys.modules, {"psycopg": None}), redirect_stderr(io.StringIO()):
            self.assertFalse(record_success("collect", AT, {}))

    def test_warning_printed_at_most_once_per_hour(self):
        connect = MagicMock(side_effect=OperationalError("down"))
        stderr = io.StringIO()
        with patch.dict(sys.modules, driver(connect)), redirect_stderr(stderr), \
                patch("time.monotonic", side_effect=[0.0, 300.0, 600.0]):
            for _ in range(3):
                record_success("collect", AT, {})
        self.assertEqual(len(stderr.getvalue().strip().splitlines()), 1)

    def test_connect_uses_short_timeout(self):
        connect, _ = fake_connect()
        with patch.dict(sys.modules, driver(connect)):
            record_success("collect", AT, {"host": "h"})
        self.assertEqual(connect.call_args.kwargs["connect_timeout"], 2)

    def test_queries_are_bounded_by_statement_and_lock_timeouts(self):
        connect, _ = fake_connect()
        with patch.dict(sys.modules, driver(connect)):
            record_attempt("aggregate", None, AT, {"host": "h"})
        options = connect.call_args.kwargs["options"]
        self.assertIn("statement_timeout=5000", options)
        self.assertIn("lock_timeout=2000", options)

    def test_throttled_success_writes_first_then_once_per_minute(self):
        times = iter([0, 10, 59, 61])
        recorder = MagicMock()
        throttle = ThrottledSuccess("collect", recorder=recorder, clock=lambda: next(times))
        for _ in range(4):
            throttle.success()
        self.assertEqual(recorder.call_count, 2)


if __name__ == "__main__":
    unittest.main()
