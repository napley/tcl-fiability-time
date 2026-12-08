import io
import json
import lzma
import tarfile
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.compare_positions import (
    compare_trip,
    default_day,
    distance_m,
    gps_arrival,
    gps_departure,
    gps_passage,
    iter_vehicle_documents,
    vehicle_positions,
)

# Arrêts fictifs alignés vers l'est, à 1 km l'un de l'autre (0,0128° de longitude à 45,76° N).
STEP = 0.0128
STOPS = {f"s{i}": (45.76, 4.80 + i * STEP) for i in range(1, 5)}
DAY = date(2026, 12, 4)


def at(minutes: float) -> datetime:
    return datetime(2026, 12, 4, 8, 0) + timedelta(minutes=minutes)


def along(km: float) -> tuple[float, float]:
    return (45.76, 4.80 + STEP + km * STEP)


def activity(trip_ref: str, recorded: str, lat: float, lon: float, line: str = "115") -> dict:
    # Forme réelle d'une entrée du flux SIRI Lite Vehicle Monitoring (04/12/2026).
    return {
        "RecordedAtTime": recorded,
        "MonitoredVehicleJourney": {
            "LineRef": {"value": f"ActIV:Line::{line}:SYTRAL"},
            "FramedVehicleJourneyRef": {
                "DataFrameRef": {"value": "ActIV:DataFrame::2026.12.04:LOC"},
                "DatedVehicleJourneyRef": f"ActIV:VehicleJourney::{trip_ref}:LOC",
            },
            "VehicleLocation": {"Longitude": lon, "Latitude": lat},
            "VehicleStatus": "IN_PROGRESS",
        },
    }


def document(*activities) -> dict:
    return {"Siri": {"ServiceDelivery": {"VehicleMonitoringDelivery": [{"VehicleActivity": list(activities)}]}}}


class GeometryTests(unittest.TestCase):
    def test_distance_matches_one_kilometre_steps(self):
        self.assertAlmostEqual(distance_m(STOPS["s1"], STOPS["s2"]), 1000, delta=10)

    def test_departure_is_dated_when_the_vehicle_leaves_the_radius(self):
        # Attente à 120 m du poteau (comme aux terminus réels), puis départ entre 8:02 et 8:03.
        track = [(at(0), along(0.12)), (at(1), along(0.12)), (at(2), along(0.2)), (at(3), along(0.6))]
        self.assertEqual(gps_departure(track, STOPS["s1"]), at(2.5))
        # Vu pour la première fois déjà loin : départ inconnu plutôt que deviné.
        self.assertIsNone(gps_departure(track[3:] + [(at(4), along(0.9))], STOPS["s1"]))

    def test_passage_is_the_closest_record_within_80_m(self):
        track = [(at(0), along(0.8)), (at(1), along(0.97)), (at(2), along(1.2))]
        self.assertEqual(gps_passage(track, STOPS["s2"]), at(1))
        self.assertIsNone(gps_passage([(at(0), along(0.5)), (at(1), along(1.5))], STOPS["s2"]))

    def test_arrival_is_dated_when_entering_the_terminus_radius(self):
        track = [(at(0), along(1.5)), (at(1), along(1.8)), (at(2), along(2.0))]
        self.assertEqual(gps_arrival(track, STOPS["s3"]), at(1.5))
        # Relevés trop espacés (plus de 3 min) : pas de datation.
        self.assertIsNone(gps_arrival([(at(0), along(1.5)), (at(5), along(2.0))], STOPS["s3"]))


class VehicleFeedTests(unittest.TestCase):
    def test_positions_decode_escaped_trip_ids_and_use_paris_time(self):
        doc = document(activity("115_115B-001A_x0040__00801009", "2026-12-04T13:42:12.4297039Z", 45.75, 4.83))
        [(line, trip, day, moment, point)] = list(vehicle_positions(doc))
        self.assertEqual((line, trip, day), ("115", "115_115B-001A@_00801009", DAY))
        self.assertEqual(moment, datetime(2026, 12, 4, 14, 42, 12))
        self.assertEqual(point, (45.75, 4.83))

    def test_both_archive_formats_and_loose_files_are_read(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            body = json.dumps(document(activity("t", "2026-12-04T10:00:00Z", 45.7, 4.8))).encode()
            with tarfile.open(directory / "2026-12-03.vm.tar", "w") as archive:  # ancien format
                info = tarfile.TarInfo("20261203T100000.000000Z.vm.json.xz")
                data = lzma.compress(body)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            with tarfile.open(directory / "2026-12-04.vm.tar.xz", "w:xz") as archive:
                info = tarfile.TarInfo("20261204T100000.000000Z.vm.json")
                info.size = len(body)
                archive.addfile(info, io.BytesIO(body))
            (directory / "20261205T100000.000000Z.vm.json.xz").write_bytes(lzma.compress(body))
            (directory / "20261209T100000.000000Z.vm.json.xz").write_bytes(lzma.compress(body))  # hors période

            documents = list(iter_vehicle_documents(directory, date(2026, 12, 3), date(2026, 12, 5)))

        self.assertEqual(len(documents), 3)

    def test_default_day_is_yesterday_in_paris(self):
        self.assertEqual(default_day(datetime.fromisoformat("2026-12-08T23:30:00+00:00")), date(2026, 12, 8))


class CompareTripTests(unittest.TestCase):
    def test_estimates_are_compared_to_gps_at_each_step(self):
        # Course prévue de s1 (8:00) à s4 (8:06), 2 min par arrêt.
        stops = (("s1", "s2", "s3", "s4"), [28800, 28920, 29040, 29160], [28800, 28920, 29040, 29160])
        # Départ réel à 8:02:30 ; passages à 8:04 (s2) et 8:06 (s3) ; arrivée à 8:07:30.
        track = [(at(0), along(0.1)), (at(2), along(0.1)), (at(3), along(0.5)), (at(4), along(1.0)),
                 (at(6), along(2.0)), (at(7), along(2.8)), (at(8), along(3.0))]
        # Le flux annonce l'heure prévue au départ, et +1 min aux arrêts suivants.
        announced = {"s1": at(0), "s2": at(3), "s3": at(5), "s4": at(7)}

        result = compare_trip(stops, STOPS, DAY, announced, track, max_rank=6)

        self.assertEqual(result["depart"], (0, 150))
        self.assertEqual(result["2"], (60, 120))
        self.assertEqual(result["3"], (60, 120))
        self.assertEqual(result["terminus"], (60, 90))
        self.assertNotIn("4", result)  # le dernier arrêt est le terminus


if __name__ == "__main__":
    unittest.main()
