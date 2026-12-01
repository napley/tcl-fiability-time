#!/usr/bin/env python3
"""
Chargement du GTFS statique TCL : horaires théoriques des courses.

Le module lit trips.txt, stop_times.txt, routes.txt, stops.txt, calendar.txt et
calendar_dates.txt pour obtenir, pour chaque course, ses arrêts de départ et
d'arrivée, ses horaires et ses jours de circulation.

Les versions successives du GTFS sont conservées par `scripts/gtfs_versions.py`.

Usage :
    from scripts.gtfs_loader import load_gtfs, load_gtfs_file

    # Dernière version (retéléchargée si des identifiants sont fournis)
    gtfs = load_gtfs(gtfs_dir=Path("data/gtfs"), username=..., password=...)

    # Version précise
    gtfs = load_gtfs_file(Path("data/gtfs/versions/GTFS_TCL-20261201-0123456789ab.zip"))
"""

import csv
import io
import zipfile
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError

from scripts.gtfs_versions import CURRENT_GTFS_FILENAME, refresh_gtfs


def parse_gtfs_time_seconds(value: str) -> int | None:
    """Convert a GTFS HH:MM:SS time to seconds, allowing hours above 24."""
    parts = value.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hours, minutes = int(parts[0]), int(parts[1])
        seconds = int(parts[2]) if len(parts) == 3 else 0
    except ValueError:
        return None
    if hours < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        return None
    return hours * 3600 + minutes * 60 + seconds


def parse_gtfs_csv(zip_file: zipfile.ZipFile, filename: str) -> list[dict]:
    """Parse un fichier CSV du GTFS depuis l'archive ZIP."""
    try:
        with zip_file.open(filename) as f:
            content = f.read().decode("utf-8")
            reader = csv.DictReader(io.StringIO(content))
            return list(reader)
    except KeyError:
        print(f"  ⚠ Fichier {filename} non trouvé dans le GTFS")
        return []


def get_active_service_ids(gtfs: dict, service_date: str | date) -> set[str]:
    """Return GTFS services running on a calendar date, including exceptions."""
    target_date = date.fromisoformat(service_date) if isinstance(service_date, str) else service_date
    date_key = target_date.strftime("%Y%m%d")
    weekday = target_date.strftime("%A").lower()
    active_services = set()

    for service in gtfs.get("calendar", []):
        service_id = service.get("service_id")
        if (
            service_id
            and service.get("start_date", "") <= date_key <= service.get("end_date", "")
            and service.get(weekday) == "1"
        ):
            active_services.add(service_id)

    for exception in gtfs.get("calendar_dates", []):
        if exception.get("date") != date_key:
            continue
        service_id = exception.get("service_id")
        if not service_id:
            continue
        if exception.get("exception_type") == "1":
            active_services.add(service_id)
        elif exception.get("exception_type") == "2":
            active_services.discard(service_id)

    return active_services


def load_gtfs(
    gtfs_dir: Path | None = None,
    username: str | None = None,
    password: str | None = None,
) -> dict | None:
    """
    Charge le GTFS statique TCL.
    
    Si les identifiants sont fournis, télécharge le GTFS depuis data.grandlyon.com.
    Sinon, cherche un fichier GTFS_TCL.ZIP existant dans gtfs_dir.
    
    Retourne un dictionnaire avec :
    - trips: dict[trip_id, {route_id, direction_id, service_id}]
    - trip_schedules: dict[trip_id, {premier/dernier arrêt, départ, arrivée, durée, service_id}]
    - trip_schedule_suffix_index: {route_id: {suffixe: {direction_id: horaire}}}
    - routes: dict[route_id, {route_short_name, route_long_name}]
    - stops: dict[stop_id, {stop_name}]
    - calendar, calendar_dates: lignes brutes des fichiers GTFS
    
    Retourne None si le GTFS n'est pas disponible.
    """
    if gtfs_dir is None:
        gtfs_dir = Path("data/gtfs")

    gtfs_zip_path = gtfs_dir / CURRENT_GTFS_FILENAME

    # Avec des identifiants, on vérifie à chaque exécution si TCL a publié une
    # nouvelle version ; elle est archivée avant de remplacer GTFS_TCL.ZIP.
    if username and password:
        print("  Vérification de la version publiée du GTFS TCL...")
        try:
            version, is_new = refresh_gtfs(gtfs_dir, username, password)
            print(("  ✓ Nouvelle version GTFS : " if is_new else "  ✓ GTFS à jour : ") + version.label())
        except (SystemExit, OSError, HTTPError, URLError, zipfile.BadZipFile) as error:
            print(f"  ⚠ Impossible de télécharger le GTFS : {error}")
            if not gtfs_zip_path.exists():
                return None
            print("    → utilisation de la dernière version locale")

    if not gtfs_zip_path.exists():
        print("  ⚠ GTFS non trouvé et pas d'identifiants fournis")
        return None
    return load_gtfs_file(gtfs_zip_path)


