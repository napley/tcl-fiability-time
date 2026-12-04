import io
import json
import lzma
import os
import tarfile
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request

from scripts.collect_vehicle_positions import (
    archive_completed_vehicle_days,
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

    def test_completed_days_are_archived_and_removed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            body = json.dumps(SIRI_RESPONSE).encode("utf-8")
            yesterday = write_vehicles_snapshot(output_dir, datetime(2026, 12, 2, 23, 59, tzinfo=timezone.utc), body)
            today = write_vehicles_snapshot(output_dir, datetime(2026, 12, 3, 0, 0, 30, tzinfo=timezone.utc), body)

            archives = archive_completed_vehicle_days(output_dir, date(2026, 12, 3))

            self.assertEqual([path.name for path in archives], ["2026-12-02.vm.tar"])
            self.assertFalse(yesterday.exists())
            self.assertTrue(today.exists())
            with tarfile.open(archives[0]) as archive:
                self.assertEqual(archive.getnames(), [yesterday.name])


class VehiclesDirTests(unittest.TestCase):
    def test_default_is_next_to_the_data_dir_never_inside(self):
        with patch.dict(os.environ, {"TCL_DATA_DIR": "/srv/tcl/data"}, clear=False):
            os.environ.pop("TCL_VEHICLES_DIR", None)
            self.assertEqual(vehicles_dir(), Path("/srv/tcl/data-vehicles"))
        with patch.dict(os.environ, {"TCL_VEHICLES_DIR": "/srv/positions", "TCL_DATA_DIR": "/srv/tcl/data"}):
            self.assertEqual(vehicles_dir(), Path("/srv/positions"))


if __name__ == "__main__":
    unittest.main()
