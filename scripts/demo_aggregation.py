#!/usr/bin/env python3
"""
Démo : transformation des données brutes TCL en agrégats horaires.

Ce script montre comment les données collectées (fichiers JSON bruts) sont
transformées localement en statistiques horaires prêtes pour la base de données.

Flux de transformation :
  1. Lecture des instantanés JSON d'une journée
  2. Parsing des retards (deux formats : "X min" et "XhYY")
  3. Chargement du GTFS statique (optionnel) pour l'heure de départ théorique
  4. Classement par créneau horaire de départ théorique (GTFS) ou heurepassage (fallback)
  5. Agrégation par (ligne, direction, heure)
  6. Calcul des statistiques (médiane, p90, ratio à l'heure)
  7. Export JSON prêt pour insertion en base de données

Usage :
    python3 scripts/demo_aggregation.py [--data-dir data] [--line T4] [--gtfs-username USER] [--gtfs-password PASS]
"""

import argparse
import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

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
                if key and key not in os.environ:
                    os.environ[key] = value


_load_env()

# Import du module GTFS (optionnel)
# Quand le script est lancé directement (python3 scripts/demo_aggregation.py),
# sys.path[0] pointe vers scripts/, donc on essaie les deux formes d'import.
try:
    from scripts.gtfs_loader import load_gtfs, get_trip_departure_hour, get_trip_departure_hour_by_suffix
except ImportError:
    try:
        from gtfs_loader import load_gtfs, get_trip_departure_hour, get_trip_departure_hour_by_suffix
    except ImportError:
        load_gtfs = None
        get_trip_departure_hour = None
        get_trip_departure_hour_by_suffix = None

# Import du module Alertes (optionnel)
try:
    from scripts.alerts_loader import (
        load_alerts, get_perturbations_for_line, summarize_alerts,
        check_alert_overlap, extract_service_alerts, archive_alerts,
    )
except ImportError:
    try:
        from alerts_loader import (
            load_alerts, get_perturbations_for_line, summarize_alerts,
            check_alert_overlap, extract_service_alerts, archive_alerts,
        )
    except ImportError:
        load_alerts = None
        get_perturbations_for_line = None
        summarize_alerts = None
        check_alert_overlap = None
        extract_service_alerts = None
        archive_alerts = None


def parse_delay(delay_str: str) -> int | None:
    """
    Parse le champ `delaipassage` qui a plusieurs formats :
    - "22 min" → retard de 22 minutes (vrai retard)
    - "-1 min" → avance de 1 minute (retard négatif)
    - "0 min" → à l'heure
    - "Proche" → véhicule au départ, traité comme 0 min
    - "23h34" → heure de passage, pas un retard (à ignorer)
    
    Retourne le retard en secondes, ou None si ce n'est pas un vrai retard.
    """
    delay_str = delay_str.strip()
    
    # Format "Proche" → véhicule au départ, pas de retard significatif
    if delay_str == "Proche":
        return 0
    
    # Format "X min" ou "Xmin" (peut être négatif pour les avances)
    if "min" in delay_str:
        try:
            minutes = int(delay_str.replace("min", "").strip())
            return minutes * 60
        except ValueError:
            return None
    
    # Format "XhYY" → heure de passage, pas un retard
    if "h" in delay_str and len(delay_str) <= 5:
        return None
    
    return None


def parse_snapshot_date(filename: str) -> datetime | None:
    """Extrait la date de l'instantané depuis le nom de fichier."""
    try:
        # Format: 20261121T213325.635086Z.json
        base = filename.replace(".json", "")
        return datetime.strptime(base, "%Y%m%dT%H%M%S.%fZ")
    except ValueError:
        return None


