import tempfile
import unittest
import zipfile
from pathlib import Path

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
        self.assertEqual(gtfs["trip_departure_hours"]["trip-1"], 1)
        self.assertEqual(gtfs["stops"]["end"]["stop_name"], "Terminus")
        self.assertEqual(get_active_service_ids(gtfs, "2026-11-23"), {"weekday"})
        self.assertEqual(get_active_service_ids(gtfs, "2026-11-24"), {"special"})


if __name__ == "__main__":
    unittest.main()