"""Tronçons déviés d'une course de bus suivie par GPS (doc/archives/plan-deviations.md, étape 1)."""

import unittest
from datetime import date, datetime, timedelta

from scripts.aggregation.positions import detect_detours, measure_service_date
from scripts.shape_matching import Shape, match_pattern, to_xy
from tests.test_compare_positions import flat, metres

DAY = date(2026, 12, 4)
START = datetime(2026, 12, 4, 8, 0)
# a → b → c → d → e vers l'est, 500 m entre arrêts.
IDS = ("a", "b", "c", "d", "e")
POINTS = {stop_id: metres(500 * rank) for rank, stop_id in enumerate(IDS)}


def xy(x, y=0):
    lat, lon = metres(x, y)
    return to_xy(lon, lat)


def lonlat(x, y=0):
    lat, lon = metres(x, y)
    return [round(lon, 6), round(lat, 6)]


def shape(*vertices, gid="nominal", trace_type="NOM"):
    return Shape(gid, "C13", trace_type, [xy(x, y) for x, y in vertices])


STRAIGHT = shape((0, 0), (2000, 0))
# Entre b et c, la voie fait un crochet de 400 m vers le nord (courbe entre deux arrêts).
CURVED = shape((0, 0), (500, 0), (600, 400), (900, 400), (1000, 0), (2000, 0))


def track(*records):
    """Relevés toutes les 30 s : (mètres vers l'est, mètres vers le nord)."""
    return [(START + timedelta(seconds=30 * index), metres(x, y)) for index, (x, y) in enumerate(records)]


ON_ROUTE = [(x, 0) for x in range(0, 2001, 250)]
DETOUR = [(0, 0), (250, 0), (500, 0), (750, 300), (1000, 300), (1250, 300), (1500, 0), (1750, 0), (2000, 0)]


class DetectDetoursTests(unittest.TestCase):
    def detours(self, records, first=0, last=4, route=STRAIGHT, points=POINTS):
        projection = match_pattern([xy(500 * rank) for rank in range(5)], [route]).best
        return detect_detours(track(*records), IDS, points, first, last, projection)

    def test_trip_on_its_route_has_no_detour(self):
        self.assertEqual(self.detours(ON_ROUTE), [])

    def test_detour_bracketed_by_records_on_the_route(self):
        # Quitte le tracé après b (500 m), le rejoint à d (1 500 m), 300 m au nord entre les deux.
        self.assertEqual(self.detours(DETOUR), [{
            "from": 1, "to": 3,
            "points": [lonlat(500), lonlat(750, 300), lonlat(1000, 300), lonlat(1250, 300), lonlat(1500)],
        }])

    def test_trace_starts_and_ends_at_the_stops_around_the_detour(self):
        # Quitte le tracé 300 m après b, le rejoint 200 m avant d : la carte remplace b-c et c-d
        # par la trace, qui garde donc les relevés sur le tracé entre b et l'écart, puis jusqu'à d.
        # Véhicule arrêté à 650 m (deux relevés à 5 m) : un seul point.
        records = [(0, 0), (400, 0), (550, 0), (650, 0), (655, 0), (800, 0), (900, 300), (1200, 300),
                   (1300, 0), (1450, 0), (1600, 0), (2000, 0)]
        self.assertEqual(self.detours(records), [{
            "from": 1, "to": 3,
            "points": [lonlat(550), lonlat(655), lonlat(800), lonlat(900, 300), lonlat(1200, 300),
                       lonlat(1300), lonlat(1450)],
        }])

    def test_curve_between_two_stops_is_not_a_detour(self):
        # Le véhicule suit le crochet du tracé, à 400 m de la droite b-c : pas une déviation
        # (avec des segments droits entre arrêts, les trams T3 et T7 étaient « déviés »).
        records = [(0, 0), (250, 0), (500, 0), (600, 400), (750, 400), (900, 400), (1000, 0),
                   (1250, 0), (1500, 0), (1750, 0), (2000, 0)]
        self.assertEqual(self.detours(records, route=CURVED), [])

    def test_leaving_the_curve_is_a_detour(self):
        # Même tracé courbe, véhicule resté sur la droite b-c : à 400 m du tracé.
        # (à 650 m et 850 m, le crochet n'est qu'à 145 m : seuls 700 à 800 m sont hors du tracé).
        records = [(0, 0), (250, 0), (500, 0), (650, 0), (700, 0), (750, 0), (800, 0), (850, 0), (1000, 0),
                   (1250, 0), (1500, 0), (1750, 0), (2000, 0)]
        self.assertEqual([(d["from"], d["to"]) for d in self.detours(records, route=CURVED)], [(1, 2)])

    def test_single_outlier_is_ignored(self):
        records = [(0, 0), (250, 0), (500, 0), (750, 0), (1000, 300), (1250, 0), (1500, 0), (1750, 0), (2000, 0)]
        self.assertEqual(self.detours(records), [])

    def test_off_route_records_at_the_end_are_ignored(self):
        # Arrivée à e puis départ vers le dépôt, 400 m au nord : jamais encadré par un relevé situé.
        self.assertEqual(self.detours(ON_ROUTE + [(2000, 400), (2000, 600), (2000, 800)]), [])

    def test_off_route_records_before_the_departure_are_ignored(self):
        # Fin de la course précédente du véhicule, loin du premier arrêt : écartée avec le départ.
        self.assertEqual(self.detours([(-1000, 600), (-750, 600), (-500, 600)] + ON_ROUTE), [])

    def test_record_on_a_part_already_travelled_is_not_a_landmark(self):
        # À 8:01:30, un relevé près de a alors que le véhicule a passé b (recul de 500 m) : ni
        # repère ni déviation ; la déviation reste encadrée par b et d.
        records = [(0, 0), (250, 0), (500, 0), (750, 300), (0, 0), (1000, 300), (1250, 300), (1500, 0), (2000, 0)]
        self.assertEqual([(d["from"], d["to"]) for d in self.detours(records)], [(1, 3)])

    def test_adjacent_detours_are_merged(self):
        # Deux suites hors du tracé séparées par un seul relevé situé à c : tronçons b-c et c-d.
        records = [(0, 0), (250, 0), (500, 0), (650, 300), (850, 300), (1000, 0),
                   (1150, 300), (1350, 300), (1500, 0), (1750, 0), (2000, 0)]
        self.assertEqual(self.detours(records), [{
            "from": 1, "to": 3,
            "points": [lonlat(500), lonlat(650, 300), lonlat(850, 300), lonlat(1000),
                       lonlat(1150, 300), lonlat(1350, 300), lonlat(1500)],
        }])

    def test_only_the_served_part_is_checked(self):
        # Trajet modifié, seule la partie a-c est desservie : une déviation au-delà de c ne compte pas.
        records = [(0, 0), (250, 0), (500, 0), (750, 0), (1000, 0), (1250, 300), (1500, 300), (1750, 0), (2000, 0)]
        self.assertEqual(self.detours(records, last=2), [])
        self.assertEqual([(d["from"], d["to"]) for d in self.detours(records)], [(2, 4)])


