import fcntl
import io
import json
import lzma
import os
import tarfile
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from scripts.collect_tcl_passages import AUTH_FAILURE_EXIT_CODE, AuthFailureTracker
from scripts.collect_vehicle_positions import (
    archive_completed_vehicle_days,
    collect_vehicles,
    convert_legacy_vehicle_archive,
    convert_legacy_vehicle_archives,
    fetch_vehicles_once,
    vehicle_count,
    write_vehicles_snapshot,
)
from scripts.env_files import vehicles_dir

# Forme réelle d'une réponse (instantané du 02/12/2026, voir doc/api-donnees-grand-lyon.md, section 5).
SIRI_RESPONSE = {
    "Siri": {
        "ServiceDelivery": {
            "ResponseTimestamp": "2026-12-02T09:15:52.981961941Z",
            "VehicleMonitoringDelivery": [{
                "VehicleActivity": [{
                    "RecordedAtTime": "2026-12-02T09:15:40Z",
                    "MonitoredVehicleJourney": {
                        "LineRef": {"value": "ActIV:Line::109:SYTRAL"},
                        "DirectionRef": {"value": "inbound"},
                        "FramedVehicleJourneyRef": {
                            "DatedVehicleJourneyRef": "ActIV:VehicleJourney::109_109A-002AM_00301011:LOC",
                        },
                        "VehicleLocation": {"Longitude": 4.8357, "Latitude": 45.764},
                        "VehicleRef": {"value": "ActIV:Vehicle:Bus:3634:LOC"},
                        "Delay": "PT1M5S",
                    },
                }],
            }],
        },
    },
}


