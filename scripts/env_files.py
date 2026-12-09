"""Chargement des variables d'environnement depuis les fichiers du projet.

Ordre de priorité (une variable déjà définie n'est jamais écrasée) :
1. l'environnement du processus ;
2. le `.env` à la racine du projet ;
3. `/etc/tcl-collect/credentials`, écrit par deployment/install.sh pour les
   services systemd (`root:tcl`, 640 : lisible par le groupe tcl ; ignoré sans droits).

Ainsi `make pipeline`, `make gtfs-refresh` ou `make collect`, lancés sur le serveur
par un membre du groupe tcl, utilisent les mêmes identifiants que les services.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ENV_FILE = PROJECT_ROOT / ".env"
SERVER_CREDENTIALS_FILE = Path("/etc/tcl-collect/credentials")
# DB_HOST du .env vise le réseau Compose (« db ») : inutilisable depuis l'hôte.
IGNORED_KEYS = {"DB_HOST"}


def read_env_file(path: Path) -> dict[str, str]:
    """Paires CLÉ=valeur d'un fichier, sans commentaires ni guillemets ; {} si illisible."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, PermissionError, IsADirectoryError):
        return {}
    values = {}
    for line in lines:
        line = line.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("\"'")
    return values


def load_env_files(paths: tuple[Path, ...] = (PROJECT_ENV_FILE, SERVER_CREDENTIALS_FILE)) -> list[Path]:
    """Complète os.environ avec les fichiers donnés ; renvoie ceux qui ont été lus."""
    loaded = []
    for path in paths:
        values = read_env_file(path)
        if not values:
            continue
        loaded.append(path)
        for key, value in values.items():
            if key and key not in IGNORED_KEYS and key not in os.environ:
                os.environ[key] = value
    return loaded


# --- Dossier unique des données collectées ------------------------------------------
# TCL_DATA_DIR (environnement, .env ou credentials) regroupe tout ce qui est collecté :
# captures, marqueurs .error, relevés d'alertes et archives à la racine, GTFS dans
# gtfs/, état du rattrapage. Sans cette variable, les emplacements historiques du projet
# (data/tcl-passages pour la collecte, data/ pour le reste) sont utilisés.
DATA_DIR_VARIABLE = "TCL_DATA_DIR"
PROJECT_DATA_DIR = PROJECT_ROOT / "data"


def configured_data_dir() -> Path | None:
    value = os.environ.get(DATA_DIR_VARIABLE, "").strip()
    return Path(value) if value else None


def captures_dir() -> Path:
    """Où la collecte écrit captures, marqueurs, relevés d'alertes et archives."""
    return configured_data_dir() or PROJECT_DATA_DIR / "tcl-passages"


def sources_dir() -> Path:
    """Où l'agrégation et l'audit des coupures lisent les captures (sous-dossiers compris)."""
    return configured_data_dir() or PROJECT_DATA_DIR


# Positions des véhicules (SIRI Lite Vehicle Monitoring) : dossier à part, jamais sous
# TCL_DATA_DIR, que le pipeline et l'audit des coupures parcourent en entier.
VEHICLES_DIR_VARIABLE = "TCL_VEHICLES_DIR"


def vehicles_dir() -> Path:
    """Où la collecte d'essai écrit les positions des véhicules (TCL_VEHICLES_DIR).

    Par défaut, un dossier voisin de TCL_DATA_DIR (`/srv/tcl/data` → `/srv/tcl/data-vehicles`),
    ou `data-vehicles` à la racine du projet.
    """
    value = os.environ.get(VEHICLES_DIR_VARIABLE, "").strip()
    if value:
        return Path(value)
    data_dir = configured_data_dir()
    if data_dir is not None:
        return data_dir.parent / f"{data_dir.name}-vehicles"
    return PROJECT_ROOT / "data-vehicles"


def gtfs_dir() -> Path:
    """GTFS courant (GTFS_TCL.ZIP) et versions archivées (versions/)."""
    return (configured_data_dir() or PROJECT_DATA_DIR) / "gtfs"


def shapes_dir() -> Path:
    """Archives des tracés des lignes du WFS Grand Lyon (V4, scripts/shapes_archive.py)."""
    return (configured_data_dir() or PROJECT_DATA_DIR) / "shapes"


def state_file() -> Path:
    """Dernière date de service importée par le rattrapage."""
    return (configured_data_dir() or PROJECT_DATA_DIR) / "daily_pipeline_state.json"