def load_snapshots(data_dir: Path) -> list[dict]:
    """Charge tous les instantanés JSON d'un répertoire."""
    snapshots = []
    json_files = sorted(data_dir.glob("*.json"))
    
    if not json_files:
        print(f"Aucun fichier JSON trouvé dans {data_dir}")
        return snapshots
    
    print(f"Chargement de {len(json_files)} instantanés depuis {data_dir}...")
    
    for json_file in json_files:
        try:
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            if "values" not in data:
                continue
            
            snapshot_time = parse_snapshot_date(json_file.name)
            for passage in data["values"]:
                passage["_snapshot_time"] = snapshot_time
                snapshots.append(passage)
        
        except (json.JSONDecodeError, OSError) as e:
            print(f"  ⚠ Erreur lors de la lecture de {json_file.name}: {e}")
    
    print(f"  → {len(snapshots)} passages chargés au total")
    return snapshots


def deduplicate_passages(snapshots: list[dict]) -> list[dict]:
    """
    Dédoublonne les passages par (date, ligne, direction, trip_id, stop_id, heurepassage).
    
    Comme la collecte poll toutes les 2 minutes, un même passage (course + arrêt)
    apparaît dans plusieurs instantanés successifs. On garde le dernier relevé
    pour chaque combinaison unique, car c'est le plus proche du passage effectif.
    
    La clé de dédoublonnage naturelle est :
    (date_exploitation, line_id, direction_id, trip_id, stop_id, heurepassage_theorique)
    
    Retourne la liste des passages dédoublonnés.
    """
    # Regrouper par clé complète et garder le dernier relevé
    by_key: dict[tuple[str, str, str, str, str, str], dict] = {}
    
    for passage in snapshots:
        line_id = passage.get("ligne", "")
        direction_id = passage.get("direction", "")
        trip_id = passage.get("coursetheorique", "")
        stop_id = str(passage.get("idtarretdestination", ""))
        heurepassage = passage.get("heurepassage", "")
        
        # Extraire la date depuis heurepassage
        date_str = heurepassage[:10] if len(heurepassage) >= 10 else ""
        
        key = (date_str, line_id, direction_id, trip_id, stop_id, heurepassage)
        
        # Garder le dernier relevé (le plus récent)
        if key not in by_key:
            by_key[key] = passage
        else:
            # Comparer les heures de passage pour garder le plus récent
            existing_time = by_key[key].get("heurepassage", "")
            new_time = passage.get("heurepassage", "")
            if new_time > existing_time:
                by_key[key] = passage
    
    deduplicated = list(by_key.values())
    print(f"  → {len(deduplicated)} passages uniques après dédoublonnage")
    return deduplicated


