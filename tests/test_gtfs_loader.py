import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.aggregation.journeys import aggregate_trip_journeys
from scripts.aggregation.service_dates import service_date_for_observation, trip_schedule_for
from scripts.gtfs_loader import get_active_service_ids, load_gtfs


class GtfsTripScheduleTests(unittest.TestCase):
    def test_loads_full_trip_schedule_including_gtfs_times_after_midnight(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            gtfs_dir = Path(temporary_directory)
            archive_path = gtfs_dir / "GTFS_TCL.ZIP"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "trips.txt",
                    "route_id,service_id,trip_id,direction_id\n"
                    "route-31,weekday,trip-1,0\n",
                )
                archive.writestr(
                    "stop_times.txt",
                    "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                    "trip-1,25:05:00,25:05:00,start,1\n"
                    "trip-1,26:00:00,26:00:00,end,12\n",
                )
                archive.writestr(
                    "routes.txt",
                    "route_id,route_short_name,route_long_name\n"
                    "route-31,31,Bus 31\n",
                )
                archive.writestr(
                    "stops.txt",
                    "stop_id,stop_name,stop_lat,stop_lon,parent_station\n"
                    "start,Départ,45.7578,4.8320,S1\nend,Terminus,,,\n",
                )
                archive.writestr(
                    "calendar.txt",
                    "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    "weekday,1,0,0,0,0,0,0,20261123,20261130\n",
                )
                archive.writestr(
                    "calendar_dates.txt",
                    "service_id,date,exception_type\n"
                    "weekday,20261124,2\n"
                    "special,20261124,1\n",
                )

            gtfs = load_gtfs(gtfs_dir=gtfs_dir)

        schedule = gtfs["trip_schedules"]["trip-1"]
        self.assertEqual(schedule["first_stop_id"], "start")
        self.assertEqual(schedule["last_stop_id"], "end")
        self.assertEqual(schedule["departure_time_sec"], 25 * 3600 + 5 * 60)
        self.assertEqual(schedule["arrival_time_sec"], 26 * 3600)
        self.assertEqual(schedule["scheduled_duration_sec"], 55 * 60)
        self.assertEqual(schedule["service_id"], "weekday")
        self.assertEqual(gtfs["stops"]["end"]["stop_name"], "Terminus")
        self.assertEqual(gtfs["stops"]["start"]["stop_lat"], 45.7578)
        self.assertEqual(gtfs["stops"]["start"]["stop_lon"], 4.832)
        self.assertNotIn("stop_lat", gtfs["stops"]["end"])  # coordonnées absentes : rien d'inventé
        # Zone d'arrêt du quai (référentiel des arrêts, V3) ; vide → None.
        self.assertEqual(gtfs["stops"]["start"]["parent_station"], "S1")
        self.assertIsNone(gtfs["stops"]["end"]["parent_station"])
        self.assertEqual(gtfs["routes"]["route-31"]["route_type"], "")  # colonne absente : rien d'inventé
        self.assertEqual(get_active_service_ids(gtfs, "2026-11-23"), {"weekday"})
        self.assertEqual(get_active_service_ids(gtfs, "2026-11-24"), {"special"})


