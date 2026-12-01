#!/usr/bin/env python3
"""
Agrége les instantanés bruts TCL en statistiques horaires et fiches de courses.

Il transforme les fichiers JSON bruts en statistiques horaires et fiches de
course prêtes pour la base de données.

Flux de transformation :
  1. Lecture récursive et dédoublonnage disque des instantanés
  2. Chargement du GTFS et classement par heure de départ théorique
  3. Calcul des statistiques horaires et des durées terminus-à-terminus
  4. Annotation facultative avec les alertes trafic
  5. Export JSON prêt pour insertion en base de données

Usage :
    python3 scripts/aggregate_tcl_passages.py [--input-dir data] [--output-dir data] [--line T4]
"""

import argparse
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    # Lancement direct (python3 scripts/aggregate_tcl_passages.py) : rendre `scripts` importable.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.alerts_loader import (
    archive_alerts,
    extract_service_alerts,
    get_perturbations_for_line,
    load_alerts,
    summarize_alerts,
)
from scripts.gtfs_loader import load_gtfs, load_gtfs_file
from scripts.snapshot_lock import snapshot_directory_lock
from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, file_sha256, list_versions, plan_versions
from scripts.aggregation.constants import MAX_TERMINAL_UPDATE_AGE, PARIS_TIMEZONE
from scripts.aggregation.hourly import aggregate_by_hour, annotate_stats_with_alerts
from scripts.aggregation.journeys import TerminalDisappearanceTracker
from scripts.aggregation.pipeline import aggregate_and_import_by_service_date
from scripts.aggregation.service_dates import latest_gtfs_service_time, service_date_close_time
from scripts.aggregation.reporting import display_results
from scripts.aggregation.sources import (
    capture_dates_in_sources,
    capture_window_for_service_dates,
    count_archived_snapshots,
    find_snapshot_archives,
    find_snapshot_files,
    iter_snapshot_documents,
    last_capture_before,
    move_processed_archives,
    service_dates_for_capture_dates,
)
from scripts.aggregation.store import deduplicate_passages_on_disk  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Charger les variables d'environnement depuis .env (si présent)
def _load_env() -> None:
    """Charge les variables d'environnement depuis .env à la racine du projet."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.is_file():
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip("\"'")
                if key and key != "DB_HOST" and key not in os.environ:
                    os.environ[key] = value


_load_env()


def export_json(
    stats_list: list[dict],
    output_path: Path,
    source_window: dict,
    service_alerts: list[dict] | None = None,
    trip_journeys: list[dict] | None = None,
) -> None:
    """
    Exporte les résultats agrégés en JSON avec métadonnées.

    Le format JSON suit la structure proposée pour UPSERT PostgreSQL :
    - generated_at : horodatage de génération
    - source_window : métadonnées sur les données sources
    - service_alerts : alertes légères pour la table service_alerts
    - hourly_line_stats : tableau des statistiques horaires (avec has_alert, alert_label)
    - trip_journeys : comparaison des durées prévues et estimées par course

    La clé unique (service_date, line_id, direction_id, hour_slot) permet
    un ON CONFLICT ... DO UPDATE propre en PostgreSQL.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    export_data = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        "source_window": source_window,
    }

    if service_alerts:
        export_data["service_alerts"] = service_alerts

    export_data["hourly_line_stats"] = stats_list
    export_data["trip_journeys"] = trip_journeys or []

    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            json.dump(export_data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary_path, output_path)
    except Exception:
        Path(temporary_path).unlink(missing_ok=True)
        raise

    print(f"✅ Données exportées dans {output_path} ({len(stats_list)} lignes)")
    print(f"   → Prêtes pour UPSERT dans la table `hourly_line_stats`")
    if service_alerts:
        print(f"   → {len(service_alerts)} alerte(s) dans `service_alerts`")
    if trip_journeys:
        measured_journeys = sum(
            journey["effective_duration_sec"] is not None for journey in trip_journeys
        )
        print(
            f"   → {len(trip_journeys)} courses dans `trip_journeys`, "
            f"dont {measured_journeys} avec une durée estimée"
        )


