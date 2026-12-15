#!/usr/bin/env python3
"""Collecte périodique des prochains passages TCL et Rhônexpress."""

import argparse
import base64
import hashlib
from http.client import HTTPException
from concurrent.futures import Future, ThreadPoolExecutor
import json
import os
import sys
import tarfile
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    from scripts.alerts_loader import fetch_alerts
    from scripts.env_files import captures_dir, load_env_files
    from scripts.snapshot_lock import snapshot_directory_lock
    from scripts.task_status import ThrottledSuccess
except ImportError:  # lancement direct : python3 scripts/collect_tcl_passages.py
    from alerts_loader import fetch_alerts
    from env_files import captures_dir, load_env_files
    from snapshot_lock import snapshot_directory_lock
    from task_status import ThrottledSuccess


API_URL = (
    "https://data.grandlyon.com/fr/datapusher/ws/rdata/"
    "tcl_sytral.tclpassagearret/all.json"
    "?maxfeatures=100000&start=1"
    "&filename=prochains-passages-reseau-transports-commun-"
    "lyonnais-rhonexpress-disponibilites-temps-reel"
)

MAX_RESPONSE_SIZE = 100 * 1024 * 1024  # 100 Mo
# Identifiants refusés : systemd ne relance pas le service (RestartPreventExitStatus=78).
AUTH_FAILURE_EXIT_CODE = 78
# Un HTTP 401 isolé peut venir de l'API et non des identifiants (05/12/2026 à 00:36 UTC :
# un seul 401 a arrêté la collecte des positions pendant 2 jours et demi). On ne s'arrête
# que si les refus durent au moins AUTH_FAILURE_TOLERANCE secondes sans aucun succès.
AUTH_FAILURE_TOLERANCE = 30 * 60


class AuthFailureTracker:
    """Refus d'authentification (HTTP 401) consécutifs : abandon après une durée de tolérance."""

    def __init__(self, tolerance: float = AUTH_FAILURE_TOLERANCE, clock=time.monotonic) -> None:
        self.tolerance = tolerance
        self._clock = clock
        self._first_failure: float | None = None

    def record_failure(self) -> bool:
        """Enregistre un 401 ; True s'il faut abandonner (refus depuis la durée de tolérance)."""
        now = self._clock()
        if self._first_failure is None:
            self._first_failure = now
        return now - self._first_failure >= self.tolerance

    def record_success(self) -> None:
        self._first_failure = None


def handle_auth_failure(output_dir: Path, tracker: "AuthFailureTracker", error: HTTPError) -> str:
    """Marqueur `.error` d'un 401 ; SystemExit(AUTH_FAILURE_EXIT_CODE) si les refus persistent."""
    if tracker.record_failure():
        write_failure_marker(output_dir, datetime.now(timezone.utc), "HTTP 401")
        print(
            f"Authentification refusée (HTTP 401) depuis {tracker.tolerance / 60:g} min : "
            "vérifiez vos identifiants Grand Lyon.",
            file=sys.stderr,
        )
        raise SystemExit(AUTH_FAILURE_EXIT_CODE) from error
    return "HTTP 401 (nouvel essai au prochain cycle)"
SNAPSHOT_SUFFIX = ".json"
# Un appel raté laisse une trace `<horodatage>.error` : la détection des coupures
# distingue ainsi une API indisponible d'un serveur ou collecteur arrêté.
FAILURE_MARKER_SUFFIX = ".error"
# Relevés des alertes trafic, archivés avec les captures de la journée : l'agrégation
# retrouve ainsi les alertes réellement publiées le jour traité, même terminées depuis.
ALERTS_SUFFIX = ".alerts.json"
# Relevé à chaque cycle de collecte (2 min) : une alerte courte (« Reprise de la circulation »,
# 18 à 30 min) n'échappe plus aux relevés, autrefois espacés de 15 min. Seuls les relevés
# dont le contenu a changé sont écrits (voir alerts_fingerprint).
DEFAULT_ALERTS_INTERVAL = 120
# Champs qui changent sans que l'alerte change : rang dans la réponse, date de génération.
VOLATILE_ALERT_FIELDS = ("n", "last_update_fme")
# Réponse incomplète de l'API (04/12/2026 : 123 alertes pendant 40 min au lieu de ~300) :
# moins d'alertes que le total annoncé, ou chute de plus d'un tiers depuis le dernier
# relevé complet. On refait alors un appel ALERTS_RETRY_DELAY s plus tard ; si le relevé
# reste suspect, il est archivé quand même (l'agrégation fait l'union des relevés),
# marqué `"incomplete": true`.
# Le dernier relevé complet ne sert de référence qu'une heure (incident du 04/12 : 40 min) :
# le 05/12/2026, l'API a renvoyé ~1 090 alertes pendant 6 h au lieu de ~400 (alerte
# `network` copiée sur chaque ligne) ; sans limite, tous les relevés suivants, revenus à
# ~440, étaient jugés incomplets et refaits 30 s plus tard, indéfiniment.
ALERTS_DROP_RATIO = 1 / 3
ALERTS_RETRY_DELAY = 30
ALERTS_REFERENCE_MAX_AGE = timedelta(hours=1)
# Archives quotidiennes en xz niveau 7 : 5 fois plus petites que gzip sur les
# captures réelles (environ 50 Mo par jour au lieu de 257 Mo), avec environ
# 190 Mo de mémoire pour la compression. Le niveau 9 ne gagne rien de plus.
ARCHIVE_SUFFIX = ".tar.xz"
ARCHIVE_PRESET = 7
LEGACY_ARCHIVE_SUFFIX = ".tar.gz"


