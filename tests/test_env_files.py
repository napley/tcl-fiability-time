import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.env_files import load_env_files, read_env_file


class EnvFilesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        environment = patch.dict(os.environ, {}, clear=False)
        environment.start()
        self.addCleanup(environment.stop)
        for key in ("GRANDLYON_API_USERNAME", "GRANDLYON_API_PASSWORD", "DB_HOST", "POSTGRES_DB"):
            os.environ.pop(key, None)

    def _write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_server_credentials_complete_the_project_env_without_overriding(self):
        project_env = self._write(".env", "POSTGRES_DB=tcl\nDB_HOST=db\nGRANDLYON_API_USERNAME=projet\n")
        credentials = self._write("credentials", 'GRANDLYON_API_USERNAME=serveur\nexport GRANDLYON_API_PASSWORD="secret"\n')

        loaded = load_env_files((project_env, credentials))

        self.assertEqual(loaded, [project_env, credentials])
        self.assertEqual(os.environ["GRANDLYON_API_USERNAME"], "projet")  # le .env passe en premier
        self.assertEqual(os.environ["GRANDLYON_API_PASSWORD"], "secret")
        self.assertEqual(os.environ["POSTGRES_DB"], "tcl")
        self.assertNotIn("DB_HOST", os.environ)  # réservé au réseau Compose

    def test_process_environment_wins(self):
        os.environ["GRANDLYON_API_USERNAME"] = "shell"
        load_env_files((self._write(".env", "GRANDLYON_API_USERNAME=fichier\n"),))
        self.assertEqual(os.environ["GRANDLYON_API_USERNAME"], "shell")

    def test_missing_or_unreadable_files_are_ignored(self):
        unreadable = self._write("credentials", "GRANDLYON_API_USERNAME=x\n")
        with patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertEqual(read_env_file(unreadable), {})
        self.assertEqual(load_env_files((self.root / "absent",)), [])


if __name__ == "__main__":
    unittest.main()
