import io
from array import array
import json
import lzma
import math
import tarfile
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.aggregation.positions import (
    distance_m,
    gps_arrival,
    gps_departure,
    gps_fallback_arrival,
    gps_passage,
    iter_vehicle_documents,
    VehicleTracks,
    detect_turns,
    load_vehicle_tracks,
    locate_track,
    measure_service_date,
    arrival_track,
    measured_endpoints,
    measured_stop_delays,
    relayed_arrival,
    track_points,
    turn_dwell,
    vehicle_activities,
    vehicle_positions,
)
from scripts.compare_positions import compare_trip, default_day

# Arrêts fictifs alignés vers l'est, à 1 km l'un de l'autre (0,0128° de longitude à 45,76° N).
STEP = 0.0128
STOPS = {f"s{i}": (45.76, 4.80 + i * STEP) for i in range(1, 5)}
DAY = date(2026, 12, 4)


def at(minutes: float) -> datetime:
    return datetime(2026, 12, 4, 8, 0) + timedelta(minutes=minutes)


def along(km: float) -> tuple[float, float]:
    return (45.76, 4.80 + STEP + km * STEP)


def activity(trip_ref: str, recorded: str, lat: float, lon: float, line: str = "115",
             frame: str = "2026.12.04", vehicle: str | None = None) -> dict:
    # Forme réelle d'une entrée du flux SIRI Lite Vehicle Monitoring (04/12/2026).
    entry = {
        "RecordedAtTime": recorded,
        "MonitoredVehicleJourney": {
            "LineRef": {"value": f"ActIV:Line::{line}:SYTRAL"},
            "FramedVehicleJourneyRef": {
                "DataFrameRef": {"value": f"ActIV:DataFrame::{frame}:LOC"},
                "DatedVehicleJourneyRef": f"ActIV:VehicleJourney::{trip_ref}:LOC",
            },
            "VehicleLocation": {"Longitude": lon, "Latitude": lat},
            "VehicleStatus": "IN_PROGRESS",
        },
    }
    if vehicle is not None:
        entry["MonitoredVehicleJourney"]["VehicleRef"] = {"value": f"ActIV:Vehicle:Bus:{vehicle}:LOC"}
    return entry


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


    def test_tracks_of_one_service_date_are_read_from_all_formats(self):
        # Date de service du 04/12 : course de nuit du calendrier du 03/12 (24:25), course
        # de jour du 04/12 ; la course du 05/12 et les instantanés hors fenêtre sont ignorés.
        gtfs = {"trip_schedules": {
            "nuit": {"departure_time_sec": 24 * 3600 + 25 * 60},
            "jour": {"departure_time_sec": 10 * 3600},
            "demain": {"departure_time_sec": 10 * 3600},
        }}

        def write(archive, name, *activities):
            body = json.dumps(document(*activities)).encode()
            data = lzma.compress(body) if name.endswith(".xz") else body
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))

        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            with tarfile.open(directory / "2026-12-03.vm.tar", "w") as archive:  # ancien format
                write(archive, "20261203T100000.000000Z.vm.json.xz",  # 11:00 le 03/12 : hors fenêtre
                      activity("nuit", "2026-12-03T10:00:00Z", 45.7, 4.8, frame="2026.12.03"))
                write(archive, "20261203T233000.000000Z.vm.json.xz",  # 00:30 le 04/12, heure de Paris
                      activity("nuit", "2026-12-03T23:30:00Z", 45.7, 4.8, frame="2026.12.03"))
            with tarfile.open(directory / "2026-12-04.vm.tar.xz", "w:xz") as archive:
                # Relevé inchangé d'un instantané à l'autre : gardé une fois.
                for name in ("20261204T090000.000000Z.vm.json", "20261204T090100.000000Z.vm.json"):
                    write(archive, name, activity("jour", "2026-12-04T09:00:00Z", 45.71, 4.81),
                          activity("inconnue", "2026-12-04T09:00:00Z", 45.7, 4.8))
            (directory / "20261205T001000.000000Z.vm.json.xz").write_bytes(lzma.compress(json.dumps(document(
                activity("jour", "2026-12-05T00:10:00Z", 45.72, 4.82),
                activity("demain", "2026-12-05T00:10:00Z", 45.7, 4.8, frame="2026.12.05"),
            )).encode()))

            tracks = load_vehicle_tracks(directory, DAY, gtfs)
            missing = load_vehicle_tracks(directory / "absent", DAY, gtfs)

        self.assertEqual(sorted(tracks), ["jour", "nuit"])
        self.assertEqual(track_points(tracks["nuit"]), [(datetime(2026, 12, 4, 0, 30), (45.7, 4.8))])
        self.assertEqual(track_points(tracks["jour"]), [
            (datetime(2026, 12, 4, 10, 0), (45.71, 4.81)), (datetime(2026, 12, 5, 1, 10), (45.72, 4.82)),
        ])
        self.assertEqual(missing, {})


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