def load_gtfs_file(gtfs_zip_path: Path) -> dict | None:
    """Parse une archive GTFS précise (voir `load_gtfs` pour la structure renvoyée)."""
    print(f"  Chargement du GTFS depuis {gtfs_zip_path}...")
    try:
        with zipfile.ZipFile(gtfs_zip_path, "r") as zf:
            # Parser trips.txt
            trips_raw = parse_gtfs_csv(zf, "trips.txt")
            trips: dict[str, dict] = {}
            for row in trips_raw:
                trip_id = row.get("trip_id", "")
                if trip_id:
                    trips[trip_id] = {
                        "route_id": row.get("route_id", ""),
                        "direction_id": row.get("direction_id", ""),
                        "service_id": row.get("service_id", ""),
                    }

            # Parser stop_times.txt pour retrouver le parcours complet de chaque course
            stop_times_raw = parse_gtfs_csv(zf, "stop_times.txt")
            stop_times_by_trip: dict[str, list[dict]] = {}
            for row in stop_times_raw:
                trip_id = row.get("trip_id", "")
                try:
                    stop_seq = int(row.get("stop_sequence", ""))
                except ValueError:
                    continue
                if trip_id and row.get("stop_id"):
                    stop_times_by_trip.setdefault(trip_id, []).append({
                        "stop_id": row["stop_id"],
                        "arrival_time": row.get("arrival_time", ""),
                        "departure_time": row.get("departure_time", ""),
                        "stop_sequence": stop_seq,
                    })

            # Parser routes.txt pour la normalisation
            routes_raw = parse_gtfs_csv(zf, "routes.txt")
            routes: dict[str, dict] = {}
            for row in routes_raw:
                route_id = row.get("route_id", "")
                if route_id:
                    routes[route_id] = {
                        "route_short_name": row.get("route_short_name", ""),
                        "route_long_name": row.get("route_long_name", ""),
                    }

            stops_raw = parse_gtfs_csv(zf, "stops.txt")
            stops = {
                row["stop_id"]: {"stop_name": row.get("stop_name", "")}
                for row in stops_raw
                if row.get("stop_id")
            }
            calendar = parse_gtfs_csv(zf, "calendar.txt")
            calendar_dates = parse_gtfs_csv(zf, "calendar_dates.txt")

            # Calculer les heures et durées théoriques de chaque course
            trip_schedules: dict[str, dict] = {}
            for trip_id, trip_stops in stop_times_by_trip.items():
                ordered_stops = sorted(trip_stops, key=lambda stop: stop["stop_sequence"])
                first_stop = ordered_stops[0]
                last_stop = ordered_stops[-1]
                departure_time = first_stop.get("departure_time") or first_stop.get("arrival_time", "")
                arrival_time = last_stop.get("arrival_time") or last_stop.get("departure_time", "")
                departure_time_sec = parse_gtfs_time_seconds(departure_time)
                arrival_time_sec = parse_gtfs_time_seconds(arrival_time)
                if departure_time_sec is None:
                    continue

                trip_info = trips.get(trip_id, {})
                schedule = {
                    "trip_id": trip_id,
                    "route_id": trip_info.get("route_id", ""),
                    "direction_id": trip_info.get("direction_id", ""),
                    "service_id": trip_info.get("service_id", ""),
                    "first_stop_id": first_stop["stop_id"],
                    "last_stop_id": last_stop["stop_id"],
                    "departure_time_sec": departure_time_sec,
                    "arrival_time_sec": arrival_time_sec,
                    "scheduled_duration_sec": (
                        arrival_time_sec - departure_time_sec
                        if arrival_time_sec is not None and arrival_time_sec >= departure_time_sec
                        else None
                    ),
                }
                trip_schedules[trip_id] = schedule

            # Index par suffixe : le dernier segment (ex. 00201048 dans
            # 550_T4A-1326T_00201048) reste stable quand le reste du trip_id change
            # d'une version du GTFS à l'autre.
            # Format : {route_id: {suffixe: {direction_id: horaire de la course}}}
            trip_schedule_suffix_index: dict[str, dict[str, dict[str, dict]]] = {}
            for trip_id, trip_info in trips.items():
                route_id = trip_info.get("route_id", "")
                direction_id = trip_info.get("direction_id", "")
                parts = trip_id.split("_")
                if len(parts) >= 3:
                    suffix = parts[-1]
                    schedule = trip_schedules.get(trip_id)
                    if schedule is not None:
                        trip_schedule_suffix_index.setdefault(route_id, {}).setdefault(suffix, {})[
                            direction_id
                        ] = schedule

    except zipfile.BadZipFile:
        print("  ⚠ Fichier GTFS corrompu")
        return None

    print(f"  ✓ GTFS chargé : {len(trips)} courses, {len(routes)} lignes")

    return {
        "trips": trips,
        "trip_schedules": trip_schedules,
        "routes": routes,
        "stops": stops,
        "calendar": calendar,
        "calendar_dates": calendar_dates,
        "trip_schedule_suffix_index": trip_schedule_suffix_index,
    }
