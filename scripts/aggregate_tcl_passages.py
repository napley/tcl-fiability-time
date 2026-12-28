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
import zipfile
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    # Lancement direct (python3 scripts/aggregate_tcl_passages.py) : rendre `scripts` importable.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.env_files import gtfs_dir, load_env_files, shapes_dir, sources_dir, state_file, vehicles_dir
from scripts.alerts_loader import (
    AlertBook,
    get_perturbations_for_line,
    load_alerts,
    service_alerts_for_dates,
    summarize_alerts,
)
from scripts.gtfs_loader import load_gtfs, load_gtfs_file
from scripts.progress import with_archive_progress
from scripts.task_status import record_attempt, record_success
from scripts.snapshot_lock import snapshot_directory_lock
from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, file_sha256, list_versions, plan_versions, select_version
from scripts.planned_offer import planned_offer_rows, summarize as summarize_planned_offer
from scripts.aggregation.constants import MAX_TERMINAL_UPDATE_AGE, PARIS_TIMEZONE
from scripts.aggregation.hourly import aggregate_by_hour, annotate_stats_with_alerts
from scripts.aggregation.pipeline import aggregate_and_import_by_service_date
from scripts.aggregation.positions import load_vehicle_tracks
from scripts.pattern_shapes import shapes_version
from scripts.shape_matching import load_shapes
from scripts.aggregation.service_dates import latest_gtfs_service_time, service_date_close_time
from scripts.aggregation.reporting import display_results
from scripts.aggregation.sources import (
    capture_dates_in_sources,
    capture_window_for_service_dates,
    count_archived_snapshots,
    find_snapshot_archives,
    find_snapshot_files,
    iter_alert_snapshots,
    iter_snapshot_documents,
    last_capture_before,
    service_dates_for_capture_dates,
)
from scripts.aggregation.store import deduplicate_passages_on_disk  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Import fait, mais des passages estimés ont été écartés (capturés après l'import de leur date) :
# code distinct pour que le service passe en échec et que l'alerte (OnFailure=) parte,
# alors que l'état du rattrapage est bien mis à jour.
IMPORTED_WITH_WARNINGS_EXIT = 3


def late_observations_exit(late: list[dict]) -> int:
    """Code de sortie selon les passages écartés : 3 si l'un d'eux est estimé en temps réel (`E`).

    Un horaire théorique (`T`) écarté ne fait perdre aucune mesure : le journal suffit.
    """
    return IMPORTED_WITH_WARNINGS_EXIT if any(item["type"] == "E" for item in late) else 0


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


def _shapes_loader(directory: Path) -> Callable[[date], dict | None] | None:
    """Tracés WFS en vigueur à une date de service, par ligne (`pattern_shapes.shapes_version`),
    une seule version gardée en mémoire ; dossier absent : avertissement, pas de détection des
    écarts au tracé officiel."""
    if not directory.is_dir():
        print(f"⚠ Tracés des lignes introuvables ({directory}) : écarts au tracé officiel non détectés.")
        return None
    loaded: dict = {}

    def shapes_for(service_day: date) -> dict | None:
        valid_from, paths = shapes_version(directory, service_day)
        if not paths:
            return None
        if loaded.get("version") != valid_from:
            loaded.clear()
            loaded.update(version=valid_from, shapes=load_shapes(paths))
        return loaded["shapes"]

    return shapes_for


def _run_daily_import(args, gtfs, gtfs_username, gtfs_password) -> int:
    archives = find_snapshot_archives(args.input_dir)
    json_files = find_snapshot_files(args.input_dir)
    if not json_files and not archives:
        print("❌ Aucun instantané JSON ni archive trouvé.", file=sys.stderr)
        return 1

    # Alertes : relevés archivés par la collecte pendant la période lue, complétés
    # par le flux actuel (utile pour les journées antérieures aux relevés).
    alert_book = AlertBook()
    alerts = alert_book.alerts
    if gtfs_username and gtfs_password:
        print("Chargement des alertes trafic actuelles...")
        live_alerts = load_alerts(username=gtfs_username, password=gtfs_password)
        if live_alerts:
            alert_book.add(datetime.now(timezone.utc).replace(tzinfo=None), live_alerts, from_snapshot=False)
            print(f"  ✓ {summarize_alerts(live_alerts)['active_count']} alertes actives")
    else:
        print("⚠ Alertes actuelles non chargées (identifiants Grand Lyon absents)")

    if args.service_date:
        print(f"Filtre : date de service GTFS {args.service_date.isoformat()}")
    elif args.service_date_from or args.service_date_to:
        print(
            "Filtre : dates de service GTFS "
            f"{args.service_date_from or 'début'} → {args.service_date_to or 'fin'}"
        )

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
            + " : ces dates ne sont pas traitées.",
            file=sys.stderr,
        )

    def source_documents(capture_date_from, capture_date_to):
        if capture_date_from or capture_date_to:
            print(
                "Captures lues (UTC) : "
                f"{capture_date_from or 'début'} → {capture_date_to or 'fin'}"
            )
        for snapshot_time, source_path, member_name, passages in iter_snapshot_documents(
            args.input_dir, capture_date_from, capture_date_to, failure_times.append, alert_book.add
        ):
            if member_name is not None:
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
            from scripts.import_to_db import (
                database_config, import_rows, validate_data, validate_trip_stop_delays,
            )
        except ImportError as error:
            try:
                from import_to_db import (
                    database_config, import_rows, validate_data, validate_trip_stop_delays,
                )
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
            trip_stop_delays=validate_trip_stop_delays(journeys),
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

    # V2 : positions des véhicules (départ et arrivée mesurés) ; dossier absent : V1 seule.
    vehicles_available = args.vehicles_dir.is_dir()
    if not vehicles_available:
        print(f"⚠ Positions des véhicules introuvables ({args.vehicles_dir}) : "
              "départs et arrivées estimés seulement.")
    # Écarts au tracé officiel : tracés WFS en vigueur à chaque date, une version en mémoire.
    shapes_for = _shapes_loader(args.shapes_dir) if vehicles_available else None
    result = {
        "stats_count": 0, "journeys_count": 0, "snapshots_count": 0,
        "raw_passages_count": 0, "late_observations": [], "elapsed_sec": 0.0,
    }
    imported_service_dates = []
    # Verrou partagé : l'archivage quotidien de la collecte attend la fin de la lecture.
    stops_stored: set[str] = set()  # versions du GTFS dont les arrêts sont enregistrés
    with snapshot_directory_lock(args.input_dir, exclusive=False):
        for load_group_gtfs, group_key, group_path, group_from, group_to in groups:
            if group_from or group_to:
                print(f"\n── Dates de service {group_from or 'début'} → {group_to or 'fin'}")
            # Une seule version en mémoire à la fois (en plus de la courante) : la précédente
            # n'est plus référencée quand celle-ci se charge.
            group_gtfs = vehicle_tracks_for = None
            group_gtfs = load_group_gtfs()
            if not group_gtfs:
                print(f"❌ Version GTFS illisible : {group_path}", file=sys.stderr)
                return 1
            if group_key not in stops_stored:
                stops_stored.add(group_key)
                _store_stops(group_gtfs)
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
            vehicle_tracks_for = (
                (lambda service_day, gtfs_version=group_gtfs:
                    load_vehicle_tracks(args.vehicles_dir, service_day, gtfs_version))
                if vehicles_available else None
            )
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
                        vehicle_tracks_for=vehicle_tracks_for,
                        shapes_for=shapes_for,
                    )
            except (OSError, ValueError, RuntimeError, sqlite3.Error, tarfile.TarError, EOFError) as error:
                print(f"❌ Le pipeline journalier a échoué; les archives restent en place : {error}", file=sys.stderr)
                return 1
            finally:
                snapshot_iterator.close()
            for key in result:
                result[key] += group_result[key]
            imported_service_dates.extend(group_result["service_dates"])
    result["elapsed_sec"] = round(result["elapsed_sec"], 3)
    _record_service_dates(args.gtfs_dir, imported_service_dates)

    if not result["stats_count"]:
        if not args.catch_up:
            print("❌ Aucune statistique importée; les archives sont conservées.", file=sys.stderr)
            return 1
        print("⚠ Aucune statistique importée pour ces dates (collecte absente ?).", file=sys.stderr)

    print(f"Alertes : {alert_book.snapshot_count} relevé(s) archivé(s) lu(s), {len(alerts)} alerte(s) connue(s).")

    print(
        f"Pipeline terminé : {result['snapshots_count']} instantanés, "
        f"{result['raw_passages_count']} passages, {result['stats_count']} statistiques, "
        f"{result['journeys_count']} courses importées en {result['elapsed_sec']} s."
    )
    late = result["late_observations"]
    if late:
        print(
            f"⚠ {len(late)} passage(s) capturé(s) après l'import de leur date, écarté(s) "
            "(annonces anormales ; les dates importées restent complètes) :",
            file=sys.stderr,
        )
        for item in late[:20]:
            print(
                f"  {item['service_date']} ligne {item['line_id']} course {item['trip_id']} "
                f"arrêt {item['stop_id']} passage {item['heurepassage']} ({item['type']}), "
                f"vu dès {item['first_capture']} dans {item['captures']} capture(s)",
                file=sys.stderr,
            )
        if len(late) > 20:
            print(f"  … et {len(late) - 20} autre(s).", file=sys.stderr)
    return late_observations_exit(late)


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
    # Seule l'exécution planifiée (--record-task) inscrit ses passages dans le statut public.
    task = getattr(args, "record_task", None)
    if task:
        record_attempt(task, None)
    args.service_date_from, args.service_date_to = start, last_closed
    try:
        status = _run_daily_import(args, gtfs, gtfs_username, gtfs_password)
    except Exception:
        if task:
            record_attempt(task, False)
        raise
    if status in (0, IMPORTED_WITH_WARNINGS_EXIT):
        _write_last_imported_service_date(args.state_file, last_closed)
        print(f"✓ État mis à jour : dernière date importée {last_closed}")
        if task:
            record_success(task)
    elif task:
        record_attempt(task, False)
    return status