def _run_daily_import(args, gtfs, gtfs_username, gtfs_password) -> int:
    processed_archive_dir = args.input_dir / "processed_archives"
    archives = find_snapshot_archives(args.input_dir, processed_archive_dir)
    json_files = find_snapshot_files(args.input_dir)
    if not json_files and not archives:
        print("❌ Aucun instantané JSON ou archive .tar.gz trouvé.", file=sys.stderr)
        return 1

    alerts = None
    if gtfs_username and gtfs_password:
        print("Chargement des alertes trafic (optionnel)...")
        alerts = load_alerts(username=gtfs_username, password=gtfs_password)
        if alerts:
            print(f"  ✓ {summarize_alerts(alerts)['active_count']} alertes actives")
    else:
        print("⚠ Alertes non chargées (identifiants Grand Lyon ou module manquant)")

    if args.service_date:
        print(f"Filtre : date de service GTFS {args.service_date.isoformat()}")
    elif args.service_date_from or args.service_date_to:
        print(
            "Filtre : dates de service GTFS "
            f"{args.service_date_from or 'début'} → {args.service_date_to or 'fin'}"
        )

    processed_archives = set()
    requested_from = args.service_date or args.service_date_from
    requested_to = args.service_date or args.service_date_to
    user_date_filter = bool(requested_from or requested_to)

    groups, uncovered_dates = _plan_gtfs_groups(args, gtfs, requested_from, requested_to)
    if groups is None:
        return 1
    if uncovered_dates:
        print(
            "⚠ Aucune version du GTFS ne couvre "
            + ", ".join(day.isoformat() for day in uncovered_dates)
            + " : ces dates ne sont pas traitées et les archives restent en place.",
            file=sys.stderr,
        )

    def source_documents(capture_date_from, capture_date_to):
        if capture_date_from or capture_date_to:
            print(
                "Captures lues (UTC) : "
                f"{capture_date_from or 'début'} → {capture_date_to or 'fin'}"
            )
        for snapshot_time, source_path, member_name, passages in iter_snapshot_documents(
            args.input_dir, capture_date_from, capture_date_to, failure_times.append
        ):
            if member_name is not None:
                processed_archives.add(source_path)
                label = f"{source_path}:{member_name}"
            else:
                label = str(source_path)
            yield snapshot_time, label, passages

    def import_batch(
        stats,
        service_alerts,
        journeys,
        replacement_scopes,
        replace_full_service_date=False,
    ):
        try:
            from scripts.import_to_db import database_config, import_rows, validate_data
        except ImportError as error:
            try:
                from import_to_db import database_config, import_rows, validate_data
            except ImportError:
                raise RuntimeError("Impossible de charger l'importeur PostgreSQL") from error

        normalized = validate_data({
            "hourly_line_stats": stats,
            "service_alerts": service_alerts,
            "trip_journeys": journeys,
        })
        replace_service_dates = (
            [date.fromisoformat(stats[0]["service_date"])]
            if replace_full_service_date and stats
            else None
        )
        replacement_label = (
            f"la journée complète {stats[0]['service_date']}"
            if replace_full_service_date and stats
            else f"{len(replacement_scopes)} périmètres"
        )
        print(
            f"  Import PostgreSQL : {len(stats)} statistiques et "
            f"{len(journeys)} courses, remplacement de {replacement_label}...",
            flush=True,
        )
        import_rows(
            *normalized,
            database_config(),
            replace_scope=True,
            replacement_scopes=replacement_scopes,
            replace_service_dates=replace_service_dates,
        )

    def persist_collection_gaps(gaps):
        try:
            from scripts.import_to_db import database_config, import_collection_gaps as persist_gaps
        except ImportError as error:
            try:
                from import_to_db import database_config, import_collection_gaps as persist_gaps
            except ImportError:
                raise RuntimeError("Impossible de charger l'importeur des coupures") from error

        print(f"  Enregistrement de {len(gaps)} coupure(s) de collecte dans PostgreSQL...")
        persist_gaps(
            gaps,
            database_config(),
            threshold=timedelta(minutes=args.snapshot_gap_threshold_minutes),
        )

    result = {
        "stats_count": 0, "journeys_count": 0, "snapshots_count": 0,
        "raw_passages_count": 0, "elapsed_sec": 0.0,
    }
    # Verrou partagé : l'archivage quotidien de la collecte attend la fin de la lecture.
    with snapshot_directory_lock(args.input_dir, exclusive=False):
        for group_gtfs, group_from, group_to in groups:
            if group_from or group_to:
                print(f"\n── Dates de service {group_from or 'début'} → {group_to or 'fin'}")
            capture_date_from, capture_date_to = capture_window_for_service_dates(
                group_from, group_to
            )
            previous_capture_time = (
                last_capture_before(
                    args.input_dir, datetime.combine(capture_date_from, datetime.min.time())
                )
                if capture_date_from else None
            )
            failure_times = []
            snapshot_iterator = source_documents(capture_date_from, capture_date_to)
            try:
                with tempfile.TemporaryDirectory(
                    prefix=".daily-aggregation-", dir=args.output.parent
                ) as work_dir:
                    group_result = aggregate_and_import_by_service_date(
                        snapshot_iterator,
                        group_gtfs,
                        Path(work_dir),
                        import_batch,
                        line_filter=args.line,
                        alerts=alerts,
                        close_buffer=(
                            timedelta(hours=args.service_date_close_buffer_hours)
                            + MAX_TERMINAL_UPDATE_AGE
                        ),
                        verbose=args.verbose,
                        gap_threshold=timedelta(minutes=args.snapshot_gap_threshold_minutes),
                        import_gaps=persist_collection_gaps,
                        service_date_from_filter=group_from,
                        service_date_to_filter=group_to,
                        replace_full_service_dates=user_date_filter and not args.line,
                        previous_capture_time=previous_capture_time,
                        failure_times=failure_times,
                    )
            except (OSError, ValueError, RuntimeError, sqlite3.Error, tarfile.TarError, EOFError) as error:
                print(f"❌ Le pipeline journalier a échoué; les archives restent en place : {error}", file=sys.stderr)
                return 1
            finally:
                snapshot_iterator.close()
            for key in result:
                result[key] += group_result[key]
    result["elapsed_sec"] = round(result["elapsed_sec"], 3)

    if not result["stats_count"]:
        if not args.catch_up:
            print("❌ Aucune statistique importée; les archives sont conservées.", file=sys.stderr)
            return 1
        print("⚠ Aucune statistique importée pour ces dates (collecte absente ?).", file=sys.stderr)

    if alerts:
        try:
            archive_path = archive_alerts(alerts, PROJECT_ROOT / "data" / "alerts_archive")
            print(f"✓ Alertes archivées dans {archive_path}")
        except Exception as error:
            print(f"⚠ Erreur lors de l'archivage des alertes : {error}", file=sys.stderr)

    if processed_archives:
        if uncovered_dates:
            print("⚠ Des dates n'ont pas de GTFS : les archives sont conservées dans le répertoire source.")
        elif args.line or user_date_filter:
            active_filters = []
            if args.line:
                active_filters.append(f"ligne {args.line}")
            if args.service_date:
                active_filters.append(f"date de service {args.service_date.isoformat()}")
            elif args.service_date_from or args.service_date_to:
                active_filters.append(
                    "dates de service "
                    f"{args.service_date_from or 'début'} → {args.service_date_to or 'fin'}"
                )
            print(
                f"⚠ Filtre(s) {' et '.join(active_filters)} actif(s) : "
                "les archives sont conservées dans le répertoire source."
            )
        else:
            try:
                moved_archives = move_processed_archives(
                    sorted(processed_archives), processed_archive_dir
                )
                print(f"✓ {len(moved_archives)} archive(s) déplacée(s) dans {processed_archive_dir}")
            except OSError as error:
                print(
                    f"❌ Les imports ont réussi, mais les archives n'ont pas pu être déplacées : {error}",
                    file=sys.stderr,
                )
                return 1

    print(
        f"Pipeline terminé : {result['snapshots_count']} instantanés, "
        f"{result['raw_passages_count']} passages, {result['stats_count']} statistiques, "
        f"{result['journeys_count']} courses importées en {result['elapsed_sec']} s."
    )
    return 0