def _snapshot_date(path: Path) -> date | None:
    for suffix in (ALERTS_SUFFIX, SNAPSHOT_SUFFIX, FAILURE_MARKER_SUFFIX):
        try:
            return datetime.strptime(path.name, f"%Y%m%dT%H%M%S.%fZ{suffix}").date()
        except ValueError:
            continue
    return None


def _archive_matches(archive_path: Path, snapshots: list[Path]) -> bool:
    with tarfile.open(archive_path, "r:*") as archive:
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


def fsync_path(path: Path) -> None:
    """Force l'écriture d'un fichier ou d'un dossier sur le disque."""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_atomically(destination: Path, content: bytes) -> Path:
    """Fichier temporaire, fsync, renommage, fsync du dossier.

    Sans fsync, un arrêt brutal du serveur juste après le renommage peut laisser un
    fichier vide (le renommage est écrit avant le contenu) : constaté le 02/12/2026.
    """
    temporary = destination.with_name(f".{destination.name}.tmp")
    with temporary.open("wb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, destination)
    fsync_path(destination.parent)
    return destination


def write_snapshot(output_dir: Path, timestamp: datetime, body: bytes) -> Path:
    """Écrit un instantané de façon atomique : un lecteur ne voit jamais de JSON partiel."""
    return _write_atomically(
        output_dir / timestamp.strftime(f"%Y%m%dT%H%M%S.%fZ{SNAPSHOT_SUFFIX}"), body
    )


def write_alerts_snapshot(
    output_dir: Path,
    timestamp: datetime,
    alerts: list[dict],
    reported_total: int | None = None,
    incomplete: bool = False,
) -> Path:
    """Écrit un relevé des alertes trafic de façon atomique.

    `nb_results` : total annoncé par l'API ; `incomplete` : relevé jugé incomplet.
    """
    document: dict = {"values": alerts}
    if reported_total is not None:
        document["nb_results"] = reported_total
    if incomplete:
        document["incomplete"] = True
    return _write_atomically(
        output_dir / timestamp.strftime(f"%Y%m%dT%H%M%S.%fZ{ALERTS_SUFFIX}"),
        json.dumps(document, ensure_ascii=False).encode("utf-8"),
    )


def alerts_fingerprint(alerts: list[dict]) -> str:
    """Empreinte du contenu des alertes, sans les champs volatils ni l'ordre de la réponse."""
    entries = sorted(
        json.dumps(
            {key: value for key, value in alert.items() if key not in VOLATILE_ALERT_FIELDS},
            sort_keys=True,
            ensure_ascii=False,
        )
        for alert in alerts
    )
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False).encode("utf-8")).hexdigest()