class MeasuredEndpointsTests(unittest.TestCase):
    # Course prévue de s1 (8:00) à s3 (8:04) : départ réel à 8:02:30, arrivée à 8:05:30.
    STOPS = (("s1", "s2", "s3"), [28800, 28920, 29040], [28800, 28920, 29040])
    TRACK = [(at(0), along(0.1)), (at(2), along(0.1)), (at(3), along(0.5)),
             (at(5), along(1.8)), (at(6), along(2.0))]

    def test_departure_and_arrival_are_measured(self):
        result = measured_endpoints(self.TRACK, self.STOPS, STOPS, DAY)
        self.assertEqual(result, {"start_delay_sec": 150, "end_delay_sec": 90, "rejected": [], "relayed": False,
                                  "approached": False})

    def test_arrival_ignores_an_early_pass_near_the_terminus(self):
        # Boucle (88 du 10/12/2026 vers St-Genis-Laval Hôp. Sud) : le terminus est à 55 m d'un
        # arrêt du milieu de course ; le bus entre dans son rayon vers 8:04, bien avant d'y
        # revenir vers 8:11 après l'arrêt le plus éloigné (s3, 8:08).
        terminus = (45.7605, along(1.0)[1])
        coordinates = {**STOPS, "t": terminus}
        stops = (("s1", "s2", "s3", "t"), [28800, 29040, 29280, 29520], [28800, 29040, 29280, 29520])
        track = [(at(0), along(0.1)), (at(2), along(0.1)), (at(3), along(0.5)), (at(5), along(0.9)),
                 (at(6), along(1.5)), (at(8), along(2.0)), (at(10), along(1.5)), (at(12), terminus)]
        self.assertEqual(gps_arrival(track, terminus, timedelta(minutes=5)), at(4))
        result = measured_endpoints(track, stops, coordinates, DAY)
        self.assertEqual((result["start_delay_sec"], result["end_delay_sec"]), (150, -60))
        # Entrée à moins de 1 km du terminus le long des arrêts (approche normale) : gardée.
        self.assertEqual(gps_arrival(arrival_track(track[5:], stops[0], coordinates), terminus, timedelta(minutes=5)), at(11))
        # Terminus sans coordonnées : trace entière, rien d'écarté.
        self.assertEqual(arrival_track(track, stops[0], {**STOPS}), track)

    def test_undatable_endpoints_are_left_to_the_estimates(self):
        # Vu pour la première fois en route, et jamais arrivé dans les relevés.
        result = measured_endpoints([(at(3), along(0.5)), (at(4), along(1.0))], self.STOPS, STOPS, DAY)
        self.assertEqual(result, {"start_delay_sec": None, "end_delay_sec": None, "rejected": [], "relayed": False,
                                  "approached": False})
        # Arrêts sans coordonnées dans le GTFS : rien de mesuré, rien d'inventé.
        self.assertEqual(measured_endpoints(self.TRACK, self.STOPS, {}, DAY)["start_delay_sec"], None)

    def test_arrival_accepts_up_to_five_minutes_between_records(self):
        # Entrée dans le rayon entre 8:01 et 8:05 (bouchon possible) : datée à 8:03, ±2 min.
        track = [(at(-1), along(0.1)), (at(0), along(0.1)), (at(1), along(1.5)), (at(5), along(2.0))]
        self.assertEqual(measured_endpoints(track, self.STOPS, STOPS, DAY)["end_delay_sec"], -60)
        # Le départ et la comparaison aux estimations (compare_positions) gardent 3 min.
        self.assertIsNone(gps_arrival(track, STOPS["s3"]))
        # Au-delà de 5 min, pas de mesure.
        track[-1] = (at(6.5), along(2.0))
        self.assertIsNone(measured_endpoints(track, self.STOPS, STOPS, DAY)["end_delay_sec"])

    def test_out_of_range_delays_are_rejected(self):
        # Mêmes positions 2 h plus tard : départ à +122,5 min (> +90), arrivée à +121,5 min (> +120).
        late = [(moment + timedelta(hours=2), point) for moment, point in self.TRACK]
        result = measured_endpoints(late, self.STOPS, STOPS, DAY)
        self.assertEqual(result, {"start_delay_sec": None, "end_delay_sec": None,
                                  "rejected": ["depart", "arrivee"], "relayed": False, "approached": False})
        # Départ 6 min avant l'heure (< −5 min) : écarté, l'arrivée reste mesurée.
        early = [(at(-8), along(0.1)), (at(-7), along(0.1)), (at(-6), along(0.5)),
                 (at(5), along(1.8)), (at(6), along(2.0))]
        result = measured_endpoints(early, self.STOPS, STOPS, DAY)
        self.assertEqual((result["start_delay_sec"], result["end_delay_sec"], result["rejected"]),
                         (None, 90, ["depart"]))

    def test_a_whole_service_date_is_measured_with_counts(self):
        gtfs = {
            "trip_schedules": {
                "mesuree": {"trip_id": "mesuree", "departure_time_sec": 28800, "arrival_time_sec": 29040,
                            "first_stop_id": "s1", "last_stop_id": "s3"},
                "trop_tard": {"trip_id": "trop_tard", "departure_time_sec": 28800, "arrival_time_sec": 29040,
                              "first_stop_id": "s1", "last_stop_id": "s3"},
            },
            "stops": {stop_id: {"stop_name": stop_id, "stop_lat": lat, "stop_lon": lon}
                      for stop_id, (lat, lon) in STOPS.items()},
        }

        def flat(track):
            epoch = datetime(1970, 1, 1)
            return array("d", [v for moment, (lat, lon) in track
                               for v in ((moment - epoch).total_seconds(), lat, lon)])

        late = [(moment + timedelta(hours=2), point) for moment, point in self.TRACK]
        measured, counts = measure_service_date(
            {"mesuree": flat(self.TRACK), "trop_tard": flat(late), "inconnue": flat(self.TRACK)}, gtfs, DAY)

        # Retards par arrêt (V3) : départ et arrivée mesurés aux deux extrémités.
        self.assertEqual(measured, {"mesuree": {"start_delay_sec": 150, "end_delay_sec": 90, "rejected": [], "relayed": False, "approached": False,
                                                "stop_delays": [150, 90], "detours": []}})
        self.assertEqual(counts, {"departs": 1, "arrivees": 1, "arrivees_relais": 0, "arrivees_approche": 0, "trajets_modifies": 0, "ecartes": 2, "courses_deviees": 0})

    def test_departure_after_arrival_rejects_both(self):
        # Véhicule affiché sous cette course en finissant la précédente : il entre dans le
        # rayon du terminus avant de quitter celui du premier arrêt (ligne en boucle).
        loop_stops = (("s1", "s2", "s1b"), [28800, 28920, 29040], [28800, 28920, 29040])
        coordinates = {**STOPS, "s1b": along(0.3)}
        # À 200 m du départ, le véhicule est déjà à 100 m du terminus (300 m plus loin).
        track = [(at(0), along(0.0)), (at(1), along(0.2)), (at(2), along(0.6))]
        result = measured_endpoints(track, loop_stops, coordinates, DAY)
        self.assertEqual(result, {"start_delay_sec": None, "end_delay_sec": None,
                                  "rejected": ["depart", "arrivee"], "relayed": False, "approached": False})


def flat(track):
    epoch = datetime(1970, 1, 1)
    return array("d", [v for moment, (lat, lon) in track for v in ((moment - epoch).total_seconds(), lat, lon)])


