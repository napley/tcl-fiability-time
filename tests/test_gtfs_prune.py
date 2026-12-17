"""Réduction des versions passées du GTFS (scripts/gtfs_prune.py, ROADMAP étape 13)."""

import json
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from scripts.gtfs_prune import prune_plan, prune_version, reference_dates, served_dates
from scripts.gtfs_versions import coverage, list_versions, register_version
from scripts.planned_offer import planned_offer_rows

# Format TCL (en-têtes et identifiants du GTFS du 10/12/2026), une course par jour de
# décembre : service propre à chaque jour (`calendar_dates`), comme les services datés de TCL.
DAYS = [date(2026, 12, day) for day in range(1, 32)]


def trip_id(day: date) -> str:
    return f"913_C13B-010AB_{day:%d}601014"


def write_version(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "feed_info.txt",
            "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version\n"
            "SYTRAL,https://www.tcl.fr/,fr,20261204,20261231,\n",
        )
        archive.writestr("agency.txt", "agency_id,agency_name,agency_url,agency_timezone\nTCL,TCL,https://www.tcl.fr/,Europe/Paris\n")
        archive.writestr("routes.txt", "route_id,agency_id,route_short_name,route_long_name,route_type\n913,TCL,C13,Grange Blanche - Montessuy Gutenberg,3\n")
        archive.writestr(
            "calendar.txt",
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            "VIDE,0,0,0,0,0,0,0,20261201,20261231\n",
        )
        archive.writestr("calendar_dates.txt", "service_id,date,exception_type\n" + "".join(
            f"J{day:%d},{day:%Y%m%d},1\n" for day in DAYS
        ))
        archive.writestr("trips.txt", "route_id,service_id,trip_id,trip_headsign,direction_id\n" + "".join(
            f"913,J{day:%d},{trip_id(day)},Montessuy Gutenberg,0\n" for day in DAYS
        ))
        archive.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n" + "".join(
            f"{trip_id(day)},08:{minute:02d}:00,08:{minute:02d}:00,{stop},{rank}\n"
            for day in DAYS for rank, (minute, stop) in enumerate([(0, "1069"), (4, "2027"), (9, "10245")], 1)
        ))
        archive.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\n1069,Grange Blanche,45.743,4.879\n")
    return path


def kept_trips(path: Path) -> set[str]:
    with zipfile.ZipFile(path) as archive:
        lines = archive.read("trips.txt").decode().splitlines()[1:]
    return {line.split(",")[2] for line in lines}


class GtfsPruneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        # Versions publiées les 04, 06 et 08/12 (une version par jour sur le serveur).
        for published in (4, 6, 8):
            source = write_version(self.directory / f"source-{published}.zip")
            # Contenu différent d'une version à l'autre (empreintes distinctes).
            with zipfile.ZipFile(source, "a") as archive:
                archive.writestr("transfers.txt", f"from_stop_id,to_stop_id,transfer_type\n{published},{published},2\n")
            register_version(self.directory, source, date(2026, 12, published))

    def tearDown(self):
        self.temp.cleanup()

    def test_dates_served_and_used_as_reference(self):
        first, second, last = list_versions(self.directory, migrate_current=False)
        versions = [first, second, last]
        self.assertEqual(served_dates(versions, first), [date(2026, 12, 4), date(2026, 12, 5)])
        # Référence de l'offre réduite : version publiée au moins 7 jours avant la date.
        self.assertEqual(reference_dates(versions, first), [date(2026, 12, 11), date(2026, 12, 12)])
        self.assertEqual(served_dates(versions, second), [date(2026, 12, 6), date(2026, 12, 7)])
        self.assertEqual(reference_dates(versions, second), [date(2026, 12, 13), date(2026, 12, 14)])

    def test_a_version_waits_for_its_reference_dates_and_the_latest_is_kept(self):
        versions = list_versions(self.directory, migrate_current=False)
        # Le 14/12 : dates de référence de la première passées depuis 2 jours, pas celles de la deuxième.
        self.assertEqual([item["version"] for item in prune_plan(versions, date(2026, 12, 14))], versions[:1])
        self.assertEqual([item["version"] for item in prune_plan(versions, date(2026, 12, 16))], versions[:2])
        # Marge du service quotidien : rien avant 30 jours après la dernière date utile.
        self.assertEqual(prune_plan(versions, date(2026, 12, 16), min_age_days=30), [])
        self.assertEqual([item["version"] for item in prune_plan(versions, date(2027, 1, 11), min_age_days=30)],
                         versions[:1])
        # Une marge plus courte que 2 jours n'est pas acceptée.
        self.assertEqual([item["version"] for item in prune_plan(versions, date(2026, 12, 14), min_age_days=0)],
                         versions[:1])
        # Jamais la plus récente, même longtemps après.
        self.assertEqual([item["version"] for item in prune_plan(versions, date(2027, 6, 1))], versions[:2])

    def test_pruned_version_keeps_the_needed_days_and_the_same_offer(self):
        versions = list_versions(self.directory, migrate_current=False)
        offer_dates = [date(2026, 12, 1) + timedelta(days=offset) for offset in range(20)]
        before = planned_offer_rows(versions, offer_dates)
        first = versions[0]
        original_sha = json.loads(first.path.with_suffix(".json").read_text())["sha256"]
        period = coverage(first.path)

        [item] = prune_plan(versions, date(2026, 12, 14))
        result = prune_version(item, apply=True, today=date(2026, 12, 14))

        # Veille, jour et lendemain des dates servies (04 et 05/12), et dates de référence.
        expected = {trip_id(date(2026, 12, day)) for day in (3, 4, 5, 6, 11, 12)}
        self.assertEqual(kept_trips(first.path), expected)
        self.assertEqual((result["kept"], result["total"]), (6, 31))
        with zipfile.ZipFile(first.path) as archive:
            stop_times = archive.read("stop_times.txt").decode().splitlines()
            self.assertEqual(len(stop_times), 1 + 6 * 3)
            self.assertIn("transfers.txt", archive.namelist())
        self.assertEqual(coverage(first.path), period)

        metadata = json.loads(first.path.with_suffix(".json").read_text())
        self.assertEqual(metadata["sha256"], original_sha)  # republiée à l'identique : pas réarchivée
        self.assertEqual(metadata["pruned"]["kept_days"], ["2026-12-03", "2026-12-12"])
        self.assertEqual(metadata["pruned"]["original_trips"], 31)

        versions = list_versions(self.directory, migrate_current=False)
        self.assertEqual(planned_offer_rows(versions, offer_dates), before)
        # Déjà réduite : plus rien à faire le même jour.
        self.assertEqual(prune_plan(versions, date(2026, 12, 14)), [])

    def test_simulation_leaves_the_archive_untouched(self):
        versions = list_versions(self.directory, migrate_current=False)
        first = versions[0]
        content = first.path.read_bytes()
        [item] = prune_plan(versions, date(2026, 12, 14))
        result = prune_version(item, apply=False, today=date(2026, 12, 14))
        self.assertEqual(result["kept"], 6)
        self.assertEqual(first.path.read_bytes(), content)
        self.assertEqual(sorted(path.name for path in first.path.parent.iterdir()),
                         sorted(path.name for path in first.path.parent.iterdir() if not path.name.startswith(".")))


if __name__ == "__main__":
    unittest.main()