def aggregate_by_hour(
    snapshots: list[dict],
    line_filter: str | None = None,
    gtfs: dict | None = None,
) -> tuple[list[dict], dict]:
    """
    Agrège les passages par (ligne, direction, heure de départ théorique).
    
    Si le GTFS est disponible, chaque course est classée selon son heure de départ
    théorique au terminus (stop_sequence=1 dans stop_times.txt). Sinon, fallback
    sur `heurepassage` (arrêt intermédiaire) qui peut décaler les créneaux.
    
    Les passages sont d'abord dédoublonnés par (date, ligne, direction, trip_id,
    stop_id, heurepassage) pour éviter qu'un bus bloqué 10 minutes ne pèse 5×
    plus lourd dans les stats.
    
    Retourne (stats_list, parsing_stats) où parsing_stats contient les compteurs
    valid_delays_count et ignored_passages_count pour les métadonnées source.
    """
    # Étape 1 : Dédoublonnage
    print("\nDédoublonnage des passages :")
    deduplicated = deduplicate_passages(snapshots)
    
    # Étape 2 : Construire un cache d'heure de départ par course (si GTFS disponible)
    gtfs_available = gtfs is not None and "trip_departure_hours" in gtfs
    suffix_index_available = gtfs is not None and "suffix_index" in gtfs
    if gtfs_available:
        # Pré-calculer les heures de départ pour les courses observées
        # Deux stratégies :
        # 1. Match exact du trip_id dans le GTFS (dates futures couvertes par le GTFS)
        # 2. Match par suffixe (dates passées non couvertes, suffixe stable entre horaires)
        observed_trips = set(p.get("coursetheorique", "") for p in deduplicated)
        gtfs_trip_hours = {}
        suffix_mapped = 0
        for trip_id in observed_trips:
            # Essayer d'abord le match exact
            hour = get_trip_departure_hour(gtfs, trip_id)
            if hour is not None:
                gtfs_trip_hours[trip_id] = hour
            elif suffix_index_available and get_trip_departure_hour_by_suffix is not None:
                # Essayer le match par suffixe
                # Extraire le route_id du trip_id (ex: 550_T4A-1326T_00201048 → T4A)
                # Mais le suffix_index utilise route_id du GTFS (ex: "T4")
                # Il faut donc essayer les route_id possibles
                parts = trip_id.split("_")
                if len(parts) >= 2:
                    # Le route_id est dans la partie avant le premier _
                    # ex: 550_T4A-1326T → on cherche le route_id GTFS
                    # On essaie de deviner le route_id à partir du line_id
                    # Pour l'instant, on itère sur les route_id du suffix_index
                    for route_id, route_suffix_map in gtfs.get("suffix_index", {}).items():
                        hour = get_trip_departure_hour_by_suffix(gtfs, route_id, trip_id)
                        if hour is not None:
                            gtfs_trip_hours[trip_id] = hour
                            suffix_mapped += 1
                            break
        exact_mapped = len(gtfs_trip_hours) - suffix_mapped
        print(f"  ✓ GTFS : {exact_mapped} courses par match exact, {suffix_mapped} par suffixe")
    
    # Regroupement par clé (ligne, direction, heure)
    groups = defaultdict(list)
    
    parsed_count = 0
    skipped_count = 0
    proche_count = 0
    gtfs_mapped_count = 0
    fallback_count = 0
    
    for passage in deduplicated:
        delay_str = passage.get("delaipassage", "")
        delay_sec = parse_delay(delay_str)
        
        if delay_sec is None:
            skipped_count += 1
            continue
        
        # Compter les "Proche" séparément pour information
        if delay_str.strip() == "Proche":
            proche_count += 1
        
        parsed_count += 1
        
        line_id = passage.get("ligne", "")
        direction = passage.get("direction", "")
        
        # Filtrer par ligne si spécifié
        if line_filter and line_id != line_filter:
            continue
        
        trip_id = passage.get("coursetheorique", "")
        
        # Déterminer l'heure de classement
        hour_slot = None
        date_str = None
        
        if gtfs_available and trip_id in gtfs_trip_hours:
            # GTFS : heure de départ théorique au terminus (match exact ou suffixe)
            hour_slot = gtfs_trip_hours[trip_id]
            # Extraire la date depuis heurepassage
            heure_passage = passage.get("heurepassage", "")
            if len(heure_passage) >= 10:
                date_str = heure_passage[:10]
            gtfs_mapped_count += 1
        else:
            # Fallback : heure de passage à l'arrêt intermédiaire
            heure_passage = passage.get("heurepassage", "")
            try:
                dt = datetime.strptime(heure_passage, "%Y-%m-%d %H:%M:%S")
                hour_slot = dt.hour
                date_str = dt.strftime("%Y-%m-%d")
                fallback_count += 1
            except ValueError:
                continue
        
        if hour_slot is None or date_str is None:
            continue
        
        key = (date_str, line_id, direction, hour_slot)
        groups[key].append((delay_sec, trip_id))
    
    print(f"\nParsing des retards (après dédoublonnage) :")
    print(f"  ✓ {parsed_count} retards valides")
    print(f"  ⚠ {skipped_count} ignorés (format 'XhYY' = heure de passage)")
    if proche_count:
        print(f"  ℹ {proche_count} marqués 'Proche' (traités comme 0 min)")
    
    # Afficher le statut du GTFS
    if gtfs_available:
        print(f"  📊 Classement : {gtfs_mapped_count} passages via GTFS, {fallback_count} via fallback (heurepassage)")
    else:
        print(f"  ⚠ GTFS non disponible : classement par heurepassage (arrêt intermédiaire)")
        print(f"    → Les créneaux peuvent être décalés par rapport à l'heure de départ réelle")
    
    # Calcul des statistiques
    # Pour chaque groupe, on a besoin de :
    # - trip_count : nombre de courses distinctes (pour la largeur de la pyramide)
    # - observation_count : nombre de mesures réelles (pour la fiabilité des stats)
    # - delays : les retards pour calculer médiane, p90, ratio
    
    stats_list = []
    
    for (date_str, line_id, direction, hour_slot), observations in sorted(groups.items()):
        # observations est une liste de (delay_sec, trip_id)
        if not observations:
            continue
        
        delays = [obs[0] for obs in observations]
        trip_ids = set(obs[1] for obs in observations)
        
        median_delay = int(statistics.median(delays))
        
        # Calcul du p90
        sorted_delays = sorted(delays)
        p90_index = int(len(sorted_delays) * 0.9)
        p90_delay = sorted_delays[min(p90_index, len(sorted_delays) - 1)]
        
        # Ratio à l'heure : <= 2 min (120 sec) = à l'heure
        # Les avances (négatives) sont aussi considérées comme "à l'heure"
        on_time_count = sum(1 for d in delays if d <= 120)
        on_time_ratio = round(on_time_count / len(delays), 2)
        
        # Couleur selon la médiane (bornes exactes) :
        #   vert   : médiane <= 120 sec (≤ 2 min) — service à l'heure
        #   orange : 120 < médiane <= 300 sec (> 2 min et ≤ 5 min) — retard modéré
        #   rouge  : médiane > 300 sec (> 5 min) — retard important
        if median_delay <= 120:
            status_color = "vert"
        elif median_delay <= 300:
            status_color = "orange"
        else:
            status_color = "rouge"
        
        stat = {
            "service_date": date_str,
            "line_id": line_id,
            "direction_id": direction,
            "hour_slot": hour_slot,
            "trip_count": len(trip_ids),
            "observation_count": len(delays),
            "median_delay_sec": median_delay,
            "p90_delay_sec": p90_delay,
            "on_time_ratio": on_time_ratio,
            "status_color": status_color,
            "has_alert": False,
            "alert_label": "",
        }
        stats_list.append(stat)
    
    parsing_stats = {
        "valid_delays_count": parsed_count,
        "ignored_passages_count": skipped_count,
    }

    return stats_list, parsing_stats