def collect_alerts(
    output_dir: Path,
    username: str,
    password: str,
    last_written: dict | None = None,
) -> Path | None:
    """Relève les alertes ; un échec n'interrompt jamais la collecte des passages.

    Avec `last_written` (état tenu par la boucle de collecte), un relevé identique au
    dernier écrit n'est pas enregistré, sauf s'il est le premier de la journée (UTC) :
    chaque archive quotidienne garde ainsi l'état des alertes. Renvoie le fichier écrit,
    ou None (échec, ou contenu inchangé).
    """
    def fetch() -> tuple[list[dict] | None, int | None]:
        try:
            return fetch_alerts(username=username, password=password)
        except (OSError, ValueError, HTTPException, TimeoutError) as error:
            print(f"Échec du relevé des alertes : {type(error).__name__} : {error}", file=sys.stderr)
            return None, None

    previous_count = (last_written or {}).get("complete_count")
    previous_at = (last_written or {}).get("complete_at")
    if previous_at is None or datetime.now(timezone.utc) - previous_at > ALERTS_REFERENCE_MAX_AGE:
        previous_count = None

    def suspicion(alerts: list[dict], reported_total: int | None) -> str | None:
        if reported_total is not None and len(alerts) < reported_total:
            return f"{len(alerts)} alertes reçues pour {reported_total} annoncées"
        if previous_count and len(alerts) < previous_count * (1 - ALERTS_DROP_RATIO):
            return f"{len(alerts)} alertes contre {previous_count} au dernier relevé complet"
        return None

    alerts, reported_total = fetch()
    if alerts is None:
        return None
    reason = suspicion(alerts, reported_total)
    if reason is not None:
        print(f"Relevé des alertes suspect ({reason}) : nouvel appel dans {ALERTS_RETRY_DELAY} s.", file=sys.stderr)
        time.sleep(ALERTS_RETRY_DELAY)
        retried, retried_total = fetch()
        if retried is not None and len(retried) >= len(alerts):
            alerts, reported_total = retried, retried_total
        reason = suspicion(alerts, reported_total)
        if reason is not None:
            print(f"Relevé des alertes incomplet ({reason}) : archivé et marqué.", file=sys.stderr)
    incomplete = reason is not None
    timestamp = datetime.now(timezone.utc)
    if last_written is not None:
        if not incomplete:
            # Même si le relevé est inchangé : la référence reste ainsi récente.
            last_written.update(complete_count=len(alerts), complete_at=timestamp)
        fingerprint = alerts_fingerprint(alerts)
        if (
            last_written.get("fingerprint") == fingerprint
            and last_written.get("date") == timestamp.date()
        ):
            return None
        last_written.update(fingerprint=fingerprint, date=timestamp.date())
    return write_alerts_snapshot(output_dir, timestamp, alerts, reported_total, incomplete)


def write_failure_marker(output_dir: Path, timestamp: datetime, reason: str) -> Path:
    """Trace un appel à l'API en échec (motif court, sans identifiants)."""
    return _write_atomically(
        output_dir / timestamp.strftime(f"%Y%m%dT%H%M%S.%fZ{FAILURE_MARKER_SUFFIX}"),
        reason.replace("\n", " ")[:500].encode("utf-8"),
    )


def archive_completed_days(output_dir: Path, today: date) -> list[Path]:
    """Archive les journées UTC terminées, sous verrou exclusif (voir snapshot_lock)."""
    with snapshot_directory_lock(output_dir, exclusive=True):
        return _archive_completed_days_unlocked(output_dir, today)


def _archive_completed_days_unlocked(output_dir: Path, today: date) -> list[Path]:
    snapshots_by_day: dict[date, list[Path]] = {}
    candidates = [*output_dir.glob(f"*{SNAPSHOT_SUFFIX}"), *output_dir.glob(f"*{FAILURE_MARKER_SUFFIX}")]
    for snapshot in candidates:
        snapshot_day = _snapshot_date(snapshot)
        if snapshot_day is not None and snapshot_day < today:
            snapshots_by_day.setdefault(snapshot_day, []).append(snapshot)

    created_archives = []
    for snapshot_day, snapshots in sorted(snapshots_by_day.items()):
        archive_path = output_dir / f"{snapshot_day.isoformat()}{ARCHIVE_SUFFIX}"
        existing = next(
            (
                path for path in (
                    archive_path,
                    output_dir / f"{snapshot_day.isoformat()}{LEGACY_ARCHIVE_SUFFIX}",
                )
                if path.exists()
            ),
            None,
        )
        if existing is not None:
            if not _archive_matches(existing, snapshots):
                raise RuntimeError(f"Archive existante invalide : {existing}")
        else:
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=output_dir,
                    prefix=f".{snapshot_day.isoformat()}.",
                    suffix=f"{ARCHIVE_SUFFIX}.tmp",
                    delete=False,
                ) as temp_file:
                    temp_path = Path(temp_file.name)

                with tarfile.open(temp_path, "w:xz", preset=ARCHIVE_PRESET) as archive:
                    for snapshot in sorted(snapshots):
                        archive.add(snapshot, arcname=snapshot.name)

                if not _archive_matches(temp_path, snapshots):
                    raise tarfile.TarError(f"Vérification de l’archive échouée : {temp_path}")
                # Archive sur le disque avant de supprimer les captures : un arrêt brutal
                # ne doit pas laisser une archive vide et plus de captures.
                fsync_path(temp_path)
                temp_path.replace(archive_path)
                fsync_path(output_dir)
                created_archives.append(archive_path)
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)

        for snapshot in snapshots:
            snapshot.unlink()

    return created_archives


