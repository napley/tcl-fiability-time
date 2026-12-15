#!/usr/bin/env python3
"""Collecte d'essai des positions des véhicules TCL (SIRI Lite Vehicle Monitoring).

Étape 2 de la V2 (ROADMAP) : mesurer la couverture du flux (lignes et courses suivies,
stabilité selon l'heure) avant de s'en servir pour dater les passages aux arrêts.

Les instantanés vont dans un dossier **distinct de TCL_DATA_DIR** : le pipeline et
`make detect-gaps` parcourent tout TCL_DATA_DIR, archives comprises, et ~600 Ko par
minute les ralentiraient. Chaque instantané est compressé dès l'écriture (~29 Ko au lieu
de ~600 Ko) ; les journées UTC terminées sont regroupées dans une archive `.vm.tar.xz` au
même format que celles des passages : JSON décompressés, xz niveau 7 sur toute la journée
(44 % plus petite qu'un `.tar` d'instantanés compressés un par un : les instantanés
successifs se ressemblent). Un appel raté laisse un marqueur `.error`.

`--convert-archives` convertit les anciennes archives `.vm.tar` (avant le 08/12/2026).
"""

import argparse
import base64
import fcntl
import hashlib
import io
import json
import lzma
import os
import sys
import tarfile
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date, datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

try:
    from scripts.collect_tcl_passages import (
        ARCHIVE_PRESET,
        FAILURE_MARKER_SUFFIX,
        MAX_RESPONSE_SIZE,
        AuthFailureTracker,
        _archive_matches,
        _write_atomically,
        fsync_path,
        handle_auth_failure,
        submit_status_success,
        write_failure_marker,
    )
    from scripts.env_files import load_env_files, vehicles_dir
    from scripts.task_status import ThrottledSuccess
except ImportError:  # lancement direct : python3 scripts/collect_vehicle_positions.py
    from collect_tcl_passages import (
        ARCHIVE_PRESET,
        FAILURE_MARKER_SUFFIX,
        MAX_RESPONSE_SIZE,
        AuthFailureTracker,
        _archive_matches,
        _write_atomically,
        fsync_path,
        handle_auth_failure,
        submit_status_success,
        write_failure_marker,
    )
    from env_files import load_env_files, vehicles_dir
    from task_status import ThrottledSuccess


VEHICLE_MONITORING_URL = "https://data.grandlyon.com/siri-lite/2.0/vehicle-monitoring.json"
VEHICLES_SUFFIX = ".vm.json.xz"
VEHICLES_ARCHIVE_SUFFIX = ".vm.tar.xz"
# Ancien format (jusqu'au 08/12/2026) : instantanés compressés un par un, sans recompression.
LEGACY_VEHICLES_ARCHIVE_SUFFIX = ".vm.tar"
# 30 s depuis le 09/12/2026 (60 s avant) : le flux se met à jour environ toutes les 30 s ;
# à 60 s, une vague de positions sur deux était perdue (ROADMAP, V2 étape 2).
DEFAULT_VEHICLES_INTERVAL = 30
# Compression rapide à l'écriture (à chaque relevé) ; l'archive du jour recompresse tout.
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


def archived_name(name: str) -> str:
    """Nom d'un fichier dans l'archive du jour : instantané décompressé (`.vm.json`)."""
    return name[: -len(".xz")] if name.endswith(VEHICLES_SUFFIX) else name


def archived_content(name: str, content: bytes) -> bytes:
    return lzma.decompress(content) if name.endswith(VEHICLES_SUFFIX) else content


def _expected_members(sources) -> list[tuple[str, str]]:
    """(nom archivé, SHA-256 du contenu archivé) pour des sources (nom, contenu)."""
    return sorted(
        (archived_name(name), hashlib.sha256(archived_content(name, content)).hexdigest())
        for name, content in sources
    )


def _archive_members(archive_path: Path) -> list[tuple[str, str]]:
    members = []
    with tarfile.open(archive_path, "r:*") as archive:
        for member in archive:
            if member.isfile():
                handle = archive.extractfile(member)
                members.append((member.name, hashlib.sha256(handle.read() if handle else b"").hexdigest()))
    return sorted(members)


