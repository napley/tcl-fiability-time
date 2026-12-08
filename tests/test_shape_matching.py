"""Rapprochement des courses et des tracés du WFS Grand Lyon (V4)."""

import unittest

from scripts.shape_matching import (
    MAX_DISTANCE_M,
    Shape,
    assemble_parts,
    match_pattern,
    project_ordered,
    shape_from_feature,
    to_xy,
)

# Coordonnées planes en mètres : une ligne droite vers l'est, arrêts tous les 500 m.
STOPS = [(x, 0.0) for x in (0, 500, 1000, 1500, 2000)]


def shape(points, gid=1, trace_type="NOM"):
    return Shape(gid, "C13", trace_type, points)


def feature(parts_lonlat, gid=3571, trace_type="NOM"):
    """Entité GeoJSON du WFS au format réel (MultiLineString, longitude puis latitude)."""
    return {"type": "Feature", "geometry": {"type": "MultiLineString", "coordinates": parts_lonlat},
            "properties": {"gid": gid, "ligne": "32", "code_trace": "32B-2", "sens": "Retour",
                           "type_trace": trace_type}}


class AssemblyTests(unittest.TestCase):
    def test_parts_out_of_order_or_reversed_are_chained(self):
        parts = [[(1000, 0), (2000, 0)], [(500, 0), (0, 0)], [(500, 0), (1000, 0)]]
        chain, gaps = assemble_parts(parts)
        self.assertIn(chain[0], ((0, 0), (2000, 0)))
        self.assertEqual(sorted({p[0] for p in chain}), [0, 500, 1000, 2000])
        self.assertEqual(gaps, 0)
        xs = [p[0] for p in chain]
        self.assertTrue(xs == sorted(xs) or xs == sorted(xs, reverse=True))

    def test_gaps_are_counted(self):
        _, gaps = assemble_parts([[(0, 0), (500, 0)], [(700, 0), (1000, 0)]])
        self.assertEqual(gaps, 1)

    def test_feature_coordinates_are_longitude_first(self):
        built = shape_from_feature(feature([[[4.83, 45.76], [4.84, 45.76]]]))
        self.assertEqual(built.points[0], to_xy(4.83, 45.76))
        self.assertAlmostEqual(built.length, 778, delta=5)  # 0,01° de longitude à 45,76° N
        self.assertEqual((built.gid, built.line), (3571, "32"))


class ProjectionTests(unittest.TestCase):
    def test_stops_project_in_order_and_choose_the_direction(self):
        line = shape([(0, 10), (2000, 10)])
        forward = project_ordered(line, STOPS)
        self.assertEqual(forward.distances, [10.0] * 5)
        self.assertEqual(forward.positions, [0, 500, 1000, 1500, 2000])
        # À rebours du tracé, les arrêts ne se succèdent pas : seul le sens inverse convient.
        backward = list(reversed(STOPS))
        self.assertIsNone(project_ordered(line, backward))
        self.assertEqual(project_ordered(line, backward, reverse=True).positions, [0, 500, 1000, 1500, 2000])

    def test_a_loop_is_followed_in_order(self):
        # Aller sur y = 0, retour sur y = 40 : la course dessert (500, 0) puis (500, 40).
        loop = shape([(0, 0), (1000, 0), (1000, 40), (0, 40)])
        projection = project_ordered(loop, [(0, 0), (500, 0), (1000, 20), (500, 40), (0, 40)])
        self.assertEqual(projection.positions, sorted(projection.positions))
        self.assertLess(max(projection.distances), 1)

    def test_a_few_stops_off_route_are_tolerated(self):
        stops = [(x, 0.0) for x in range(0, 10001, 500)]          # 21 arrêts
        stops[10] = (5000, 400)                                     # détour de 400 m
        projection = project_ordered(shape([(0, 0), (10000, 0)]), stops)
        self.assertEqual(projection.off_route, 1)
        self.assertTrue(projection.acceptable())
        stops[4], stops[6], stops[14] = (2000, 400), (3000, 400), (7000, 400)   # 4 sur 21 : trop
        self.assertIsNone(project_ordered(shape([(0, 0), (10000, 0)]), stops))


class MatchTests(unittest.TestCase):
    def test_the_variant_of_the_trip_wins_over_a_longer_one(self):
        branch = shape([(0, 0), (2000, 0)], gid="court")
        longer = shape([(-3000, 0), (5000, 0)], gid="long")    # même rue, prolongée des deux côtés
        self.assertEqual(match_pattern(STOPS, [longer, branch]).best.shape.gid, "court")

    def test_works_route_only_when_no_nominal_route_fits(self):
        nominal = shape([(0, 0), (2000, 0)], gid="nominal")
        works = shape([(0, 0), (2000, 0)], gid="travaux", trace_type="TVX")
        self.assertEqual(match_pattern(STOPS, [works, nominal]).best.shape.gid, "nominal")
        detour = shape([(0, 0), (2000, 0)], gid="travaux", trace_type="TVX")
        far_nominal = shape([(0, 3000), (2000, 3000)], gid="nominal")
        self.assertEqual(match_pattern(STOPS, [far_nominal, detour]).best.shape.gid, "travaux")

    def test_no_route_fits(self):
        parallel = shape([(0, MAX_DISTANCE_M + 20), (2000, MAX_DISTANCE_M + 20)])
        self.assertIsNone(match_pattern(STOPS, [parallel]).best)
        self.assertIsNone(match_pattern(STOPS, []).best)


if __name__ == "__main__":
    unittest.main()
