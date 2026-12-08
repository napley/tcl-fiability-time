#!/usr/bin/env python3
"""Collecte d'essai des positions des véhicules TCL (SIRI Lite Vehicle Monitoring).

Étape 2 de la V4 (ROADMAP) : mesurer la couverture du flux (lignes et courses suivies,
stabilité selon l'heure) avant de s'en servir pour dater les passages aux arrêts.

Les instantanés vont dans un dossier **distinct de TCL_DATA_DIR** : le pipeline et
`make detect-gaps` parcourent tout TCL_DATA_DIR, archives comprises, et ~600 Ko par
minute les ralentiraient. Chaque instantané est compressé dès l'écriture (~29 Ko au lieu
de ~600 Ko) ; les journées UTC terminées sont regroupées dans une archive `.tar` (sans
recompression, les membres sont déjà en xz). Un appel raté laisse un marqueur `.error`.
"""

import argparse
import base64
import json
import lzma
import os
import sys
import tarfile
import tempfile
import time
from datetime import date, datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

try:
    from scripts.collect_tcl_passages import (
        FAILURE_MARKER_SUFFIX,
        MAX_RESPONSE_SIZE,
        AuthFailureTracker,
        _archive_matches,
        _write_atomically,
        fsync_path,
        handle_auth_failure,
        write_failure_marker,
    )
    from scripts.env_files import load_env_files, vehicles_dir
except ImportError:  # lancement direct : python3 scripts/collect_vehicle_positions.py
    from collect_tcl_passages import (
        FAILURE_MARKER_SUFFIX,
        MAX_RESPONSE_SIZE,
        AuthFailureTracker,
        _archive_matches,
        _write_atomically,
        fsync_path,
        handle_auth_failure,
        write_failure_marker,
    )
    from env_files import load_env_files, vehicles_dir


VEHICLE_MONITORING_URL = "https://data.grandlyon.com/siri-lite/2.0/vehicle-monitoring.json"
VEHICLES_SUFFIX = ".vm.json.xz"
VEHICLES_ARCHIVE_SUFFIX = ".vm.tar"
DEFAULT_VEHICLES_INTERVAL = 60
# Compression rapide : écrite chaque minute, l'archive du jour n'en recompresse rien.
VEHICLES_XZ_PRESET = 6


def _file_date(path: Path) -> date | None:
    for suffix in (VEHICLES_SUFFIX, FAILURE_MARKER_SUFFIX):
        try:
            return datetime.strptime(path.name, f"%Y%m%dT%H%M%S.%fZ{suffix}").date()
        except ValueError:
            continue
    return None


def vehicle_count(document: dict) -> int:
    """Nombre de véhicules d'un instantané ; ValueError si ce n'est pas une réponse SIRI Lite."""
    try:
        deliveries = document["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"]
    except (KeyError, TypeError) as error:
        raise ValueError("Réponse sans Siri.ServiceDelivery.VehicleMonitoringDelivery") from error
    return sum(len(delivery.get("VehicleActivity") or []) for delivery in deliveries)


def write_vehicles_snapshot(output_dir: Path, timestamp: datetime, body: bytes) -> Path:
    """Écrit un instantané compressé de façon atomique."""
    return _write_atomically(
        output_dir / timestamp.strftime(f"%Y%m%dT%H%M%S.%fZ{VEHICLES_SUFFIX}"),
        lzma.compress(body, preset=VEHICLES_XZ_PRESET),
    )


def archive_completed_vehicle_days(output_dir: Path, today: date) -> list[Path]:
    """Regroupe les journées UTC terminées dans `AAAA-MM-JJ.vm.tar`, vérifiée avant suppression."""
    files_by_day: dict[date, list[Path]] = {}
    for path in [*output_dir.glob(f"*{VEHICLES_SUFFIX}"), *output_dir.glob(f"*{FAILURE_MARKER_SUFFIX}")]:
        file_day = _file_date(path)
        if file_day is not None and file_day < today:
            files_by_day.setdefault(file_day, []).append(path)

    created = []
    for file_day, files in sorted(files_by_day.items()):
        archive_path = output_dir / f"{file_day.isoformat()}{VEHICLES_ARCHIVE_SUFFIX}"
        if archive_path.exists():
            if not _archive_matches(archive_path, files):
                raise RuntimeError(f"Archive existante invalide : {archive_path}")
        else:
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=output_dir, prefix=f".{file_day.isoformat()}.", suffix=".vm.tar.tmp", delete=False,
                ) as temp_file:
                    temp_path = Path(temp_file.name)
                with tarfile.open(temp_path, "w") as archive:
                    for path in sorted(files):
                        archive.add(path, arcname=path.name)
                if not _archive_matches(temp_path, files):
                    raise tarfile.TarError(f"Vérification de l’archive échouée : {temp_path}")
                fsync_path(temp_path)
                temp_path.replace(archive_path)
                fsync_path(output_dir)
                created.append(archive_path)
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
        for path in files:
            path.unlink()
        fsync_path(output_dir)
    return created


