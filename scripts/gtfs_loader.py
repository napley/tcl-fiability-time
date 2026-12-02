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
import sys
from array import array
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
    - trip_stop_times: dict[trip_id, (arrêts dans l'ordre, heures d'arrivée, heures de départ)] en secondes
    - trip_schedule_suffix_index: {route_id: {suffixe: {direction_id: [horaires]}}}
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


def _iter_gtfs_rows(zip_file: zipfile.ZipFile, filename: str):
    """Lit un fichier CSV du GTFS ligne à ligne, sans le charger en mémoire."""
    try:
        source = zip_file.open(filename)
    except KeyError:
        print(f"  ⚠ Fichier {filename} non trouvé dans le GTFS")
        return
    with source, io.TextIOWrapper(source, encoding="utf-8-sig", newline="") as text:
        reader = csv.reader(text)
        header = next(reader, None)
        if header is None:
            return
        columns = {name.strip(): index for index, name in enumerate(header)}
        yield columns
        yield from reader


def _read_stop_times(
    zip_file: zipfile.ZipFile,
) -> dict[str, tuple[tuple[str, ...], array, array]]:
    """Horaires par course : (arrêts dans l'ordre, heures d'arrivée, heures de départ), en secondes.

    stop_times.txt compte des millions de lignes, ni triées par course ni par
    stop_sequence : on accumule chaque course dans des tableaux compacts, puis on
    trie une fois le fichier lu.
    """
    rows = _iter_gtfs_rows(zip_file, "stop_times.txt")
    columns = next(rows, None)
    if columns is None:
        return {}
    trip_col, stop_col, seq_col = columns["trip_id"], columns["stop_id"], columns["stop_sequence"]
    arrival_col, departure_col = columns.get("arrival_time"), columns.get("departure_time")
    pending: dict[str, tuple[array, list[str], array, array]] = {}

    for row in rows:
        try:
            trip_id, stop_id, sequence = row[trip_col], row[stop_col], int(row[seq_col])
        except (IndexError, ValueError):
            continue
        arrival = parse_gtfs_time_seconds(row[arrival_col]) if arrival_col is not None else None
        departure = parse_gtfs_time_seconds(row[departure_col]) if departure_col is not None else None
        arrival = arrival if arrival is not None else departure
        departure = departure if departure is not None else arrival
        if not trip_id or not stop_id or arrival is None:
            continue
        entry = pending.get(trip_id)
        if entry is None:
            entry = pending[trip_id] = (array("i"), [], array("i"), array("i"))
        entry[0].append(sequence)
        entry[1].append(sys.intern(stop_id))
        entry[2].append(arrival)
        entry[3].append(departure)

    stop_times: dict[str, tuple[tuple[str, ...], array, array]] = {}
    for trip_id in list(pending):
        sequences, stop_ids, arrivals, departures = pending.pop(trip_id)
        order = sorted(range(len(sequences)), key=sequences.__getitem__)
        stop_times[trip_id] = (
            tuple(stop_ids[index] for index in order),
            array("i", (arrivals[index] for index in order)),
            array("i", (departures[index] for index in order)),
        )
    return stop_times


def load_gtfs_file(gtfs_zip_path: Path) -> dict | None:
    """Parse une archive GTFS précise (voir `load_gtfs` pour la structure renvoyée)."""
    print(f"  Chargement du GTFS depuis {gtfs_zip_path}...")
    try:
        with zipfile.ZipFile(gtfs_zip_path, "r") as zf:
            trips: dict[str, dict] = {}
            rows = _iter_gtfs_rows(zf, "trips.txt")
            columns = next(rows, None)
            if columns is not None:
                trip_col = columns["trip_id"]
                optional = {name: columns.get(name) for name in ("route_id", "direction_id", "service_id")}
                for row in rows:
                    trip_id = row[trip_col] if trip_col < len(row) else ""
                    if trip_id:
                        trips[trip_id] = {
                            name: sys.intern(row[index]) if index is not None and index < len(row) else ""
                            for name, index in optional.items()
                        }

            trip_stop_times = _read_stop_times(zf)

            routes: dict[str, dict] = {
                row["route_id"]: {
                    "route_short_name": row.get("route_short_name", ""),
                    "route_long_name": row.get("route_long_name", ""),
                }
                for row in parse_gtfs_csv(zf, "routes.txt")
                if row.get("route_id")
            }
            stops = {
                row["stop_id"]: {"stop_name": row.get("stop_name", "")}
                for row in parse_gtfs_csv(zf, "stops.txt")
                if row.get("stop_id")
            }
            calendar = parse_gtfs_csv(zf, "calendar.txt")
            calendar_dates = parse_gtfs_csv(zf, "calendar_dates.txt")

            # Horaires et durées théoriques de chaque course (premier et dernier arrêt)
            trip_schedules: dict[str, dict] = {}
            for trip_id, (stop_ids, arrivals, departures) in trip_stop_times.items():
                departure_time_sec, arrival_time_sec = departures[0], arrivals[-1]
                trip_info = trips.get(trip_id, {})
                trip_schedules[trip_id] = {
                    "trip_id": trip_id,
                    "route_id": trip_info.get("route_id", ""),
                    "direction_id": trip_info.get("direction_id", ""),
                    "service_id": trip_info.get("service_id", ""),
                    "first_stop_id": stop_ids[0],
                    "last_stop_id": stop_ids[-1],
                    "departure_time_sec": departure_time_sec,
                    "arrival_time_sec": arrival_time_sec,
                    "scheduled_duration_sec": (
                        arrival_time_sec - departure_time_sec
                        if arrival_time_sec >= departure_time_sec
                        else None
                    ),
                }

            # Index par suffixe : le dernier segment (ex. 00201048 dans
            # 550_T4A-1326T_00201048) reste stable quand le reste du trip_id change
            # d'une version du GTFS à l'autre. Il n'est pas unique pour autant :
            # 00201010 numérote une course dans chaque service (510_T7-050AN_00201010,
            # 510_T7-6506M_00201010…). On garde donc toutes les courses, et le
            # rapprochement n'utilise le suffixe que s'il désigne un seul horaire.
            # Format : {route_id: {suffixe: {direction_id: [horaires des courses]}}}
            trip_schedule_suffix_index: dict[str, dict[str, dict[str, list[dict]]]] = {}
            for trip_id, trip_info in trips.items():
                route_id = trip_info.get("route_id", "")
                direction_id = trip_info.get("direction_id", "")
                parts = trip_id.split("_")
                if len(parts) >= 3:
                    suffix = parts[-1]
                    schedule = trip_schedules.get(trip_id)
                    if schedule is not None:
                        trip_schedule_suffix_index.setdefault(route_id, {}).setdefault(
                            suffix, {}
                        ).setdefault(direction_id, []).append(schedule)

    except zipfile.BadZipFile:
        print("  ⚠ Fichier GTFS corrompu")
        return None

    print(f"  ✓ GTFS chargé : {len(trips)} courses, {len(routes)} lignes")

    return {
        "trips": trips,
        "trip_schedules": trip_schedules,
        "trip_stop_times": trip_stop_times,
        "routes": routes,
        "stops": stops,
        "calendar": calendar,
        "calendar_dates": calendar_dates,
        "trip_schedule_suffix_index": trip_schedule_suffix_index,
    }
