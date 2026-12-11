import unittest
from datetime import datetime
from unittest.mock import patch

from scripts.alerts_loader import (
    AlertBook,
    alert_key,
    alert_line_ids,
    clean_alert_message,
    check_alert_overlap,
    extract_service_alerts,
    fetch_alerts,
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


class ReportedTotalTests(unittest.TestCase):
    def test_total_announced_by_the_api_is_returned(self):
        page = {"nb_results": 380, "values": [{"n": 1}, {"n": 2}]}
        with patch("scripts.alerts_loader._fetch_alert_page", return_value=page):
            alerts, total = fetch_alerts("user", "password")

        self.assertEqual((len(alerts), total), (2, 380))


class AlertNetworkFailureTests(unittest.TestCase):
    """Une panne du flux d'alertes ne doit pas arrêter l'agrégation (11/12/2026 : délai de
    lecture dépassé, `TimeoutError` hors de `URLError`, agrégation de 9h en échec)."""

    def test_read_timeout_returns_no_alerts(self):
        with patch("scripts.alerts_loader._fetch_alert_page",
                   side_effect=TimeoutError("The read operation timed out")):
            self.assertEqual(fetch_alerts("user", "password"), (None, None))

    def test_dropped_connection_and_invalid_json_return_no_alerts(self):
        from http.client import IncompleteRead, RemoteDisconnected
        from json import JSONDecodeError

        for error in (
            RemoteDisconnected("Remote end closed connection without response"),
            IncompleteRead(b"{"),
            JSONDecodeError("Expecting value", "<html>", 0),
        ):
            with self.subTest(error=type(error).__name__), \
                    patch("scripts.alerts_loader._fetch_alert_page", side_effect=error):
                self.assertIsNone(load_alerts("user", "password"))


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

        self.assertEqual([item["alert_id"] for item in extracted], [alert_key(alert)])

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


# Relevés réels du 02/12/2026 (ligne 115) : la même alerte change de `n` d'un relevé à
# l'autre, et un `n` désigne ensuite une autre alerte.
DEVIATION_115 = {
    "n": 167, "type": "Perturbation", "niveauseverite": 20,
    "ligne_cli": "115", "ligne_com": "115", "typeobjet": "line", "listeobjet": "115",
    "debut": "2026-11-16 04:30:00", "fin": "2027-03-01 01:30:00",
    "titre": "Déviée deux sens -", "cause": "travaux", "typeseverite": "SIGNIFICANT_DELAYS",
    "message": "La ligne est déviée dans les deux sens.",
}
SHORT_DEVIATION_115 = {
    **DEVIATION_115, "n": 168,
    "debut": "2026-12-01 04:30:00", "fin": "2026-12-09 01:30:00",
}
SAULAIE_115 = {
    **DEVIATION_115, "n": 169,
    "titre": "Arrêt La Saulaie reporté -", "debut": "2026-11-16 18:33:00", "fin": "2027-02-16 01:30:00",
}


class AlertKeyTests(unittest.TestCase):
    def test_same_alert_keeps_its_key_when_its_rank_n_changes(self):
        renumbered = {**DEVIATION_115, "n": 177, "last_update_fme": "2026-12-02 18:05:05"}

        self.assertEqual(alert_key(renumbered), alert_key(DEVIATION_115))

    def test_updated_end_or_message_keeps_the_key(self):
        # « Arrêt Musée de Confluence reporté » : fin ramenée du 01/03/2027 au 07/12/2026.
        updated = {**DEVIATION_115, "fin": "2026-12-07 21:00:00", "message": "Texte corrigé."}

        self.assertEqual(alert_key(updated), alert_key(DEVIATION_115))

    def test_same_title_with_another_period_is_another_alert(self):
        keys = {alert_key(alert) for alert in (DEVIATION_115, SHORT_DEVIATION_115, SAULAIE_115)}

        self.assertEqual(len(keys), 3)

    def test_same_alert_on_another_line_is_another_alert(self):
        self.assertNotEqual(
            alert_key(DEVIATION_115),
            alert_key({**DEVIATION_115, "ligne_cli": "C19", "ligne_com": "C19", "listeobjet": "C19"}),
        )

    def test_key_never_looks_like_a_legacy_numeric_id(self):
        self.assertRegex(alert_key(DEVIATION_115), r"^a[0-9a-f]{16}$")
        self.assertEqual(alert_key({"n": 3}), "")


class ServiceAlertDeduplicationTests(unittest.TestCase):
    def test_renumbered_copies_of_an_alert_are_exported_once(self):
        alerts = [DEVIATION_115, {**DEVIATION_115, "n": 171}, SHORT_DEVIATION_115, SAULAIE_115]

        extracted = extract_service_alerts(alerts, "2026-12-02", datetime(2026, 12, 2))

        self.assertEqual(
            sorted((item["title"], item["starts_at"]) for item in extracted),
            [
                ("Arrêt La Saulaie reporté -", "2026-11-16 18:33:00"),
                ("Déviée deux sens -", "2026-11-16 04:30:00"),
                ("Déviée deux sens -", "2026-12-01 04:30:00"),
            ],
        )


class AlertMessageTests(unittest.TestCase):
    def test_message_spacing_is_normalized(self):
        # Forme réelle (relevé du 02/12/2026) : insécables et tabulations à la place des retours.
        raw = (
            "A l'occasion des Salons AUTOCAR EXPO\xa0et EUROPEAN ROTORS\xa0la ligne T5 est renforcée. "
            "Derniers départs d'Eurexpo direction Grange Blanche:\tMardi, mercredi et vendredi à 21h55.\tJeudi à 00h00."
        )

        self.assertEqual(
            clean_alert_message(raw),
            "A l'occasion des Salons AUTOCAR EXPO et EUROPEAN ROTORS la ligne T5 est renforcée. "
            "Derniers départs d'Eurexpo direction Grange Blanche: Mardi, mercredi et vendredi à 21h55. "
            "Jeudi à 00h00.",
        )
        self.assertEqual(clean_alert_message(None), "")

    def test_exported_alert_carries_its_message(self):
        extracted = extract_service_alerts([DEVIATION_115], "2026-12-02", datetime(2026, 12, 2))

        self.assertEqual(extracted[0]["message"], "La ligne est déviée dans les deux sens.")


class AlertBookTests(unittest.TestCase):
    def test_latest_version_of_each_alert_wins_whatever_the_reading_order(self):
        book = AlertBook()
        alerts = book.alerts
        later = {**DEVIATION_115, "n": 175, "fin": "2026-12-20 01:30:00"}
        book.add(datetime(2026, 12, 2, 12, 0), [later])
        book.add(datetime(2026, 12, 2, 8, 0), [DEVIATION_115, SAULAIE_115])
        book.add(datetime(2026, 12, 3, 9, 0), [{"n": 4}], from_snapshot=False)

        self.assertIs(book.alerts, alerts)  # liste mise à jour sur place
        self.assertEqual(
            sorted((a["titre"], a["fin"]) for a in alerts),
            [
                ("Arrêt La Saulaie reporté -", "2027-02-16 01:30:00"),
                ("Déviée deux sens -", "2026-12-20 01:30:00"),
            ],
        )
        self.assertEqual(book.snapshot_count, 2)

    def test_a_rank_n_reused_by_another_alert_no_longer_overwrites_it(self):
        book = AlertBook()
        book.add(datetime(2026, 12, 2, 8, 0), [DEVIATION_115])
        book.add(datetime(2026, 12, 2, 9, 0), [{**SAULAIE_115, "n": DEVIATION_115["n"]}])

        self.assertEqual(
            sorted(a["titre"] for a in book.alerts),
            ["Arrêt La Saulaie reporté -", "Déviée deux sens -"],
        )

    def test_network_alerts_copied_on_every_line_are_ignored(self):
        # 05/12/2026 : alerte « mouvement social » copiée sur chaque ligne, avec le titre
        # d'une autre alerte, différent à chaque relevé.
        strike = {
            "cause": "mouvement social", "debut": "2026-12-05 04:30:00", "fin": "2026-12-09 01:30:00",
            "last_update_fme": "2026-12-05 04:35:05", "ligne_cli": "C12", "ligne_com": "C12",
            "listeobjet": "TCL", "mode": "Bus", "n": 1, "niveauseverite": 20,
            "titre": "Arrêt  Musée des Confluences reporté -", "type": "Perturbation",
            "typeobjet": "network", "typeseverite": "SIGNIFICANT_DELAYS",
        }
        book = AlertBook()
        book.add(datetime(2026, 12, 5, 4, 37), [strike, DEVIATION_115])
        book.add(datetime(2026, 12, 5, 4, 41), [{**strike, "titre": "Ne circule pas -"}])

        self.assertEqual([a["titre"] for a in book.alerts], ["Déviée deux sens -"])
        self.assertEqual(book.snapshot_count, 2)


if __name__ == "__main__":
    unittest.main()