def _write_vehicle_archive(destination: Path, sources, expected: list[tuple[str, str]], mode: int | None = None) -> None:
    """Archive `.vm.tar.xz` écrite à côté, vérifiée membre par membre, fsync, puis renommée."""
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent, prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
        with tarfile.open(temp_path, "w:xz", preset=ARCHIVE_PRESET) as archive:
            for name, content, mtime in sources():
                data = archived_content(name, content)
                info = tarfile.TarInfo(archived_name(name))
                info.size, info.mtime, info.mode = len(data), mtime, 0o644
                archive.addfile(info, io.BytesIO(data))
        if _archive_members(temp_path) != expected:
            raise tarfile.TarError(f"Vérification de l’archive échouée : {temp_path}")
        if mode is not None:
            os.chmod(temp_path, mode)
        fsync_path(temp_path)
        temp_path.replace(destination)
        fsync_path(destination.parent)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def archive_completed_vehicle_days(output_dir: Path, today: date) -> list[Path]:
    """Regroupe les journées UTC terminées dans `AAAA-MM-JJ.vm.tar.xz`, vérifiée avant suppression."""
    files_by_day: dict[date, list[Path]] = {}
    for path in [*output_dir.glob(f"*{VEHICLES_SUFFIX}"), *output_dir.glob(f"*{FAILURE_MARKER_SUFFIX}")]:
        file_day = _file_date(path)
        if file_day is not None and file_day < today:
            files_by_day.setdefault(file_day, []).append(path)

    created = []
    for file_day, files in sorted(files_by_day.items()):
        files = sorted(files)
        archive_path = output_dir / f"{file_day.isoformat()}{VEHICLES_ARCHIVE_SUFFIX}"
        legacy_path = output_dir / f"{file_day.isoformat()}{LEGACY_VEHICLES_ARCHIVE_SUFFIX}"
        expected = _expected_members((path.name, path.read_bytes()) for path in files)
        if archive_path.exists():
            if not set(expected) <= set(_archive_members(archive_path)):
                raise RuntimeError(f"Archive existante invalide : {archive_path}")
        elif legacy_path.exists():
            # Archivage interrompu avant le 08/12/2026 : fichiers déjà dans l'ancienne archive.
            if not _archive_matches(legacy_path, files):
                raise RuntimeError(f"Archive existante invalide : {legacy_path}")
        else:
            _write_vehicle_archive(
                archive_path,
                lambda files=files: ((path.name, path.read_bytes(), int(path.stat().st_mtime)) for path in files),
                expected,
            )
            created.append(archive_path)
        for path in files:
            path.unlink()
        fsync_path(output_dir)
    return created


def convert_legacy_vehicle_archive(legacy_path: Path, keep_original: bool = False) -> Path:
    """Convertit une archive `.vm.tar` (instantanés compressés un par un) en `.vm.tar.xz` vérifiée."""
    destination = legacy_path.with_name(
        legacy_path.name[: -len(LEGACY_VEHICLES_ARCHIVE_SUFFIX)] + VEHICLES_ARCHIVE_SUFFIX
    )
    if destination.exists():
        raise FileExistsError(f"{destination} existe déjà : {legacy_path} n'est pas converti")

    def sources():
        with tarfile.open(legacy_path, "r:") as archive:
            for member in sorted((m for m in archive.getmembers() if m.isfile()), key=lambda m: m.name):
                handle = archive.extractfile(member)
                yield member.name, handle.read() if handle else b"", int(member.mtime)

    expected = _expected_members((name, content) for name, content, _ in sources())
    _write_vehicle_archive(destination, sources, expected, legacy_path.stat().st_mode & 0o777)
    if not keep_original:
        legacy_path.unlink()
        fsync_path(legacy_path.parent)
    return destination


