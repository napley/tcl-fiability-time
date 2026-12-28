import io
import json
import stat
import tempfile
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts import pipeline_request
from scripts.pipeline_request import main, read_request, validate, write_request


class ValidateTests(unittest.TestCase):
    def test_accepts_the_options_of_a_recalculation(self):
        arguments = ["--service-date-from", "2026-12-04", "--service-date-to=2026-12-08", "--line", "C13", "--verbose"]
        self.assertEqual(
            validate(arguments),
            ["--service-date-from", "2026-12-04", "--service-date-to", "2026-12-08", "--line", "C13", "--verbose"],
        )
        self.assertEqual(validate(["--catch-up"]), ["--catch-up"])
        self.assertEqual(validate([]), [])

    def test_refuses_anything_else(self):
        for arguments in (
            ["--input-dir", "/tmp"],                      # option hors recalcul
            ["--state-file=/etc/passwd"],
            ["--service-date", "2026-12-32"],             # date impossible
            ["--service-date", "08/12/2026"],
            ["--service-date", "2026-12-08T00:00"],
            ["--line", "C13; rm"],                        # valeur hors motif
            ["--line", "a b"],
            ["--service-date"],                           # valeur manquante
            ["--verbose=1"],
            ["2026-12-08"],
            "--catch-up",                                 # pas une liste
            [1],
        ):
            with self.subTest(arguments), self.assertRaises(ValueError):
                validate(arguments)


class RequestFileTests(unittest.TestCase):
    def test_round_trip_with_group_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipeline-request.json"
            write_request(path, ["--service-date", "2026-12-08"])
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o660)
            self.assertEqual(read_request(path), ["--service-date", "2026-12-08"])
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_invalid_request_is_not_written_and_a_tampered_one_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipeline-request.json"
            with self.assertRaises(ValueError):
                write_request(path, ["--input-dir", "/tmp"])
            self.assertFalse(path.exists())
            with self.assertRaisesRegex(ValueError, "aucune demande"):
                read_request(path)
            path.write_text(json.dumps({"arguments": ["--gtfs-dir", "/tmp"]}))
            with self.assertRaises(ValueError):
                read_request(path)
            path.write_text("pas du json")
            with self.assertRaisesRegex(ValueError, "illisible"):
                read_request(path)

    def test_run_executes_the_daily_import_with_the_validated_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipeline-request.json"
            write_request(path, ["--service-date", "2026-12-08"])
            with patch.object(pipeline_request.os, "execv") as execv, \
                    patch.object(pipeline_request.os, "chdir"), \
                    patch.dict(pipeline_request.os.environ, {}, clear=False), redirect_stdout(io.StringIO()):
                pipeline_request.os.environ.pop("CACHE_DIRECTORY", None)
                main(["run", str(path)])
            executable, command = execv.call_args.args
            self.assertEqual(command[0], executable)
            self.assertEqual(command[2:], [str(pipeline_request.AGGREGATE_SCRIPT), "--daily-import", "--service-date", "2026-12-08"])

    def test_temporary_files_go_to_the_unit_cache_directory(self):
        command = pipeline_request.command(["--service-date", "2026-12-08"], {"CACHE_DIRECTORY": "/var/cache/tcl-pipeline"})
        self.assertEqual(command[3:], ["--daily-import", "--output-dir", "/var/cache/tcl-pipeline", "--service-date", "2026-12-08"])
        self.assertNotIn("--output-dir", pipeline_request.command([], {}))

    def test_cli_reports_refusals(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipeline-request.json"
            with redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(main(["write", str(path), "--input-dir", "/tmp"]), 1)
                self.assertEqual(main(["run", str(path)]), 1)
                self.assertEqual(main(["autre"]), 2)
            self.assertIn("option non permise", errors.getvalue())


class ParallelTests(unittest.TestCase):
    RANGE = ["--service-date-from", "2026-12-04", "--service-date-to", "2026-12-06"]

    def test_only_an_explicit_range_is_split_by_day(self):
        self.assertEqual(pipeline_request.parallel_dates(self.RANGE),
                         [date(2026, 12, 4), date(2026, 12, 5), date(2026, 12, 6)])
        self.assertIsNone(pipeline_request.parallel_dates(["--service-date", "2026-12-04"]))
        self.assertIsNone(pipeline_request.parallel_dates(["--service-date-from", "2026-12-04"]))
        self.assertIsNone(pipeline_request.parallel_dates([*self.RANGE, "--catch-up"]))
        self.assertIsNone(pipeline_request.parallel_dates(
            ["--service-date-from", "2026-12-04", "--service-date-to", "2026-12-04"]))

    def test_each_day_keeps_the_other_options(self):
        self.assertEqual(pipeline_request.day_arguments([*self.RANGE, "--line", "88", "--verbose"], date(2026, 12, 5)),
                         ["--line", "88", "--verbose", "--service-date", "2026-12-05"])

    def test_the_most_serious_exit_code_wins(self):
        self.assertEqual(pipeline_request.combined_exit([0, 0]), 0)
        self.assertEqual(pipeline_request.combined_exit([0, 3]), 3)
        self.assertEqual(pipeline_request.combined_exit([3, 1, 0]), 1)
        self.assertEqual(pipeline_request.combined_exit([0, -9]), 1)  # tué par un signal

    def test_workers_setting_is_bounded(self):
        self.assertEqual(pipeline_request.workers_from({}), 1)
        self.assertEqual(pipeline_request.workers_from({"PIPELINE_WORKERS": "3"}), 3)
        self.assertEqual(pipeline_request.workers_from({"PIPELINE_WORKERS": "0"}), 1)
        self.assertEqual(pipeline_request.workers_from({"PIPELINE_WORKERS": "abc"}), 1)
        self.assertEqual(pipeline_request.workers_from({"PIPELINE_WORKERS": "64"}), pipeline_request.MAX_WORKERS)

    def test_days_run_in_separate_processes_with_prefixed_logs(self):
        started = []

        def spawn(command, **options):
            # Faux calcul : écrit sa journée, sort avec 3 le 05/12 (passages écartés).
            day = command[command.index("--service-date") + 1]
            started.append(day)
            code = 3 if day == "2026-12-05" else 0
            script = f"print('Pipeline terminé'); print('ligne 2'); raise SystemExit({code})"
            return subprocess.Popen([sys.executable, "-c", script], **options)

        with redirect_stdout(io.StringIO()) as output:
            code = pipeline_request.run_parallel(self.RANGE, pipeline_request.parallel_dates(self.RANGE), 2, spawn)
        self.assertEqual(code, 3)
        self.assertEqual(started, ["2026-12-04", "2026-12-05", "2026-12-06"])
        lines = output.getvalue().splitlines()
        for day in started:
            self.assertIn(f"[{day}] Pipeline terminé", lines)
            self.assertIn(f"[{day}] ligne 2", lines)
        self.assertEqual(lines[-1], "Recalcul en 2 processus : 3 journée(s), 0 en échec, passages estimés écartés le 2026-12-05")

    def test_run_splits_a_range_when_workers_are_set(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipeline-request.json"
            write_request(path, self.RANGE)
            with patch.object(pipeline_request, "run_parallel", return_value=0) as parallel, \
                    patch.object(pipeline_request.os, "execv") as execv, \
                    patch.dict(pipeline_request.os.environ, {"PIPELINE_WORKERS": "3"}), redirect_stdout(io.StringIO()):
                self.assertEqual(main(["run", str(path)]), 0)
            execv.assert_not_called()
            self.assertEqual(parallel.call_args.args[2], 3)


if __name__ == "__main__":
    unittest.main()