def annotate_stats_with_alerts(
    stats_list: list[dict],
    alerts: list[dict],
    reference_date: datetime | None = None,
) -> None:
    """
    Enrichit chaque créneau horaire avec has_alert et alert_label.

    Pour chaque ligne de stats, vérifie si une alerte active chevauche
    le créneau (date, ligne, heure). Si oui, pose has_alert=True et
    alert_label avec le titre de l'alerte (ou les deux premiers titres
    s'il y a plusieurs alertes).

    Modifie stats_list en place.
    """
    if check_alert_overlap is None:
        return

    if reference_date is None:
        reference_date = datetime.now()

    for stat in stats_list:
        overlapping = check_alert_overlap(
            alerts,
            stat["service_date"],
            stat["line_id"],
            stat["hour_slot"],
            reference_date,
        )

        if overlapping:
            stat["has_alert"] = True
            titles = [a.get("titre", "") for a in overlapping if a.get("titre")]
            if len(titles) == 1:
                stat["alert_label"] = titles[0]
            elif titles:
                stat["alert_label"] = ", ".join(titles[:2])
            else:
                stat["alert_label"] = f"{len(overlapping)} alerte(s) active(s)"


def display_results(stats_list: list[dict], alerts: list[dict] | None = None) -> None:
    """Affiche les résultats agrégés en console, avec les alertes actives si disponibles."""
    
    if not stats_list:
        print("\nAucune donnée à afficher.")
        return
    
    # Regrouper par ligne pour l'affichage
    by_line = defaultdict(list)
    for stat in stats_list:
        by_line[stat["line_id"]].append(stat)
    
    print(f"\n{'='*70}")
    print(f"RÉSULTATS AGRÉGÉS — {len(stats_list)} créneaux horaires")
    if alerts and summarize_alerts is not None:
        summary = summarize_alerts(alerts)
        print(f"(avec {summary['active_count']} alertes actives sur le réseau)")
    print(f"{'='*70}\n")
    
    for line_id in sorted(by_line.keys()):
        line_stats = by_line[line_id]
        
        # Afficher les alertes pour cette ligne
        if alerts and get_perturbations_for_line is not None:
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
            
            print(f"📍 Ligne {line_id} — {direction}")
            header = "   {:<8} {:<10} {:<10} {:<10} {:<8} {:<8} {}".format(
                "Heure", "Mediane", "P90", "A l'heure", "Courses", "Obs", "Couleur"
            )
            print(header)
            print(f"   {'-'*70}")
            
            for stat in sorted(dir_stats, key=lambda x: x["hour_slot"]):
                hour = f"{stat['hour_slot']:02d}h"
                median_min = stat['median_delay_sec'] // 60
                p90_min = stat['p90_delay_sec'] // 60
                on_time = f"{stat['on_time_ratio'] * 100:.0f}%"
                
                emoji = {"vert": "🟢", "orange": "🟠", "rouge": "🔴"}.get(stat['status_color'], "⚪")
                alert_marker = " ⚠️" if stat.get('has_alert') else ""

                print(f"   {hour:<8} {median_min:>3d} min    {p90_min:>3d} min    {on_time:>6}    {stat['trip_count']:>4}    {stat['observation_count']:>4}     {emoji} {stat['status_color']}{alert_marker}")
            
            print()