def _record_service_dates(gtfs_directory: Path, service_dates: list[str]) -> None:
    """Après l'import : heure du calcul et version du GTFS de chaque journée, puis offre prévue.

    Sans effet sur le code de sortie : un échec laisse ces informations absentes ou
    anciennes (l'offre se recalcule avec `make planned-offer`, sans relancer le pipeline).
    """
    if not service_dates:
        return
    from scripts.import_to_db import database_config, import_planned_offer, record_service_date_imports

    versions = list_versions(gtfs_directory, migrate_current=False)
    days = sorted({date.fromisoformat(value) for value in service_dates})
    imported_at = datetime.now(timezone.utc).isoformat()
    runs = []
    for day in days:
        # Même choix que le pipeline (_plan_gtfs_groups) ; sans historique, version inconnue.
        version = select_version(versions, day) if versions else None
        runs.append({
            "service_date": day.isoformat(),
            "imported_at": imported_at,
            "gtfs_first_seen": version.first_seen.isoformat() if version else None,
            "gtfs_sha256": version.sha256 if version else None,
        })
    try:
        record_service_date_imports(runs, database_config())
    except RuntimeError as error:
        print(f"⚠ Heure du calcul non enregistrée : {error}", file=sys.stderr)

    if not versions:
        print("⚠ Offre prévue non calculée : aucune version du GTFS archivée.")
        return
    try:
        rows = planned_offer_rows(versions, days)
        import_planned_offer(rows, days, database_config())
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as error:
        print(f"⚠ Offre prévue non enregistrée : {error}", file=sys.stderr)
        return
    print("Offre prévue (comparée à la version du GTFS d'une semaine avant) :")
    print("\n".join(summarize_planned_offer(rows)))


