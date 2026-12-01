import unittest
from datetime import datetime

from scripts.alerts_loader import extract_service_alerts


class ServiceAlertExtractionTests(unittest.TestCase):
    def test_includes_alerts_during_the_overnight_part_of_service_date(self):
        alert = {
            "n": "overnight",
            "debut": "2026-11-28 01:00:00",
            "fin": "2026-11-28 02:00:00",
            "ligne_cli": "TB11",
            "titre": "Service nocturne",
        }

        extracted = extract_service_alerts(
            [alert],
            "2026-11-27",
            datetime(2026, 11, 27, 3, 1),
        )

        self.assertEqual([item["alert_id"] for item in extracted], ["overnight"])

    def test_excludes_alerts_ending_before_the_operational_day_starts(self):
        alert = {
            "n": "expired",
            "debut": "2026-11-27 01:00:00",
            "fin": "2026-11-27 02:00:00",
            "ligne_cli": "TB11",
            "titre": "Terminée avant le service",
        }

        extracted = extract_service_alerts(
            [alert],
            "2026-11-27",
            datetime(2026, 11, 27, 3, 1),
        )

        self.assertEqual(extracted, [])


if __name__ == "__main__":
    unittest.main()