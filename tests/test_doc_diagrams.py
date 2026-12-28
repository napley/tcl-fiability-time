"""Schémas Mermaid de doc/calculs.md et doc/schemas.md : fonctions et routes citées existantes."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend" / "src"
DIAGRAM = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)
CITED = re.compile(r"\b([A-Za-z_]\w*)\(\)")


def diagrams(name: str) -> str:
    return "\n".join(DIAGRAM.findall((ROOT / "doc" / name).read_text(encoding="utf-8")))


def defined_functions() -> set[str]:
    names = set()
    for path in (ROOT / "scripts").rglob("*.py"):
        names.update(re.findall(r"^def (\w+)\(", path.read_text(encoding="utf-8"), re.MULTILINE))
    for path in (FRONTEND / "lib").glob("*.ts"):
        if not path.name.endswith(".test.ts"):
            names.update(re.findall(
                r"^export (?:async )?function (\w+)", path.read_text(encoding="utf-8"), re.MULTILINE
            ))
    return names


class DocDiagramsTests(unittest.TestCase):
    def test_functions_cited_in_the_diagrams_exist(self):
        known = defined_functions()
        for name in ("calculs.md", "schemas.md"):
            with self.subTest(name):
                cited = set(CITED.findall(diagrams(name)))
                self.assertTrue(cited, "aucune fonction citée : format changé ?")
                self.assertEqual(cited - known, set(), "fonctions renommées ou supprimées")

    def test_routes_cited_in_the_diagrams_exist(self):
        routes = re.findall(r"/api((?:/\w+)+)", diagrams("schemas.md"))
        self.assertTrue(routes)
        for route in routes:
            with self.subTest(route):
                self.assertTrue((FRONTEND / "app" / "api" / route.strip("/") / "route.ts").is_file())


if __name__ == "__main__":
    unittest.main()
