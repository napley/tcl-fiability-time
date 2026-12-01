import unittest
from datetime import datetime
from unittest.mock import patch

from scripts.alerts_loader import (
    AlertBook,
    alert_line_ids,
    check_alert_overlap,
    extract_service_alerts,
    load_alerts,
    summarize_alerts,
)

# Formes réelles relevées le 01/12/2026 (voir doc/api-donnees-grand-lyon.md).
LINE_ALERT_WITH_OPERATING_CODE = {
    "n": 191, "type": "Information ligne", "niveauseverite": 40,
    "ligne_cli": "212", "ligne_com": "3081", "typeobjet": "line", "listeobjet": "3081",
    "debut": "2026-09-14 05:00:00", "fin": "2026-12-18 23:59:00",
    "titre": "Modification itinéraire", "typeseverite": "OTHER_EFFECT",
}
STOP_POINT_ALERT = {
    "n": 66, "type": "Information", "niveauseverite": 30,
    "ligne_cli": "52", "ligne_com": "52", "typeobjet": "stop_point", "listeobjet": "39996-37170",
    "debut": "2025-01-20 04:30:00", "fin": "2027-01-01 01:30:00",
    "titre": "Travaux", "typeseverite": "OTHER_EFFECT",
}
PERTURBATION_ALERT = {
    "n": 67, "type": "Perturbation", "niveauseverite": 20,
    "ligne_cli": "52", "ligne_com": "52", "typeobjet": "line", "listeobjet": "52",
    "debut": "2026-06-05 04:30:00", "fin": "2027-01-01 01:30:00",
    "titre": "Déviée", "typeseverite": "SIGNIFICANT_DELAYS",
}


class AlertLineMatchingTests(unittest.TestCase):
    def test_includes_commercial_and_operating_line_codes(self):
        self.assertEqual(alert_line_ids(LINE_ALERT_WITH_OPERATING_CODE), ["212", "3081"])

    def test_stop_point_objects_are_not_line_codes(self):
        self.assertEqual(alert_line_ids(STOP_POINT_ALERT), ["52"])

    def test_slot_overlap_matches_the_operating_code_used_by_passages(self):
        overlapping = check_alert_overlap(
            [LINE_ALERT_WITH_OPERATING_CODE], "2026-12-01", "3081", 8,
            reference_date=datetime(2026, 12, 1),
        )
        self.assertEqual(overlapping, [LINE_ALERT_WITH_OPERATING_CODE])

    def test_summary_keeps_the_lowest_level_as_most_severe(self):
        summary = summarize_alerts(
            [STOP_POINT_ALERT, PERTURBATION_ALERT], reference_date=datetime(2026, 12, 1)
        )
        self.assertEqual(summary["by_line"]["52"]["most_severe_level"], 20)


class AlertPaginationTests(unittest.TestCase):
    def test_follows_pages_until_the_last_one(self):
        pages = [
            {"values": [{"n": index} for index in range(1000)], "next": "page-2"},
            {"values": [{"n": 1000}, {"n": 1001}]},
        ]
        with patch("scripts.alerts_loader._fetch_alert_page", side_effect=pages) as fetch:
            alerts = load_alerts("user", "password")

        self.assertEqual(len(alerts), 1002)
        self.assertEqual([call.kwargs["start"] for call in fetch.call_args_list], [1, 1001])


class ServiceAlertExtractionTests(unittest.TestCase):
    def test_includes_alerts_of_the_civil_service_day_including_night(self):
        alert = {
            "n": "overnight",
            "debut": "2026-11-28 01:00:00",
            "fin": "2026-11-28 02:00:00",
            "ligne_cli": "TB11",
            "titre": "Service nocturne",
        }

        extracted = extract_service_alerts([alert], "2026-11-28", datetime(2026, 11, 28, 0, 0))

        self.assertEqual([item["alert_id"] for item in extracted], ["overnight"])

    def test_excludes_alerts_that_ended_the_previous_day(self):
        alert = {
            "n": "expired",
            "debut": "2026-11-27 22:00:00",
            "fin": "2026-11-27 23:30:00",
            "ligne_cli": "TB11",
            "titre": "Terminée la veille",
        }

        extracted = extract_service_alerts([alert], "2026-11-28", datetime(2026, 11, 28, 0, 0))

        self.assertEqual(extracted, [])


class AlertBookTests(unittest.TestCase):
    def test_latest_version_of_each_alert_wins_whatever_the_reading_order(self):
        book = AlertBook()
        alerts = book.alerts
        book.add(datetime(2026, 11, 20, 12, 0), [{"n": 7, "fin": "2026-11-20 18:00:00"}])
        book.add(datetime(2026, 11, 20, 8, 0), [{"n": 7, "fin": "2026-11-20 10:00:00"}, {"n": 8}])
        book.add(datetime(2026, 11, 21, 9, 0), [{"titre": "sans identifiant"}], from_snapshot=False)

        self.assertIs(book.alerts, alerts)  # liste mise à jour sur place
        self.assertEqual(
            sorted((str(a["n"]), a.get("fin")) for a in alerts),
            [("7", "2026-11-20 18:00:00"), ("8", None)],
        )
        self.assertEqual(book.snapshot_count, 2)


if __name__ == "__main__":
    unittest.main()