class MeasureServiceDateDetoursTests(unittest.TestCase):
    def gtfs(self, route_type="3"):
        return {
            "trip_schedules": {"devie": {
                "trip_id": "devie", "route_id": "C13", "direction_id": "0",
                "departure_time_sec": 28800, "arrival_time_sec": 29280,
                "first_stop_id": "a", "last_stop_id": "e",
            }},
            "trip_stop_times": {"devie": (IDS, [28800 + 120 * r for r in range(5)], [28800 + 120 * r for r in range(5)])},
            "routes": {"C13": {"route_short_name": "C13", "route_type": route_type}},
            "stops": {stop_id: {"stop_lat": lat, "stop_lon": lon} for stop_id, (lat, lon) in POINTS.items()},
        }

    def measure(self, records, route_type="3", shapes=None):
        return measure_service_date({"devie": flat(track(*records))}, self.gtfs(route_type), DAY, shapes)

    def test_detours_are_part_of_the_measure(self):
        measured, counts = self.measure(DETOUR, shapes={"C13": [STRAIGHT]})
        self.assertEqual([(d["from"], d["to"]) for d in measured["devie"]["detours"]], [(1, 3)])
        self.assertEqual(counts["courses_deviees"], 1)

    def test_trip_without_detour_has_an_empty_list(self):
        measured, counts = self.measure(ON_ROUTE, shapes={"C13": [STRAIGHT]})
        self.assertEqual(measured["devie"]["detours"], [])
        self.assertEqual(counts["courses_deviees"], 0)

    def test_no_detection_without_a_route_or_outside_buses(self):
        for route_type, shapes in (("3", None), ("3", {}), ("3", {"C13": [shape((0, 3000), (2000, 3000))]}),
                                   ("0", {"C13": [STRAIGHT]})):
            with self.subTest(route_type=route_type, shapes=shapes):
                measured, counts = self.measure(DETOUR, route_type, shapes)
                self.assertEqual(measured["devie"]["detours"], [])
                self.assertEqual(counts["courses_deviees"], 0)


if __name__ == "__main__":
    unittest.main()