def submit_status_success(
    executor: ThreadPoolExecutor, status_recorder: ThrottledSuccess, pending: Future | None
) -> Future | None:
    """Soumet l'enregistrement de la réussite sans jamais en empiler plus d'un.

    Une écriture bloquée (verrou en base) ne doit ni retarder la collecte ni accumuler de tâches :
    tant que la précédente n'est pas terminée, cette réussite n'est pas soumise.
    """
    if pending is not None and not pending.done():
        return pending
    return executor.submit(status_recorder.success)


def collect(
    output_dir: Path,
    interval: float,
    username: str,
    password: str,
    alerts_interval: float = DEFAULT_ALERTS_INTERVAL,
    status_recorder: ThrottledSuccess | None = None,
) -> None:
    status_recorder = status_recorder or ThrottledSuccess("collect")
    output_dir.mkdir(parents=True, exist_ok=True)
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(API_URL, headers={"Authorization": f"Basic {credentials}"})
    print(f"Collecte toutes les {interval:g} secondes dans {output_dir} (Ctrl+C pour arrêter).")

    archive_future: Future[list[Path]] | None = None
    last_archive_check = 0.0
    last_alerts_check: float | None = None
    last_alerts_written: dict = {}
    auth_failures = AuthFailureTracker()
    status_future: Future | None = None
    # Fil dédié au statut, distinct de l'archivage : la collecte ne dépend jamais de la base.
    with ThreadPoolExecutor(max_workers=1) as archive_executor, \
            ThreadPoolExecutor(max_workers=1) as status_executor:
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
            failure = None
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
                print(f"Échec de la récupération : {failure}", file=sys.stderr)
                write_failure_marker(output_dir, datetime.now(timezone.utc), failure)
            else:
                auth_failures.record_success()
                timestamp = datetime.now(timezone.utc)
                destination = write_snapshot(output_dir, timestamp, body)
                print(f"{timestamp.isoformat()} — {len(body)} octets enregistrés dans {destination}")
                status_future = submit_status_success(status_executor, status_recorder, status_future)

            if alerts_interval > 0 and (
                last_alerts_check is None or time.monotonic() - last_alerts_check >= alerts_interval
            ):
                last_alerts_check = time.monotonic()
                alerts_path = collect_alerts(output_dir, username, password, last_alerts_written)
                if alerts_path is not None:
                    print(f"Alertes enregistrées dans {alerts_path}")

            time.sleep(max(0, interval - (time.monotonic() - started_at)))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Enregistre périodiquement les prochains passages TCL et Rhônexpress."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="répertoire des instantanés JSON (défaut : TCL_DATA_DIR, sinon data/tcl-passages)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=120,
        help="intervalle entre deux collectes, en secondes (défaut : 120)",
    )
    parser.add_argument(
        "--alerts-interval",
        type=float,
        default=DEFAULT_ALERTS_INTERVAL,
        help=f"intervalle entre deux relevés des alertes trafic, en secondes, 0 pour désactiver "
             f"(défaut : {DEFAULT_ALERTS_INTERVAL})",
    )
    args = parser.parse_args()
    if args.interval <= 0:
        parser.error("--interval doit être supérieur à zéro")
    if args.alerts_interval < 0:
        parser.error("--alerts-interval doit être positif ou nul")

    load_env_files()
    args.output_dir = args.output_dir or captures_dir()
    username = os.environ.get("GRANDLYON_API_USERNAME")
    password = os.environ.get("GRANDLYON_API_PASSWORD")
    if not username or not password:
        parser.error(
            "définissez GRANDLYON_API_USERNAME et GRANDLYON_API_PASSWORD "
            "avec les identifiants fournis par data.grandlyon.com"
        )

    try:
        collect(args.output_dir, args.interval, username, password, args.alerts_interval)
    except KeyboardInterrupt:
        print("\nCollecte arrêtée.")


if __name__ == "__main__":
    main()
