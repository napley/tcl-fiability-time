import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

from scripts.diagnose_journeys import analyse, collect_tracks, print_report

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
        capture_times, trips = collect_tracks(captures(), GTFS, None)
        self.summary, self.rows = analyse(capture_times, trips)

    def test_theoretical_passages_match_the_schedule_unlike_estimates(self):
        matching_t, total_t = self.summary["type_matches"]["T"]
        matching_e, total_e = self.summary["type_matches"]["E"]
        self.assertEqual(matching_t, total_t)
        self.assertEqual(matching_e, 0)
        self.assertGreater(total_e, 0)

    def test_arrival_of_a_theoretical_passage_sits_on_the_schedule(self):
        by_type = self.summary["end_delays_by_type"]
        self.assertEqual(by_type["T"], [-60])          # disparue entre 08:18 et 08:20
        self.assertEqual(by_type["E"], [7 * 60])        # vue à 08:26, absente à 08:28 → 08:27

    def test_departure_methods_are_compared(self):
        estimee = next(row for row in self.rows if row["trip_id"] == "estimee")
        self.assertEqual(estimee["start_delay_estimate_sec"], 4 * 60)
        self.assertEqual(estimee["start_delay_disappearance_sec"], 3 * 60)
        theorique = next(row for row in self.rows if row["trip_id"] == "theorique")
        self.assertIsNone(theorique["start_delay_estimate_sec"])
        self.assertEqual(self.summary["counts"]["start_estimate"], 1)
        self.assertEqual(self.summary["counts"]["start_disappearance"], 2)

    def test_report_is_printed(self):
        output = io.StringIO()
        with redirect_stdout(output):
            print_report(self.summary)
        self.assertIn("Type des passages", output.getvalue())


if __name__ == "__main__":
    unittest.main()