def export_json(
    stats_list: list[dict],
    output_path: Path,
    source_window: dict,
    service_alerts: list[dict] | None = None,
) -> None:
    """
    Exporte les résultats agrégés en JSON avec métadonnées.

    Le format JSON suit la structure proposée pour UPSERT PostgreSQL :
    - generated_at : horodatage de génération
    - source_window : métadonnées sur les données sources
    - service_alerts : alertes légères pour la table service_alerts
    - hourly_line_stats : tableau des statistiques horaires (avec has_alert, alert_label)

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

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(export_data, f, indent=2, ensure_ascii=False)

    print(f"✅ Données exportées dans {output_path} ({len(stats_list)} lignes)")
    print(f"   → Prêtes pour UPSERT dans la table `hourly_line_stats`")
    if service_alerts:
        print(f"   → {len(service_alerts)} alerte(s) dans `service_alerts`")


def main():
    parser = argparse.ArgumentParser(
        description="Démo : agrégation des données brutes TCL en statistiques horaires"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Répertoire des instantanés JSON (défaut: data)",
    )
    parser.add_argument(
        "--line",
        type=str,
        default=None,
        help="Filtrer par ligne (ex: T4, C3). Par défaut: toutes les lignes.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/aggregated_demo.json"),
        help="Fichier JSON de sortie (défaut: data/aggregated_demo.json)",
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
    
    args = parser.parse_args()
    
    print("="*70)
    print("DÉMO : Transformation des données brutes TCL")
    print("="*70)
    print()
    
    # Étape 0 : Charger le GTFS statique (optionnel)
    gtfs = None
    print("ÉTAPE 0 : Chargement du GTFS statique (optionnel)")
    gtfs_username = args.gtfs_username or os.environ.get("GRANDLYON_API_USERNAME")
    gtfs_password = args.gtfs_password or os.environ.get("GRANDLYON_API_PASSWORD")
    existing_gtfs = Path("data/gtfs/GTFS_TCL.ZIP")
    
    if load_gtfs is not None:
        if gtfs_username and gtfs_password:
            gtfs = load_gtfs(
                gtfs_dir=Path("data/gtfs"),
                username=gtfs_username,
                password=gtfs_password,
            )
            if gtfs:
                print("  ✓ GTFS chargé — classement par heure de départ théorique")
        elif existing_gtfs.exists():
            print("  Chargement du GTFS déjà téléchargé...")
            gtfs = load_gtfs(gtfs_dir=Path("data/gtfs"))
            if gtfs:
                print("  ✓ GTFS chargé — classement par heure de départ théorique")
        else:
            print("  ⚠ GTFS non disponible (pas d'identifiants Grand Lyon)")
            print("    → Classement par heurepassage (arrêt intermédiaire)")
            print("    → Pour le GTFS, passez --gtfs-username / --gtfs-password")
    else:
        print("  ⚠ Module GTFS non disponible (scripts/gtfs_loader.py manquant)")
    print()
    
    # Étape 1: Charger les données brutes
    print("ÉTAPE 1 : Chargement des instantanés bruts")
    print(f"   Répertoire : {args.data_dir}")
    snapshots = load_snapshots(args.data_dir)
    
    if not snapshots:
        print("❌ Aucune donnée chargée. Vérifiez le répertoire --data-dir.")
        sys.exit(1)
    
    # Étape 2: Agrégation
    print("\nÉTAPE 2 : Agrégation par créneau horaire")
    if args.line:
        print(f"   Filtre : ligne {args.line}")
    
    stats_list, parsing_stats = aggregate_by_hour(snapshots, args.line, gtfs=gtfs)
    
    # Préparer les métadonnées source
    json_files = [f for f in args.data_dir.glob("*.json") if "aggregated" not in f.name]
    
    # Déduire la date d'exploitation depuis les statistiques agrégées
    service_date = ""
    if stats_list:
        service_date = stats_list[0]["service_date"]
    
    source_window = {
        "service_date": service_date,
        "snapshots_count": len(json_files),
        "raw_passages_count": len(snapshots),
        "valid_delays_count": parsing_stats["valid_delays_count"],
        "ignored_passages_count": parsing_stats["ignored_passages_count"],
    }
    
    # Étape 3 : Charger les alertes (optionnel)
    alerts = None
    print("\nÉTAPE 3 : Chargement des alertes trafic (optionnel)")
    if load_alerts is not None and gtfs_username and gtfs_password:
        alerts = load_alerts(username=gtfs_username, password=gtfs_password)
        if alerts and summarize_alerts is not None:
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
    if alerts and extract_service_alerts is not None and service_date:
        service_alerts_list = extract_service_alerts(alerts, service_date)
        print(f"\nÉTAPE 6 : {len(service_alerts_list)} alerte(s) pour service_alerts")
    else:
        print("\nÉTAPE 6 : Aucune alerte extraite pour service_alerts")

    # Étape 7 : Archiver les alertes
    if alerts and archive_alerts is not None:
        alerts_dir = Path("data/alerts_archive")
        try:
            archive_path = archive_alerts(alerts, alerts_dir)
            print(f"  ✓ Alertes archivées dans {archive_path}")
        except Exception as e:
            print(f"  ⚠ Erreur lors de l'archivage : {e}")

    # Étape 8: Export
    print("\nÉTAPE 7 : Export JSON")
    export_json(stats_list, args.output, source_window, service_alerts_list)
    
    print("\n" + "="*70)
    print("Flux de transformation résumé :")
    print("="*70)
    print()
    print("  [GTFS statique TCL] (optionnel)")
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
        print("  [Classement par heurepassage (FALLBACK)]")
        print("       │  ⚠ Heure d'un arrêt intermédiaire — peut décaler les créneaux")
        print("       │  → Passez --gtfs-username / --gtfs-password pour le GTFS")
    print("       ▼")
    print("  [Calcul des statistiques]")
    print("       │  - trip_count : courses distinctes (largeur de la pyramide)")
    print("       │  - observation_count : mesures réelles (fiabilité des stats)")
    print("       │  - médiane, p90, ratio à l'heure (≤ 2 min)")
    print("       │  - Couleur : vert (≤ 2 min), orange (2–5 min), rouge (> 5 min)")
    print("       ▼")
    print("  [JSON agrégé avec métadonnées]")
    print("       │  - generated_at, source_window, hourly_line_stats")
    print("       │  → Prêt pour UPSERT PostgreSQL (ON CONFLICT DO UPDATE)")
    print("       ▼")
    print("  [Table hourly_line_stats]")
    print()


if __name__ == "__main__":
    main()