class RelayedArrivalTests(unittest.TestCase):
    """Arrivée datée sous la course suivante du même véhicule (constat du 08/12/2026 :
    115 vers Musée des Confluences, la trace de la course s'arrête à 500 m du terminus
    et le véhicule réapparaît au poteau sous la course retour)."""

    # Course prévue de s1 (8:00) à s3 (8:04) ; s3 = along(2.0).
    STOPS = MeasuredEndpointsTests.STOPS
    # Départ à 8:02:30, puis la trace s'arrête à 600 m (trop loin pour `approach_arrival`) du terminus à 8:04.
    TRACK = [(at(0), along(0.1)), (at(2), along(0.1)), (at(3), along(0.5)), (at(4), along(1.4))]

    def test_arrival_is_dated_on_the_next_trip_of_the_same_vehicle(self):
        relay = [(at(5), along(1.95)), (at(6), along(1.6))]  # au poteau à 8:05, puis départ du retour
        result = measured_endpoints(self.TRACK, self.STOPS, STOPS, DAY, relay)
        self.assertEqual(result, {"start_delay_sec": 150, "end_delay_sec": 30, "rejected": [], "relayed": True,
                                  "approached": False})
        # Sans relais : arrivée laissée à l'estimation, comme avant.
        self.assertIsNone(measured_endpoints(self.TRACK, self.STOPS, STOPS, DAY)["end_delay_sec"])

    def test_relay_follows_the_five_minute_rule(self):
        # 4 min entre le dernier relevé de la course et le premier au terminus (cas réel du
        # 08/12) : arrivée datée au milieu, à 8:06, à ±2 min près.
        result = measured_endpoints(self.TRACK, self.STOPS, STOPS, DAY, [(at(8), along(1.95))])
        self.assertEqual((result["end_delay_sec"], result["relayed"]), (120, True))
        # 6 min : trop imprécis, l'arrivée reste à l'estimation.
        result = measured_endpoints(self.TRACK, self.STOPS, STOPS, DAY, [(at(10), along(1.95))])
        self.assertEqual((result["end_delay_sec"], result["relayed"]), (None, False))
        # Relevés du relais hors du rayon, puis entrée : datée entre les deux relevés du relais.
        relay = [(at(6), along(1.7)), (at(7), along(1.9))]
        self.assertEqual(relayed_arrival(self.TRACK, relay, STOPS["s3"]), at(6.5))

    def test_relay_is_ignored_when_the_trip_reached_the_terminus(self):
        # Course vue pour la première fois déjà au terminus : pas d'arrivée, et pas de relais.
        track = [(at(4), along(1.95)), (at(5), along(1.9))]
        self.assertIsNone(relayed_arrival(track, [(at(6), along(1.95))], STOPS["s3"]))
        # Relevés du relais antérieurs à la fin de la course : ignorés.
        self.assertIsNone(relayed_arrival(self.TRACK, [(at(3.5), along(1.95))], STOPS["s3"]))

    def test_relayed_arrival_out_of_range_is_rejected(self):
        relay = [(at(4.5) + timedelta(hours=2), along(1.95))]
        late = [(moment + timedelta(hours=2), point) for moment, point in self.TRACK]
        result = measured_endpoints(late[-1:], self.STOPS, STOPS, DAY, relay)
        self.assertEqual(result, {"start_delay_sec": None, "end_delay_sec": None,
                                  "rejected": ["arrivee"], "relayed": False, "approached": False})

    def test_relays_are_read_from_the_same_vehicle_and_line(self):
        gtfs = {"trip_schedules": {
            "aller": {"departure_time_sec": 10 * 3600, "route_id": "115"},
            "retour": {"departure_time_sec": 10 * 3600 + 120, "route_id": "115"},
            "autre": {"departure_time_sec": 10 * 3600 + 240, "route_id": "C8"},
            "voisin": {"departure_time_sec": 10 * 3600, "route_id": "115"},
        }}
        records = [  # (instant UTC, course, véhicule, longitude)
            ("09:00", "aller", "2519", 4.80), ("09:01", "aller", "2519", 4.81),
            ("09:02", "retour", "2519", 4.82), ("09:03", "retour", "2519", 4.83),
            ("09:02", "voisin", "3308", 4.90),  # autre véhicule : jamais un relais de « aller »
            ("09:04", "autre", "2519", 4.84),  # autre ligne : fin du relais
            ("09:05", "retour", "2519", 4.85),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            for moment, trip, vehicle, lon in records:
                name = f"20261204T{moment.replace(':', '')}00.000000Z.vm.json"
                body = document(activity(trip, f"2026-12-04T{moment}:00Z", 45.7, lon, vehicle=vehicle))
                path = directory / f"{name}.xz"
                previous = json.loads(lzma.decompress(path.read_bytes())) if path.exists() else None
                if previous:
                    body["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"][0]["VehicleActivity"] += (
                        previous["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"][0]["VehicleActivity"])
                path.write_bytes(lzma.compress(json.dumps(body).encode()))
            tracks = load_vehicle_tracks(directory, DAY, gtfs)

        self.assertIsInstance(tracks, VehicleTracks)
        self.assertEqual(sorted(tracks), ["aller", "autre", "retour", "voisin"])
        self.assertEqual(track_points(tracks.relays["aller"]), [
            (datetime(2026, 12, 4, 10, 2), (45.7, 4.82)), (datetime(2026, 12, 4, 10, 3), (45.7, 4.83)),
        ])
        self.assertEqual(sorted(tracks.relays), ["aller"])

    def test_vehicle_ref_is_decoded(self):
        [(_, trip, _, _, _, vehicle)] = list(vehicle_activities(document(
            activity("aller", "2026-12-04T09:00:00Z", 45.7, 4.8, vehicle="2519"))))
        self.assertEqual((trip, vehicle), ("aller", "ActIV:Vehicle:Bus:2519:LOC"))
        [(*_, vehicle)] = list(vehicle_activities(document(activity("aller", "2026-12-04T09:00:00Z", 45.7, 4.8))))
        self.assertEqual(vehicle, "")

    def test_a_service_date_counts_relayed_arrivals(self):
        gtfs = {
            "trip_schedules": {"aller": {"trip_id": "aller", "departure_time_sec": 28800, "arrival_time_sec": 29040,
                                         "first_stop_id": "s1", "last_stop_id": "s3"}},
            "stops": {stop_id: {"stop_lat": lat, "stop_lon": lon} for stop_id, (lat, lon) in STOPS.items()},
        }
        tracks = VehicleTracks({"aller": flat(self.TRACK)})
        tracks.relays["aller"] = flat([(at(5), along(1.95))])
        measured, counts = measure_service_date(tracks, gtfs, DAY)
        self.assertEqual(measured["aller"]["end_delay_sec"], 30)
        self.assertEqual(counts, {"departs": 1, "arrivees": 1, "arrivees_relais": 1, "arrivees_approche": 0, "trajets_modifies": 0, "ecartes": 0, "courses_deviees": 0})
        # Un simple dict (sans relais) reste accepté.
        self.assertEqual(measure_service_date({"aller": flat(self.TRACK)}, gtfs, DAY)[1]["arrivees_relais"], 0)


class ApproachArrivalTests(unittest.TestCase):
    """Arrivée d'une course qui quitte le flux juste avant son terminus (T2 vers Saint-Priest
    Bel Air, 17/12/2026 : dernier relevé à 230 m, retour 6 à 10 min plus tard sous la course
    suivante)."""

    STOPS = MeasuredEndpointsTests.STOPS
    # Dernier relevé à 400 m du terminus à 8:04 : 250 m à 5 m/s jusqu'à son rayon, soit 50 s.
    TRACK = [(at(0), along(0.1)), (at(2), along(0.1)), (at(3), along(0.9)), (at(4), along(1.6))]

    def arrival(self, track, relay=(), **options):
        result = measured_endpoints(track, self.STOPS, STOPS, DAY, relay, **options)
        return result["end_delay_sec"], result["relayed"], result["approached"]

    def test_the_last_metres_are_added(self):
        delay, relayed, approached = self.arrival(self.TRACK)
        self.assertAlmostEqual(delay, 50, delta=2)
        self.assertEqual((relayed, approached), (False, True))
        # Demi-tour avant le terminus : rien n'est complété.
        self.assertEqual(self.arrival(self.TRACK, approach=False), (None, False, False))

    def test_a_late_relay_is_less_precise_than_the_approach(self):
        delay, relayed, approached = self.arrival(self.TRACK, [(at(8.5), along(1.95))])
        self.assertAlmostEqual(delay, 50, delta=2)
        self.assertEqual((relayed, approached), (False, True))
        # Relais dans la minute : gardé.
        self.assertEqual(self.arrival(self.TRACK, [(at(5), along(1.95))]), (30, True, False))

    def test_a_stopped_or_distant_vehicle_is_not_approaching(self):
        stopped = self.TRACK + [(at(5), along(1.61))]
        self.assertEqual(self.arrival(stopped)[0], None)
        self.assertEqual(self.arrival(self.TRACK[:-1] + [(at(4), along(1.4))])[0], None)
        # Position répétée : admise 90 s, comptée depuis le dernier relevé ; au-delà, véhicule arrêté.
        delay = self.arrival(self.TRACK + [(at(4.5), along(1.6)), (at(5), along(1.6))])[0]
        self.assertAlmostEqual(delay, 110, delta=2)
        self.assertIsNone(self.arrival(self.TRACK + [(at(6), along(1.6))])[0])
        # Plus de 3 min entre les deux derniers relevés.
        self.assertEqual(self.arrival(self.TRACK[:-1] + [(at(6.5), along(1.6))])[0], None)
        # Terminus déjà atteint : véhicule qui en repart puis y revient.
        self.assertEqual(self.arrival([(at(1), along(2.0)), (at(2), along(1.4)), (at(3), along(1.6))])[0], None)

    def test_a_loop_passing_near_its_terminus_is_not_an_arrival(self):
        # Terminus à 300 m de s2, desservi en milieu de course ; trace perdue près de s2.
        terminus = (45.76 + 300 / 111_195, along(1.0)[1])
        coordinates = {**STOPS, "t": terminus}
        stops = (("s1", "s2", "s3", "t"), [28800, 29040, 29280, 29520], [28800, 29040, 29280, 29520])
        track = [(at(0), along(0.1)), (at(3), along(0.5)), (at(4), along(0.95))]
        self.assertIsNone(measured_endpoints(track, stops, coordinates, DAY)["end_delay_sec"])


class RouteModificationTests(unittest.TestCase):
    """Trajet modifié (constat du 08/12/2026, bus 2522 de la 115 et 2012 de la C13) : le
    véhicule fait demi-tour avant le terminus et repart sous la course retour en route."""

    # Aller s1 → s4 (8:00 → 8:06) et retour s4 → s1 (8:01 → 8:07), 2 min entre arrêts.
    GTFS = {
        "trip_schedules": {
            "aller": {"trip_id": "aller", "route_id": "115", "direction_id": "0",
                      "departure_time_sec": 28800, "arrival_time_sec": 29160,
                      "first_stop_id": "s1", "last_stop_id": "s4"},
            "retour": {"trip_id": "retour", "route_id": "115", "direction_id": "1",
                       "departure_time_sec": 28860, "arrival_time_sec": 29220,
                       "first_stop_id": "s4", "last_stop_id": "s1"},
            "suivante": {"trip_id": "suivante", "route_id": "115", "direction_id": "0",
                         "departure_time_sec": 28860, "arrival_time_sec": 29220,
                         "first_stop_id": "s1", "last_stop_id": "s4"},
        },
        "trip_stop_times": {
            "aller": (("s1", "s2", "s3", "s4"), [28800, 28920, 29040, 29160], [28800, 28920, 29040, 29160]),
            "retour": (("s4", "s3", "s2", "s1"), [28860, 28980, 29100, 29220], [28860, 28980, 29100, 29220]),
            "suivante": (("s1", "s2", "s3", "s4"), [28860, 28980, 29100, 29220], [28860, 28980, 29100, 29220]),
        },
        "stops": {stop_id: {"stop_lat": lat, "stop_lon": lon} for stop_id, (lat, lon) in STOPS.items()},
    }

    def turns(self, *records):
        return list(detect_turns(
            [(at(minute).timestamp(), trip, point) for minute, trip, point in records],
            self.GTFS["trip_schedules"], self.GTFS, STOPS,
        ))

    def test_a_turn_is_a_switch_to_the_opposite_direction_on_the_spot(self):
        # Demi-tour à s2, 2 km avant le terminus s4 : relevés à 1 min et 50 m d'écart.
        self.assertEqual(self.turns((4, "aller", along(1.0)), (5, "retour", along(1.05))),
                         [("aller", "retour", along(1.0), along(1.05))])
        # Même sens : erreur d'étiquette (tramways T2 du 08/12), pas un demi-tour.
        self.assertEqual(self.turns((4, "aller", along(1.0)), (5, "suivante", along(1.05))), [])
        # Passage au terminus entre deux relevés : 400 m avant, 300 m après.
        self.assertEqual(self.turns((4, "aller", along(2.6)), (5, "retour", along(2.7))), [])
        # Relevés trop espacés, ou véhicule qui a roulé entre les deux.
        self.assertEqual(self.turns((4, "aller", along(1.0)), (7, "retour", along(1.0))), [])
        self.assertEqual(self.turns((4, "aller", along(1.0)), (5, "retour", along(0.6))), [])

    def test_a_trip_that_reached_its_terminus_is_not_a_turn(self):
        # Étiquette en retard (constat du 11/12/2026 sur le 10/12 : 22 cas sur 148, dont la
        # C14 `914_C14A-066A£_00401025`, dans le rayon de Jean Macé à 22:00:37 puis encore
        # 41 relevés sous la même course en repartant) : le bus est allé au terminus s4,
        # repart vers s1 toujours sous « aller » et ne passe à « retour » qu'1 km plus loin.
        self.assertEqual(self.turns(
            (5, "aller", along(2.5)), (6, "aller", along(3.0)), (7, "aller", along(2.5)),
            (8, "aller", along(2.0)), (9, "retour", along(1.95)),
        ), [])
        # Le même véhicule, sans être allé au terminus : demi-tour.
        self.assertEqual(self.turns(
            (5, "aller", along(1.5)), (8, "aller", along(2.0)), (9, "retour", along(1.95)),
        ), [("aller", "retour", along(2.0), along(1.95))])

    def test_a_long_wait_before_the_turn_ends_the_trip_where_the_vehicle_stopped(self):
        # C14 du 14/12/2026 (bus 3343) : à s2 à 8:04, garé 15 min un peu plus loin (plus près
        # de s2), demi-tour à 8:21 plus près de s3. Sans tenir compte de l'attente : s3 compté
        # comme desservi et arrivée non datable (jamais dans son rayon) ou datée à la manœuvre.
        records = [
            (0, "aller", along(0.0)), (1, "aller", along(0.0)), (2, "aller", along(0.5)),
            (3, "aller", along(0.95)), (4, "aller", along(1.0)), (5, "aller", along(1.2)),
            *((minute, "aller", along(1.45)) for minute in range(6, 21)),
            (21, "aller", along(1.55)), (22, "retour", along(1.54)),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            for minute, trip, (lat, lon) in records:
                moment = at(minute) - timedelta(hours=1)  # heure de Paris = UTC + 1
                name = f"{moment:%Y%m%dT%H%M%S}.000000Z.vm.json.xz"
                body = document(activity(trip, f"{moment:%Y-%m-%dT%H:%M:%S}Z", lat, lon, vehicle="3343"))
                (directory / name).write_bytes(lzma.compress(json.dumps(body).encode()))
            tracks = load_vehicle_tracks(directory, DAY, self.GTFS)
        self.assertEqual(tracks.turns["aller"], {"end": along(1.55)})

        measured, _ = measure_service_date(tracks, self.GTFS, DAY)
        # Fin à s2 : entré dans son rayon entre 8:02 et 8:03 (8:02:30 pour 8:02 prévu).
        self.assertEqual(measured["aller"]["served_end_stop_id"], "s2")
        self.assertEqual(measured["aller"]["end_delay_sec"], 30)
        self.assertEqual(measured["aller"]["stop_delays"][2:], [None, None])

    def test_a_short_wait_before_the_turn_is_kept(self):
        points = [(at(minute), along(1.45)) for minute in range(6, 15)] + [(at(15), along(1.55))]
        self.assertIsNone(turn_dwell(points))  # 9 min
        self.assertEqual(turn_dwell(points[:1] + [(at(16), along(1.55))]), ([(at(6), along(1.45))], along(1.45)))
        # Relevés gardés 2 min après l'arrivée dans la zone (entrée dans le rayon d'un arrêt).
        kept, point = turn_dwell([(at(5), along(1.2))] + points + [(at(20), along(1.55))])
        self.assertEqual((kept[-1][0], point), (at(8), along(1.45)))
        self.assertIsNone(turn_dwell([]))

    def test_modified_trips_are_measured_at_the_served_stops(self):
        records = [  # (minute, course, position) du bus 2522
            (0, "aller", along(0.0)), (1, "aller", along(0.0)), (2, "aller", along(0.5)),
            (3, "aller", along(0.95)), (4, "aller", along(1.0)),
            (5, "retour", along(1.0)), (6, "retour", along(0.6)), (7, "retour", along(0.05)),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            for minute, trip, (lat, lon) in records:
                moment = at(minute) - timedelta(hours=1)  # heure de Paris = UTC + 1
                name = f"{moment:%Y%m%dT%H%M%S}.000000Z.vm.json.xz"
                body = document(activity(trip, f"{moment:%Y-%m-%dT%H:%M:%S}Z", lat, lon, vehicle="2522"))
                (directory / name).write_bytes(lzma.compress(json.dumps(body).encode()))
            tracks = load_vehicle_tracks(directory, DAY, self.GTFS)
        self.assertEqual(tracks.turns, {"aller": {"end": along(1.0)}, "retour": {"start": along(1.0)}})

        measured, counts = measure_service_date(tracks, self.GTFS, DAY)
        # Aller : parti à 8:01:30 (+90 s), arrivé à s2 à 8:02:30 pour 8:02 (+30 s) ; il restait
        # 4 min jusqu'au terminus prévu.
        self.assertEqual(measured["aller"], {
            "start_delay_sec": 90, "end_delay_sec": 30, "rejected": [], "relayed": False, "approached": False,
            "served_start_stop_id": None, "served_end_stop_id": "s2",
            "served_start_offset_sec": 0, "served_end_lead_sec": 240, "served_duration_sec": 120,
            "stop_delays": [90, 30, None, None],  # rien au-delà du dernier arrêt desservi (V3)
            "detours": [],
        })
        # Retour : parti de s2 (prévu 8:05, 4 min après le départ de s4) à 8:05:30, arrivé à s1
        # à 8:06:30 pour 8:07.
        self.assertEqual(measured["retour"], {
            "start_delay_sec": 30, "end_delay_sec": -30, "rejected": [], "relayed": False, "approached": False,
            "served_start_stop_id": "s2", "served_end_stop_id": None,
            "served_start_offset_sec": 240, "served_end_lead_sec": 0, "served_duration_sec": 120,
            # Rien avant le premier arrêt desservi, départ mesuré à celui-ci (V3).
            "stop_delays": [None, None, 30, -30],
            "detours": [],
        })
        self.assertEqual(counts["trajets_modifies"], 2)


class GapTurnTests(unittest.TestCase):
    """Demi-tour pendant un trou de relevés (constat du 17/12/2026) : bus 2704 de la 115 le
    16/12, course `…00601013` vers Irigny quittée à Gare d'Oullins, garé 40 min à 590 m du
    parcours, puis 17 min sans relevé et repris à Gare d'Oullins sous `…00601014` vers
    Bellecour ; aller au terminus et revenir prenait 55 min prévues."""

    # Aller s1 → s4 (8:00 → 8:30) et retour s4 → s1 (8:35 → 9:05), 10 min entre arrêts.
    GTFS = {
        "trip_schedules": {
            "aller": {"trip_id": "aller", "route_id": "115", "direction_id": "0",
                      "departure_time_sec": 28800, "arrival_time_sec": 30600,
                      "first_stop_id": "s1", "last_stop_id": "s4"},
            "retour": {"trip_id": "retour", "route_id": "115", "direction_id": "1",
                       "departure_time_sec": 30900, "arrival_time_sec": 32700,
                       "first_stop_id": "s4", "last_stop_id": "s1"},
        },
        "trip_stop_times": {
            "aller": (("s1", "s2", "s3", "s4"), [28800, 29400, 30000, 30600], [28800, 29400, 30000, 30600]),
            "retour": (("s4", "s3", "s2", "s1"), [30900, 31500, 32100, 32700], [30900, 31500, 32100, 32700]),
        },
        "stops": {stop_id: {"stop_lat": lat, "stop_lon": lon} for stop_id, (lat, lon) in STOPS.items()},
    }

    def turns(self, *records, visited=(set(), set())):
        return list(detect_turns(
            [(at(minute).timestamp(), trip, point) for minute, trip, point in records],
            self.GTFS["trip_schedules"], self.GTFS, STOPS, visited,
        ))

    @staticmethod
    def north(km: float, metres: float) -> tuple[float, float]:
        """Point à `metres` au nord du parcours, au kilomètre `km`."""
        return (along(km)[0] + metres / 111_195, along(km)[1])

    def test_a_gap_shorter_than_half_the_missing_trip_is_a_turn(self):
        # Quitté à s2 (8:10), repris à s2 à 8:25 : aller au terminus s4 et revenir à s2
        # prenait 40 min prévues (20 + 20), le trou de 15 min en représente moins de la moitié.
        self.assertEqual(self.turns((10, "aller", along(1.0)), (25, "retour", along(1.0))),
                         [("aller", "retour", along(1.0), along(1.0))])
        # 25 min : plus de la moitié, le bus a pu aller au terminus sans être relevé.
        self.assertEqual(self.turns((10, "aller", along(1.0)), (35, "retour", along(1.0))), [])

    def test_a_short_missing_trip_is_not_enough(self):
        # Quitté à 600 m du terminus (cas des boucles de la 143 et de la 140) : 2 × 6 min de
        # trajet manquant, sous les 15 min, même avec un trou de 3 min.
        self.assertEqual(self.turns((26, "aller", along(2.4)), (29, "retour", along(2.4))), [])

    def test_the_turn_is_placed_at_the_most_advanced_record(self):
        # Rame T4 893 le 15/12 : vue à Lénine, reprise 26 min plus tard à Part-Dieu en sens
        # inverse ; elle a continué sur la course quittée avant de tourner.
        self.assertEqual(self.turns((5, "aller", along(0.5)), (20, "retour", along(1.5))),
                         [("aller", "retour", along(1.5), along(1.5))])

    def test_a_vehicle_parked_off_the_route_left_its_trip_where_it_resumed(self):
        # Bus 2704 : dernier relevé de la course quittée à 590 m du parcours.
        self.assertEqual(self.turns((10, "aller", self.north(1.0, 590)), (25, "retour", along(1.0))),
                         [("aller", "retour", along(1.0), along(1.0))])
        # Au dépôt, à 4 km (106 le 15/12) : rien.
        self.assertEqual(self.turns((10, "aller", self.north(1.0, 4000)), (25, "retour", along(1.0))), [])
        # Point de reprise hors du parcours : rien.
        self.assertEqual(self.turns((10, "aller", along(1.0)), (25, "retour", self.north(1.0, 300))), [])

    def test_a_trip_seen_at_its_ends_by_another_vehicle_is_not_a_turn(self):
        # Erreur d'étiquette : un autre véhicule a fait la course quittée jusqu'au terminus,
        # ou est parti du premier arrêt de la suivante.
        records = ((10, "aller", along(1.0)), (25, "retour", along(1.0)))
        self.assertEqual(self.turns(*records, visited=({"aller"}, set())), [])
        self.assertEqual(self.turns(*records, visited=(set(), {"retour"})), [])

    def test_turns_are_read_from_the_vehicle_positions(self):
        def tracks(records):
            with tempfile.TemporaryDirectory() as temp_dir:
                directory = Path(temp_dir)
                for minute, trip, vehicle, (lat, lon) in records:
                    moment = at(minute) - timedelta(hours=1)  # heure de Paris = UTC + 1
                    name = f"{moment:%Y%m%dT%H%M%S}.{vehicle}Z.vm.json.xz"
                    body = document(activity(trip, f"{moment:%Y-%m-%dT%H:%M:%S}Z", lat, lon, vehicle=vehicle))
                    (directory / name).write_bytes(lzma.compress(json.dumps(body).encode()))
                return load_vehicle_tracks(directory, DAY, self.GTFS)

        records = [
            (0, "aller", "2704", along(0.0)), (5, "aller", "2704", along(0.5)),
            (10, "aller", "2704", along(1.0)),
            (25, "retour", "2704", along(1.0)), (26, "retour", "2704", along(0.9)),
        ]
        self.assertEqual(tracks(records).turns,
                         {"aller": {"end": along(1.0)}, "retour": {"start": along(1.0)}})
        # Un autre véhicule publié au départ de « retour » : erreur d'étiquette.
        self.assertEqual(tracks(records + [(36, "retour", "2522", along(3.0))]).turns, {})


# Arrêts d'une ligne en boucle (GpsFallbackTests) : n2, 1 km au nord de s2.
LOOP_POINTS = {**STOPS, "n2": (45.76 + 1000 / 111_195, along(1.0)[1])}


class GpsFallbackTests(unittest.TestCase):
    """Repli GPS (15/12/2026) : arrivée estimée d'après le point le plus avancé sur le parcours,
    pour une course suivie par GPS qui n'a ni arrivée mesurée ni estimation `E`."""

    # s1 (8:00) → s2 (8:10) → s3 (8:20) → s4 (8:30), 1 km et 10 min entre arrêts.
    STOPS = (("s1", "s2", "s3", "s4"), [28800, 29400, 30000, 30600], [28800, 29400, 30000, 30600])
    # Parti à 8:01:30 (+90 s), dernier relevé à mi-chemin entre s2 et s3 à 8:17 (prévu 8:15).
    TRACK = [(at(0), along(0.0)), (at(1), along(0.1)), (at(2), along(0.4)),
             (at(12), along(1.0)), (at(17), along(1.5))]

    def fallback(self, track, **options):
        return gps_fallback_arrival(track, self.STOPS, STOPS, DAY, **options)

    def test_delay_at_the_last_located_record_is_kept_to_the_terminus(self):
        # Horaire interpolé : 8:10 + 0,5 × 10 min = 8:15 ; il restait 15 min prévues jusqu'à s4.
        self.assertEqual(self.fallback(self.TRACK), {"end_delay_sec": 120, "lead_sec": 900, "stop_id": "s3"})
        # Correction des bus, appliquée par l'appelant selon le route_type.
        self.assertEqual(self.fallback(self.TRACK, correction_sec=-48)["end_delay_sec"], 72)

    def test_no_fallback_beyond_twenty_minutes_before_the_terminus(self):
        # Dernier relevé à 8:07, 500 m après s1 (prévu 8:05) : 25 min prévues restantes.
        self.assertIsNone(self.fallback(self.TRACK[:3] + [(at(7), along(0.5))]))
        # À 20 min tout juste (s2, 8:12 pour 8:10, fin du premier segment) : retenu après un départ mesuré.
        self.assertEqual(self.fallback(self.TRACK[:4], departed=at(1.5)),
                         {"end_delay_sec": 120, "lead_sec": 1200, "stop_id": "s2"})

    def test_records_after_the_furthest_point_do_not_date_the_passage(self):
        # Le flux garde le véhicule sous la course sans qu'il avance (C8 du 11/12/2026, relevés
        # jusqu'à 1 h après l'arrivée prévue) : le point le plus avancé, atteint à 8:17, fait foi.
        stale = self.TRACK + [(at(40), along(1.5)), (at(65), along(1.45))]
        self.assertEqual(self.fallback(stale), {"end_delay_sec": 120, "lead_sec": 900, "stop_id": "s3"})

    def test_records_off_the_route_are_ignored(self):
        north = 200 / 111_195  # 200 m au nord du parcours, en degrés de latitude
        # Dernier relevé hors parcours : le relevé situé précédent sert.
        track = self.TRACK + [(at(19), (along(1.8)[0] + north, along(1.8)[1]))]
        self.assertEqual(self.fallback(track)["end_delay_sec"], 120)
        # Aucun relevé à moins de 150 m du parcours : pas de repli.
        self.assertIsNone(self.fallback([(moment, (lat + north, lon)) for moment, (lat, lon) in self.TRACK]))
        # À 100 m : sur le parcours.
        near = 100 / 111_195
        self.assertEqual(self.fallback([(m, (lat + near, lon)) for m, (lat, lon) in self.TRACK])["end_delay_sec"], 120)

    def test_progress_never_goes_back(self):
        # Après s2, un relevé 500 m avant s2 n'est pas sur le reste du parcours.
        located = locate_track([(at(17), along(1.5)), (at(18), along(0.5))], [STOPS[s] for s in self.STOPS[0]])
        self.assertEqual(located[0][2], 1)
        self.assertAlmostEqual(located[0][3], 0.5)
        self.assertIsNone(located[1])

    def test_a_record_still_near_the_first_stop_is_ignored(self):
        # Seul relevé situé à 200 m du premier arrêt : attente au départ, pas un retard en route.
        self.assertIsNone(self.fallback([(at(0), along(0.0)), (at(1), along(0.2))]))

    def test_guards_of_the_measured_arrival_apply(self):
        # Même trace 2 h plus tard : +122 min, au-delà des +120 min admis.
        late = [(moment + timedelta(hours=2), point) for moment, point in self.TRACK]
        self.assertIsNone(self.fallback(late))
        # Relevé antérieur au départ mesuré : véhicule encore sous la course précédente.
        self.assertIsNone(self.fallback(self.TRACK, departed=at(18)))
        self.assertEqual(self.fallback(self.TRACK, departed=at(1.5))["end_delay_sec"], 120)
        # Arrêts sans coordonnées : rien d'inventé.
        self.assertIsNone(gps_fallback_arrival(self.TRACK, self.STOPS, {}, DAY))

    def test_no_fallback_once_the_track_reached_the_terminus(self):
        # 7 min sans relevé avant l'entrée dans le rayon de s4 (au-delà des 5 min de
        # MAX_ARRIVAL_GAP : arrivée non datable), puis attente au terminus jusqu'à 8:32. Le
        # dernier relevé (s4, 0 min restante) compterait cette attente comme du retard.
        track = self.TRACK + [(at(24), along(2.95)), (at(26), along(3.0)), (at(32), along(3.0))]
        self.assertIsNone(measured_endpoints(track, self.STOPS, STOPS, DAY)["end_delay_sec"])
        self.assertIsNone(self.fallback(track, departed=at(1.5)))
        self.assertIsNone(self.fallback(track))

    # Ligne en boucle : s1 (8:00) → s2 (8:10) → n2, 1 km au nord de s2 (8:20) → s1 (8:30).
    LOOP = (("s1", "s2", "n2", "s1"), [28800, 29400, 30000, 30600], [28800, 29400, 30000, 30600])
    # Attente au premier arrêt, départ à 8:01:30, s2 à 8:11, n2 à 8:21 (+60 s).
    LOOP_TRACK = [(at(-5), along(0.0)), (at(0), along(0.0)), (at(1), along(0.1)), (at(2), along(0.4)),
                  (at(11), along(1.0)), (at(21), (45.76 + 1000 / 111_195, along(1.0)[1]))]

    def test_a_loop_back_at_its_terminus_has_no_fallback(self):
        # Revenu au premier arrêt (terminus) à 8:31 puis en attente : l'arrivée n'est pas datable
        # (la trace commence dans le rayon), et l'attente n'est pas un retard.
        track = self.LOOP_TRACK + [(at(31), along(0.0)), (at(36), along(0.0))]
        self.assertIsNone(measured_endpoints(track, self.LOOP, LOOP_POINTS, DAY)["end_delay_sec"])
        self.assertIsNone(gps_fallback_arrival(track, self.LOOP, LOOP_POINTS, DAY, departed=at(1.5)))
        self.assertIsNone(gps_fallback_arrival(track, self.LOOP, LOOP_POINTS, DAY))

    def test_a_loop_that_loses_the_signal_gets_the_fallback(self):
        # Signal perdu à n2, 10 min prévues avant le terminus : l'attente initiale au premier
        # arrêt (qui est aussi le terminus) n'empêche pas le repli.
        expected = {"end_delay_sec": 60, "lead_sec": 600, "stop_id": "n2"}
        self.assertEqual(
            gps_fallback_arrival(self.LOOP_TRACK, self.LOOP, LOOP_POINTS, DAY, departed=at(1.5)), expected)
        self.assertEqual(gps_fallback_arrival(self.LOOP_TRACK, self.LOOP, LOOP_POINTS, DAY), expected)

    def test_an_intermediate_stop_without_coordinates(self):
        # s2 sans coordonnées : les segments s1-s2 et s2-s3 sont inconnus, rien n'y est situé.
        coordinates = {stop_id: point for stop_id, point in STOPS.items() if stop_id != "s2"}
        self.assertIsNone(gps_fallback_arrival(self.TRACK, self.STOPS, coordinates, DAY, departed=at(1.5)))
        # Relevé sur s3-s4 (8:27 pour 8:25) : retenu.
        track = self.TRACK + [(at(27), along(2.5))]
        self.assertEqual(gps_fallback_arrival(track, self.STOPS, coordinates, DAY, departed=at(1.5)),
                         {"end_delay_sec": 120, "lead_sec": 300, "stop_id": "s4"})

    def test_without_measured_departure_the_record_must_follow_the_scheduled_departure(self):
        # Vu 3 min avant le départ prévu, déjà en route : sans doute la course précédente.
        self.assertIsNone(self.fallback([(at(-4), along(0.6)), (at(-3), along(1.5))]))
        # Sur le premier segment, sans départ mesuré : peut-être pas encore parti.
        self.assertIsNone(self.fallback([(at(5), along(0.5)), (at(6), along(0.6))]))
        # Au-delà du premier segment, après l'heure prévue : retenu.
        self.assertEqual(self.fallback([(at(5), along(0.6)), (at(17), along(1.5))])["end_delay_sec"], 120)

    def test_an_isolated_jump_ahead_does_not_freeze_the_progress(self):
        # À 8:05:30, un relevé 2 km plus loin que celui de 8:05 (67 m/s) : écarté. Sans cette
        # borne, il figeait la progression sur s3-s4 et le relevé de 8:15 était hors parcours.
        track = self.TRACK[:3] + [(at(5), along(0.5)), (at(5.5), along(2.5)), (at(15), along(1.5))]
        located = locate_track(track, [STOPS[s] for s in self.STOPS[0]])
        self.assertIsNone(located[4])
        self.assertEqual(located[5][2], 1)
        self.assertEqual(self.fallback(track, departed=at(1.5)), {"end_delay_sec": 0, "lead_sec": 900, "stop_id": "s3"})
        # À vitesse plausible (1 km/min), la même avance est acceptée.
        located = locate_track([(at(5), along(0.5)), (at(7), along(2.5))], [STOPS[s] for s in self.STOPS[0]])
        self.assertEqual(located[1][2], 2)

    def test_a_loop_passing_near_its_way_back_is_followed_in_order(self):
        # Boucle : aller vers l'est (a → b), nord (c), retour vers l'ouest (d) 100 m au nord de
        # l'aller, puis fin (e). La rue de l'aller s’écarte de 75 m vers le nord entre a et b : ses
        # relevés sont plus près de la branche du retour (25 m) que de l’aller (75 m).
        def at_xy(x, y):
            return (45.75 + y / 111_195, 4.85 + x / (111_195 * math.cos(math.radians(45.75))))

        points = [at_xy(0, 0), at_xy(1500, 0), at_xy(1500, 1000), at_xy(700, 1000), at_xy(700, 100), at_xy(-600, 100)]
        track = [
            (at(0), at_xy(0, 0)), (at(3), at_xy(600, 75)), (at(4), at_xy(1000, 0)), (at(5), at_xy(1500, 100)),
            (at(6), at_xy(1500, 700)), (at(7), at_xy(1200, 1000)), (at(8), at_xy(700, 900)),
            (at(9), at_xy(700, 300)), (at(10), at_xy(300, 100)), (at(11), at_xy(-300, 100)),
        ]
        located = locate_track(track, points)
        self.assertEqual([found and found[2] for found in located], [0, 0, 0, 1, 1, 2, 3, 3, 4, 4])

    def test_a_few_records_off_the_route_keep_the_simple_placement(self):
        # Vrai écart au parcours : aucun trajet n'explique mieux ces relevés, ils restent hors parcours.
        north = 400 / 111_195
        track = self.TRACK[:3] + [(at(minute), (along(0.5 + minute / 100)[0] + north, along(0.6)[1])) for minute in (5, 6, 7)]
        located = locate_track(track + [(at(15), along(1.5))], [STOPS[s] for s in self.STOPS[0]])
        self.assertEqual([found and found[2] for found in located[-4:]], [None, None, None, 1])

    def gtfs(self):
        trips = {"bus": "C13", "tram": "T1", "complet": "C13", "modifie": "C13"}
        return {
            "trip_schedules": {
                trip_id: {"trip_id": trip_id, "route_id": route, "direction_id": "0",
                          "departure_time_sec": 28800, "arrival_time_sec": 30600,
                          "first_stop_id": "s1", "last_stop_id": "s4"}
                for trip_id, route in trips.items()
            },
            "trip_stop_times": {trip_id: self.STOPS for trip_id in trips},
            "routes": {"C13": {"route_short_name": "C13", "route_type": "3"},
                       "T1": {"route_short_name": "T1", "route_type": "0"}},
            "stops": {stop_id: {"stop_lat": lat, "stop_lon": lon} for stop_id, (lat, lon) in STOPS.items()},
        }

    def test_a_service_date_proposes_the_fallback_with_the_bus_correction(self):
        # Course arrivée au terminus (rayon de 150 m de s4 à 8:29:30) : mesurée, pas de repli.
        complete = self.TRACK + [(at(29), along(2.7)), (at(30), along(2.9))]
        tracks = VehicleTracks({"bus": flat(self.TRACK), "tram": flat(self.TRACK),
                                "complet": flat(complete), "modifie": flat(self.TRACK)})
        tracks.turns["modifie"] = {"end": along(1.6)}  # demi-tour à s3 : trajet modifié côté arrivée
        measured, counts = measure_service_date(tracks, self.gtfs(), DAY)
        self.assertEqual(measured["bus"]["gps_fallback"], {"end_delay_sec": 72, "lead_sec": 900, "stop_id": "s3"})
        self.assertEqual(measured["tram"]["gps_fallback"], {"end_delay_sec": 120, "lead_sec": 900, "stop_id": "s3"})
        self.assertEqual(measured["bus"]["end_delay_sec"], None)
        self.assertEqual(measured["complet"]["end_delay_sec"], -30)
        self.assertNotIn("gps_fallback", measured["complet"])
        self.assertTrue(measured["modifie"]["served_end_stop_id"])
        self.assertNotIn("gps_fallback", measured["modifie"])
        # Les compteurs des mesures sont inchangés : le repli n'est pas une mesure.
        self.assertEqual(counts["arrivees"], 1)
        # Course de nuit : départ prévu à 24:50 (jour du calendrier GTFS : la veille), date de
        # service le lendemain, relevés après minuit.
        night = self.gtfs()
        shift = 16 * 3600 + 50 * 60
        night["trip_schedules"] = {"nuit": {**night["trip_schedules"]["bus"], "trip_id": "nuit",
                                            "departure_time_sec": 28800 + shift, "arrival_time_sec": 30600 + shift}}
        night["trip_stop_times"] = {"nuit": (self.STOPS[0], [t + shift for t in self.STOPS[1]],
                                             [t + shift for t in self.STOPS[2]])}
        late = [(moment + timedelta(seconds=shift), point) for moment, point in self.TRACK]
        self.assertEqual(late[-1][0], datetime(2026, 12, 5, 1, 7))
        measured, _ = measure_service_date(VehicleTracks({"nuit": flat(late)}), night, DAY + timedelta(days=1))
        self.assertEqual(measured["nuit"]["start_delay_sec"], 90)
        self.assertEqual(measured["nuit"]["gps_fallback"], {"end_delay_sec": 72, "lead_sec": 900, "stop_id": "s3"})
        # Course sans départ mesuré, gardée pour son seul repli.
        unseen_start = VehicleTracks({"bus": flat(self.TRACK[2:])})
        result = measure_service_date(unseen_start, self.gtfs(), DAY)[0]["bus"]
        self.assertEqual((result["start_delay_sec"], result["gps_fallback"]["end_delay_sec"]), (None, 72))

    def test_bus_route_types_of_the_tcl_gtfs_get_the_correction(self):
        from scripts.aggregation.constants import is_bus_route_type
        for route_type in ("3", "11", "700", "711", "713", "714", "800"):
            self.assertTrue(is_bus_route_type(route_type), route_type)
        for route_type in ("0", "1", "4", "7", "900", "", None, "x"):
            self.assertFalse(is_bus_route_type(route_type), route_type)


# Retards à chaque arrêt (V3) : arrêts placés en mètres (x vers l'est, y vers le nord) autour
# d'un point de Lyon, 400 m entre arrêts voisins, comme des arrêts TCL de centre-ville.
def metres(x: float, y: float = 0.0) -> tuple[float, float]:
    import math
    radius = 6_371_000
    return (45.76 + math.degrees(y / radius),
            4.80 + math.degrees(x / (radius * math.cos(math.radians(45.76)))))


class StopPassageTests(unittest.TestCase):
    """Passage interpolé à chaque arrêt intermédiaire (plan V3, décision 2), relevés à 30 s."""

    # a (8:00) → b (8:02) → c (8:04) → d (8:06) → e (8:08), 400 m entre arrêts.
    IDS = ("a", "b", "c", "d", "e")
    POINTS = {stop_id: metres(400 * rank) for rank, stop_id in enumerate(IDS)}
    STOPS = (IDS, [28800 + 120 * rank for rank in range(5)], [28800 + 120 * rank for rank in range(5)])

    def track(self, *records, start=at(0)):
        """Relevés (secondes après `start`, mètres parcourus vers l'est)."""
        return [(start + timedelta(seconds=seconds), metres(x)) for seconds, x in records]

    def steady(self, start=at(0), until=600):
        # Attente au premier arrêt, départ à 8:01, 400 m en 2 min : 51 s de retard à 30 m
        # avant chaque arrêt (8:02:51 pour 8:02 à b).
        return self.track((0, 0), (30, 0), *((t, min((t - 60) * 400 / 120, 1600)) for t in range(60, until, 30)),
                          start=start)

    def test_intermediate_stop_interpolated_between_bracketing_records(self):
        # Seuil de b à 370 m : relevés à 310 m (8:02:30) et 410 m (8:03:00), 60 m avant et 40 m
        # après le seuil → 8:02:30 + 60/100 × 30 s = 8:02:48, pour 8:02 prévu.
        track = self.track((0, 0), (60, 0), (90, 100), (120, 200), (150, 310), (180, 410), (210, 500))
        self.assertEqual(measured_stop_delays(track, self.STOPS, self.POINTS, DAY), [None, 48, None, None, None])

    def test_bus_waiting_just_before_the_pole_is_dated_on_arrival(self):
        # Arrêté 8 m avant b de 8:03:00 à 8:04:00, puis redépart : daté à l'approche (8:02:52,8),
        # pas au redépart (8:04).
        track = self.track((0, 0), (60, 0), (90, 100), (120, 200), (150, 300),
                           (180, 392), (210, 392), (240, 392), (270, 470))
        expected = round(150 + 30 * 70 / 92) - 120
        self.assertEqual(expected, 53)
        self.assertEqual(measured_stop_delays(track, self.STOPS, self.POINTS, DAY)[1], expected)

    def test_gap_longer_than_three_minutes_leaves_stop_undated(self):
        track = self.track((0, 0), (60, 0), (90, 100), (150, 300), (400, 450))
        self.assertIsNone(measured_stop_delays(track, self.STOPS, self.POINTS, DAY)[1])

    def test_stop_without_coordinates_is_undated(self):
        self.assertEqual(measured_stop_delays(self.steady(), self.STOPS, self.POINTS, DAY), [None, 51, 51, 51, None])
        points = {stop_id: point for stop_id, point in self.POINTS.items() if stop_id != "c"}
        self.assertEqual(measured_stop_delays(self.steady(), self.STOPS, points, DAY), [None, 51, None, 51, None])

    def test_loop_line_dates_each_visit_of_the_same_stop(self):
        # a → b → c → d (400 m au nord de c) → e (400 m au nord de b) → b de nouveau → z (400 m
        # au sud de b) : b aux rangs 1 et 5, desservi à 8:02:51 puis à 8:10:51.
        ids = ("a", "b", "c", "d", "e", "b", "z")
        corners = [(0, 0), (400, 0), (800, 0), (800, 400), (400, 400), (400, 0), (400, -400)]
        points = {stop_id: metres(*corner) for stop_id, corner in zip(ids, corners)}
        stops = (ids, [28800 + 120 * rank for rank in range(7)], [28800 + 120 * rank for rank in range(7)])

        def position(distance):
            leg, rest = min(int(distance // 400), 5), distance - 400 * min(int(distance // 400), 5)
            (x0, y0), (x1, y1) = corners[leg], corners[leg + 1]
            return metres(x0 + (x1 - x0) * rest / 400, y0 + (y1 - y0) * rest / 400)

        track = [(at(0), position(0)), (at(0.5), position(0))] + [
            (at(0) + timedelta(seconds=t), position(min((t - 60) * 400 / 120, 2400))) for t in range(60, 900, 30)
        ]
        delays = measured_stop_delays(track, stops, points, DAY)
        self.assertEqual(delays, [None, 51, 51, 51, 51, 51, None])

    def test_endpoints_are_left_to_the_journey(self):
        delays = measured_stop_delays(self.steady(until=900), self.STOPS, self.POINTS, DAY)
        self.assertEqual((delays[0], delays[-1]), (None, None))
        self.assertEqual(delays[1:-1], [51, 51, 51])

    def test_night_trip_uses_gtfs_calendar_day(self):
        # Départ prévu à 24:50 (jour du calendrier GTFS : le 04/12), relevés le 05/12 après minuit.
        shift = 16 * 3600 + 50 * 60
        stops = (self.IDS, [t + shift for t in self.STOPS[1]], [t + shift for t in self.STOPS[2]])
        track = self.steady(start=at(0) + timedelta(seconds=shift))
        self.assertEqual(track[0][0], datetime(2026, 12, 5, 0, 50))
        self.assertEqual(measured_stop_delays(track, stops, self.POINTS, DAY), [None, 51, 51, 51, None])

    def test_delay_out_of_range_is_dropped(self):
        # Mêmes relevés 2 h 10 plus tard : +130 min, au-delà des +120 min admis.
        late = self.steady(start=at(130))
        self.assertEqual(measured_stop_delays(late, self.STOPS, self.POINTS, DAY), [None] * 5)

    def test_records_of_the_previous_trip_before_the_first_stop_are_ignored(self):
        # Le véhicule finit sa course précédente (en sens inverse, sur la même rue) sous
        # l'identifiant de celle-ci, puis repart du premier arrêt.
        previous = self.track((-240, 1200), (-180, 800), (-120, 400))
        self.assertEqual(measured_stop_delays(previous + self.steady(), self.STOPS, self.POINTS, DAY),
                         [None, 51, 51, 51, None])


if __name__ == "__main__":
    unittest.main()
