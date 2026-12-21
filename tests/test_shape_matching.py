"""Rapprochement des courses et des tracés du WFS Grand Lyon (V4)."""

import unittest

from scripts.shape_matching import (
    MAX_DISTANCE_M,
    Shape,
    assemble_parts,
    cut_segments,
    match_pattern,
    project_ordered,
    shape_from_feature,
    to_lonlat,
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


class CutTests(unittest.TestCase):
    """Découpage du tracé retenu en tronçons entre arrêts successifs (étape 3, point 6)."""

    def test_one_segment_per_pair_of_stops_following_the_route(self):
        # Le tracé fait un crochet entre 500 et 1000 : le tronçon le suit, sommets compris.
        line = shape([(0, 0), (700, 0), (750, 50), (800, 0), (2000, 0)])
        stops = STOPS
        segments = cut_segments(stops, project_ordered(line, stops))
        self.assertEqual(len(segments), 4)
        self.assertTrue(all(segment.on_route for segment in segments))
        self.assertEqual(segments[0].points, [(0, 0), (500, 0)])
        crook = segments[1].points
        self.assertEqual((crook[0], crook[-1]), ((500, 0), (1000, 0)))
        self.assertIn((750, 50), crook)
        # Les tronçons se suivent sans trou.
        for previous, following in zip(segments, segments[1:]):
            self.assertEqual(previous.points[-1], following.points[0])

    def test_a_route_drawn_the_other_way_is_cut_in_the_order_of_the_trip(self):
        line = shape([(2000, 0), (0, 0)])
        projection = project_ordered(line, STOPS, reverse=True)
        segments = cut_segments(STOPS, projection)
        self.assertEqual([segment.points for segment in segments],
                         [[(0, 0), (500, 0)], [(500, 0), (1000, 0)], [(1000, 0), (1500, 0)], [(1500, 0), (2000, 0)]])

    def test_a_loop_is_cut_along_the_way_out_then_the_way_back(self):
        loop = shape([(0, 0), (1000, 0), (1000, 40), (0, 40)])
        stops = [(0, 0), (500, 0), (500, 40), (0, 40)]
        segments = cut_segments(stops, project_ordered(loop, stops))
        self.assertEqual(segments[1].points, [(500, 0), (1000, 0), (1000, 40), (500, 40)])

    def test_stops_off_route_are_joined_by_straight_segments(self):
        stops = [(x, 0.0) for x in range(0, 10001, 500)]
        stops[10] = (5000, 400)
        segments = cut_segments(stops, project_ordered(shape([(0, 0), (10000, 0)]), stops))
        self.assertEqual([index for index, segment in enumerate(segments) if not segment.on_route], [9, 10])
        self.assertEqual(segments[9].points, [(4500, 0), (5000, 400)])
        self.assertEqual(segments[10].points, [(5000, 400), (5500, 0)])

    def test_without_route_every_segment_is_straight(self):
        segments = cut_segments(STOPS, None)
        self.assertEqual(len(segments), 4)
        self.assertFalse(any(segment.on_route for segment in segments))
        self.assertEqual(segments[2].points, [(1000, 0), (1500, 0)])
        self.assertEqual(cut_segments([(0, 0)], None), [])

    def test_route_points_start_and_end_on_the_projection_of_each_stop(self):
        line = shape([(0, 10), (2000, 10)])        # arrêts à 10 m du tracé
        segments = cut_segments(STOPS, project_ordered(line, STOPS))
        self.assertEqual(segments[0].points, [(0, 10), (500, 10)])

    def test_planar_coordinates_go_back_to_longitude_and_latitude(self):
        lon, lat = to_lonlat(to_xy(4.8357, 45.7640))
        self.assertAlmostEqual(lon, 4.8357, places=9)
        self.assertAlmostEqual(lat, 45.7640, places=9)


if __name__ == "__main__":
    unittest.main()
