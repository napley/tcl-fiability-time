#!/usr/bin/env python3
"""
Archive des tracés des lignes (V4, carte de la course), une copie par version.

Ni bus-tracker.fr ni le WFS Grand Lyon ne gardent d'historique : sans archive, une
course passée ne pourrait plus s'afficher sur le tracé de son époque. Chaque passage
(timer quotidien `tcl-shapes-archive.timer`, ou `make shapes-archive`) :

1. télécharge le GTFS enrichi de bus-tracker.fr (`tcl.zip`, un tracé par course, mêmes
   `trip_id` que le GTFS officiel) et n'en garde que `feed_info.txt`, `trips.txt` et
   `shapes.txt`, recompressés en LZMA (`bus-tracker-tcl-<début>-<empreinte>.zip`) ;
2. télécharge les cinq couches de tracés du WFS Grand Lyon (GeoJSON, WGS84, longitude
   puis latitude) et les garde compressées en xz (`<couche>-<jour>-<empreinte>.geojson.xz`) ;
3. n'écrit une archive que si son contenu a changé : l'empreinte porte sur le contenu
   utile, sans les champs qui changent chaque nuit (`last_update`, `last_update_fme`,
   horodatage de la réponse).

Les archives vont dans `TCL_DATA_DIR/shapes` (`--output-dir`) ; leurs extensions
(`.zip`, `.geojson.xz`) ne sont lues ni par le pipeline ni par l'audit des coupures.
Tracés pour l'affichage seulement, jamais pour les mesures ; attribution OpenStreetMap
(ODbL) obligatoire pour ceux de bus-tracker.fr (voir doc/api-donnees-grand-lyon.md).

Usage :
    python3 scripts/shapes_archive.py [--output-dir DOSSIER] [--gtfs-dir DOSSIER]
"""

import argparse
import csv
import hashlib
import io
import json
import lzma
import os
import sys
import tempfile
import zipfile
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.env_files import gtfs_dir, load_env_files, shapes_dir
from scripts.gtfs_versions import list_versions, select_version

BUS_TRACKER_URL = "https://gtfs.bus-tracker.fr/tcl.zip"
BUS_TRACKER_FILES = ("feed_info.txt", "trips.txt", "shapes.txt")
BUS_TRACKER_PREFIX = "bus-tracker-tcl"
WFS_URL = (
    "https://data.grandlyon.com/geoserver/sytral/ows?SERVICE=WFS&VERSION=2.0.0&request=GetFeature"
    "&typename=sytral:{layer}&outputFormat=application/json&SRSNAME=EPSG:4326&sortBy=gid"
)
WFS_LAYERS = (
    "tcl_sytral.tcllignebus_2_0_0",
    "tcl_sytral.tcllignetram_2_0_0",
    "tcl_sytral.tcllignemf_2_0_0",
    "tcl_sytral.tcllignefluv",
    "rx_rhonexpress.rxligne_2_0_0",
)
# Champs mis à jour chaque nuit même sans changement de tracé.
VOLATILE_FEATURE_FIELDS = ("last_update", "last_update_fme")
MAX_DOWNLOAD_SIZE = 200 * 1024 * 1024
USER_AGENT = "tcl-fiability-time (archivage des traces)"

Fetch = Callable[[str], bytes]


def fetch_url(url: str) -> bytes:
    """Téléchargement borné (taille, délai) ; lève une exception en cas d'échec."""
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=120) as response:
        body = response.read(MAX_DOWNLOAD_SIZE + 1)
    if len(body) > MAX_DOWNLOAD_SIZE:
        raise ValueError(f"Réponse trop volumineuse (plus de {MAX_DOWNLOAD_SIZE} octets) : {url}")
    return body


def _write_atomically(destination: Path, content: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.",
                                     suffix=".tmp", delete=False) as temporary:
        temporary.write(content)
        temporary.flush()
        os.fsync(temporary.fileno())
        temp_path = Path(temporary.name)
    try:
        os.chmod(temp_path, 0o644)
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)


def _already_archived(directory: Path, prefix: str, digest: str, suffix: str) -> Path | None:
    return next(iter(sorted(directory.glob(f"{prefix}-*-{digest}{suffix}"))), None)


