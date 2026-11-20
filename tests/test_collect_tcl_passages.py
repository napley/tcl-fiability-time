import tarfile
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.collect_tcl_passages import archive_completed_days


class ArchiveCompletedDaysTests(unittest.TestCase):
    def test_archives_completed_day_and_keeps_current_day(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            yesterday = output_dir / "20261119T235900.000000Z.json"
            today = output_dir / "20261120T000100.000000Z.json"
            yesterday.write_bytes(b'{"values":[1]}')
            today.write_bytes(b'{"values":[2]}')

            archives = archive_completed_days(output_dir, date(2026, 11, 20))

            self.assertEqual(archives, [output_dir / "2026-11-19.tar.gz"])
            self.assertFalse(yesterday.exists())
            self.assertTrue(today.exists())
            with tarfile.open(archives[0], "r:gz") as archive:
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


if __name__ == "__main__":
    unittest.main()
