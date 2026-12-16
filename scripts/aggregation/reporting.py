"""Affichage console des résultats et résumés journaliers."""

import statistics
from collections import defaultdict

from scripts.alerts_loader import get_perturbations_for_line, summarize_alerts


def _format_duration_delta(delta_sec: float | int | None) -> str:
    if delta_sec is None:
        return "—"
    return f"{delta_sec / 60:+.1f}".replace(".", ",").replace("-", "−") + " min"

def stop_delay_summary(trip_journeys: list[dict]) -> str:
    """Ligne du journal sur les retards à chaque arrêt (V3) : courses par source, et part des
    arrêts datés parmi ceux des courses qui ont des retards par arrêt."""
    records = [journey["stop_delays"] for journey in trip_journeys if journey.get("stop_delays")]
    measured = sum(record["source"] == "mesure" for record in records)
    stops = sum(len(record["delay_sec"]) for record in records)
    dated = sum(delay is not None for record in records for delay in record["delay_sec"])
    share = f"{100 * dated / stops:.0f}".replace(".", ",") if stops else "0"
    return (
        f"  Retards par arrêt : {measured} course(s) mesurée(s) par GPS, "
        f"{len(records) - measured} estimée(s), {share} % des arrêts datés"
    )


def _is_diagnostic_slot(stat: dict) -> bool:
    trip_count = stat.get("trip_count", 0)
    estimated_count = stat.get("estimated_trip_count", 0)
    scheduled_count = stat.get("scheduled_trip_count", 0)
    return (
        estimated_count < trip_count
        or (trip_count == 0 and scheduled_count > 0)
        or stat.get("status_color") in {"bleu", "rouge"}
    )

def _print_diagnostic_slots(stats: list[dict]) -> None:
    print("    Heure  Destination / sens                 Écart durée  Courses estimées/observées  Statut")
    for stat in sorted(stats, key=lambda item: (item["hour_slot"], item["direction_id"])):
        emoji = {"vert": "🟢", "orange": "🟠", "rouge": "🔴", "bleu": "🔵"}.get(
            stat.get("status_color"), "⚪"
        )
        alert_marker = " ⚠" if stat.get("has_alert") else ""
        coverage = f"{stat.get('estimated_trip_count', 0)}/{stat.get('trip_count', 0)}"
        print(
            f"    {stat['hour_slot']:02d}h    {stat['direction_id'][:32]:<32} "
            f"{_format_duration_delta(stat.get('median_duration_delta_sec')):<12} "
            f"{coverage:<26} {emoji} {stat.get('status_color', 'indisponible')}"
            f"{alert_marker}"
            + (
                f" ({stat['scheduled_trip_count']} départ(s) GTFS sans observation)"
                if stat.get("trip_count", 0) == 0 and stat.get("scheduled_trip_count", 0) > 0
                else ""
            )
        )

def display_service_date_summary(
    service_date: str,
    stats_list: list[dict],
    trip_journeys: list[dict],
    verbose: bool = False,
) -> None:
    """Affiche un résumé compact par ligne et les créneaux de diagnostic d'une date."""
    stats_by_line = defaultdict(list)
    journeys_by_line = defaultdict(list)
    for stat in stats_list:
        stats_by_line[stat["line_id"]].append(stat)
    for journey in trip_journeys:
        journeys_by_line[journey["line_id"]].append(journey)

    print(f"\n📅 Date de service {service_date}")
    print("   Ligne  Courses estimées/observées  Écart médian des courses  Créneaux")
    for line_id in sorted(stats_by_line):
        line_stats = stats_by_line[line_id]
        deltas = [
            journey["duration_delta_sec"]
            for journey in journeys_by_line[line_id]
            if journey.get("duration_delta_sec") is not None
        ]
        median_delta = statistics.median(deltas) if deltas else None
        observed_count = sum(stat.get("trip_count", 0) for stat in line_stats)
        estimated_count = sum(stat.get("estimated_trip_count", 0) for stat in line_stats)
        diagnostic_slots = [stat for stat in line_stats if _is_diagnostic_slot(stat)]
        print(
            f"   {line_id:<6} {estimated_count:>4}/{observed_count:<22} "
            f"{_format_duration_delta(median_delta):<24} {len(line_stats)}"
        )

        detail_slots = line_stats if verbose else diagnostic_slots[:10]
        if detail_slots:
            label = "Détail horaire" if verbose else "Créneaux incomplets/atypiques"
            print(f"    {label} :")
            _print_diagnostic_slots(detail_slots)
            omitted_count = len(diagnostic_slots) - len(detail_slots) if not verbose else 0
            if omitted_count > 0:
                print(
                    f"    … {omitted_count} autre(s) créneau(x) omis; "
                    "utilisez --verbose pour tout afficher."
                )
        elif not verbose:
            print("    Aucun créneau incomplet ou atypique.")

def display_results(stats_list: list[dict], alerts: list[dict] | None = None) -> None:
    """Affiche les résultats agrégés en console, avec les alertes actives si disponibles."""

    if not stats_list:
        print("\nAucune donnée à afficher.")
        return

    # Regrouper par date de service et ligne pour ne pas mélanger les journées.
    by_service_date_line = defaultdict(list)
    for stat in stats_list:
        service_date = stat.get("service_date") or "date inconnue"
        by_service_date_line[(service_date, stat["line_id"])].append(stat)

    print(f"\n{'='*70}")
    print(f"RÉSULTATS AGRÉGÉS — {len(stats_list)} créneaux horaires")
    if alerts:
        summary = summarize_alerts(alerts)
        print(f"(avec {summary['active_count']} alertes actives sur le réseau)")
    print(f"{'='*70}\n")

    for service_date, line_id in sorted(by_service_date_line):
        line_stats = by_service_date_line[(service_date, line_id)]

        # Afficher les alertes pour cette ligne
        if alerts:
            perturbations = get_perturbations_for_line(alerts, line_id)
            if perturbations:
                print(f"⚠️  Ligne {line_id} : {len(perturbations)} perturbation(s) active(s)")
                for p in perturbations[:3]:
                    print(f"   • {p.get('titre', '')}")
                    cause = p.get('cause', '')
                    if cause:
                        print(f"     Cause : {cause}")
                print()

        # Trouver les directions uniques
        directions = set(s["direction_id"] for s in line_stats)

        for direction in sorted(directions):
            dir_stats = [s for s in line_stats if s["direction_id"] == direction]

            print(f"📅 Date de service {service_date} — Ligne {line_id} — {direction}")
            header = "   {:<8} {:<14} {:<20} {}".format(
                "Heure", "Écart durée", "Courses estimées/observées", "Couleur"
            )
            print(header)
            print(f"   {'-'*60}")

            for stat in sorted(dir_stats, key=lambda x: x["hour_slot"]):
                hour = f"{stat['hour_slot']:02d}h"
                duration_delta_label = _format_duration_delta(
                    stat.get("median_duration_delta_sec")
                )
                journey_coverage = f"{stat.get('estimated_trip_count', 0)}/{stat['trip_count']}"

                emoji = {
                    "bleu": "🔵", "vert": "🟢", "orange": "🟠", "rouge": "🔴"
                }.get(stat["status_color"], "⚪")
                alert_marker = " ⚠️" if stat.get('has_alert') else ""

                print(
                    f"   {hour:<8} {duration_delta_label:<14} {journey_coverage:<20} "
                    f"{emoji} {stat['status_color']}{alert_marker}"
                )

            print()