def _store_stops(gtfs: dict) -> None:
    """Référentiel des arrêts (table `stops`, V3) d'après une version du GTFS. Un échec est
    signalé sans arrêter le pipeline : les retards par arrêt sont importés quand même."""
    try:
        try:
            from scripts.import_to_db import database_config, import_stops, stop_rows
        except ImportError:
            from import_to_db import database_config, import_stops, stop_rows
        rows = stop_rows(gtfs)
        import_stops(rows, database_config())
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        print(f"⚠ Référentiel des arrêts non enregistré : {error}", file=sys.stderr)
        return
    print(f"  Référentiel des arrêts : {len(rows)} arrêt(s) enregistré(s)")


def _plan_gtfs_groups(args, current_gtfs, requested_from, requested_to):
    """Découpe les dates de service à traiter par version du GTFS en vigueur.

    Renvoie ([(chargement, empreinte, chemin, date_début, date_fin)], dates_sans_gtfs), ou
    (None, []) en cas d'erreur ; `chargement()` lit la version quand son groupe est traité.
    Sans historique de versions, ou si une seule version sert toutes les dates,
    le traitement se fait en une passe avec les filtres demandés.
    """
    versions = list_versions(args.gtfs_dir)
    if not versions:
        return [(lambda: current_gtfs, "courant", "GTFS courant", requested_from, requested_to)], []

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

    def group_for(version, date_from, date_to):
        # Chargée au moment de traiter le groupe, libérée après : une version occupe environ
        # 285 Mo, et un recalcul de 17 jours en chargeait 17 d'un coup (constat du 17/12/2026).
        def load():
            if version.sha256 == current_sha:
                return current_gtfs
            print(f"Chargement de la version GTFS {version.label()}")
            return load_gtfs_file(version.path)
        return (load, version.sha256, str(version.path), date_from, date_to)

    if len(plan) == 1 and not uncovered:
        version = plan[0][0]
        print(f"GTFS utilisé : {version.label()}")
        return [group_for(version, requested_from, requested_to)], []

    groups = []
    for version, dates in plan:
        print(f"GTFS {version.label()} pour {dates[0]} → {dates[-1]}")
        groups.append(group_for(version, dates[0], dates[-1]))
    return groups, uncovered


