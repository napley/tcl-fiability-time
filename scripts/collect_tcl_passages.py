#!/usr/bin/env python3
"""Collecte périodique des prochains passages TCL et Rhônexpress."""

import argparse
import base64
from concurrent.futures import Future, ThreadPoolExecutor
import json
import os
import sys
import tarfile
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


API_URL = (
    "https://data.grandlyon.com/fr/datapusher/ws/rdata/"
    "tcl_sytral.tclpassagearret/all.json"
    "?maxfeatures=100000&start=1"
    "&filename=prochains-passages-reseau-transports-commun-"
    "lyonnais-rhonexpress-disponibilites-temps-reel"
)

MAX_RESPONSE_SIZE = 100 * 1024 * 1024  # 100 Mo


def _snapshot_date(path: Path) -> date | None:
    try:
        return datetime.strptime(path.name, "%Y%m%dT%H%M%S.%fZ.json").date()
    except ValueError:
        return None


def _archive_matches(archive_path: Path, snapshots: list[Path]) -> bool:
    with tarfile.open(archive_path, "r:gz") as archive:
        members = {member.name: member for member in archive.getmembers() if member.isfile()}
        for snapshot in snapshots:
            member = members.get(snapshot.name)
            if member is None or member.size != snapshot.stat().st_size:
                return False

            archived = archive.extractfile(member)
            if archived is None:
                return False
            with archived, snapshot.open("rb") as original:
                while chunk := original.read(1024 * 1024):
                    if archived.read(len(chunk)) != chunk:
                        return False
                if archived.read(1):
                    return False
    return True


def archive_completed_days(output_dir: Path, today: date) -> list[Path]:
    snapshots_by_day: dict[date, list[Path]] = {}
    for snapshot in output_dir.glob("*.json"):
        snapshot_day = _snapshot_date(snapshot)
        if snapshot_day is not None and snapshot_day < today:
            snapshots_by_day.setdefault(snapshot_day, []).append(snapshot)

    created_archives = []
    for snapshot_day, snapshots in sorted(snapshots_by_day.items()):
        archive_path = output_dir / f"{snapshot_day.isoformat()}.tar.gz"
        if archive_path.exists():
            if not _archive_matches(archive_path, snapshots):
                raise RuntimeError(f"Archive existante invalide : {archive_path}")
        else:
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=output_dir,
                    prefix=f".{snapshot_day.isoformat()}.",
                    suffix=".tar.gz.tmp",
                    delete=False,
                ) as temp_file:
                    temp_path = Path(temp_file.name)

                with tarfile.open(temp_path, "w:gz", compresslevel=6) as archive:
                    for snapshot in sorted(snapshots):
                        archive.add(snapshot, arcname=snapshot.name)

                if not _archive_matches(temp_path, snapshots):
                    raise tarfile.TarError(f"Vérification de l’archive échouée : {temp_path}")
                temp_path.replace(archive_path)
                created_archives.append(archive_path)
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)

        for snapshot in snapshots:
            snapshot.unlink()

    return created_archives


def collect(output_dir: Path, interval: float, username: str, password: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(API_URL, headers={"Authorization": f"Basic {credentials}"})
    print(f"Collecte toutes les {interval:g} secondes dans {output_dir} (Ctrl+C pour arrêter).")

    archive_future: Future[list[Path]] | None = None
    last_archive_check = 0.0
    with ThreadPoolExecutor(max_workers=1) as archive_executor:
        while True:
            if archive_future is not None and archive_future.done():
                try:
                    for archive_path in archive_future.result():
                        print(f"Journée archivée : {archive_path}")
                except (OSError, RuntimeError, tarfile.TarError) as error:
                    print(f"Échec de l’archivage quotidien : {error}", file=sys.stderr)
                archive_future = None
                last_archive_check = time.monotonic()

            if archive_future is None and time.monotonic() - last_archive_check > interval:
                archive_future = archive_executor.submit(
                    archive_completed_days, output_dir, datetime.now(timezone.utc).date()
                )
                last_archive_check = time.monotonic()

            started_at = time.monotonic()
            try:
                with urlopen(request, timeout=20) as response:
                    content_length = int(response.getheader("Content-Length", 0))
                    if content_length > MAX_RESPONSE_SIZE:
                        raise ValueError(
                            f"Réponse trop volumineuse : {content_length} octets (max {MAX_RESPONSE_SIZE})"
                        )
                    body = response.read()
                json.loads(body)
            except HTTPError as error:
                if error.code == 401:
                    raise SystemExit(
                        "Authentification refusée (HTTP 401) : vérifiez vos identifiants Grand Lyon."
                    ) from error
                print(f"Échec de la récupération : {error}", file=sys.stderr)
            except json.JSONDecodeError as error:
                print(f"Réponse JSON invalide : {error}", file=sys.stderr)
            except ValueError as error:
                print(f"Échec de la récupération : {error}", file=sys.stderr)
            except (URLError, TimeoutError) as error:
                print(f"Échec de la récupération : {error}", file=sys.stderr)
            else:
                timestamp = datetime.now(timezone.utc)
                filename = timestamp.strftime("%Y%m%dT%H%M%S.%fZ.json")
                destination = output_dir / filename
                destination.write_bytes(body)
                print(f"{timestamp.isoformat()} — {len(body)} octets enregistrés dans {destination}")

            time.sleep(max(0, interval - (time.monotonic() - started_at)))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Enregistre périodiquement les prochains passages TCL et Rhônexpress."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/tcl-passages"),
        help="répertoire des instantanés JSON (défaut : data/tcl-passages)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=120,
        help="intervalle entre deux collectes, en secondes (défaut : 120)",
    )
    args = parser.parse_args()
    if args.interval <= 0:
        parser.error("--interval doit être supérieur à zéro")

    username = os.environ.get("GRANDLYON_API_USERNAME")
    password = os.environ.get("GRANDLYON_API_PASSWORD")
    if not username or not password:
        parser.error(
            "définissez GRANDLYON_API_USERNAME et GRANDLYON_API_PASSWORD "
            "avec les identifiants fournis par data.grandlyon.com"
        )

    try:
        collect(args.output_dir, args.interval, username, password)
    except KeyboardInterrupt:
        print("\nCollecte arrêtée.")


if __name__ == "__main__":
    main()