class TripMatchingTests(unittest.TestCase):
    """Rapprochement par trip_id exact : le dernier segment numérote une course dans chaque service."""

    def setUp(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            gtfs_dir = Path(temporary_directory)
            with zipfile.ZipFile(gtfs_dir / "GTFS_TCL.ZIP", "w") as archive:
                archive.writestr(
                    "trips.txt",
                    "route_id,service_id,trip_id,trip_headsign,trip_short_name,direction_id,block_id,"
                    "shape_id,wheelchair_accessible,bikes_allowed\n"
                    "T7,T7-050AN-T7,510_T7-050AN_00201010,Vaulx-en-Velin La Soie,,1,,,1,0\n"
                    "T7,T7-6506M-T7,510_T7-6506M_00201010,Vaulx-en-Velin La Soie,,1,,,1,0\n"
                    "T4,T4-172AE-T4,550_T4A-172AE_02201005,Hôpital Feyzin Vénissieux,,0,,,1,0\n"
                    # Car 5001 : identifiant court, course circulant certains jours du mois.
                    "5001,4_5_9_10_14_15_18_20_27-5001,420,VILLEFRANCHE/S - GARE ROUTIERE,420,0,,,1,0\n"
                    # Pleine Lune : nuit codée à l'heure réelle (03:40), sans « 27:40 ».
                    "PL1,PL1B-003KB-PL1B,981_PL1B-003KB_00201007,Parilly Univ. Hippodrome,,1,,,1,0\n",
                )
                archive.writestr(
                    "stop_times.txt",
                    "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                    "510_T7-050AN_00201010,07:53:00,07:53:00,47684,1\n"
                    "510_T7-050AN_00201010,08:03:00,08:03:00,47685,2\n"
                    "510_T7-6506M_00201010,21:26:00,21:26:00,47684,1\n"
                    "510_T7-6506M_00201010,21:36:00,21:36:00,47685,2\n"
                    "550_T4A-172AE_02201005,17:24:00,17:24:00,39434,1\n"
                    "550_T4A-172AE_02201005,18:20:00,18:20:00,32138,2\n"
                    "420,20:14:00,20:14:00,27995,1\n"
                    "420,20:15:00,20:15:00,27965,2\n"
                    "420,20:23:00,20:23:00,27981,6\n"
                    "981_PL1B-003KB_00201007,03:40:00,03:40:00,599,1,,0,0,,\n"
                    "981_PL1B-003KB_00201007,04:13:00,04:13:00,50351,20,,0,0,,\n",
                )
                archive.writestr(
                    "routes.txt",
                    "route_id,agency_id,route_short_name,route_long_name,route_desc,route_type,"
                    "route_url,route_color,route_text_color\n"
                    "T7,1,T7,Vaulx-en-Velin La Soie - Décines OL Vallée,REG,0,,,\n"
                    "T4,1,T4,Hôpital Feyzin Vénissieux - La Doua,REG,0,,,\n"
                    "5001,1,231,Belleville - Villefranche-Sur-Saône,,3,,FDC300,000000\n"
                    "PL1,1,PL1,Pleine Lune 1,,3,,,\n",
                )
                archive.writestr(
                    "stops.txt",
                    "stop_id,stop_name\n47684,A\n47685,B\n39434,C\n32138,D\n"
                    "27995,E\n27965,F\n27981,G\n599,H\n50351,I\n",
                )
                archive.writestr(
                    "calendar.txt",
                    "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n",
                )
                archive.writestr(
                    "calendar_dates.txt",
                    "service_id,date,exception_type\n"
                    + "".join(
                        f"4_5_9_10_14_15_18_20_27-5001,202612{day:02d},1\n"
                        for day in (4, 5, 9, 10, 14, 15, 18, 20, 27)
                    )
                    # GTFS publié le 04/12/2026 : PL1 retirée les 05 et 06/12, annoncée pourtant
                    # le 05/12 à 03:40 par le flux.
                    + "PL1B-003KB-PL1B,20261204,1\n",
                )
            self.gtfs = load_gtfs(gtfs_dir=gtfs_dir)

    def test_route_type_distinguishes_trams_from_buses(self):
        # Repli GPS : correction des bus (route_type 3) seulement, pas des tramways (0).
        self.assertEqual(self.gtfs["routes"]["T7"]["route_type"], "0")
        self.assertEqual(self.gtfs["routes"]["5001"]["route_type"], "3")
        self.assertEqual(self.gtfs["routes"]["5001"]["route_short_name"], "231")

    def test_exact_trip_id_matches(self):
        self.assertEqual(
            trip_schedule_for(self.gtfs, "510_T7-6506M_00201010", "T7")["departure_time_sec"],
            21 * 3600 + 26 * 60,
        )

    def test_trip_absent_from_gtfs_has_no_match_even_with_a_shared_suffix(self):
        self.assertIsNone(trip_schedule_for(self.gtfs, "510_T7-050AT_00201010", "T7"))
        # Suffixe unique sur la ligne, mais autre course : 05:10 observé contre 17:24 prévu.
        self.assertIsNone(trip_schedule_for(self.gtfs, "550_T4A-174AB_02201005", "T4"))

    def test_escaped_trip_id_is_decoded(self):
        self.assertEqual(
            trip_schedule_for(self.gtfs, "510_T7-6506M_00201010".replace("-", "_x002D_"), "T7")["trip_id"],
            "510_T7-6506M_00201010",
        )

    def test_trip_number_reused_by_another_line_does_not_match(self):
        # Cars : `420` est une course de la 5001 à 20:14 dans cette version du GTFS, et peut
        # désigner une course du matin d'une autre ligne (5138) dans la suivante.
        self.assertIsNotNone(trip_schedule_for(self.gtfs, "420", "5001"))
        self.assertIsNotNone(trip_schedule_for(self.gtfs, "420", "231"))
        self.assertIsNone(trip_schedule_for(self.gtfs, "420", "5138"))
        passage = {
            "ligne": "5138", "coursetheorique": "420", "heurepassage": "2026-12-10 06:30:00",
            "type": "T", "delaipassage": "55 min", "id": 29045,
            "last_update_fme": "2026-12-10 05:35:00",
        }
        self.assertEqual(service_date_for_observation(passage, self.gtfs, {}), "2026-12-10")

    def test_unmatched_morning_passage_stays_on_its_own_day(self):
        # Passage réel du 25/11/2026 : auparavant associé à la course de 21:26, donc au 24/11.
        passage = {
            "ligne": "T7",
            "coursetheorique": "510_T7-050AT_00201010",
            "heurepassage": "2026-11-25 07:53:00",
            "type": "E",
            "delaipassage": "57 min",
            "id": 47684,
            "last_update_fme": "2026-11-25 06:55:03",
        }
        self.assertEqual(service_date_for_observation(passage, self.gtfs, {}), "2026-11-25")

    def test_unique_suffix_of_another_trip_does_not_move_the_passage_to_the_day_before(self):
        # Passage réel du 26/11/2026 qui faisait échouer le recalcul du 25/11.
        passage = {
            "ligne": "T4",
            "coursetheorique": "550_T4A-174AB_02201005",
            "heurepassage": "2026-11-26 05:10:00",
            "type": "E",
            "delaipassage": "39 min",
            "id": 39434,
            "last_update_fme": "2026-11-26 04:30:00",
        }
        self.assertEqual(service_date_for_observation(passage, self.gtfs, {}), "2026-11-26")

    # Passage réel du 09/12/2026 (capture de 05:35) qui bloquait l'import du 08/12 :
    # la course 420 de 20:14 ne circule pas le 08/12, la veille la plus proche.
    CAR_5001_PASSAGE = {
        "ligne": "5001",
        "direction": "A",
        "coursetheorique": "420",
        "heurepassage": "2026-12-09 06:30:00",
        "type": "T",
        "delaipassage": "55 min",
        "id": 27995,
        "idtarretdestination": 27981,
        "last_update_fme": "2026-12-09 05:35:00",
    }

    def test_trip_is_dated_on_a_day_it_runs_rather_than_the_nearest_day(self):
        self.assertEqual(
            service_date_for_observation(self.CAR_5001_PASSAGE, self.gtfs, {}), "2026-12-09"
        )

    def test_nearest_day_is_kept_when_the_trip_runs_that_day(self):
        # Le 10/12 à 06:30 : la veille (09/12 à 20:14) circule et reste la plus proche.
        passage = {**self.CAR_5001_PASSAGE, "heurepassage": "2026-12-10 06:30:00"}
        self.assertEqual(service_date_for_observation(passage, self.gtfs, {}), "2026-12-09")

    def test_passage_within_hours_of_the_schedule_stays_on_its_day(self):
        # Passage réel du 05/12/2026, écarté au recalcul du 11/12 (191 passages) : calculé
        # avec le GTFS du 04/12, qui ne fait circuler la course que le 04/12, il était
        # rattaché au 04/12 à 03:40, 24 h avant, au lieu du 05/12 à 5 min près.
        passage = {
            "ligne": "PL1",
            "coursetheorique": "981_PL1B-003KB_00201007",
            "heurepassage": "2026-12-05 03:40:00",
            "type": "T",
            "delaipassage": "45 min",
            "id": 599,
            "last_update_fme": "2026-12-05 02:55:00",
        }
        self.assertEqual(service_date_for_observation(passage, self.gtfs, {}), "2026-12-05")

    def test_journey_uses_the_same_service_date_as_the_daily_split(self):
        journeys = aggregate_trip_journeys([self.CAR_5001_PASSAGE], self.gtfs)
        self.assertEqual([journey["service_date"] for journey in journeys], ["2026-12-09"])
        self.assertEqual(journeys[0]["trip_id"], "420")


if __name__ == "__main__":
    unittest.main()