def _run_sync_alerts(args, username: str | None, password: str | None) -> int:
    """Recalcule les alertes depuis tous les relevés et aligne `service_alerts` dessus.

    Corrige les alertes déjà importées quand les règles changent (alertes `network`
    du 05/12/2026) : l'import quotidien ne fait que mettre à jour ou ajouter.
    """
    try:
        from scripts.import_to_db import database_config, sync_service_alerts
    except ImportError as error:
        raise RuntimeError("Impossible de charger l'importeur PostgreSQL") from error

    print(f"Lecture des relevés d'alertes sous {args.input_dir}...")
    book = AlertBook()
    captured_days: set[date] = set()
    for captured_at, alerts in iter_alert_snapshots(args.input_dir):
        book.add(captured_at, alerts)
        captured_days.add(captured_at.date())
    if not captured_days:
        print("❌ Aucun relevé d'alertes trouvé : rien n'est modifié.", file=sys.stderr)
        return 1
    if username and password:
        live_alerts = load_alerts(username=username, password=password)
        if live_alerts:
            book.add(datetime.now(timezone.utc).replace(tzinfo=None), live_alerts, from_snapshot=False)
    first_day, last_day = min(captured_days), max(captured_days)
    # Heure de Paris en avance sur UTC : un relevé de 23:30 UTC date du lendemain.
    service_dates = [
        (first_day + timedelta(days=offset)).isoformat()
        for offset in range((last_day - first_day).days + 2)
    ]
    service_alerts = service_alerts_for_dates(book.alerts, service_dates)
    print(
        f"  ✓ {book.snapshot_count} relevés du {first_day} au {last_day} : "
        f"{len(service_alerts)} alertes"
    )

    added, obsolete = sync_service_alerts(
        service_alerts,
        database_config(),
        covered_from=datetime.combine(first_day, datetime.min.time()),
        apply=args.apply,
    )
    print(f"  Alertes absentes de la base : {len(added)}")
    print(f"  Alertes en base sans relevé qui les justifie : {len(obsolete)}")
    titles: dict[str, int] = {}
    for _, title in obsolete:
        titles[title] = titles.get(title, 0) + 1
    for title, count in sorted(titles.items(), key=lambda item: -item[1])[:10]:
        print(f"    {count:6d}  {title}")
    if args.apply:
        print(f"✓ {len(service_alerts)} alertes mises à jour ou ajoutées, {len(obsolete)} supprimées.")
    else:
        print("Aperçu seulement : relancez avec --apply pour modifier la base.")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Agrège les instantanés bruts TCL en statistiques horaires"
    )
    parser.add_argument(
        "--input-dir",
        "--data-dir",
        dest="input_dir",
        type=Path,
        default=sources_dir(),
        help=(
            "Répertoire source des instantanés JSON et archives (.tar.xz ou .tar.gz) "
            "(alias historique: --data-dir; défaut: TCL_DATA_DIR, sinon data)"
        ),
    )
    parser.add_argument(
        "--vehicles-dir",
        type=Path,
        default=vehicles_dir(),
        help=(
            "Positions des véhicules pour mesurer départs et arrivées (--daily-import ; "
            "défaut : TCL_VEHICLES_DIR, sinon dossier voisin de TCL_DATA_DIR ; absent : estimations seules)"
        ),
    )
    parser.add_argument(
        "--shapes-dir",
        type=Path,
        default=shapes_dir(),
        help=(
            "Archives des tracés WFS pour repérer les écarts au tracé officiel (--daily-import ; "
            "défaut : TCL_DATA_DIR/shapes ; absent : pas de détection)"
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
        default=gtfs_dir(),
        help="Répertoire du GTFS statique (défaut: TCL_DATA_DIR/gtfs, sinon data/gtfs)",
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
        default=state_file(),
        help="Fichier d'état du rattrapage quotidien (défaut : TCL_DATA_DIR/daily_pipeline_state.json, "
             "sinon data/daily_pipeline_state.json)",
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
        "--sync-alerts",
        action="store_true",
        help=(
            "Recalcule les alertes depuis tous les relevés et aligne la table service_alerts "
            "(aperçu ; --apply pour écrire)"
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Avec --sync-alerts : met à jour, ajoute et supprime les alertes en base",
    )
    parser.add_argument(
        "--record-task",
        choices=["aggregate"],
        default=None,
        help="Enregistre les passages de ce calcul dans le statut public (calcul planifié seulement)",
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
    if args.apply and not args.sync_alerts:
        parser.error("--apply exige --sync-alerts")
    if args.sync_alerts and (args.daily_import or args.date_from or args.date_to or args.line):
        parser.error("--sync-alerts lit tous les relevés : il ne se combine avec aucun autre mode ni filtre")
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
    try:
        json_files = find_snapshot_files(args.input_dir, args.date_from, args.date_to)
        archive_snapshot_counts = {}
        for archive_path in with_archive_progress(find_snapshot_archives(args.input_dir), "Comptage"):
            snapshot_count = count_archived_snapshots(
                archive_path, args.date_from, args.date_to
            )
            if snapshot_count:
                archive_snapshot_counts[archive_path] = snapshot_count
            else:
                print(f"  ⚠ Aucun instantané correspondant à l'intervalle dans {archive_path}")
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
    alert_book = AlertBook()

    def source_passages() -> Iterator[dict]:
        snapshots_read = 0
        for snapshot_time, source_path, member_name, passages in iter_snapshot_documents(
            args.input_dir, args.date_from, args.date_to, on_alerts=alert_book.add
        ):
            snapshots_read += 1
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
            source_passages(),
            args.output.parent,
            line_filter=args.line,
        ) as deduplicated:
            stats_list, parsing_stats, trip_journeys = aggregate_by_hour(
                deduplicated,
                args.line,
                gtfs=gtfs,
                raw_passages_count=deduplicated.raw_passages_count,
                already_deduplicated=True,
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

    # Étape 3 : Alertes (relevés archivés lus avec les captures, plus le flux actuel)
    print("\nÉTAPE 3 : Alertes trafic")
    print(f"  {alert_book.snapshot_count} relevé(s) d'alertes archivé(s) lu(s)")
    if gtfs_username and gtfs_password:
        live_alerts = load_alerts(username=gtfs_username, password=gtfs_password)
        if live_alerts:
            alert_book.add(datetime.now(timezone.utc).replace(tzinfo=None), live_alerts, from_snapshot=False)
    alerts = alert_book.alerts
    if alerts:
        print(f"  ✓ {len(alerts)} alerte(s) connue(s)")
        # Perturbations encore en cours pour les lignes analysées
        lines_to_check = [args.line] if args.line else sorted({s["line_id"] for s in stats_list})
        for line_id in lines_to_check:
            perturbations = get_perturbations_for_line(alerts, line_id)
            if perturbations:
                print(f"  ⚠ {line_id} : {len(perturbations)} perturbation(s)")
                for p in perturbations[:2]:
                    print(f"     • {p.get('titre', '')}")
    else:
        print("  ⚠ Aucune alerte disponible (ni relevé archivé, ni identifiants pour le flux actuel)")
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
        service_alerts_list = service_alerts_for_dates(alerts, service_dates)
        print(f"\nÉTAPE 6 : {len(service_alerts_list)} alerte(s) pour service_alerts")
    else:
        print("\nÉTAPE 6 : Aucune alerte extraite pour service_alerts")

    # Étape 8: Export
    print("\nÉTAPE 7 : Export JSON")
    export_json(stats_list, args.output, source_window, service_alerts_list, trip_journeys)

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
    # Identifiants et réglages : .env du projet, puis /etc/tcl-collect/credentials.
    load_env_files()
    parser = _build_parser()
    args = parser.parse_args()
    _validate_args(parser, args)
    if args.sync_alerts:
        print("SYNCHRONISATION DES ALERTES TRAFIC")
        return _run_sync_alerts(
            args,
            args.gtfs_username or os.environ.get("GRANDLYON_API_USERNAME"),
            args.gtfs_password or os.environ.get("GRANDLYON_API_PASSWORD"),
        )
    args.output = args.output or args.output_dir / "aggregated_tcl_passages.json"
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"❌ Impossible de créer le répertoire de sortie {args.output.parent}: {error}", file=sys.stderr)
        if args.record_task:
            record_attempt(args.record_task, False)
        return 1

    print("="*70)
    print("AGRÉGATION DES DONNÉES TCL")
    print("="*70)
    print()

    gtfs, gtfs_username, gtfs_password = _load_run_gtfs(args)
    if args.require_gtfs and not gtfs:
        print("❌ GTFS requis mais indisponible; aucun agrégat n'a été écrit.", file=sys.stderr)
        if args.record_task:
            record_attempt(args.record_task, False)
        return 1
    if args.daily_import and not gtfs:
        print("❌ --daily-import exige un GTFS exploitable; aucune donnée n'a été importée.", file=sys.stderr)
        if args.record_task:
            record_attempt(args.record_task, False)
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
