#!/usr/bin/env python3
"""
Archive des tracés des lignes du WFS Grand Lyon (V4, carte de la course), une copie par version.

Le WFS ne publie que la version en vigueur : sans archive, une course passée ne pourrait
plus s'afficher sur le tracé de son époque. Chaque passage (timer quotidien
`tcl-shapes-archive.timer`, ou `make shapes-archive`) télécharge les cinq couches de tracés
(bus, tram, métro-funiculaire, navette fluviale, Rhônexpress ; GeoJSON, WGS84, longitude
puis latitude) et les garde compressées en xz (`<couche>-<jour>-<empreinte>.geojson.xz`),
seulement si leurs tracés ont changé : l'empreinte ignore les champs mis à jour chaque
nuit (`last_update`, `last_update_fme`, horodatage de la réponse).

Les archives vont dans `TCL_DATA_DIR/shapes` (`--output-dir`) ; leur extension
(`.geojson.xz`) n'est lue ni par le pipeline ni par l'audit des coupures. Le tracé sert à
l'affichage seulement, jamais aux mesures. Les données de bus-tracker.fr ne sont pas
utilisées (décision du 08/12/2026) : seule sa méthode de rapprochement inspire la V4.

Usage :
    python3 scripts/shapes_archive.py [--output-dir DOSSIER]
"""

import argparse
import hashlib
import json
import lzma
import os
import sys
import tempfile
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.env_files import load_env_files, shapes_dir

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


def archive_all(directory: Path, fetch: Fetch = fetch_url, today: date | None = None) -> int:
    """Archive toutes les sources ; renvoie le nombre d'échecs (une source en échec n'arrête pas les autres)."""
    today = today or datetime.now().date()
    directory.mkdir(parents=True, exist_ok=True)
    failures = 0
    sources = [(layer, WFS_URL.format(layer=layer),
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


def version_for_date(directory: Path, layer: str, service_date: date) -> Path | None:
    """Archive d'une couche en vigueur à une date de service : la dernière archivée ce jour-là
    ou avant ; pour une date antérieure à la première archive, la première (le WFS n'a pas
    d'historique, doc/archives/plan-v4.md, § 5)."""
    if not directory.is_dir():
        return None
    versions = []
    for path in directory.glob(f"{layer}-*.geojson.xz"):
        day, _, digest = path.name[len(layer) + 1:-len(".geojson.xz")].partition("-")
        if len(day) == 8 and day.isdigit() and digest:
            versions.append((day, path))
    if not versions:
        return None
    versions.sort()
    wanted = f"{service_date:%Y%m%d}"
    in_force = [path for day, path in versions if day <= wanted]
    return in_force[-1] if in_force else versions[0][1]


def main() -> int:
    parser = argparse.ArgumentParser(description="Archive les tracés des lignes du WFS Grand Lyon.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Dossier des archives (défaut : TCL_DATA_DIR/shapes)")
    args = parser.parse_args()
    load_env_files()
    failures = archive_all(args.output_dir or shapes_dir())
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