class FakeResponse(io.BytesIO):
    def getheader(self, name, default=None):
        return default

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class VehicleSnapshotTests(unittest.TestCase):
    def test_counts_vehicles_of_a_siri_lite_response(self):
        self.assertEqual(vehicle_count(SIRI_RESPONSE), 1)
        with self.assertRaises(ValueError):
            vehicle_count({"values": []})  # réponse du datapusher, pas du flux SIRI Lite

    def test_snapshot_is_compressed_and_named_by_utc_time(self):
        body = json.dumps(SIRI_RESPONSE).encode("utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_vehicles_snapshot(
                Path(temp_dir), datetime(2026, 12, 2, 9, 15, 52, tzinfo=timezone.utc), body,
            )

            self.assertEqual(path.name, "20261202T091552.000000Z.vm.json.xz")
            self.assertEqual(lzma.decompress(path.read_bytes()), body)

    def test_fetch_writes_a_snapshot_or_a_failure_marker(self):
        request = Request("https://example.invalid/vehicle-monitoring.json")
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            body = json.dumps(SIRI_RESPONSE).encode("utf-8")
            with patch("scripts.collect_vehicle_positions.urlopen", return_value=FakeResponse(body)):
                self.assertIsNotNone(fetch_vehicles_once(request, output_dir))
            with patch("scripts.collect_vehicle_positions.urlopen", side_effect=URLError("DNS")):
                self.assertIsNone(fetch_vehicles_once(request, output_dir))

            self.assertEqual(
                sorted(path.name.rsplit(".", 1)[-1] for path in output_dir.iterdir()), ["error", "xz"],
            )

    def test_an_isolated_401_is_retried_but_a_lasting_one_stops_the_collector(self):
        # 05/12/2026 à 00:36 UTC : un seul 401, identifiants valides, collecte arrêtée 2 jours et demi.
        request = Request("https://example.invalid/vehicle-monitoring.json")
        now = [0.0]
        tracker = AuthFailureTracker(tolerance=1800, clock=lambda: now[0])
        unauthorized = HTTPError(request.full_url, 401, "Unauthorized", {}, None)
        body = json.dumps(SIRI_RESPONSE).encode("utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            with patch("scripts.collect_vehicle_positions.urlopen", side_effect=unauthorized):
                self.assertIsNone(fetch_vehicles_once(request, output_dir, tracker))
            now[0] = 60
            with patch("scripts.collect_vehicle_positions.urlopen", return_value=FakeResponse(body)):
                self.assertIsNotNone(fetch_vehicles_once(request, output_dir, tracker))

            # Après un succès, la tolérance repart de zéro ; des refus continus pendant 30 min arrêtent.
            for now[0] in (100, 1000):
                with patch("scripts.collect_vehicle_positions.urlopen", side_effect=unauthorized):
                    self.assertIsNone(fetch_vehicles_once(request, output_dir, tracker))
            now[0] = 1900
            with patch("scripts.collect_vehicle_positions.urlopen", side_effect=unauthorized):
                with self.assertRaises(SystemExit) as stopped:
                    fetch_vehicles_once(request, output_dir, tracker)
            self.assertEqual(stopped.exception.code, AUTH_FAILURE_EXIT_CODE)
            self.assertEqual(len(list(output_dir.glob("*.error"))), 4)

    def test_completed_days_are_archived_and_removed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            body = json.dumps(SIRI_RESPONSE).encode("utf-8")
            yesterday = write_vehicles_snapshot(output_dir, datetime(2026, 12, 2, 23, 59, tzinfo=timezone.utc), body)
            today = write_vehicles_snapshot(output_dir, datetime(2026, 12, 3, 0, 0, 30, tzinfo=timezone.utc), body)

            archives = archive_completed_vehicle_days(output_dir, date(2026, 12, 3))

            # Même format que les passages : JSON décompressés dans une archive xz du jour.
            self.assertEqual([path.name for path in archives], ["2026-12-02.vm.tar.xz"])
            self.assertFalse(yesterday.exists())
            self.assertTrue(today.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertEqual(archive.getnames(), ["20261202T235900.000000Z.vm.json"])
                self.assertEqual(archive.extractfile("20261202T235900.000000Z.vm.json").read(), body)

    def test_legacy_archives_are_converted_and_verified(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            body = json.dumps(SIRI_RESPONSE).encode("utf-8")
            snapshot = write_vehicles_snapshot(output_dir, datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc), body)
            marker = output_dir / "20261204T100100.000000Z.error"
            marker.write_text("HTTP 503", encoding="utf-8")
            legacy = output_dir / "2026-12-04.vm.tar"
            with tarfile.open(legacy, "w") as archive:  # ancien format : instantanés déjà en xz
                for path in (snapshot, marker):
                    archive.add(path, arcname=path.name)
            snapshot.unlink()
            marker.unlink()

            converted = convert_legacy_vehicle_archive(legacy)

            self.assertEqual(converted.name, "2026-12-04.vm.tar.xz")
            self.assertFalse(legacy.exists())
            with tarfile.open(converted, "r:xz") as archive:
                self.assertEqual(
                    archive.getnames(), ["20261204T100000.000000Z.vm.json", "20261204T100100.000000Z.error"],
                )
                self.assertEqual(archive.extractfile("20261204T100000.000000Z.vm.json").read(), body)
                self.assertEqual(archive.extractfile("20261204T100100.000000Z.error").read(), b"HTTP 503")
            with self.assertRaises(FileExistsError):
                legacy.write_bytes(b"")
                convert_legacy_vehicle_archive(legacy)


    def test_an_archive_being_converted_elsewhere_is_skipped(self):
        # 08/12/2026 : deux conversions lancées en parallèle ; la seconde a planté sur les
        # archives déjà converties et supprimées par la première.
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            legacy = output_dir / "2026-12-04.vm.tar"
            with tarfile.open(legacy, "w"):
                pass
            with legacy.open("rb") as other_process, redirect_stdout(io.StringIO()) as output:
                fcntl.flock(other_process, fcntl.LOCK_EX)
                self.assertEqual(convert_legacy_vehicle_archives(output_dir), 0)
            self.assertIn("conversion en cours dans un autre processus", output.getvalue())
            self.assertTrue(legacy.exists())
            self.assertFalse((output_dir / "2026-12-04.vm.tar.xz").exists())

class _StopLoop(Exception):
    """Sort de la boucle infinie de `collect_vehicles` après le nombre de cycles voulu."""


class CollectVehiclesStatusTests(unittest.TestCase):
    def _run(self, output_dir, recorder, outcomes, on_sleep=None):
        pending = list(outcomes)

        def urlopen(*_args, **_kwargs):
            outcome = pending.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return FakeResponse(outcome)

        def sleep(_seconds):
            if on_sleep and not pending:  # appelé au dernier cycle seulement
                on_sleep()
            if not pending:
                raise _StopLoop

        with (
            patch("scripts.collect_vehicle_positions.urlopen", side_effect=urlopen),
            patch("scripts.collect_vehicle_positions.time.sleep", side_effect=sleep),
            patch("scripts.collect_vehicle_positions.archive_completed_vehicle_days", return_value=[]),
            redirect_stdout(io.StringIO()),
            self.assertRaises(_StopLoop),
        ):
            collect_vehicles(output_dir, 30, "u", "p", status_recorder=recorder)

    def test_snapshot_success_submits_status_record(self):
        body = json.dumps(SIRI_RESPONSE).encode("utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            recorder = MagicMock()
            self._run(Path(temp_dir), recorder, [body])
            recorder.success.assert_called_once_with()

        with tempfile.TemporaryDirectory() as temp_dir:
            recorder = MagicMock()
            error = HTTPError("https://example.invalid", 503, "Service Unavailable", {}, None)
            self._run(Path(temp_dir), recorder, [error])
            recorder.success.assert_not_called()

    def test_status_recorder_blocked_does_not_delay_the_snapshot(self):
        body = json.dumps(SIRI_RESPONSE).encode("utf-8")
        release = threading.Event()
        recorder = MagicMock()
        recorder.success.side_effect = lambda: release.wait(5)
        seen = {}
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            started = time.monotonic()

            def on_sleep():
                seen["elapsed"] = time.monotonic() - started
                seen["snapshots"] = len(list(output_dir.glob("*.vm.json.xz")))
                release.set()

            self._run(output_dir, recorder, [body], on_sleep)
        self.assertEqual(seen["snapshots"], 1)
        self.assertLess(seen["elapsed"], 1)

    def test_blocked_status_write_is_never_queued_twice(self):
        body = json.dumps(SIRI_RESPONSE).encode("utf-8")
        release = threading.Event()
        recorder = MagicMock()
        recorder.success.side_effect = lambda: release.wait(5)
        with tempfile.TemporaryDirectory() as temp_dir:
            self._run(Path(temp_dir), recorder, [body, body], release.set)
        self.assertEqual(recorder.success.call_count, 1)


class VehiclesDirTests(unittest.TestCase):
    def test_default_is_next_to_the_data_dir_never_inside(self):
        with patch.dict(os.environ, {"TCL_DATA_DIR": "/srv/tcl/data"}, clear=False):
            os.environ.pop("TCL_VEHICLES_DIR", None)
            self.assertEqual(vehicles_dir(), Path("/srv/tcl/data-vehicles"))
        with patch.dict(os.environ, {"TCL_VEHICLES_DIR": "/srv/positions", "TCL_DATA_DIR": "/srv/tcl/data"}):
            self.assertEqual(vehicles_dir(), Path("/srv/positions"))


if __name__ == "__main__":
    unittest.main()
