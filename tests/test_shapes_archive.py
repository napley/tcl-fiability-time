"""Archive des tracés (V4) : une copie par version, sans réseau dans les tests."""

import io
import json
import lzma
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from scripts.shapes_archive import BUS_TRACKER_URL, WFS_LAYERS, archive_all, archive_bus_tracker, archive_wfs_layer


def bus_tracker_zip(shape_point: str = "45.7600,4.8300") -> bytes:
    """GTFS enrichi au format réel (bus-tracker.fr, 08/12/2026), réduit à une course."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("feed_info.txt", "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,"
                                          "feed_end_date\nTCL,https://www.tcl.fr/,fr,20261207,20270406\n")
        archive.writestr("trips.txt", "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id\n"
                                      "T1,1-T1,520_T1A-080AM_01201002,Debourg,0,s1\n")
        archive.writestr("shapes.txt", "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
                                       f"s1,{shape_point},1\ns1,45.7610,4.8310,2\n")
        archive.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n")
    return buffer.getvalue()


def wfs_layer(last_update: str = "2026-12-08T01:15:00+01:00", lon: float = 4.93198833) -> bytes:
    """Réponse GeoJSON du WFS au format réel (une entité, coordonnées en longitude, latitude)."""
    feature = {
        "type": "Feature", "id": "tcllignebus_2_0_0.3571",
        "geometry": {"type": "MultiLineString", "coordinates": [[[lon, 45.73454117], [4.94, 45.74]]]},
        "properties": {"gid": 3571, "ligne": "32", "code_trace": "32B-2", "sens": "Retour",
                       "nom_version": "Semaine 49 - 2026 V2", "last_update": last_update,
                       "last_update_fme": last_update},
    }
    return json.dumps({"type": "FeatureCollection", "features": [feature], "numberMatched": 1,
                       "numberReturned": 1, "timeStamp": last_update,
                       "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::4326"}}}).encode()


class BusTrackerArchiveTests(unittest.TestCase):
    def test_only_useful_files_are_kept_once_per_version(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            path, created = archive_bus_tracker(directory, bus_tracker_zip(), {"520_T1A-080AM_01201002"})
            self.assertTrue(created)
            self.assertEqual(path.name[:25], "bus-tracker-tcl-20261207-")
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(sorted(archive.namelist()), ["feed_info.txt", "shapes.txt", "trips.txt"])
            # Même contenu (fichier régénéré chaque nuit) : rien de nouveau ; tracé modifié : nouvelle archive.
            self.assertEqual(archive_bus_tracker(directory, bus_tracker_zip()), (path, False))
            other, created = archive_bus_tracker(directory, bus_tracker_zip("45.7700,4.8400"))
            self.assertTrue(created)
            self.assertNotEqual(other, path)

    def test_incomplete_or_corrupt_archives_are_refused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("trips.txt", "trip_id,shape_id\n")
            with self.assertRaisesRegex(ValueError, "incomplet"):
                archive_bus_tracker(Path(temp_dir), buffer.getvalue())
            with self.assertRaises(zipfile.BadZipFile):
                archive_bus_tracker(Path(temp_dir), b"<html>maintenance</html>")
            self.assertEqual(list(Path(temp_dir).iterdir()), [])


class WfsArchiveTests(unittest.TestCase):
    def test_nightly_timestamps_do_not_create_new_versions(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            layer = "tcl_sytral.tcllignebus_2_0_0"
            path, created = archive_wfs_layer(directory, layer, wfs_layer(), date(2026, 12, 8))
            self.assertTrue(created)
            self.assertEqual(json.loads(lzma.decompress(path.read_bytes()))["features"][0]["properties"]["gid"], 3571)
            # Le lendemain, seul last_update a changé : pas de nouvelle archive.
            self.assertEqual(
                archive_wfs_layer(directory, layer, wfs_layer("2026-12-09T01:15:00+01:00"), date(2026, 12, 9)),
                (path, False))
            # Tracé déplacé : nouvelle version, datée du jour.
            moved, created = archive_wfs_layer(directory, layer, wfs_layer(lon=4.95), date(2026, 12, 9))
            self.assertTrue(created)
            self.assertIn("-20261209-", moved.name)

    def test_truncated_or_empty_answers_are_refused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            truncated = json.loads(wfs_layer())
            truncated["numberMatched"] = 1744
            with self.assertRaisesRegex(ValueError, "tronquée"):
                archive_wfs_layer(Path(temp_dir), "couche", json.dumps(truncated).encode(), date(2026, 12, 8))
            with self.assertRaisesRegex(ValueError, "sans tracé"):
                archive_wfs_layer(Path(temp_dir), "couche", b'{"type": "FeatureCollection", "features": []}',
                                  date(2026, 12, 8))


class ArchiveAllTests(unittest.TestCase):
    def test_one_failing_source_does_not_stop_the_others(self):
        def fetch(url):
            if url == BUS_TRACKER_URL:
                raise OSError("réseau indisponible")
            return wfs_layer()

        with tempfile.TemporaryDirectory() as temp_dir:
            failures = archive_all(Path(temp_dir), fetch=fetch, today=date(2026, 12, 8))
            archived = sorted(path.name.split("-")[0] for path in Path(temp_dir).iterdir())

        self.assertEqual(failures, 1)
        self.assertEqual(archived, sorted(WFS_LAYERS))


if __name__ == "__main__":
    unittest.main()
