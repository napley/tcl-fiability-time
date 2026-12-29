"""Pipeline journalier : agrégation et import date de service par date de service."""

import time
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from pathlib import Path

from scripts.alerts_loader import extract_service_alerts
from scripts.collection_gaps import detect_capture_gaps, detect_collection_incidents
from scripts.aggregation.hourly import aggregate_by_hour, annotate_stats_with_alerts
from scripts.aggregation.positions import measure_service_date
from scripts.aggregation.reporting import display_service_date_summary, stop_delay_summary
from scripts.aggregation.service_dates import (
    capture_time_in_paris,
    latest_gtfs_service_time,
    service_date_close_time,
    service_date_for_observation,
)
from scripts.aggregation.store import DailyPassageBucket, DeduplicatedPassageStore
from scripts.planned_service import PlannedService


SERVICE_DATE_CACHE_MAX = 1_000_000


def aggregate_and_import_by_service_date(
    snapshots: Iterable[tuple[datetime, str, list[dict]]],
    gtfs: dict,
    work_dir: Path,
    import_batch,
    line_filter: str | None = None,
    alerts: list[dict] | None = None,
    close_buffer: timedelta = timedelta(hours=2, minutes=10),
    verbose: bool = False,
    gap_threshold: timedelta = timedelta(minutes=5),
    import_gaps=None,
    service_date_filter: date | None = None,
    service_date_from_filter: date | None = None,
    service_date_to_filter: date | None = None,
    replace_full_service_dates: bool | None = None,
    previous_capture_time: datetime | None = None,
    failure_times: list[datetime] | None = None,
    vehicle_tracks_for: Callable[[date], dict] | None = None,
    shapes_for: Callable[[date], dict | None] | None = None,
) -> dict:
    """Aggregate and import complete service-date batches while streaming snapshots once.

    `vehicle_tracks_for(date de service)` renvoie les positions GPS de ses courses
    (`positions.load_vehicle_tracks`) ; None : aucune position lue (V1 inchangée).
    `shapes_for(date de service)` renvoie les tracés WFS en vigueur par ligne
    (`shape_matching.load_shapes`), pour les écarts au tracé officiel ; None : pas de détection.

    Un passage rattaché à une date déjà importée (annonce anormale capturée après la
    fermeture de la journée, ex. une course du soir publiée le lendemain matin) est
    écarté sans arrêter l'import : `late_observations` en donne le détail (une entrée
    par passage distinct, avec le nombre de captures) pour l'avertissement final.
    """
    if not gtfs:
        raise ValueError("Le traitement journalier exige le GTFS statique")
    if close_buffer < timedelta(0):
        raise ValueError("La marge de fermeture des journées ne peut pas être négative")
    if gap_threshold <= timedelta(0):
        raise ValueError("Le seuil de détection des coupures doit être supérieur à zéro")
    if service_date_filter and (service_date_from_filter or service_date_to_filter):
        raise ValueError("La date de service exacte ne peut pas être combinée à une plage")
    if (
        service_date_from_filter
        and service_date_to_filter
        and service_date_from_filter > service_date_to_filter
    ):
        raise ValueError("La date de début de service doit précéder la date de fin")
    service_date_filter = (
        service_date_filter.isoformat() if service_date_filter is not None else None
    )
    service_date_from_filter = (
        service_date_from_filter.isoformat()
        if service_date_from_filter is not None else None
    )
    service_date_to_filter = (
        service_date_to_filter.isoformat()
        if service_date_to_filter is not None else None
    )

    def matches_service_date(value: str) -> bool:
        return not (
            (service_date_filter and value != service_date_filter)
            or (service_date_from_filter and value < service_date_from_filter)
            or (service_date_to_filter and value > service_date_to_filter)
        )

    work_dir.mkdir(parents=True, exist_ok=True)
    latest_service_times = {}
    trip_schedule_cache = {}
    # Journée de service de chaque passage distinct (ligne, course, heure annoncée) : un même
    # passage revient dans 20 à 30 captures successives ; recalculer sa journée prenait près
    # d'un cinquième du calcul. Vidé au-delà de SERVICE_DATE_CACHE_MAX (mémoire bornée).
    service_date_cache: dict[tuple[str, str, str], str | None] = {}
    buckets: dict[str, DailyPassageBucket] = {}
    completed_dates = set()
    imported_dates = []
    imported_stats_count = 0
    imported_journeys_count = 0
    snapshots_count = 0
    raw_passages_count = 0
    late_observations: dict[tuple, dict] = {}
    # Dernière capture avant les sources lues : une coupure qui a commencé avant
    # le début de la lecture est ainsi détectée dès la première capture.
    previous_snapshot_time = previous_capture_time
    collection_gaps = []
    # Captures lues : (horodatage, vide alors que des courses sont prévues). La capture
    # antérieure à la lecture compte comme normale (contenu non relu).
    capture_states = [(previous_capture_time, False)] if previous_capture_time else []
    planned_service = PlannedService(lambda _calendar_date: gtfs)
    persisted_incidents = set()
    if replace_full_service_dates is None:
        replace_full_service_dates = bool(
            (service_date_filter or service_date_from_filter or service_date_to_filter)
            and not line_filter
        )
    started_at = time.perf_counter()

    def detected_incidents() -> list[dict]:
        return detect_collection_incidents(capture_states, gap_threshold, failure_times or ())

    def persist_detected_gaps() -> None:
        """Enregistre les incidents (coupures et flux vides, fusionnés) nouveaux ou modifiés.

        Appelé après chaque date importée, puis en fin de lecture : un pipeline
        interrompu ne perd pas les incidents déjà vus. Les marqueurs d'échec d'un
        intervalle sont lus avant la capture qui le clôt (sources parcourues dans
        l'ordre chronologique) : la cause est donc connue au moment de l'enregistrement.
        Un incident encore en cours est enregistré tel quel puis remplacé par sa version
        prolongée : en base, un incident remplace ceux qui le chevauchent.
        """
        if import_gaps is None:
            return
        new_incidents = [
            incident for incident in detected_incidents()
            if (incident["gap_start_at"], incident["gap_end_at"], incident["cause"])
            not in persisted_incidents
        ]
        if new_incidents:
            import_gaps(new_incidents)
            persisted_incidents.update(
                (incident["gap_start_at"], incident["gap_end_at"], incident["cause"])
                for incident in new_incidents
            )

    def flush_service_date(service_date: str) -> None:
        nonlocal imported_stats_count, imported_journeys_count
        bucket = buckets.pop(service_date)
        try:
            # V2 : positions des véhicules de la date (départ et arrivée mesurés, plan V2 étape 3).
            vehicle_tracks = (
                vehicle_tracks_for(date.fromisoformat(service_date)) if vehicle_tracks_for else {}
            )
            shapes_by_line = (
                shapes_for(date.fromisoformat(service_date)) if shapes_for and vehicle_tracks else None
            )
            measured, measure_counts = measure_service_date(
                vehicle_tracks, gtfs, date.fromisoformat(service_date), shapes_by_line
            )
            if vehicle_tracks_for:
                print(
                    f"  Positions des véhicules : {len(vehicle_tracks)} course(s) suivie(s) par GPS, "
                    f"{measure_counts['departs']} départ(s) et {measure_counts['arrivees']} arrivée(s) "
                    f"mesurés (dont {measure_counts['arrivees_relais']} arrivée(s) par la course suivante "
                    f"du véhicule, {measure_counts['arrivees_approche']} en approche du terminus), "
                    f"{measure_counts['trajets_modifies']} trajet(s) modifié(s), "
                    f"{measure_counts['ecartes']} mesure(s) écartée(s) par les garde-fous"
                )
                if shapes_by_line:
                    print(f"  Écarts au tracé officiel : {measure_counts['courses_deviees']} course(s) de bus")
            del vehicle_tracks
            bucket.flush()
            store = DeduplicatedPassageStore(bucket.connection, bucket.raw_passages_count)
            stats_list, parsing_stats, trip_journeys = aggregate_by_hour(
                store,
                line_filter=line_filter,
                gtfs=gtfs,
                raw_passages_count=bucket.raw_passages_count,
                already_deduplicated=True,
                # Date close : toutes les courses prévues, même des lignes jamais vues.
                complete_service_dates=[service_date],
                measured_endpoints={(service_date, trip_id): value for trip_id, value in measured.items()},
            )
            if vehicle_tracks_for:
                # Repli GPS : retenu seulement sans arrivée mesurée ni estimation `E`.
                measure_counts["arrivees_repli_gps"] = sum(
                    journey.get("end_delay_source") == "repli_gps" for journey in trip_journeys
                )
                print(
                    f"  Repli GPS : {measure_counts['arrivees_repli_gps']} arrivée(s) estimée(s) "
                    "d'après la dernière position du véhicule"
                )
            print(stop_delay_summary(trip_journeys))
            if not stats_list:
                print(f"⚠ Aucune statistique exploitable pour le {service_date}; lot non importé")
                return

            if alerts:
                annotate_stats_with_alerts(stats_list, alerts)
            service_alerts = []
            if alerts:
                reference_date = datetime.strptime(f"{service_date} 00:00:00", "%Y-%m-%d %H:%M:%S")
                service_alerts = extract_service_alerts(alerts, service_date, reference_date)

            replacement_scopes = [
                (date.fromisoformat(scope["service_date"]), scope["line_id"])
                for scope in parsing_stats["replacement_scopes"]
            ]
            if replace_full_service_dates:
                import_batch(
                    stats_list,
                    service_alerts,
                    trip_journeys,
                    replacement_scopes,
                    replace_full_service_date=True,
                )
            else:
                import_batch(stats_list, service_alerts, trip_journeys, replacement_scopes)
            imported_dates.append(service_date)
            imported_stats_count += len(stats_list)
            imported_journeys_count += len(trip_journeys)
            print(
                f"✓ {service_date} importé : {len(stats_list)} statistiques, "
                f"{len(trip_journeys)} courses, {len(replacement_scopes)} périmètres"
            )
            display_service_date_summary(
                service_date, stats_list, trip_journeys, verbose=verbose
            )
            persist_detected_gaps()
        finally:
            bucket.close()
            completed_dates.add(service_date)

    try:
        for snapshot_time, source_label, passages in snapshots:
            snapshots_count += 1
            if previous_snapshot_time is not None:
                new_gaps = detect_capture_gaps(
                    (previous_snapshot_time, snapshot_time), gap_threshold
                )
                for gap in new_gaps:
                    local_start = capture_time_in_paris(gap["gap_start_at"])
                    local_end = capture_time_in_paris(gap["gap_end_at"])
                    print(
                        f"⚠ Coupure de collecte détectée : "
                        f"{local_start:%d/%m %H:%M} → {local_end:%d/%m %H:%M} "
                        f"({gap['duration_seconds'] / 60:.1f} min)",
                        flush=True,
                    )
            previous_snapshot_time = snapshot_time
            capture_states.append((
                snapshot_time,
                not passages
                and planned_service.is_running(
                    capture_time_in_paris(snapshot_time).replace(tzinfo=None)
                ) is True,
            ))
            if verbose or snapshots_count == 1 or snapshots_count % 100 == 0:
                print(
                    f"  Instantanés lus : {snapshots_count} (dernier : {source_label})",
                    flush=True,
                )
            for passage in passages:
                if not isinstance(passage, dict):
                    continue
                raw_passages_count += 1
                line_id = str(passage.get("ligne", "")).strip()
                if line_filter and line_id != line_filter:
                    continue
                cache_key = (
                    line_id, str(passage.get("coursetheorique", "")), str(passage.get("heurepassage", "")),
                )
                if cache_key in service_date_cache:
                    service_date = service_date_cache[cache_key]
                else:
                    service_date = service_date_for_observation(
                        passage, gtfs, trip_schedule_cache
                    )
                    if len(service_date_cache) >= SERVICE_DATE_CACHE_MAX:
                        service_date_cache.clear()
                    service_date_cache[cache_key] = service_date
                if service_date is None:
                    continue
                if not matches_service_date(service_date):
                    continue
                if service_date in completed_dates:
                    key = (
                        service_date, line_id, str(passage.get("coursetheorique", "")).strip(),
                        str(passage.get("id", "")).strip(), str(passage.get("heurepassage", "")),
                    )
                    if key not in late_observations:
                        late_observations[key] = {
                            "service_date": service_date,
                            "line_id": line_id,
                            "trip_id": key[2],
                            "stop_id": key[3],
                            "heurepassage": key[4],
                            "type": str(passage.get("type", "")),
                            "first_capture": capture_time_in_paris(snapshot_time).isoformat(
                                timespec="minutes"
                            ),
                            "captures": 0,
                        }
                        print(
                            f"⚠ Passage du {service_date} capturé après l'import de cette date, "
                            f"écarté : ligne {line_id}, course {key[2]}, arrêt {key[3]}, "
                            f"passage {key[4]} ({passage.get('type', '?')})",
                            flush=True,
                        )
                    late_observations[key]["captures"] += 1
                    if passage.get("type") == "E":
                        late_observations[key]["type"] = "E"
                    continue
                if service_date not in buckets:
                    buckets[service_date] = DailyPassageBucket(service_date, work_dir)
                passage_with_time = dict(passage)
                passage_with_time["_snapshot_time"] = snapshot_time
                buckets[service_date].add(passage_with_time)

            capture_time = capture_time_in_paris(snapshot_time)
            due_dates = []
            for service_date in buckets:
                if service_date not in latest_service_times:
                    latest_service_times[service_date] = latest_gtfs_service_time(
                        gtfs, service_date
                    )
                if service_date_close_time(
                    service_date, latest_service_times[service_date], close_buffer
                ) <= capture_time:
                    due_dates.append(service_date)
            due_dates.sort()
            for service_date in due_dates:
                flush_service_date(service_date)

        for service_date in sorted(buckets):
            flush_service_date(service_date)
        # Tous les incidents de la lecture (résultat), puis enregistrement de ceux
        # qui ne l'ont pas encore été avec une date importée.
        collection_gaps.extend(detected_incidents())
        persist_detected_gaps()
    except Exception:
        for bucket in buckets.values():
            bucket.close()
        buckets.clear()
        raise

    return {
        "service_dates": imported_dates,
        "stats_count": imported_stats_count,
        "journeys_count": imported_journeys_count,
        "snapshots_count": snapshots_count,
        "raw_passages_count": raw_passages_count,
        "collection_gaps": collection_gaps,
        "late_observations": list(late_observations.values()),
        "elapsed_sec": round(time.perf_counter() - started_at, 3),
    }
