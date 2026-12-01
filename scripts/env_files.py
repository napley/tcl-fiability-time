"""Chargement des variables d'environnement depuis les fichiers du projet.

Ordre de priorité (une variable déjà définie n'est jamais écrasée) :
1. l'environnement du processus ;
2. le `.env` à la racine du projet ;
3. `/etc/tcl-collect/credentials`, écrit par deployment/install.sh pour les
   services systemd (lisible par root seulement : ignoré sans droits).

Ainsi `make pipeline`, `make gtfs-refresh` ou `make collect`, lancés avec
`sudo` sur le serveur, utilisent les mêmes identifiants que les services.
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
