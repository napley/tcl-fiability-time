import json
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts.gtfs_versions import (
    add_version,
    CURRENT_GTFS_FILENAME,
    calendar_coverage,
    coverage,
    list_versions,
    plan_versions,
    refresh_gtfs,
    register_version,
    select_version,
)


def write_gtfs(
    path: Path, start: str, end: str, extra_date: str | None = None,
    feed_period: tuple[str, str] | None = None,
) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        if feed_period:
            archive.writestr(
                "feed_info.txt",
                "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version\n"
                f"TCL,https://www.tcl.fr/,fr,{feed_period[0]},{feed_period[1]},\n",
            )
        archive.writestr(
            "calendar.txt",
            "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
            f"S,1,1,1,1,1,1,1,{start},{end}\n",
        )
        rows = "service_id,date,exception_type\n"
        if extra_date:
            rows += f"S,{extra_date},1\n"
        archive.writestr("calendar_dates.txt", rows)
    return path


class GtfsVersionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.gtfs_dir = Path(self.temporary_directory.name)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def _gtfs(self, name, start, end, extra_date=None):
        return write_gtfs(self.gtfs_dir / name, start, end, extra_date)

    def test_coverage_includes_added_calendar_dates(self):
        path = self._gtfs("a.zip", "20261101", "20261130", extra_date="20261205")
        self.assertEqual(calendar_coverage(path), (date(2026, 11, 1), date(2026, 12, 5)))

    def test_feed_info_period_restricts_the_calendar_coverage(self):
        # Version réelle du 01/12/2026 : calendrier 31/10/2026 → 31/08/2027 (quelques
        # services anciens), feed_info.txt 01/12/2026 → 31/03/2027.
        path = write_gtfs(
            self.gtfs_dir / "december.zip", "20261031", "20270831",
            feed_period=("20261201", "20270331"),
        )
        self.assertEqual(coverage(path), (date(2026, 12, 1), date(2027, 3, 31)))

        version, _ = register_version(self.gtfs_dir, path, date(2026, 12, 1))
        self.assertIsNone(select_version([version], date(2026, 11, 25)))
        self.assertEqual(select_version([version], date(2026, 12, 2)), version)

    def test_existing_metadata_is_recomputed_with_feed_info(self):
        path = write_gtfs(
            self.gtfs_dir / "december.zip", "20261031", "20270831",
            feed_period=("20261201", "20270331"),
        )
        version, _ = register_version(self.gtfs_dir, path, date(2026, 12, 1))
        # Métadonnées écrites avant la prise en compte de feed_info.txt.
        metadata_path = version.path.with_suffix(".json")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["valid_from"] = "2026-10-31"
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

        self.assertEqual(list_versions(self.gtfs_dir)[0].valid_from, date(2026, 12, 1))

    def test_added_past_version_serves_november_and_not_december(self):
        # GTFS du 22/11/2026 retrouvé après coup, puis la version du 01/12.
        november = write_gtfs(self.gtfs_dir / "nov.zip", "20261031", "20270831",
                              feed_period=("20261122", "20270228"))
        with zipfile.ZipFile(november, "a") as archive:
            for name in ("trips.txt", "stop_times.txt", "routes.txt"):
                archive.writestr(name, "")
        december = write_gtfs(self.gtfs_dir / "dec.zip", "20261031", "20270831",
                              feed_period=("20261201", "20270331"))
        added, is_new = add_version(self.gtfs_dir, november, date(2026, 11, 22))
        current, _ = register_version(self.gtfs_dir, december, date(2026, 12, 1))
        versions = list_versions(self.gtfs_dir, migrate_current=False)

        self.assertTrue(is_new)
        self.assertEqual(select_version(versions, date(2026, 11, 25)), added)
        self.assertEqual(select_version(versions, date(2026, 12, 2)), current)
        self.assertIsNone(select_version(versions, date(2026, 11, 21)))

    def test_add_rejects_an_incomplete_gtfs(self):
        incomplete = write_gtfs(self.gtfs_dir / "partial.zip", "20261101", "20261130")
        with self.assertRaisesRegex(ValueError, "trips.txt"):
            add_version(self.gtfs_dir, incomplete, date(2026, 11, 22))

    def test_same_content_is_registered_once(self):
        path = self._gtfs("a.zip", "20261101", "20261130")
        first, first_is_new = register_version(self.gtfs_dir, path, date(2026, 11, 1))
        second, second_is_new = register_version(self.gtfs_dir, path, date(2026, 11, 5))

        self.assertTrue(first_is_new)
        self.assertFalse(second_is_new)
        self.assertEqual(second, first)
        self.assertEqual(len(list_versions(self.gtfs_dir)), 1)

    def test_existing_current_file_is_archived_on_first_listing(self):
        self._gtfs(CURRENT_GTFS_FILENAME, "20261101", "20261130")

        versions = list_versions(self.gtfs_dir)

        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0].valid_to, date(2026, 11, 30))
        self.assertTrue(versions[0].path.is_file())

    def test_selects_the_version_in_force_on_the_service_date(self):
        old, _ = register_version(
            self.gtfs_dir, self._gtfs("old.zip", "20261101", "20261231"), date(2026, 11, 1)
        )
        new, _ = register_version(
            self.gtfs_dir, self._gtfs("new.zip", "20261115", "20270131"), date(2026, 11, 20)
        )
        versions = list_versions(self.gtfs_dir)

        # Avant la publication de la nouvelle version, l'ancienne était en vigueur.
        self.assertEqual(select_version(versions, date(2026, 11, 16)), old)
        self.assertEqual(select_version(versions, date(2026, 11, 25)), new)
        # Seule la nouvelle couvre janvier.
        self.assertEqual(select_version(versions, date(2027, 1, 10)), new)
        self.assertIsNone(select_version(versions, date(2027, 3, 1)))

    def test_dates_before_the_history_use_the_oldest_covering_version(self):
        old, _ = register_version(
            self.gtfs_dir, self._gtfs("old.zip", "20261001", "20261231"), date(2026, 11, 20)
        )
        register_version(
            self.gtfs_dir, self._gtfs("new.zip", "20261001", "20270131"), date(2026, 12, 1)
        )

        self.assertEqual(select_version(list_versions(self.gtfs_dir), date(2026, 10, 15)), old)

    def test_plan_groups_consecutive_dates_by_version(self):
        old, _ = register_version(
            self.gtfs_dir, self._gtfs("old.zip", "20261101", "20261130"), date(2026, 11, 1)
        )
        new, _ = register_version(
            self.gtfs_dir, self._gtfs("new.zip", "20261201", "20261231"), date(2026, 11, 28)
        )
        dates = [date(2026, 11, 29), date(2026, 11, 30), date(2026, 12, 1), date(2027, 1, 2)]

        plan, uncovered = plan_versions(list_versions(self.gtfs_dir), dates)

        self.assertEqual(
            [(version, group) for version, group in plan],
            [(old, dates[:2]), (new, dates[2:3])],
        )
        self.assertEqual(uncovered, [date(2027, 1, 2)])

    def test_refresh_archives_new_publications_and_updates_the_current_file(self):
        publications = [("20261101", "20261130"), ("20261101", "20261130"), ("20261201", "20261231")]

        def fake_fetch(destination, username, password):
            start, end = publications.pop(0)
            write_gtfs(destination, start, end)

        with patch("scripts.gtfs_versions.fetch_gtfs", side_effect=fake_fetch):
            _, first_is_new = refresh_gtfs(self.gtfs_dir, "u", "p", today=date(2026, 11, 1))
            _, same_is_new = refresh_gtfs(self.gtfs_dir, "u", "p", today=date(2026, 11, 2))
            latest, latest_is_new = refresh_gtfs(self.gtfs_dir, "u", "p", today=date(2026, 11, 28))

        self.assertEqual((first_is_new, same_is_new, latest_is_new), (True, False, True))
        self.assertEqual(len(list_versions(self.gtfs_dir)), 2)
        self.assertEqual(latest.first_seen, date(2026, 11, 28))
        self.assertEqual(
            calendar_coverage(self.gtfs_dir / CURRENT_GTFS_FILENAME),
            (date(2026, 12, 1), date(2026, 12, 31)),
        )
        self.assertEqual(list(self.gtfs_dir.glob("*.download")), [])

    def test_failed_download_keeps_the_current_file(self):
        current = self._gtfs(CURRENT_GTFS_FILENAME, "20261101", "20261130")
        before = current.read_bytes()

        with patch("scripts.gtfs_versions.fetch_gtfs", side_effect=OSError("réseau")):
            with self.assertRaises(OSError):
                refresh_gtfs(self.gtfs_dir, "u", "p", today=date(2026, 12, 1))

        self.assertEqual(current.read_bytes(), before)
        self.assertEqual(list(self.gtfs_dir.glob("*.download")), [])


if __name__ == "__main__":
    unittest.main()
