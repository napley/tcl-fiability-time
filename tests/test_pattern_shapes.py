"""Tronçons des motifs de course en base (V4, doc/archives/plan-v4.md, étape 4), sans base ni réseau."""

import hashlib
import json
import lzma
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.pattern_shapes import (
    DATES_QUERY,
    EXISTING_QUERY,
    PATTERN_SHAPES_UPSERT,
    PATTERNS_QUERY,
    pattern_row,
    run,
    rows_for_date,
    shapes_version,
    simplify,
    stops_key,
)
from scripts.shape_matching import load_shapes

BUS_LAYER = "tcl_sytral.tcllignebus_2_0_0"
TRAM_LAYER = "tcl_sytral.tcllignetram_2_0_0"

# Trois arrêts le long d'une rue est-ouest à 45,76° N (environ 390 m entre deux arrêts).
STOP_IDS = ["30001", "30002", "30003"]


def gtfs(stop_ids=STOP_IDS, with_coordinates=True):
    """GTFS chargé (`gtfs_loader.load_gtfs_file`), réduit à ce que lit le calcul."""
    stops = {
        stop_id: {"stop_name": f"Arrêt {index}", "parent_station": None,
                  **({"stop_lat": 45.76, "stop_lon": 4.830 + 0.005 * index} if with_coordinates else {})}
        for index, stop_id in enumerate(stop_ids)
    }
    return {
        "routes": {"C13A": {"route_short_name": "C13", "route_long_name": "", "route_type": "3"}},
        "trip_schedules": {"1234_C13A_00701016": {"trip_id": "1234_C13A_00701016", "route_id": "C13A"}},
        "stops": stops,
    }


def wfs_document(coordinates, line="C13", gid=3571):
    """Couche du WFS au format réel (MultiLineString, longitude puis latitude)."""
    return {"type": "FeatureCollection", "numberMatched": 1, "features": [{
        "type": "Feature", "id": f"tcllignebus_2_0_0.{gid}",
        "geometry": {"type": "MultiLineString", "coordinates": [coordinates]},
        "properties": {"gid": gid, "ligne": line, "code_trace": f"{line}-1", "sens": "Aller",
                       "type_trace": "NOM", "nom_version": "Semaine 51 - 2026 V1"},
    }]}


def write_layer(directory: Path, layer: str, day: str, document: dict) -> Path:
    path = directory / f"{layer}-{day}-0123456789ab.geojson.xz"
    path.write_bytes(lzma.compress(json.dumps(document).encode()))
    return path


# Tracé de la rue, avec un léger crochet entre le deuxième et le troisième arrêt.
STREET = [[4.829, 45.76], [4.836, 45.76], [4.8375, 45.7604], [4.839, 45.76], [4.842, 45.76]]


def shapes_for(document) -> dict:
    with tempfile.TemporaryDirectory() as temp:
        return load_shapes([write_layer(Path(temp), BUS_LAYER, "20261215", document)])


class StopsKeyTests(unittest.TestCase):
    def test_key_is_the_md5_computed_by_the_site_in_sql(self):
        # Côté site : md5(array_to_string(stop_ids, '|')).
        self.assertEqual(stops_key(STOP_IDS), hashlib.md5(b"30001|30002|30003").hexdigest())
        self.assertNotEqual(stops_key(STOP_IDS), stops_key(list(reversed(STOP_IDS))))


class SimplifyTests(unittest.TestCase):
    def test_points_within_tolerance_are_dropped_corners_kept(self):
        points = [(0, 0), (100, 1), (200, 0), (200, 100)]
        self.assertEqual(simplify(points, 5.0), [(0, 0), (200, 0), (200, 100)])

    def test_short_lines_are_kept(self):
        self.assertEqual(simplify([(0, 0), (10, 0)], 5.0), [(0, 0), (10, 0)])


