"""Archive des tracés du WFS Grand Lyon (V4) : une copie par version, sans réseau dans les tests."""

import json
import lzma
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.shapes_archive import WFS_LAYERS, archive_all, archive_wfs_layer, version_for_date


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
            if "tcllignetram" in url:
                raise OSError("réseau indisponible")
            return wfs_layer()

        with tempfile.TemporaryDirectory() as temp_dir:
            failures = archive_all(Path(temp_dir), fetch=fetch, today=date(2026, 12, 8))
            archived = sorted(path.name.split("-")[0] for path in Path(temp_dir).iterdir())

        self.assertEqual(failures, 1)
        self.assertEqual(archived, sorted(layer for layer in WFS_LAYERS if "tram" not in layer))



class VersionForDateTests(unittest.TestCase):
    """Version des tracés en vigueur à une date de service (étape 1)."""

    LAYER = "tcl_sytral.tcllignebus_2_0_0"

    def archive(self, directory: Path, day: str, digest: str, layer: str = LAYER) -> Path:
        path = directory / f"{layer}-{day}-{digest}.geojson.xz"
        path.write_bytes(lzma.compress(wfs_layer()))
        return path

    def test_latest_archive_on_or_before_the_date(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            first = self.archive(directory, "20261208", "aaaaaaaaaaaa")
            second = self.archive(directory, "20261215", "bbbbbbbbbbbb")
            self.archive(directory, "20261210", "cccccccccccc", layer="tcl_sytral.tcllignetram_2_0_0")
            self.assertEqual(version_for_date(directory, self.LAYER, date(2026, 12, 14)), first)
            self.assertEqual(version_for_date(directory, self.LAYER, date(2026, 12, 15)), second)
            self.assertEqual(version_for_date(directory, self.LAYER, date(2026, 12, 20)), second)

    def test_dates_before_the_first_archive_use_the_first_one(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            first = self.archive(directory, "20261208", "aaaaaaaaaaaa")
            self.archive(directory, "20261215", "bbbbbbbbbbbb")
            self.assertEqual(version_for_date(directory, self.LAYER, date(2026, 11, 25)), first)

    def test_no_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(version_for_date(Path(temp), self.LAYER, date(2026, 12, 14)))
            self.assertIsNone(version_for_date(Path(temp) / "absent", self.LAYER, date(2026, 12, 14)))

    def test_temporary_files_and_other_names_are_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            first = self.archive(directory, "20261208", "aaaaaaaaaaaa")
            (directory / f".{self.LAYER}-20261215-bbbbbbbbbbbb.geojson.xz.abc.tmp").write_bytes(b"")
            (directory / f"{self.LAYER}-notes.txt").write_text("x")
            self.assertEqual(version_for_date(directory, self.LAYER, date(2026, 12, 20)), first)


if __name__ == "__main__":
    unittest.main()