def _read_last_imported_service_date(state_file: Path) -> date | None:
    if not state_file.is_file():
        return None
    value = json.loads(state_file.read_text(encoding="utf-8")).get("last_imported_service_date")
    return date.fromisoformat(value) if value else None


def _write_last_imported_service_date(state_file: Path, service_date: date) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    temporary = state_file.with_name(f".{state_file.name}.tmp")
    temporary.write_text(
        json.dumps({
            "last_imported_service_date": service_date.isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(state_file)


def last_closed_service_date(gtfs: dict, close_buffer: timedelta, now: datetime) -> date | None:
    """Date de service la plus récente dont la fermeture (dernier horaire GTFS + marge) est passée."""
    for days_back in range(1, 4):
        service_date = now.date() - timedelta(days=days_back)
        try:
            close_time = service_date_close_time(
                service_date.isoformat(),
                latest_gtfs_service_time(gtfs, service_date.isoformat()),
                close_buffer,
            )
        except ValueError:  # aucun service ce jour-là dans le GTFS courant
            close_time = datetime.combine(
                service_date + timedelta(days=1), datetime.min.time(), tzinfo=PARIS_TIMEZONE
            ) + timedelta(hours=12)
        if close_time <= now:
            return service_date
    return None


def _run_catch_up(args, gtfs, gtfs_username, gtfs_password, now: datetime | None = None) -> int:
    """Importe les dates de service closes depuis la dernière exécution réussie."""
    now = now or datetime.now(PARIS_TIMEZONE)
    close_buffer = timedelta(hours=args.service_date_close_buffer_hours) + MAX_TERMINAL_UPDATE_AGE
    last_closed = last_closed_service_date(gtfs, close_buffer, now)
    last_imported = _read_last_imported_service_date(args.state_file)
    if last_closed is None:
        print("Aucune date de service close pour l'instant.")
        return 0
    start = last_imported + timedelta(days=1) if last_imported else last_closed
    if start > last_closed:
        print(f"Rien à rattraper : dernière date importée {last_imported}.")
        return 0

    print(f"Rattrapage des dates de service {start} → {last_closed}")
    args.service_date_from, args.service_date_to = start, last_closed
    status = _run_daily_import(args, gtfs, gtfs_username, gtfs_password)
    if status == 0:
        _write_last_imported_service_date(args.state_file, last_closed)
        print(f"✓ État mis à jour : dernière date importée {last_closed}")
    return status


def _plan_gtfs_groups(args, current_gtfs, requested_from, requested_to):
    """Découpe les dates de service à traiter par version du GTFS en vigueur.

    Renvoie ([(gtfs, date_début, date_fin)], dates_sans_gtfs), ou (None, []) en cas d'erreur.
    Sans historique de versions, ou si une seule version sert toutes les dates,
    le traitement se fait en une passe avec les filtres demandés.
    """
    versions = list_versions(args.gtfs_dir)
    if not versions:
        return [(current_gtfs, requested_from, requested_to)], []

    if requested_from and requested_to:
        candidate_dates = [
            requested_from + timedelta(days=offset)
            for offset in range((requested_to - requested_from).days + 1)
        ]
    else:
        candidate_dates = sorted(
            service_date
            for service_date in service_dates_for_capture_dates(
                capture_dates_in_sources(args.input_dir)
            )
            if (not requested_from or service_date >= requested_from)
            and (not requested_to or service_date <= requested_to)
        )
    plan, uncovered = plan_versions(versions, candidate_dates)
    if (requested_from or requested_to) and not plan:
        print(
            f"❌ Aucune version du GTFS ne couvre les dates demandées ({requested_from} → {requested_to}).",
            file=sys.stderr,
        )
        return None, []

    current_path = args.gtfs_dir / CURRENT_GTFS_FILENAME
    current_sha = file_sha256(current_path) if current_path.is_file() else None
    loaded = {}

    def gtfs_for(version):
        if version.sha256 == current_sha:
            return current_gtfs
        if version.sha256 not in loaded:
            print(f"Chargement de la version GTFS {version.label()}")
            loaded[version.sha256] = load_gtfs_file(version.path)
        return loaded[version.sha256]

    if len(plan) == 1 and not uncovered:
        version = plan[0][0]
        print(f"GTFS utilisé : {version.label()}")
        return [(gtfs_for(version), requested_from, requested_to)], []

    groups = []
    for version, dates in plan:
        print(f"GTFS {version.label()} pour {dates[0]} → {dates[-1]}")
        version_gtfs = gtfs_for(version)
        if not version_gtfs:
            print(f"❌ Version GTFS illisible : {version.path}", file=sys.stderr)
            return None, []
        groups.append((version_gtfs, dates[0], dates[-1]))
    return groups, uncovered


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Agrège les instantanés bruts TCL en statistiques horaires"
    )
    parser.add_argument(
        "--input-dir",
        "--data-dir",
        dest="input_dir",
        type=Path,
        default=PROJECT_ROOT / "data",
        help=(
            "Répertoire source des instantanés JSON et archives .tar.gz "
            "(alias historique: --data-dir; défaut: data)"
        ),
    )
    parser.add_argument(
        "--line",
        type=str,
        default=None,
        help="Filtrer par ligne (ex: T4, C3). Par défaut: toutes les lignes.",
    )
    parser.add_argument(
        "--date-from",
        type=date.fromisoformat,
        default=None,
        help="Première date d'instantané incluse (format YYYY-MM-DD)",
    )
    parser.add_argument(
        "--date-to",
        type=date.fromisoformat,
        default=None,
        help="Dernière date d'instantané incluse (format YYYY-MM-DD)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data",
        help="Répertoire de sortie de l'agrégat JSON (défaut: data)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Chemin complet du fichier JSON; remplace --output-dir/nom de fichier par défaut",
    )
    parser.add_argument(
        "--gtfs-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "gtfs",
        help="Répertoire du GTFS statique (défaut: data/gtfs)",
    )
    parser.add_argument(
        "--require-gtfs",
        action="store_true",
        help="Interrompt le traitement si le GTFS n'est pas disponible",
    )
    parser.add_argument(
        "--daily-import",
        action="store_true",
        help="Agrège et importe chaque date de service dans sa propre transaction PostgreSQL",
    )
    parser.add_argument(
        "--service-date",
        type=date.fromisoformat,
        default=None,
        help="Limiter --daily-import à cette date de service GTFS (format YYYY-MM-DD)",
    )
    parser.add_argument(
        "--service-date-from",
        type=date.fromisoformat,
        default=None,
        help="Première date de service GTFS incluse dans --daily-import",
    )
    parser.add_argument(
        "--service-date-to",
        type=date.fromisoformat,
        default=None,
        help="Dernière date de service GTFS incluse dans --daily-import",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Affiche chaque instantané et tous les créneaux horaires du pipeline journalier",
    )
    parser.add_argument(
        "--snapshot-gap-threshold-minutes",
        type=float,
        default=5,
        help="Seuil strict de détection d'une coupure entre captures en minutes (défaut : 5)",
    )
    parser.add_argument(
        "--catch-up",
        action="store_true",
        help=(
            "Avec --daily-import : traite les dates de service closes non encore importées, "
            "depuis la dernière exécution réussie (voir --state-file)"
        ),
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=PROJECT_ROOT / "data" / "daily_pipeline_state.json",
        help="Fichier d'état du rattrapage quotidien (défaut : data/daily_pipeline_state.json)",
    )
    parser.add_argument(
        "--service-date-close-buffer-hours",
        type=float,
        default=2.0,
        help=(
            "Marge après le dernier horaire GTFS avant de finaliser une journée de service "
            "(défaut: 2 h, auxquelles s'ajoutent 10 min de fraîcheur source)"
        ),
    )
    parser.add_argument(
        "--gtfs-username",
        type=str,
        default=None,
        help="Identifiant Grand Lyon pour télécharger le GTFS (ou GRANDLYON_API_USERNAME)",
    )
    parser.add_argument(
        "--gtfs-password",
        type=str,
        default=None,
        help="Mot de passe Grand Lyon pour télécharger le GTFS (ou GRANDLYON_API_PASSWORD)",
    )
    return parser


def _validate_args(parser: argparse.ArgumentParser, args) -> None:
    if args.date_from and args.date_to and args.date_from > args.date_to:
        parser.error("--date-from doit être antérieure ou égale à --date-to")
    if args.daily_import and (args.date_from or args.date_to):
        parser.error("--daily-import ne peut pas être combiné avec les filtres de dates d'instantané")
    if args.service_date and (args.service_date_from or args.service_date_to):
        parser.error("--service-date ne peut pas être combiné avec une plage de dates de service")
    if (
        args.service_date_from
        and args.service_date_to
        and args.service_date_from > args.service_date_to
    ):
        parser.error("--service-date-from doit précéder ou être égale à --service-date-to")
    if (args.service_date or args.service_date_from or args.service_date_to) and not args.daily_import:
        parser.error("Les filtres de date de service exigent --daily-import")
    if args.catch_up and not args.daily_import:
        parser.error("--catch-up exige --daily-import")
    if args.catch_up and (args.service_date or args.service_date_from or args.service_date_to):
        parser.error("--catch-up calcule lui-même les dates de service à traiter")
    if args.verbose and not args.daily_import:
        parser.error("--verbose est disponible uniquement avec --daily-import")
    if args.snapshot_gap_threshold_minutes <= 0:
        parser.error("--snapshot-gap-threshold-minutes doit être supérieur à zéro")
    if args.service_date_close_buffer_hours < 0:
        parser.error("--service-date-close-buffer-hours doit être positive ou nulle")


def _load_run_gtfs(args) -> tuple[dict | None, str | None, str | None]:
    """Charge le GTFS (téléchargé si des identifiants sont fournis) et renvoie les identifiants."""
    gtfs = None
    print(f"ÉTAPE 0 : Chargement du GTFS statique depuis {args.gtfs_dir}")
    gtfs_username = args.gtfs_username or os.environ.get("GRANDLYON_API_USERNAME")
    gtfs_password = args.gtfs_password or os.environ.get("GRANDLYON_API_PASSWORD")
    existing_gtfs = args.gtfs_dir / "GTFS_TCL.ZIP"

    if gtfs_username and gtfs_password:
        gtfs = load_gtfs(
            gtfs_dir=args.gtfs_dir,
            username=gtfs_username,
            password=gtfs_password,
        )
        if gtfs:
            print("  ✓ GTFS chargé — classement par heure de départ théorique")
    elif existing_gtfs.exists():
        print(f"  Chargement du GTFS déjà téléchargé depuis {args.gtfs_dir}...")
        gtfs = load_gtfs(gtfs_dir=args.gtfs_dir)
        if gtfs:
            print("  ✓ GTFS chargé — classement par heure de départ théorique")
    else:
        print("  ⚠ GTFS non disponible (pas d'identifiants Grand Lyon)")
        print("    → Classement approximatif par première observation de chaque course")
        print("    → Pour le GTFS, passez --gtfs-username / --gtfs-password")
    return gtfs, gtfs_username, gtfs_password


def _run_export(args, gtfs, gtfs_username, gtfs_password) -> int:
    """Mode export : agrège toutes les sources et écrit un JSON global."""
    # Étape 1: Charger les données brutes
    print("ÉTAPE 1 : Chargement des instantanés bruts")
    print(f"   Répertoire d'entrée : {args.input_dir}")
    print(f"   Répertoire de sortie : {args.output.parent}")
    if args.date_from or args.date_to:
        print(
            "   Intervalle des instantanés : "
            f"{args.date_from or 'début'} → {args.date_to or 'fin'}"
        )
    processed_archive_dir = args.input_dir / "processed_archives"
    try:
        json_files = find_snapshot_files(args.input_dir, args.date_from, args.date_to)
        archive_snapshot_counts = {}
        for archive_path in find_snapshot_archives(args.input_dir, processed_archive_dir):
            snapshot_count = count_archived_snapshots(
                archive_path, args.date_from, args.date_to
            )
            if snapshot_count:
                archive_snapshot_counts[archive_path] = snapshot_count
            else:
                print(
                    f"  ⚠ Aucun instantané correspondant à l'intervalle dans {archive_path}; "
                    "archive conservée"
                )
    except (OSError, tarfile.TarError, EOFError) as error:
        print(f"❌ Impossible de lire les archives de données : {error}", file=sys.stderr)
        return 1

    if not json_files and not archive_snapshot_counts:
        print("❌ Aucune donnée chargée. Vérifiez --input-dir et l'intervalle de dates.")
        return 1
    # Étape 2: Agrégation
    print("\nÉTAPE 2 : Agrégation par créneau horaire")
    if args.line:
        print(f"   Filtre : ligne {args.line}")
    if args.date_from or args.date_to:
        print(
            "   Filtre : dates d'instantané "
            f"{args.date_from or 'début'} → {args.date_to or 'fin'}"
        )
    aggregation_started = time.perf_counter()
    terminal_tracker = TerminalDisappearanceTracker(
        gtfs,
        max_snapshot_gap=timedelta(minutes=args.snapshot_gap_threshold_minutes),
        line_filter=args.line,
    )

    def tracked_passages() -> Iterator[dict]:
        snapshots_read = 0
        for snapshot_time, source_path, member_name, passages in iter_snapshot_documents(
            args.input_dir, args.date_from, args.date_to
        ):
            snapshots_read += 1
            terminal_tracker.observe_snapshot(snapshot_time, passages)
            if snapshots_read == 1 or snapshots_read % 100 == 0:
                source_label = f"{source_path}:{member_name}" if member_name else str(source_path)
                print(
                    f"  Instantanés lus : {snapshots_read} (dernier : {source_label})",
                    flush=True,
                )
            for passage in passages:
                passage_with_time = dict(passage)
                passage_with_time["_snapshot_time"] = snapshot_time
                yield passage_with_time

    try:
        with deduplicate_passages_on_disk(
            tracked_passages(),
            args.output.parent,
            line_filter=args.line,
        ) as deduplicated:
            stats_list, parsing_stats, trip_journeys = aggregate_by_hour(
                deduplicated,
                args.line,
                gtfs=gtfs,
                raw_passages_count=deduplicated.raw_passages_count,
                already_deduplicated=True,
                terminal_disappearance_times=terminal_tracker.disappearance_times,
            )
    except (OSError, ValueError, tarfile.TarError, EOFError) as error:
        print(f"❌ L'agrégation a échoué; les archives sont conservées : {error}", file=sys.stderr)
        return 1
    aggregation_elapsed_sec = round(time.perf_counter() - aggregation_started, 3)
    if not parsing_stats["raw_passages_count"] or not stats_list:
        print("❌ Aucune statistique exploitable; le fichier de sortie est conservé.", file=sys.stderr)
        return 1

    replacement_scopes = parsing_stats["replacement_scopes"]
    service_dates = sorted(
        {stat["service_date"] for stat in stats_list}
        | {scope["service_date"] for scope in replacement_scopes}
    )
    service_date = service_dates[-1]
    source_window = {
        "service_date": service_date,
        "service_date_start": service_dates[0],
        "service_date_end": service_dates[-1],
        "service_dates": service_dates,
        "line_ids": sorted(
            {stat["line_id"] for stat in stats_list}
            | {scope["line_id"] for scope in replacement_scopes}
        ),
        "replacement_scopes": replacement_scopes,
        "line_filter": args.line,
        "date_from": args.date_from.isoformat() if args.date_from else None,
        "date_to": args.date_to.isoformat() if args.date_to else None,
        "is_complete_aggregation": args.date_from is None and args.date_to is None,
        "gtfs_available": bool(gtfs),
        "hour_assignment": "gtfs_departure" if gtfs else "first_observation_fallback",
        "aggregation_elapsed_sec": aggregation_elapsed_sec,
        "snapshots_count": len(json_files) + sum(archive_snapshot_counts.values()),
        "raw_passages_count": parsing_stats["raw_passages_count"],
        "valid_delays_count": parsing_stats["valid_delays_count"],
        "ignored_passages_count": parsing_stats["ignored_passages_count"],
        "gtfs_matched_course_count": parsing_stats["gtfs_matched_course_count"],
        "fallback_course_count": parsing_stats["fallback_course_count"],
        "trip_journey_count": parsing_stats["trip_journey_count"],
        "estimated_trip_journey_count": parsing_stats["estimated_trip_journey_count"],
        "journeys_missing_terminal_observation": parsing_stats[
            "journeys_missing_terminal_observation"
        ],
    }

    # Étape 3 : Charger les alertes (optionnel)
    alerts = None
    print("\nÉTAPE 3 : Chargement des alertes trafic (optionnel)")
    if gtfs_username and gtfs_password:
        alerts = load_alerts(username=gtfs_username, password=gtfs_password)
        if alerts:
            summary = summarize_alerts(alerts)
            print(f"  ✓ {summary['active_count']} alertes actives")
            # Afficher les alertes pour les lignes analysées
            if args.line:
                lines_to_check = [args.line]
            else:
                lines_to_check = list(set(s["line_id"] for s in stats_list))
            for line_id in lines_to_check:
                perturbations = get_perturbations_for_line(alerts, line_id)
                if perturbations:
                    print(f"  ⚠ {line_id} : {len(perturbations)} perturbation(s)")
                    for p in perturbations[:2]:
                        print(f"     • {p.get('titre', '')}")
    else:
        print("  ⚠ Alertes non disponibles (identifiants ou module manquant)")
    print()

    # Étape 4 : Annoter les créneaux avec les alertes
    print("\nÉTAPE 4 : Annotation des créneaux avec les alertes")
    if alerts and annotate_stats_with_alerts is not None:
        annotate_stats_with_alerts(stats_list, alerts)
        alert_count = sum(1 for s in stats_list if s.get("has_alert"))
        print(f"  ✓ {alert_count} créneau(x) marqué(s) avec des alertes")
    else:
        print("  ⚠ Alertes non disponibles")
    print()

    # Étape 5: Affichage
    print("ÉTAPE 5 : Affichage des résultats")
    display_results(stats_list, alerts)

    # Étape 6 : Extraire les service_alerts pour le JSON
    service_alerts_list: list[dict] = []
    if alerts and service_dates:
        unique_alerts = {}
        for alert_date in service_dates:
            reference_date = datetime.strptime(alert_date, "%Y-%m-%d")
            for alert in extract_service_alerts(alerts, alert_date, reference_date):
                unique_alerts[alert["alert_id"]] = alert
        service_alerts_list = list(unique_alerts.values())
        print(f"\nÉTAPE 6 : {len(service_alerts_list)} alerte(s) pour service_alerts")
    else:
        print("\nÉTAPE 6 : Aucune alerte extraite pour service_alerts")

    # Étape 7 : Archiver les alertes
    if alerts:
        alerts_dir = PROJECT_ROOT / "data" / "alerts_archive"
        try:
            archive_path = archive_alerts(alerts, alerts_dir)
            print(f"  ✓ Alertes archivées dans {archive_path}")
        except Exception as e:
            print(f"  ⚠ Erreur lors de l'archivage : {e}")

    # Étape 8: Export
    print("\nÉTAPE 7 : Export JSON")
    export_json(stats_list, args.output, source_window, service_alerts_list, trip_journeys)

    if archive_snapshot_counts:
        if args.line or args.date_from is not None or args.date_to is not None:
            active_filters = []
            if args.line:
                active_filters.append("--line")
            if args.date_from is not None or args.date_to is not None:
                active_filters.append("--date-from/--date-to")
            print(
                "⚠ Archives conservées dans le répertoire source : les filtres "
                f"{' et '.join(active_filters)} ne traitent qu'une partie des données."
            )
        else:
            try:
                moved_archives = move_processed_archives(
                    archive_snapshot_counts,
                    processed_archive_dir,
                )
                print(f"✓ {len(moved_archives)} archive(s) déplacée(s) dans {processed_archive_dir}")
            except OSError as error:
                print(
                    f"❌ L'agrégat est écrit, mais les archives n'ont pas pu être déplacées : {error}",
                    file=sys.stderr,
                )
                return 1

    print("\n" + "="*70)
    print("Flux de transformation résumé :")
    print("="*70)
    print()
    print("  [GTFS statique TCL]")
    print("       │  - trips.txt : trip_id → route_id, direction_id")
    print("       │  - stop_times.txt : heure de départ au premier arrêt")
    print("       │  - routes.txt : normalisation des IDs de lignes")
    print("       ▼")
    print("  [Fichiers JSON bruts]")
    print("       │")
    print("       ▼")
    print("  [Dédoublonnage par (date, ligne, direction, course, arrêt, heure)]")
    print("       │  - Un même passage apparaît dans plusieurs instantanés")
    print("       │  - On garde le dernier relevé par clé complète")
    print("       ▼")
    print("  [Parsing des retards]")
    print("       │  - '22 min'  → 1320 sec")
    print("       │  - '-1 min'  → -60 sec (avance)")
    print("       │  - 'Proche'  → 0 sec (véhicule au départ)")
    print("       │  - '23h34'   → ignoré (heure de passage)")
    print("       ▼")
    if gtfs:
        print("  [Classement par heure de départ théorique (GTFS)]")
        print("       │  ✓ Chaque course classée à son heure de départ au terminus")
        print("       │  ✓ Évite l'effet 'boule de neige' des retards cumulés")
        print("       │  ✓ trip_count stable basé sur les courses distinctes")
    else:
        print("  [Classement de secours par première observation]")
        print("       │  ⚠ Approximation : le créneau ne remplace pas l'horaire GTFS")
        print("       │  → Passez --gtfs-username / --gtfs-password pour le GTFS")
    print("       ▼")
    print("  [Calcul des statistiques]")
    print("       │  - trip_count : courses distinctes (largeur de la pyramide)")
    print("       │  - observation_count : mesures réelles (fiabilité des stats)")
    print("       │  - médiane, p90, ratio à l'heure (≤ 2 min)")
    print("       │  - Couleur : vert (≤ 5 min), orange (> 5–15 min), rouge (> 15 min)")
    print("       ▼")
    print("  [JSON agrégé avec métadonnées]")
    print("       │  - generated_at, source_window, hourly_line_stats, trip_journeys")
    print("       │  → Prêt pour UPSERT PostgreSQL (ON CONFLICT DO UPDATE)")
    print("       ▼")
    print("  [Tables hourly_line_stats et trip_journeys]")
    print(f"  Durée lecture/dédoublonnage/agrégation : {aggregation_elapsed_sec:.1f} s")
    print()
    return 0


def main():
    parser = _build_parser()
    args = parser.parse_args()
    _validate_args(parser, args)
    args.output = args.output or args.output_dir / "aggregated_tcl_passages.json"
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"❌ Impossible de créer le répertoire de sortie {args.output.parent}: {error}", file=sys.stderr)
        return 1

    print("="*70)
    print("AGRÉGATION DES DONNÉES TCL")
    print("="*70)
    print()

    gtfs, gtfs_username, gtfs_password = _load_run_gtfs(args)
    if args.require_gtfs and not gtfs:
        print("❌ GTFS requis mais indisponible; aucun agrégat n'a été écrit.", file=sys.stderr)
        return 1
    if args.daily_import and not gtfs:
        print("❌ --daily-import exige un GTFS exploitable; aucune donnée n'a été importée.", file=sys.stderr)
        return 1
    print()

    if args.daily_import and args.catch_up:
        return _run_catch_up(args, gtfs, gtfs_username, gtfs_password)
    if args.daily_import:
        return _run_daily_import(
            args,
            gtfs,
            gtfs_username,
            gtfs_password,
        )

    return _run_export(args, gtfs, gtfs_username, gtfs_password)


if __name__ == "__main__":
    sys.exit(main())
