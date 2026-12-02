import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from scripts.aggregation.sources import iter_snapshot_documents
from scripts.recompress_archives import find_legacy_archives, recompress_archive


def _passage(heure: str) -> dict:
    # Format réel de tclpassagearret (extrait).
    return {
        "coursetheorique": "115_115B-001A_x0040__00701012", "delaipassage": "3 min",
        "direction": "Bellecour A. Poncet", "heurepassage": f"2026-11-25 {heure}",
        "id": 39334, "idtarretdestination": 50208, "last_update_fme": "2026-11-25 08:52:00",
        "ligne": "115", "type": "E",
    }


def write_legacy_archive(path: Path) -> list[tuple[str, bytes]]:
    members = [
        ("20261125T075000.100000Z.json", json.dumps({"values": [_passage("08:55:00")]}).encode()),
        ("20261125T075021.100000Z.error", b"TimeoutError : The read operation timed out"),
        ("20261125T075200.100000Z.alerts.json", json.dumps({"values": [{"n": "8"}]}).encode()),
        ("20261125T075400.100000Z.json", json.dumps({"values": [_passage("08:57:00")]}).encode()),
    ]
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return members


class RecompressArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temporary_directory.name)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_gzip_archive_becomes_an_identical_xz_archive(self):
        gz_path = self.data_dir / "2026-11-25.tar.gz"
        members = write_legacy_archive(gz_path)
        gz_path.chmod(0o644)
        before = [passages for *_, passages in iter_snapshot_documents(self.data_dir)]

        xz_path = recompress_archive(gz_path)

        self.assertEqual(xz_path.name, "2026-11-25.tar.xz")
        self.assertEqual(xz_path.stat().st_mode & 0o777, 0o644)
        self.assertFalse(gz_path.exists())
        with tarfile.open(xz_path, "r:xz") as archive:
            self.assertEqual(
                [(member.name, archive.extractfile(member).read()) for member in archive], members
            )
        self.assertEqual([passages for *_, passages in iter_snapshot_documents(self.data_dir)], before)
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["2026-11-25.tar.xz"])

    def test_existing_xz_archive_is_never_overwritten(self):
        gz_path = self.data_dir / "2026-11-25.tar.gz"
        write_legacy_archive(gz_path)
        (self.data_dir / "2026-11-25.tar.xz").write_bytes(b"deja la")

        with self.assertRaises(FileExistsError):
            recompress_archive(gz_path)
        self.assertTrue(gz_path.exists())
        self.assertEqual((self.data_dir / "2026-11-25.tar.xz").read_bytes(), b"deja la")

    def test_keep_original_and_subfolders(self):
        processed = self.data_dir / "processed_archives"
        processed.mkdir()
        gz_path = processed / "2026-11-24.tar.gz"
        write_legacy_archive(gz_path)

        self.assertEqual(find_legacy_archives(self.data_dir), [gz_path])
        recompress_archive(gz_path, keep_original=True)
        self.assertTrue(gz_path.exists())
        self.assertTrue((processed / "2026-11-24.tar.xz").exists())

    def test_corrupted_archive_is_left_untouched(self):
        gz_path = self.data_dir / "2026-11-25.tar.gz"
        gz_path.write_bytes(b"pas une archive gzip")

        with self.assertRaises((tarfile.TarError, OSError, EOFError)):
            recompress_archive(gz_path)
        self.assertTrue(gz_path.exists())
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["2026-11-25.tar.gz"])


if __name__ == "__main__":
    unittest.main()
