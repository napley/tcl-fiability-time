#!/usr/bin/env python3
"""
Chargement du GTFS statique TCL pour mapper les courses vers leurs heures de départ.

Ce module télécharge le GTFS statique depuis data.grandlyon.com (avec authentification)
et le parse pour extraire :
- trips.txt : mapping trip_id → route_id + direction_id + service_id
- stop_times.txt : heure de départ théorique au premier arrêt (stop_sequence=1)
- routes.txt : normalisation des IDs de lignes

Usage :
    from scripts.gtfs_loader import load_gtfs, get_trip_departure_hour

    # Charger le GTFS (téléchargement automatique si absent)
    gtfs = load_gtfs(gtfs_dir=Path("data/gtfs"), username=..., password=...)

    # Obtenir l'heure de départ théorique d'une course
    hour = get_trip_departure_hour(gtfs, "550_T4A-1326T_01301060")
"""

import csv
import io
import os
import zipfile
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError

GTFS_URL = (
    "https://download.data.grandlyon.com/files/rdata/"
    "tcl_sytral.tcltheorique/GTFS_TCL.ZIP"
)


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


def download_gtfs(gtfs_dir: Path, username: str, password: str) -> Path:
    """
    Télécharge le GTFS statique TCL depuis download.data.grandlyon.com.
    
    Retourne le chemin du fichier ZIP téléchargé.
    Lève SystemExit si l'authentification échoue.
    """
    import base64
    from urllib.request import Request, urlopen

    gtfs_dir.mkdir(parents=True, exist_ok=True)
    gtfs_zip = gtfs_dir / "GTFS_TCL.ZIP"

    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(GTFS_URL, headers={"Authorization": f"Basic {credentials}"})

    try:
        with urlopen(request, timeout=30) as response:
            content_length = int(response.getheader("Content-Length", 0))
            body = response.read()

        if not body or body.startswith(b"Unauthorized"):
            raise SystemExit(
                "Authentification refusée pour le GTFS : vérifiez vos identifiants Grand Lyon."
            )

        gtfs_zip.write_bytes(body)
        print(f"  ✓ GTFS téléchargé : {len(body)} octets")
        return gtfs_zip

    except HTTPError as e:
        if e.code == 401:
            raise SystemExit(
                "Authentification refusée (HTTP 401) : vérifiez vos identifiants Grand Lyon."
            ) from e
        raise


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
    - stop_times: dict[trip_id, list[{stop_id, arrival_time, departure_time, stop_sequence}]]
    - routes: dict[route_id, {route_short_name, route_long_name}]
    - trip_departure_hours: dict[trip_id, int] (heure de départ au premier arrêt)
    
    Retourne None si le GTFS n'est pas disponible.
    """
    if gtfs_dir is None:
        gtfs_dir = Path("data/gtfs")

    gtfs_zip_path = gtfs_dir / "GTFS_TCL.ZIP"

    # Télécharger si nécessaire
    if not gtfs_zip_path.exists():
        if username and password:
            print("  Téléchargement du GTFS statique TCL...")
            try:
                download_gtfs(gtfs_dir, username, password)
            except (SystemExit, HTTPError, URLError) as e:
                print(f"  ⚠ Impossible de télécharger le GTFS : {e}")
                return None
        else:
            print("  ⚠ GTFS non trouvé et pas d'identifiants fournis")
            return None

    # Parser l'archive ZIP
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
            trip_first_stop: dict[str, dict] = {}
            trip_schedules: dict[str, dict] = {}
            trip_departure_hours: dict[str, int] = {}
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

                trip_first_stop[trip_id] = {
                    "stop_id": first_stop["stop_id"],
                    "departure_time": departure_time,
                    "arrival_time": first_stop.get("arrival_time", ""),
                }
                trip_departure_hours[trip_id] = (departure_time_sec // 3600) % 24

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

            # Construire un index par suffixe pour matcher les courses des dates passées
            # Le suffixe (ex: 00201048 dans 550_T4A-1326T_00201048) est stable à travers
            # les horaires, même quand le trip_id complet change d'une semaine à l'autre.
            # Format: {route_id: {suffix: {direction_id: departure_hour}}}
            suffix_index: dict[str, dict[str, dict[str, int]]] = {}
            trip_schedule_suffix_index: dict[str, dict[str, dict[str, dict]]] = {}
            for trip_id, trip_info in trips.items():
                route_id = trip_info.get("route_id", "")
                direction_id = trip_info.get("direction_id", "")
                parts = trip_id.split("_")
                if len(parts) >= 3:
                    suffix = parts[2]
                    hour = trip_departure_hours.get(trip_id)
                    if hour is not None:
                        suffix_index.setdefault(route_id, {}).setdefault(suffix, {})[direction_id] = hour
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
        "trip_first_stop": trip_first_stop,
        "trip_schedules": trip_schedules,
        "routes": routes,
        "stops": stops,
        "calendar": calendar,
        "calendar_dates": calendar_dates,
        "trip_departure_hours": trip_departure_hours,
        "suffix_index": suffix_index,
        "trip_schedule_suffix_index": trip_schedule_suffix_index,
    }


def get_trip_departure_hour(gtfs: dict, trip_id: str) -> int | None:
    """
    Retourne l'heure de départ théorique (0-23) d'une course depuis le GTFS.
    
    Retourne None si la course n'est pas trouvée dans le GTFS.
    """
    return gtfs.get("trip_departure_hours", {}).get(trip_id)


def get_route_short_name(gtfs: dict, route_id: str) -> str:
    """
    Retourne le nom court d'une ligne (ex: "T4", "C3") depuis le GTFS.
    
    Retourne route_id si non trouvé.
    """
    route = gtfs.get("routes", {}).get(route_id, {})
    return route.get("route_short_name", route_id)


def get_trip_departure_hour_by_suffix(
    gtfs: dict, route_id: str, trip_id: str, direction_id: str | None = None
) -> int | None:
    """
    Retourne l'heure de départ théorique (0-23) en cherchant par suffixe.
    
    Le suffixe (ex: 00201048 dans 550_T4A-1326T_00201048) est stable à travers
    les horaires TCL, même quand le trip_id complet change d'une semaine à l'autre.
    Cela permet de trouver l'heure de départ pour les dates passées non couvertes
    par le GTFS actuel.
    
    Si direction_id est fourni et que le suffixe existe dans les deux directions,
    on filtre par direction pour un résultat précis.
    Si direction_id est None et que le suffixe n'existe que dans une direction,
    on retourne l'heure de cette direction.
    Si le suffixe existe dans les deux directions et que direction_id est None,
    on retourne None (ambigu).
    
    Retourne None si aucune correspondance n'est trouvée.
    """
    parts = trip_id.split("_")
    if len(parts) < 3:
        return None
    suffix = parts[2]
    
    suffix_index = gtfs.get("suffix_index", {})
    route_index = suffix_index.get(route_id, {})
    dir_hours = route_index.get(suffix)
    
    if dir_hours is None:
        return None
    
    # Si direction_id est fourni, l'utiliser pour disambiguïguer
    if direction_id is not None:
        hour = dir_hours.get(direction_id)
        if hour is not None:
            return hour
    
    # Si le suffixe n'existe que dans une seule direction, utiliser celle-ci
    if len(dir_hours) == 1:
        return next(iter(dir_hours.values()))
    
    # Suffixe dans les deux directions mais pas de direction_id : ambigu
    return None


def get_theoretical_trip_count(gtfs: dict, service_date: str) -> dict[str, int]:
    """
    Compte le nombre de courses théoriques par (route_id, direction_id, heure)
    pour une date donnée.
    
    Retourne un dict {(route_id, direction_id, hour): count}.
    
    NOTE: Pour une implémentation complète, il faudrait aussi parser calendar.txt
    et calendar_dates.txt pour filtrer par date. Pour l'instant, on compte toutes
    les courses du GTFS.
    """
    from collections import defaultdict

    count_by_slot: dict[tuple[str, str, int], int] = defaultdict(int)

    for trip_id, trip_info in gtfs.get("trips", {}).items():
        route_id = trip_info.get("route_id", "")
        direction_id = trip_info.get("direction_id", "")
        hour = gtfs.get("trip_departure_hours", {}).get(trip_id)

        if hour is not None:
            count_by_slot[(route_id, direction_id, hour)] += 1

    return dict(count_by_slot)