def archive_bus_tracker(directory: Path, body: bytes, official_trip_ids: set[str] | None = None) -> tuple[Path, bool]:
    """Archive le GTFS enrichi s'il a changé ; renvoie (archive, nouvelle ?)."""
    with zipfile.ZipFile(io.BytesIO(body)) as source:
        missing = [name for name in BUS_TRACKER_FILES if name not in source.namelist()]
        if missing:
            raise ValueError(f"GTFS enrichi incomplet : {', '.join(missing)} absent(s)")
        contents = {name: source.read(name) for name in BUS_TRACKER_FILES}

    trips = list(csv.DictReader(io.StringIO(contents["trips.txt"].decode("utf-8-sig"))))
    if not trips:
        raise ValueError("GTFS enrichi sans course")
    without_shape = sum(1 for trip in trips if not (trip.get("shape_id") or "").strip())
    if without_shape:
        print(f"  ⚠ bus-tracker : {without_shape} course(s) sans shape_id sur {len(trips)}")
    feed = next(csv.DictReader(io.StringIO(contents["feed_info.txt"].decode("utf-8-sig"))), {})
    feed_start = (feed.get("feed_start_date") or "").strip() or "inconnu"
    if official_trip_ids:
        covered = len(official_trip_ids & {trip["trip_id"] for trip in trips}) / len(official_trip_ids)
        print(f"  bus-tracker : {covered:.1%} des courses du GTFS officiel en vigueur ont un tracé")

    digest = hashlib.sha256(contents["trips.txt"] + b"\0" + contents["shapes.txt"]).hexdigest()[:12]
    existing = _already_archived(directory, BUS_TRACKER_PREFIX, digest, ".zip")
    if existing:
        return existing, False
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_LZMA) as archive:
        for name in BUS_TRACKER_FILES:
            archive.writestr(name, contents[name])
    destination = directory / f"{BUS_TRACKER_PREFIX}-{feed_start}-{digest}.zip"
    _write_atomically(destination, buffer.getvalue())
    return destination, True


def wfs_digest(document: dict) -> str:
    """Empreinte des tracés d'une couche, sans les champs mis à jour chaque nuit."""
    features = []
    for feature in document["features"]:
        properties = {key: value for key, value in (feature.get("properties") or {}).items()
                      if key not in VOLATILE_FEATURE_FIELDS}
        features.append({"properties": properties, "geometry": feature.get("geometry")})
    features.sort(key=lambda feature: json.dumps(feature["properties"], sort_keys=True))
    canonical = json.dumps(features, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:12]


def archive_wfs_layer(directory: Path, layer: str, body: bytes, today: date) -> tuple[Path, bool]:
    """Archive une couche WFS si ses tracés ont changé ; renvoie (archive, nouvelle ?)."""
    document = json.loads(body)
    if document.get("type") != "FeatureCollection" or not document.get("features"):
        raise ValueError(f"Couche {layer} : réponse sans tracé")
    matched = document.get("numberMatched")
    if isinstance(matched, int) and matched != len(document["features"]):
        raise ValueError(f"Couche {layer} : {len(document['features'])} tracés reçus sur {matched} (réponse tronquée)")
    digest = wfs_digest(document)
    existing = _already_archived(directory, layer, digest, ".geojson.xz")
    if existing:
        return existing, False
    destination = directory / f"{layer}-{today:%Y%m%d}-{digest}.geojson.xz"
    _write_atomically(destination, lzma.compress(body, preset=9))
    return destination, True


def official_trip_ids(gtfs_directory: Path, today: date) -> set[str] | None:
    """Courses du GTFS officiel en vigueur (versions archivées), pour mesurer la couverture."""
    if not gtfs_directory.is_dir():
        return None
    version = select_version(list_versions(gtfs_directory, migrate_current=False), today)
    if version is None:
        return None
    with zipfile.ZipFile(version.path) as archive, archive.open("trips.txt") as trips:
        return {row["trip_id"] for row in csv.DictReader(io.TextIOWrapper(trips, "utf-8-sig"))}


def archive_all(directory: Path, fetch: Fetch = fetch_url, today: date | None = None,
                official: set[str] | None = None) -> int:
    """Archive toutes les sources ; renvoie le nombre d'échecs (une source en échec n'arrête pas les autres)."""
    today = today or datetime.now().date()
    directory.mkdir(parents=True, exist_ok=True)
    failures = 0
    sources = [("bus-tracker.fr", BUS_TRACKER_URL, lambda body: archive_bus_tracker(directory, body, official))]
    sources += [(layer, WFS_URL.format(layer=layer),
                 lambda body, layer=layer: archive_wfs_layer(directory, layer, body, today)) for layer in WFS_LAYERS]
    for label, url, archive in sources:
        try:
            path, created = archive(fetch(url))
        except Exception as error:  # réseau, archive corrompue, réponse inattendue : source suivante
            failures += 1
            print(f"❌ {label} : {type(error).__name__} : {error}", file=sys.stderr)
            continue
        state = "nouvelle version archivée" if created else "inchangé"
        print(f"✓ {label} : {state} ({path.name}, {path.stat().st_size / 1e6:.1f} Mo)")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive les tracés des lignes (bus-tracker.fr et WFS Grand Lyon).")
    parser.add_argument("--output-dir", type=Path, default=None, help="Dossier des archives (défaut : TCL_DATA_DIR/shapes)")
    parser.add_argument("--gtfs-dir", type=Path, default=None,
                        help="GTFS officiel, pour mesurer la couverture des tracés (défaut : TCL_DATA_DIR/gtfs)")
    args = parser.parse_args()
    load_env_files()
    official = official_trip_ids(args.gtfs_dir or gtfs_dir(), datetime.now().date())
    failures = archive_all(args.output_dir or shapes_dir(), official=official)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
