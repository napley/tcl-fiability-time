import tempfile
import unittest
import zipfile
from pathlib import Path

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
                    "stop_id,stop_name\nstart,Départ\nend,Terminus\n",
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
        self.assertEqual(get_active_service_ids(gtfs, "2026-11-23"), {"weekday"})
        self.assertEqual(get_active_service_ids(gtfs, "2026-11-24"), {"special"})


class TripSuffixMatchingTests(unittest.TestCase):
    """Le dernier segment du trip_id numérote une course dans chaque service : il n'est pas unique."""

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
                    "T4,T4-1326T-T4,550_T4A-1326T_00201048,Hôpital Feyzin Vénissieux,,0,,,1,0\n",
                )
                archive.writestr(
                    "stop_times.txt",
                    "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                    "510_T7-050AN_00201010,07:53:00,07:53:00,47684,1\n"
                    "510_T7-050AN_00201010,08:03:00,08:03:00,47685,2\n"
                    "510_T7-6506M_00201010,21:26:00,21:26:00,47684,1\n"
                    "510_T7-6506M_00201010,21:36:00,21:36:00,47685,2\n"
                    "550_T4A-1326T_00201048,10:00:00,10:00:00,40001,1\n"
                    "550_T4A-1326T_00201048,10:40:00,10:40:00,40002,2\n",
                )
                archive.writestr(
                    "routes.txt",
                    "route_id,agency_id,route_short_name,route_long_name,route_desc,route_type,"
                    "route_url,route_color,route_text_color\n"
                    "T7,1,T7,Vaulx-en-Velin La Soie - Décines OL Vallée,REG,0,,,\n"
                    "T4,1,T4,Hôpital Feyzin Vénissieux - La Doua,REG,0,,,\n",
                )
                archive.writestr("stops.txt", "stop_id,stop_name\n47684,A\n47685,B\n40001,C\n40002,D\n")
                archive.writestr(
                    "calendar.txt",
                    "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n",
                )
                archive.writestr("calendar_dates.txt", "service_id,date,exception_type\n")
            self.gtfs = load_gtfs(gtfs_dir=gtfs_dir)

    def test_index_keeps_every_trip_sharing_a_suffix(self):
        schedules = self.gtfs["trip_schedule_suffix_index"]["T7"]["00201010"]["1"]
        self.assertEqual(
            sorted(schedule["trip_id"] for schedule in schedules),
            ["510_T7-050AN_00201010", "510_T7-6506M_00201010"],
        )

    def test_ambiguous_suffix_gives_no_match(self):
        self.assertIsNone(trip_schedule_for(self.gtfs, "510_T7-050AT_00201010", "T7"))

    def test_exact_trip_id_and_unique_suffix_still_match(self):
        self.assertEqual(
            trip_schedule_for(self.gtfs, "510_T7-6506M_00201010", "T7")["departure_time_sec"],
            21 * 3600 + 26 * 60,
        )
        self.assertEqual(
            trip_schedule_for(self.gtfs, "550_T4A-1327T_00201048", "T4")["trip_id"],
            "550_T4A-1326T_00201048",
        )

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


if __name__ == "__main__":
    unittest.main()