def convert_legacy_vehicle_archives(output_dir: Path, dry_run: bool = False) -> int:
    """Convertit toutes les `.vm.tar` du dossier ; renvoie le nombre d'échecs."""
    archives = sorted(p for p in output_dir.glob(f"*{LEGACY_VEHICLES_ARCHIVE_SUFFIX}") if not p.name.startswith("."))
    print(f"{len(archives)} archive(s) {LEGACY_VEHICLES_ARCHIVE_SUFFIX} dans {output_dir}.")
    failures = 0
    for index, path in enumerate(archives, start=1):
        try:
            # Verrou sur l'archive elle-même : une seconde conversion lancée en parallèle
            # (08/12/2026) passe son chemin au lieu de la traiter deux fois. Aucun fichier
            # de verrou créé : lancé avec sudo, il appartiendrait à root.
            with path.open("rb") as legacy_handle:
                try:
                    fcntl.flock(legacy_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    print(f"… [{index}/{len(archives)}] {path.name} : conversion en cours dans un autre processus")
                    continue
                if not path.exists():
                    print(f"✓ [{index}/{len(archives)}] {path.name} : déjà convertie par un autre processus")
                    continue
                size_before = path.stat().st_size
                if dry_run:
                    print(f"  {path.name} : {size_before / 1e6:.1f} Mo")
                    continue
                converted = convert_legacy_vehicle_archive(path)
        except FileNotFoundError:
            print(f"✓ [{index}/{len(archives)}] {path.name} : déjà convertie par un autre processus")
            continue
        except (OSError, tarfile.TarError, lzma.LZMAError, EOFError) as error:
            failures += 1
            print(f"❌ [{index}/{len(archives)}] {path.name} : {error}", file=sys.stderr)
            continue
        print(
            f"✓ [{index}/{len(archives)}] {path.name} → {converted.name} : "
            f"{size_before / 1e6:.1f} Mo → {converted.stat().st_size / 1e6:.1f} Mo",
            flush=True,
        )
    return failures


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


def collect_vehicles(
    output_dir: Path, interval: float, username: str, password: str,
    status_recorder: ThrottledSuccess | None = None,
) -> None:
    status_recorder = status_recorder or ThrottledSuccess("collect-vehicles")
    output_dir.mkdir(parents=True, exist_ok=True)
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(VEHICLE_MONITORING_URL, headers={"Authorization": f"Basic {credentials}"})
    print(f"Positions des véhicules toutes les {interval:g} secondes dans {output_dir}.")
    # Archivage en tâche de fond (environ 1 min par journée en xz) : pas de relevé manqué à minuit.
    archive_future: Future[list[Path]] | None = None
    archived_until: date | None = None
    auth_failures = AuthFailureTracker()
    status_future: Future | None = None
    # Fil dédié au statut, distinct de l'archivage : la collecte ne dépend jamais de la base.
    with ThreadPoolExecutor(max_workers=1) as archive_executor, \
            ThreadPoolExecutor(max_workers=1) as status_executor:
        while True:
            started_at = time.monotonic()
            today = datetime.now(timezone.utc).date()
            if archive_future is not None and archive_future.done():
                try:
                    for archive_path in archive_future.result():
                        print(f"Journée archivée : {archive_path}")
                except (OSError, RuntimeError, tarfile.TarError, lzma.LZMAError) as error:
                    print(f"Échec de l’archivage quotidien : {error}", file=sys.stderr)
                    archived_until = None  # nouvel essai au cycle suivant
                archive_future = None
            if archive_future is None and archived_until != today:
                archive_future = archive_executor.submit(archive_completed_vehicle_days, output_dir, today)
                archived_until = today
            if fetch_vehicles_once(request, output_dir, auth_failures) is not None:
                status_future = submit_status_success(status_executor, status_recorder, status_future)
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
    parser.add_argument(
        "--convert-archives", action="store_true",
        help=f"convertit les anciennes archives {LEGACY_VEHICLES_ARCHIVE_SUFFIX} en "
             f"{VEHICLES_ARCHIVE_SUFFIX} puis s'arrête (sans collecter)",
    )
    parser.add_argument("--dry-run", action="store_true", help="avec --convert-archives : liste sans convertir")
    args = parser.parse_args()
    if args.interval <= 0:
        parser.error("--interval doit être strictement positif")
    load_env_files()
    if args.convert_archives:
        raise SystemExit(1 if convert_legacy_vehicle_archives(args.output_dir or vehicles_dir(), args.dry_run) else 0)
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
