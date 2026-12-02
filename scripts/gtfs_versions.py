#!/usr/bin/env python3
"""
Historique des versions du GTFS statique TCL.

Le GTFS publié par TCL change de temps en temps. Pour recalculer une ancienne
date de service avec les horaires alors en vigueur, chaque version distincte
(empreinte SHA-256) est conservée dans `<gtfs_dir>/versions/` avec :
- `first_seen` : date de première observation de cette version ;
- `valid_from` / `valid_to` : période couverte par `calendar.txt` et
  `calendar_dates.txt`, restreinte à `feed_start_date` / `feed_end_date` de
  `feed_info.txt` quand ils sont présents (recalculée à chaque lecture).

Pourquoi `feed_info.txt` : quelques services anciens étendent le calendrier bien avant
la période réellement décrite. La version du 01/12/2026 couvrait ainsi le 31/10 →
31/08/2027 d'après son calendrier, mais ne prévoyait que 601 à 1 748 courses par jour
en novembre (contre ~21 700 en décembre) ; son `feed_info.txt` déclare 01/12 → 31/03.

`<gtfs_dir>/GTFS_TCL.ZIP` reste une copie de la dernière version observée.

Usage :
    python3 scripts/gtfs_versions.py list [--gtfs-dir data/gtfs]
    python3 scripts/gtfs_versions.py refresh [--gtfs-dir data/gtfs]
    python3 scripts/gtfs_versions.py add FICHIER.zip --first-seen AAAA-MM-JJ [--gtfs-dir data/gtfs]
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

try:
    from scripts.env_files import gtfs_dir, load_env_files
except ImportError:  # lancement direct : python3 scripts/gtfs_versions.py
    from env_files import gtfs_dir, load_env_files

GTFS_URL = (
    "https://download.data.grandlyon.com/files/rdata/"
    "tcl_sytral.tcltheorique/GTFS_TCL.ZIP"
)
CURRENT_GTFS_FILENAME = "GTFS_TCL.ZIP"
VERSIONS_DIRNAME = "versions"


@dataclass(frozen=True)
class GtfsVersion:
    path: Path
    sha256: str
    first_seen: date
    valid_from: date | None
    valid_to: date | None

    def covers(self, service_date: date) -> bool:
        return (self.valid_from is None or self.valid_from <= service_date) and (
            self.valid_to is None or service_date <= self.valid_to
        )

    def label(self) -> str:
        period = f"{self.valid_from or '?'} → {self.valid_to or '?'}"
        return f"{self.path.name} (vue le {self.first_seen}, valide {period})"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _gtfs_date(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%Y%m%d").date()
    except ValueError:
        return None


def calendar_coverage(zip_path: Path) -> tuple[date | None, date | None]:
    """Période couverte par les services : calendar.txt et ajouts de calendar_dates.txt."""
    dates: list[date] = []
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
        if "calendar.txt" in names:
            with archive.open("calendar.txt") as source:
                for row in csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig")):
                    dates.extend(
                        parsed for parsed in (
                            _gtfs_date(row.get("start_date", "")),
                            _gtfs_date(row.get("end_date", "")),
                        ) if parsed
                    )
        if "calendar_dates.txt" in names:
            with archive.open("calendar_dates.txt") as source:
                for row in csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig")):
                    parsed = _gtfs_date(row.get("date", ""))
                    if parsed and row.get("exception_type", "").strip() == "1":
                        dates.append(parsed)
    return (min(dates), max(dates)) if dates else (None, None)


def feed_info_period(zip_path: Path) -> tuple[date | None, date | None]:
    """Période déclarée par l'éditeur dans feed_info.txt (None si absente)."""
    with zipfile.ZipFile(zip_path) as archive:
        if "feed_info.txt" not in archive.namelist():
            return None, None
        with archive.open("feed_info.txt") as source:
            row = next(csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig")), None)
    if not row:
        return None, None
    return _gtfs_date(row.get("feed_start_date", "")), _gtfs_date(row.get("feed_end_date", ""))


def coverage(zip_path: Path) -> tuple[date | None, date | None]:
    """Dates de service décrites : calendrier, restreint à la période de feed_info.txt."""
    valid_from, valid_to = calendar_coverage(zip_path)
    feed_start, feed_end = feed_info_period(zip_path)
    if feed_start and (valid_from is None or feed_start > valid_from):
        valid_from = feed_start
    if feed_end and (valid_to is None or feed_end < valid_to):
        valid_to = feed_end
    return valid_from, valid_to


def _metadata_path(version_path: Path) -> Path:
    return version_path.with_suffix(".json")


def _read_version(version_path: Path) -> GtfsVersion:
    metadata = json.loads(_metadata_path(version_path).read_text(encoding="utf-8"))
    # Période recalculée depuis l'archive : les métadonnées écrites avant la prise en
    # compte de feed_info.txt (avant le 02/12/2026) surestiment la couverture.
    valid_from, valid_to = coverage(version_path)
    return GtfsVersion(
        path=version_path,
        sha256=metadata["sha256"],
        first_seen=date.fromisoformat(metadata["first_seen"]),
        valid_from=valid_from,
        valid_to=valid_to,
    )


def _atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    try:
        shutil.copyfile(source, temporary)
        Path(temporary).replace(destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def register_version(gtfs_dir: Path, zip_path: Path, first_seen: date) -> tuple[GtfsVersion, bool]:
    """Archive `zip_path` s'il s'agit d'une version inconnue. Renvoie (version, nouvelle ?)."""
    sha256 = file_sha256(zip_path)
    for version in list_versions(gtfs_dir, migrate_current=False):
        if version.sha256 == sha256:
            return version, False

    with zipfile.ZipFile(zip_path) as archive:
        if archive.testzip() is not None:
            raise zipfile.BadZipFile(f"Archive GTFS corrompue : {zip_path}")
    valid_from, valid_to = coverage(zip_path)
    version_path = (
        gtfs_dir / VERSIONS_DIRNAME / f"GTFS_TCL-{first_seen:%Y%m%d}-{sha256[:12]}.zip"
    )
    _atomic_copy(zip_path, version_path)
    _metadata_path(version_path).write_text(
        json.dumps({
            "sha256": sha256,
            "first_seen": first_seen.isoformat(),
            "valid_from": valid_from.isoformat() if valid_from else None,
            "valid_to": valid_to.isoformat() if valid_to else None,
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    return _read_version(version_path), True


def list_versions(gtfs_dir: Path, migrate_current: bool = True) -> list[GtfsVersion]:
    """Versions connues, triées par date de première observation.

    Un `GTFS_TCL.ZIP` antérieur au versionnement est archivé à la première
    lecture, avec la date de modification du fichier comme `first_seen`.
    """
    current = gtfs_dir / CURRENT_GTFS_FILENAME
    versions_dir = gtfs_dir / VERSIONS_DIRNAME
    versions = []
    if versions_dir.is_dir():
        versions = [
            _read_version(path)
            for path in sorted(versions_dir.glob("GTFS_TCL-*.zip"))
            if _metadata_path(path).is_file()
        ]
    if migrate_current and current.is_file():
        sha256 = file_sha256(current)
        if all(version.sha256 != sha256 for version in versions):
            first_seen = date.fromtimestamp(current.stat().st_mtime)
            register_version(gtfs_dir, current, first_seen)
            return list_versions(gtfs_dir, migrate_current=False)
    return sorted(versions, key=lambda version: (version.first_seen, version.path.name))


def select_version(versions: list[GtfsVersion], service_date: date) -> GtfsVersion | None:
    """Version en vigueur pour une date de service.

    Parmi les versions dont le calendrier couvre la date, on retient la plus
    récente déjà publiée ce jour-là ; à défaut (date antérieure au début de
    l'historique), la plus ancienne qui la couvre.
    """
    covering = [version for version in versions if version.covers(service_date)]
    if not covering:
        return None
    published = [version for version in covering if version.first_seen <= service_date]
    if published:
        return max(published, key=lambda version: (version.first_seen, version.path.name))
    return min(covering, key=lambda version: (version.first_seen, version.path.name))


def plan_versions(
    versions: list[GtfsVersion], service_dates: list[date]
) -> tuple[list[tuple[GtfsVersion, list[date]]], list[date]]:
    """Regroupe les dates consécutives servies par la même version.

    Renvoie les groupes et les dates qu'aucune version ne couvre.
    """
    groups: list[tuple[GtfsVersion, list[date]]] = []
    uncovered = []
    for service_date in sorted(set(service_dates)):
        version = select_version(versions, service_date)
        if version is None:
            uncovered.append(service_date)
        elif groups and groups[-1][0] == version:
            groups[-1][1].append(service_date)
        else:
            groups.append((version, [service_date]))
    return groups, uncovered


def fetch_gtfs(destination: Path, username: str, password: str) -> None:
    """Télécharge le GTFS publié vers `destination`."""
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(GTFS_URL, headers={"Authorization": f"Basic {credentials}"})
    try:
        with urlopen(request, timeout=60) as response:
            body = response.read()
    except HTTPError as error:
        if error.code == 401:
            raise SystemExit(
                "Authentification refusée (HTTP 401) : vérifiez vos identifiants Grand Lyon."
            ) from error
        raise
    if not body or body.startswith(b"Unauthorized"):
        raise SystemExit("Authentification refusée pour le GTFS : vérifiez vos identifiants Grand Lyon.")
    destination.write_bytes(body)


def refresh_gtfs(
    gtfs_dir: Path, username: str, password: str, today: date | None = None
) -> tuple[GtfsVersion, bool]:
    """Télécharge le GTFS, l'archive s'il est nouveau et met à jour GTFS_TCL.ZIP."""
    today = today or date.today()
    gtfs_dir.mkdir(parents=True, exist_ok=True)
    list_versions(gtfs_dir)  # archive un ancien GTFS_TCL.ZIP avant de le remplacer
    descriptor, temporary = tempfile.mkstemp(prefix=".GTFS_TCL.", suffix=".download", dir=gtfs_dir)
    os.close(descriptor)
    try:
        fetch_gtfs(Path(temporary), username, password)
        version, is_new = register_version(gtfs_dir, Path(temporary), today)
        current = gtfs_dir / CURRENT_GTFS_FILENAME
        if not current.is_file() or file_sha256(current) != version.sha256:
            _atomic_copy(version.path, current)
        return version, is_new
    finally:
        Path(temporary).unlink(missing_ok=True)


REQUIRED_GTFS_FILES = ("trips.txt", "stop_times.txt", "routes.txt", "calendar.txt")


def add_version(gtfs_dir: Path, zip_path: Path, first_seen: date) -> tuple[GtfsVersion, bool]:
    """Archive un GTFS obtenu par ailleurs (version passée), sans toucher à la version courante.

    `first_seen` est la date à partir de laquelle cette version était publiée : elle
    décide, avec la période couverte, des dates de service qu'elle sert.
    """
    with zipfile.ZipFile(zip_path) as archive:
        missing = [name for name in REQUIRED_GTFS_FILES if name not in archive.namelist()]
    if missing:
        raise ValueError(f"{zip_path} n'est pas un GTFS complet : {', '.join(missing)} manquant(s)")
    return register_version(gtfs_dir, zip_path, first_seen)


def main() -> int:
    parser = argparse.ArgumentParser(description="Historique des versions du GTFS TCL.")
    parser.add_argument("command", choices=("list", "refresh", "add"))
    parser.add_argument("file", nargs="?", type=Path, help="GTFS à archiver (commande add)")
    parser.add_argument(
        "--first-seen", type=date.fromisoformat,
        help="Date de publication de la version ajoutée (AAAA-MM-JJ, commande add)",
    )
    parser.add_argument(
        "--gtfs-dir", type=Path, default=None,
        help="Dossier du GTFS (défaut : TCL_DATA_DIR/gtfs, sinon data/gtfs)",
    )
    args = parser.parse_args()
    load_env_files()
    args.gtfs_dir = args.gtfs_dir or gtfs_dir()

    if args.command == "add":
        if args.file is None or args.first_seen is None:
            parser.error("add exige un fichier et --first-seen AAAA-MM-JJ")
        try:
            version, is_new = add_version(args.gtfs_dir, args.file, args.first_seen)
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            print(f"❌ {error}", file=sys.stderr)
            return 1
        print(("Version ajoutée : " if is_new else "Version déjà connue : ") + version.label())
        return 0

    if args.command == "refresh":
        username = os.environ.get("GRANDLYON_API_USERNAME")
        password = os.environ.get("GRANDLYON_API_PASSWORD")
        if not username or not password:
            parser.error(
                "identifiants introuvables : définissez GRANDLYON_API_USERNAME et "
                "GRANDLYON_API_PASSWORD (environnement, .env ou /etc/tcl-collect/credentials, "
                "ce dernier lisible avec sudo)"
            )
        version, is_new = refresh_gtfs(args.gtfs_dir, username, password)
        print(("Nouvelle version : " if is_new else "Version inchangée : ") + version.label())
        return 0

    versions = list_versions(args.gtfs_dir)
    if not versions:
        print(f"Aucune version GTFS dans {args.gtfs_dir}")
        return 1
    for version in versions:
        print(version.label())
    return 0


if __name__ == "__main__":
    sys.exit(main())
