import json
import tarfile
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from unittest.mock import patch

from scripts.collect_tcl_passages import (
    archive_completed_days,
    collect_alerts,
    write_alerts_snapshot,
    write_failure_marker,
    write_snapshot,
)


class ArchiveCompletedDaysTests(unittest.TestCase):
    def test_archives_completed_day_and_keeps_current_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            yesterday = output_dir / "20261119T235900.000000Z.json"
            today = output_dir / "20261120T000100.000000Z.json"
            yesterday.write_bytes(b'{"values":[1]}')
            today.write_bytes(b'{"values":[2]}')

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertEqual(archives, [output_dir / "2026-11-19.tar.xz"])
            self.assertFalse(yesterday.exists())
            self.assertTrue(today.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertEqual(archive.extractfile(yesterday.name).read(), b'{"values":[1]}')

    def test_recovers_cleanup_when_archive_already_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            snapshot = output_dir / "20261119T235900.000000Z.json"
            snapshot.write_bytes(b'{"values":[1]}')

            archive_completed_days(output_dir, date(2026, 11, 20))
            snapshot.write_bytes(b'{"values":[1]}')

            self.assertEqual(archive_completed_days(output_dir, date(2026, 11, 20)), [])
            self.assertFalse(snapshot.exists())

    def test_existing_gzip_archive_is_still_recognised(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            snapshot = output_dir / "20261119T235900.000000Z.json"
            snapshot.write_bytes(b'{"values":[1]}')
            with tarfile.open(output_dir / "2026-11-19.tar.gz", "w:gz") as archive:
                archive.add(snapshot, arcname=snapshot.name)

            self.assertEqual(archive_completed_days(output_dir, date(2026, 11, 20)), [])
            self.assertFalse(snapshot.exists())
            self.assertFalse((output_dir / "2026-11-19.tar.xz").exists())

    def test_alerts_snapshots_are_archived_with_the_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            alerts = write_alerts_snapshot(
                output_dir, datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc), [{"n": 3, "titre": "Travaux"}]
            )
            self.assertEqual(alerts.name, "20261119T220000.000000Z.alerts.json")

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertFalse(alerts.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertIn(alerts.name, archive.getnames())

    def test_failed_alerts_fetch_does_not_stop_the_collection(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            with patch("scripts.collect_tcl_passages.fetch_alerts", side_effect=TimeoutError("lent")):
                self.assertIsNone(collect_alerts(output_dir, "u", "p"))
            with patch("scripts.collect_tcl_passages.fetch_alerts", return_value=([{"n": 1}], 1)):
                path = collect_alerts(output_dir, "u", "p")
            self.assertTrue(path.name.endswith(".alerts.json"))

    def test_unchanged_alerts_are_not_written_again(self):
        # Forme réelle (relevés du 02/12/2026) : `n` et `last_update_fme` changent d'un
        # relevé à l'autre sans que l'alerte change.
        deviation = {
            "n": 167, "type": "Perturbation", "niveauseverite": 20, "ligne_cli": "115",
            "ligne_com": "115", "typeobjet": "line", "listeobjet": "115",
            "debut": "2026-11-16 04:30:00", "fin": "2027-03-01 01:30:00",
            "titre": "Déviée deux sens -", "cause": "travaux", "typeseverite": "SIGNIFICANT_DELAYS",
            "message": "La ligne est déviée.", "last_update_fme": "2026-12-02 06:05:05",
        }
        renumbered = {**deviation, "n": 171, "last_update_fme": "2026-12-02 06:07:05"}
        resumed = {
            **deviation, "n": 12, "ligne_cli": "31", "ligne_com": "31", "listeobjet": "31",
            "titre": "Reprise de la circulation", "debut": "2026-12-02 09:13:00", "fin": "2026-12-02 09:31:00",
        }
        state = {}
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)

            def fetch(alerts, moment):
                with (
                    patch("scripts.collect_tcl_passages.fetch_alerts", return_value=(alerts, len(alerts))),
                    patch("scripts.collect_tcl_passages.datetime") as clock,
                ):
                    clock.now.return_value = moment
                    return collect_alerts(output_dir, "u", "p", state)

            first = fetch([deviation], datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc))
            same = fetch([renumbered], datetime(2026, 12, 2, 8, 2, tzinfo=timezone.utc))
            changed = fetch([renumbered, resumed], datetime(2026, 12, 2, 8, 4, tzinfo=timezone.utc))
            next_day = fetch([renumbered, resumed], datetime(2026, 12, 3, 0, 0, 30, tzinfo=timezone.utc))

            self.assertIsNotNone(first)
            self.assertIsNone(same)  # même contenu : rien d'écrit
            self.assertIsNotNone(changed)  # nouvelle alerte : relevé écrit
            self.assertIsNotNone(next_day)  # premier relevé du jour, même inchangé
            self.assertEqual(len(list(output_dir.glob("*.alerts.json"))), 3)

    def _incident_alerts(self, count):
        """`count` alertes distinctes au format réel (lignes de bus fictives)."""
        return [
            {"n": index, "type": "Perturbation", "ligne_cli": str(100 + index), "ligne_com": str(100 + index),
             "typeobjet": "line", "titre": "Déviée deux sens -", "debut": "2026-11-16 04:30:00",
             "fin": "2027-03-01 01:30:00", "last_update_fme": "2026-12-04 10:44:00"}
            for index in range(count)
        ]

    def _collect(self, output_dir, state, responses):
        with (
            patch("scripts.collect_tcl_passages.fetch_alerts", side_effect=responses) as fetch,
            patch("scripts.collect_tcl_passages.time.sleep") as sleep,
        ):
            path = collect_alerts(output_dir, "u", "p", state)
        return path, fetch.call_count, sleep.call_count

    def test_truncated_alerts_are_fetched_again(self):
        # 04/12/2026 : ~300 alertes, puis 123 pendant 40 min (réponse incomplète de l'API).
        state = {}
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            self._collect(output_dir, state, [(self._incident_alerts(300), 300)])
            path, calls, sleeps = self._collect(
                output_dir, state, [(self._incident_alerts(123), 123), (self._incident_alerts(301), 301)],
            )

            document = json.loads(path.read_text())
            self.assertEqual((calls, sleeps), (2, 1))  # second appel après une pause
            self.assertEqual((len(document["values"]), document["nb_results"]), (301, 301))
            self.assertNotIn("incomplete", document)

    def test_persistent_drop_is_archived_and_marked(self):
        state = {}
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            self._collect(output_dir, state, [(self._incident_alerts(300), 300)])
            path, _, _ = self._collect(
                output_dir, state, [(self._incident_alerts(123), 123), (self._incident_alerts(122), 122)],
            )
            # Le relevé suivant est toujours comparé au dernier relevé complet (300).
            next_path, calls, _ = self._collect(
                output_dir, state, [(self._incident_alerts(121), 121), (self._incident_alerts(121), 121)],
            )

            self.assertTrue(json.loads(path.read_text())["incomplete"])
            self.assertEqual(len(json.loads(path.read_text())["values"]), 123)  # le meilleur des deux appels
            self.assertEqual(calls, 2)
            self.assertTrue(json.loads(next_path.read_text())["incomplete"])

    def test_complete_reference_expires_after_an_hour(self):
        # 05/12/2026 : ~1 090 alertes pendant 6 h, puis retour à ~440 ; ces relevés ne
        # doivent pas rester comparés indéfiniment au pic.
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            state = {}
            self._collect(output_dir, state, [(self._incident_alerts(1090), 1090)])
            state["complete_at"] -= timedelta(minutes=61)
            path, calls, sleeps = self._collect(output_dir, state, [(self._incident_alerts(440), 440)])

            self.assertEqual((calls, sleeps), (1, 0))
            self.assertNotIn("incomplete", json.loads(path.read_text()))
            self.assertEqual(state["complete_count"], 440)

    def test_unchanged_complete_snapshot_refreshes_the_reference(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            state = {}
            self._collect(output_dir, state, [(self._incident_alerts(300), 300)])
            state["complete_at"] -= timedelta(minutes=50)
            path, _, _ = self._collect(output_dir, state, [(self._incident_alerts(300), 300)])

            self.assertIsNone(path)  # contenu inchangé : rien d'écrit
            self.assertLess(datetime.now(timezone.utc) - state["complete_at"], timedelta(minutes=1))

    def test_fewer_alerts_than_announced_is_suspect(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path, calls, _ = self._collect(
                Path(temp_dir), {}, [(self._incident_alerts(123), 380), (self._incident_alerts(123), 380)],
            )

            self.assertEqual(calls, 2)
            self.assertTrue(json.loads(path.read_text())["incomplete"])

    def test_snapshot_write_leaves_no_partial_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            path = write_snapshot(
                output_dir, datetime(2026, 12, 1, 15, 54, tzinfo=timezone.utc), b'{"values":[]}'
            )

            self.assertEqual(path.name, "20261201T155400.000000Z.json")
            self.assertEqual(sorted(p.name for p in output_dir.iterdir()), [path.name])

    def test_failure_markers_are_archived_with_the_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            marker = write_failure_marker(
                output_dir, datetime(2026, 11, 19, 23, 0, tzinfo=timezone.utc), "HTTP 503"
            )
            write_snapshot(output_dir, datetime(2026, 11, 19, 23, 2, tzinfo=timezone.utc), b"{}")

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertFalse(marker.exists())
            with tarfile.open(archives[0], "r:xz") as archive:
                self.assertEqual(archive.extractfile(marker.name).read(), b"HTTP 503")


if __name__ == "__main__":
    unittest.main()
