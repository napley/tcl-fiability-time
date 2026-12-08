import io
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone

from scripts.diagnose_journeys import analyse, collect_tracks, default_capture_date, print_report

GTFS = {
    "trip_schedules": {
        trip_id: {
            "trip_id": trip_id, "route_id": "R31", "first_stop_id": "start", "last_stop_id": "end",
            "departure_time_sec": 8 * 3600, "arrival_time_sec": 8 * 3600 + 20 * 60,
            "scheduled_duration_sec": 20 * 60,
        }
        for trip_id in ("theorique", "estimee")
    },
    "routes": {"R31": {"route_short_name": "31"}},
    "stops": {}, "calendar": [], "calendar_dates": [],
}


def passage(trip_id, stop_id, announced, kind, capture):
    return {
        "ligne": "31", "coursetheorique": trip_id, "id": stop_id, "type": kind,
        "heurepassage": announced.strftime("%Y-%m-%d %H:%M:%S"),
        "last_update_fme": capture.strftime("%Y-%m-%d %H:%M:00"),
    }


def captures():
    """Captures toutes les 2 min de 07:50 à 08:40 (Paris = UTC+1 en décembre)."""
    paris = lambda hour, minute: datetime(2026, 12, 2, hour, minute)
    result = []
    for step in range(26):
        local = paris(7, 50) + timedelta(minutes=2 * step)
        passages = []
        # Course théorique : annoncée à l'horaire, disparaît à l'horaire (départ 08:00, arrivée 08:20).
        if local < paris(8, 0):
            passages.append(passage("theorique", "start", paris(8, 0), "T", local))
        if local < paris(8, 20):
            passages.append(passage("theorique", "end", paris(8, 20), "T", local))
        # Course estimée : 4 min de retard au départ, arrivée réelle 08:27.
        if local < paris(8, 4):
            passages.append(passage("estimee", "start", paris(8, 4), "E", local))
        if local < paris(8, 27):
            passages.append(passage("estimee", "end", paris(8, 27), "E", local))
        result.append(((local - timedelta(hours=1)).replace(tzinfo=timezone.utc), passages))
    return result


class DiagnoseJourneysTests(unittest.TestCase):
    def setUp(self):
        capture_times, trips, type_matches = collect_tracks(captures(), GTFS, None)
        self.summary, self.rows = analyse(capture_times, trips, type_matches)

    def test_theoretical_passages_match_the_schedule_unlike_estimates(self):
        matching_t, total_t = self.summary["type_matches"]["T"]
        matching_e, total_e = self.summary["type_matches"]["E"]
        self.assertEqual(matching_t, total_t)
        self.assertEqual(matching_e, 0)
        self.assertGreater(total_e, 0)

    def test_removal_lag_after_the_last_announcement_is_reported(self):
        # Passage annoncé 08:20 (T) ou 08:27 (E), retiré entre deux captures : +1 min ici.
        self.assertEqual(self.summary["lags"], {"T": [-1.0], "E": [0.0]})

    def test_delays_come_from_real_time_estimates_only(self):
        rows = {row["trip_id"]: row for row in self.rows}
        self.assertEqual(rows["estimee"]["start_delay_sec"], 4 * 60)
        self.assertEqual(rows["estimee"]["end_delay_sec"], 7 * 60)
        self.assertEqual(rows["estimee"]["end_stop_id"], "end")
        self.assertNotIn("start_delay_sec", rows["theorique"])
        self.assertNotIn("end_delay_sec", rows["theorique"])
        counts = self.summary["counts"]
        self.assertEqual((counts["start"], counts["end"], counts["duration"]), (1, 1, 1))

    def test_default_date_is_the_previous_utc_capture_day(self):
        # 00:30 à Paris le 08/12 = 23:30 UTC le 07/12 : les captures du 07/12 (UTC) ne sont pas closes.
        paris_after_midnight = datetime(2026, 12, 8, 0, 30, tzinfo=timezone(timedelta(hours=1)))
        self.assertEqual(default_capture_date(paris_after_midnight), date(2026, 12, 6))
        self.assertEqual(default_capture_date(datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)), date(2026, 12, 7))

    def test_report_is_printed(self):
        output = io.StringIO()
        with redirect_stdout(output):
            print_report(self.summary)
        self.assertIn("Retards mesurés comme dans l'agrégation", output.getvalue())


if __name__ == "__main__":
    unittest.main()
