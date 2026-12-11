"""Offre prévue comparée à celle prévue une semaine avant (scripts/planned_offer.py)."""

import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from scripts.gtfs_versions import list_versions, register_version
from scripts.planned_offer import planned_offer_rows, planned_trips_by_line, reference_version, summarize

ROUTES = (
    "route_id,agency_id,route_short_name,route_long_name,route_type\n"
    "913,TCL,C13,Grange Blanche - Montessuy Gutenberg,3\n"
    "5101,TCL,JD1,Collège Jean Moulin,3\n"
)
CALENDAR_HEADER = "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
TRIPS_HEADER = "route_id,service_id,trip_id,trip_headsign,direction_id\n"


def write_version(path: Path, calendar: str, calendar_dates: str, trips: str) -> Path:
    """GTFS au format TCL, réduit aux fichiers lus pour l'offre (et feed_info pour la période)."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "feed_info.txt",
            "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version\n"
            "SYTRAL,https://www.tcl.fr/,fr,20261201,20270331,\n",
        )
        archive.writestr("routes.txt", ROUTES)
        archive.writestr("calendar.txt", CALENDAR_HEADER + calendar)
        archive.writestr("calendar_dates.txt", "service_id,date,exception_type\n" + calendar_dates)
        archive.writestr("trips.txt", TRIPS_HEADER + trips)
    return path


# Offre normale de semaine : 3 courses de C13, 2 de la ligne scolaire JD1.
NORMAL_CALENDAR = (
    "C13B-010AB-C13B,1,1,1,1,1,0,0,20261201,20270331\n"
    "JD1-001AB-JD1,1,1,1,1,1,0,0,20261201,20270331\n"
)
NORMAL_TRIPS = (
    "913,C13B-010AB-C13B,913_C13B-010AB_00701016,Montessuy Gutenberg,0\n"
    "913,C13B-010AB-C13B,913_C13B-010AB_00701017,Grange Blanche,1\n"
    "913,C13B-010AB-C13B,913_C13B-010AB_00701018,Montessuy Gutenberg,0\n"
    "5101,JD1-001AB-JD1,5101_JD1-001AB_00100001,Collège Jean Moulin,0\n"
    "5101,JD1-001AB-JD1,5101_JD1-001AB_00100002,Collège Jean Moulin,1\n"
)
# Plan de grève publié le 08/12 : service normal retiré ce jour-là, 2 courses de C13 seulement.
STRIKE_DATES = (
    "C13B-010AB-C13B,20261208,2\n"
    "JD1-001AB-JD1,20261208,2\n"
    "C13G-020AB-C13G,20261208,1\n"
)
STRIKE_TRIPS = NORMAL_TRIPS + (
    "913,C13G-020AB-C13G,913_C13G-020AB_00100001,Montessuy Gutenberg,0\n"
    "913,C13G-020AB-C13G,913_C13G-020AB_00100002,Grange Blanche,1\n"
)


class PlannedOfferTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.gtfs_dir = Path(self.temporary_directory.name)
        source = self.gtfs_dir / "source"
        source.mkdir()
        normal = write_version(source / "normal.zip", NORMAL_CALENDAR, "", NORMAL_TRIPS)
        strike = write_version(source / "strike.zip", NORMAL_CALENDAR, STRIKE_DATES, STRIKE_TRIPS)
        register_version(self.gtfs_dir, normal, date(2026, 12, 1))
        register_version(self.gtfs_dir, strike, date(2026, 12, 8))
        self.versions = list_versions(self.gtfs_dir, migrate_current=False)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_counts_trips_by_line_for_each_calendar_day(self):
        strike = self.versions[1]
        counts = planned_trips_by_line(strike.path, [date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 12)])
        self.assertEqual(counts[date(2026, 12, 8)], {"C13": 2})
        self.assertEqual(counts[date(2026, 12, 9)], {"C13": 3, "JD1": 2})
        self.assertEqual(counts[date(2026, 12, 12)], {})  # samedi

    def test_strike_plan_is_compared_with_the_version_of_a_week_before(self):
        rows = planned_offer_rows(self.versions, [date(2026, 12, 8)])
        self.assertEqual(rows, [
            {"service_date": "2026-12-08", "line_id": "C13", "planned_trip_count": 2, "reference_trip_count": 3,
             "gtfs_first_seen": "2026-12-08", "reference_first_seen": "2026-12-01"},
            # Ligne retirée par le plan : 0 course prévue, gardée pour la signaler.
            {"service_date": "2026-12-08", "line_id": "JD1", "planned_trip_count": 0, "reference_trip_count": 2,
             "gtfs_first_seen": "2026-12-08", "reference_first_seen": "2026-12-01"},
        ])
        self.assertIn("2 courses prévues, 5 une semaine avant (version du 2026-12-01) : -60%", summarize(rows)[0])
        self.assertIn("1 ligne(s) retirée(s)", summarize(rows)[0])

    def test_no_reference_when_no_version_was_published_a_week_before(self):
        rows = planned_offer_rows(self.versions, [date(2026, 12, 4)])
        self.assertEqual({row["reference_trip_count"] for row in rows}, {None})
        self.assertEqual({row["reference_first_seen"] for row in rows}, {None})
        self.assertIn("sans référence", summarize(rows)[0])

    def test_reference_is_the_latest_version_published_a_week_before(self):
        self.assertEqual(reference_version(self.versions, date(2026, 12, 8)).first_seen, date(2026, 12, 1))
        self.assertEqual(reference_version(self.versions, date(2026, 12, 15)).first_seen, date(2026, 12, 8))
        self.assertIsNone(reference_version(self.versions, date(2026, 12, 7)))

    def test_unchanged_plan_gives_the_same_counts(self):
        rows = planned_offer_rows(self.versions, [date(2026, 12, 9)])
        self.assertEqual(
            [(row["line_id"], row["planned_trip_count"], row["reference_trip_count"]) for row in rows],
            [("C13", 3, 3), ("JD1", 2, 2)],
        )


if __name__ == "__main__":
    unittest.main()