def fetch_vehicles_once(
    request: Request, output_dir: Path, auth_failures: AuthFailureTracker | None = None,
) -> Path | None:
    """Un relevé : instantané écrit, ou marqueur `.error` ; SystemExit si les identifiants
    sont refusés depuis la durée de tolérance (voir AuthFailureTracker)."""
    auth_failures = auth_failures or AuthFailureTracker()
    failure = None
    try:
        with urlopen(request, timeout=20) as response:
            content_length = int(response.getheader("Content-Length", 0))
            if content_length > MAX_RESPONSE_SIZE:
                raise ValueError(f"Réponse trop volumineuse : {content_length} octets")
            body = response.read()
        count = vehicle_count(json.loads(body))
    except HTTPError as error:
        failure = (
            handle_auth_failure(output_dir, auth_failures, error)
            if error.code == 401 else f"HTTP {error.code}"
        )
    except json.JSONDecodeError as error:
        failure = f"Réponse JSON invalide : {error}"
    except ValueError as error:
        failure = str(error)
    except (OSError, HTTPException, TimeoutError) as error:  # URLError inclus
        failure = f"{type(error).__name__} : {error}"
    if failure is not None:
        print(f"Échec du relevé des véhicules : {failure}", file=sys.stderr)
        write_failure_marker(output_dir, datetime.now(timezone.utc), failure)
        return None
    auth_failures.record_success()
    timestamp = datetime.now(timezone.utc)
    path = write_vehicles_snapshot(output_dir, timestamp, body)
    print(f"{timestamp.isoformat()} — {count} véhicules, {path.stat().st_size} octets dans {path}")
    return path


def collect_vehicles(output_dir: Path, interval: float, username: str, password: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(VEHICLE_MONITORING_URL, headers={"Authorization": f"Basic {credentials}"})
    print(f"Positions des véhicules toutes les {interval:g} secondes dans {output_dir}.")
    archived_until: date | None = None
    auth_failures = AuthFailureTracker()
    while True:
        started_at = time.monotonic()
        today = datetime.now(timezone.utc).date()
        if archived_until != today:
            try:
                for archive_path in archive_completed_vehicle_days(output_dir, today):
                    print(f"Journée archivée : {archive_path}")
                archived_until = today
            except (OSError, RuntimeError, tarfile.TarError) as error:
                print(f"Échec de l’archivage quotidien : {error}", file=sys.stderr)
        fetch_vehicles_once(request, output_dir, auth_failures)
        time.sleep(max(0, interval - (time.monotonic() - started_at)))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Enregistre périodiquement les positions des véhicules TCL (SIRI Lite Vehicle Monitoring)."
    )
    parser.add_argument(
        "--output-dir", type=Path, default=None,
        help="dossier des instantanés, hors de TCL_DATA_DIR (défaut : TCL_VEHICLES_DIR, "
        "sinon data-vehicles à côté de TCL_DATA_DIR)",
    )
    parser.add_argument(
        "--interval", type=float, default=DEFAULT_VEHICLES_INTERVAL,
        help=f"intervalle entre deux relevés, en secondes (défaut : {DEFAULT_VEHICLES_INTERVAL})",
    )
    args = parser.parse_args()
    if args.interval <= 0:
        parser.error("--interval doit être strictement positif")
    load_env_files()
    username = os.environ.get("GRANDLYON_API_USERNAME")
    password = os.environ.get("GRANDLYON_API_PASSWORD")
    if not username or not password:
        parser.error("définissez GRANDLYON_API_USERNAME et GRANDLYON_API_PASSWORD (.env ou /etc/tcl-collect/credentials)")
    try:
        collect_vehicles(args.output_dir or vehicles_dir(), args.interval, username, password)
    except KeyboardInterrupt:
        print("\nCollecte des positions arrêtée.")


if __name__ == "__main__":
    main()
