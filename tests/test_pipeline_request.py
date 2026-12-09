import io
import json
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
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


if __name__ == "__main__":
    unittest.main()