class ShapesVersionTests(unittest.TestCase):
    def test_version_is_the_latest_layer_in_force(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            bus = write_layer(directory, BUS_LAYER, "20261208", wfs_document(STREET))
            tram = write_layer(directory, TRAM_LAYER, "20261215", wfs_document(STREET, line="T1"))
            write_layer(directory, TRAM_LAYER, "20261220", wfs_document(STREET, line="T1"))
            valid_from, paths = shapes_version(directory, date(2026, 12, 16))
            self.assertEqual(valid_from, date(2026, 12, 15))
            self.assertEqual(sorted(paths), sorted([bus, tram]))

    def test_dates_before_the_archives_use_the_first_ones(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            write_layer(directory, BUS_LAYER, "20261208", wfs_document(STREET))
            self.assertEqual(shapes_version(directory, date(2026, 11, 25))[0], date(2026, 12, 8))
            self.assertEqual(shapes_version(directory / "absent", date(2026, 12, 8)), (None, []))


class PatternRowTests(unittest.TestCase):
    def test_segments_follow_the_route_in_longitude_latitude(self):
        row = pattern_row(STOP_IDS, "C13", gtfs()["stops"], shapes_for(wfs_document(STREET)), date(2026, 12, 15))
        key, valid_from, line, gid, segments = row
        self.assertEqual((key, valid_from, line, gid), (stops_key(STOP_IDS), date(2026, 12, 15), "C13", "3571"))
        segments = json.loads(segments)
        self.assertEqual(len(segments), len(STOP_IDS) - 1)
        self.assertTrue(all(segment["on_route"] for segment in segments))
        first, second = segments
        self.assertAlmostEqual(first["coordinates"][0][0], 4.830, places=5)
        self.assertAlmostEqual(first["coordinates"][-1][0], 4.835, places=5)
        self.assertEqual(first["coordinates"][-1], second["coordinates"][0])
        # Le crochet du tracé (4.8375, 45.7604) est gardé : 44 m, bien au-delà de 5 m.
        self.assertIn([4.8375, 45.7604], second["coordinates"])
        # Coordonnées arrondies au millionième de degré (environ 10 cm).
        self.assertTrue(all(len(str(value).split(".")[1]) <= 6
                            for segment in segments for point in segment["coordinates"] for value in point))

    def test_without_route_segments_are_straight_lines_between_stops(self):
        far = [[4.829, 45.77], [4.842, 45.77]]                    # 1,1 km au nord
        row = pattern_row(STOP_IDS, "C13", gtfs()["stops"], shapes_for(wfs_document(far)), date(2026, 12, 15))
        self.assertIsNone(row[3])
        segments = json.loads(row[4])
        self.assertFalse(any(segment["on_route"] for segment in segments))
        self.assertEqual(segments[0]["coordinates"], [[4.83, 45.76], [4.835, 45.76]])
        # Ligne absente du WFS : segments droits aussi.
        self.assertIsNone(pattern_row(STOP_IDS, "JD858", gtfs()["stops"], {}, date(2026, 12, 15))[3])

    def test_a_stop_without_coordinates_gives_no_row(self):
        self.assertIsNone(pattern_row(STOP_IDS, "C13", gtfs(with_coordinates=False)["stops"], {}, date(2026, 12, 15)))
        self.assertIsNone(pattern_row(["30001"], "C13", gtfs()["stops"], {}, date(2026, 12, 15)))


class RowsForDateTests(unittest.TestCase):
    def test_only_new_patterns_are_computed_once(self):
        patterns = [("1234_C13A_00701016", STOP_IDS), ("1234_C13A_00701016", list(STOP_IDS))]
        shapes = shapes_for(wfs_document(STREET))
        rows, counts = rows_for_date(patterns, set(), gtfs(), shapes, date(2026, 12, 15))
        self.assertEqual(len(rows), 1)
        self.assertEqual(counts["motifs"], 1)
        rows, counts = rows_for_date(patterns, {stops_key(STOP_IDS)}, gtfs(), shapes, date(2026, 12, 15))
        self.assertEqual((rows, counts["deja_calcules"]), ([], 1))

    def test_trips_absent_from_the_gtfs_are_counted_not_computed(self):
        rows, counts = rows_for_date([("inconnue", STOP_IDS)], set(), gtfs(), {}, date(2026, 12, 15))
        self.assertEqual((rows, counts["hors_gtfs"]), ([], 1))

    def test_straight_line_patterns_are_counted(self):
        rows, counts = rows_for_date([("1234_C13A_00701016", STOP_IDS)], set(), gtfs(), {}, date(2026, 12, 15))
        self.assertEqual((len(rows), counts["segments_droits"]), (1, 1))


class FakeConnection:
    """Connexion psycopg factice : réponses par requête, écritures et commits enregistrés."""

    def __init__(self, answers):
        self.answers = answers
        self.written = []
        self.commits = 0

    def cursor(self):
        connection = self

        class Cursor:
            rows = []

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def execute(self, query, parameters=None):
                self.rows = connection.answers[query](parameters)

            def executemany(self, query, rows):
                connection.written.append((query, list(rows)))

            def fetchall(self):
                return self.rows

        return Cursor()

    def commit(self):
        self.commits += 1


class RunTests(unittest.TestCase):
    def run_with(self, existing, shapes_directory, versions=("gtfs",)):
        connection = FakeConnection({
            DATES_QUERY: lambda _: [(date(2026, 12, 16),)],
            PATTERNS_QUERY: lambda _: [("1234_C13A_00701016", STOP_IDS)],
            EXISTING_QUERY: lambda _: [(key,) for key in existing],
        })
        version = SimpleNamespace(path=Path("gtfs.zip")) if versions else None
        with patch("scripts.pattern_shapes.list_versions", return_value=[]), \
                patch("scripts.pattern_shapes.select_version", return_value=version), \
                patch("scripts.pattern_shapes.load_gtfs_file", return_value=gtfs()) as loader:
            written = run(connection, date(2026, 12, 10), date(2026, 12, 17), Path("gtfs"), shapes_directory)
        return written, connection, loader

    def test_missing_patterns_are_written_with_the_version_in_force(self):
        with tempfile.TemporaryDirectory() as temp:
            write_layer(Path(temp), BUS_LAYER, "20261215", wfs_document(STREET))
            written, connection, _ = self.run_with(set(), Path(temp))
        self.assertEqual(written, 1)
        (query, rows), = connection.written
        self.assertEqual(query, PATTERN_SHAPES_UPSERT)
        self.assertEqual(rows[0][:4], (stops_key(STOP_IDS), date(2026, 12, 15), "C13", "3571"))
        self.assertEqual(connection.commits, 1)

    def test_nothing_is_loaded_when_every_pattern_is_known(self):
        with tempfile.TemporaryDirectory() as temp:
            write_layer(Path(temp), BUS_LAYER, "20261215", wfs_document(STREET))
            written, connection, loader = self.run_with({stops_key(STOP_IDS)}, Path(temp))
        self.assertEqual((written, connection.written), (0, []))
        loader.assert_not_called()

    def test_dates_without_shapes_or_gtfs_are_skipped(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(self.run_with(set(), Path(temp))[0], 0)
            write_layer(Path(temp), BUS_LAYER, "20261215", wfs_document(STREET))
            self.assertEqual(self.run_with(set(), Path(temp), versions=())[0], 0)


if __name__ == "__main__":
    unittest.main()
