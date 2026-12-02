#!/usr/bin/env python3
"""
Recompresse les anciennes archives quotidiennes `AAAA-MM-JJ.tar.gz` en `.tar.xz`.

Les archives créées depuis le 01/12/2026 sont en xz niveau 7 (environ 50 Mo par jour
au lieu de 257 Mo en gzip). Pour chaque `.tar.gz` trouvé (sous-dossiers compris) :

1. les membres sont recopiés dans le même ordre (chronologique) vers un fichier
   temporaire `.AAAA-MM-JJ.tar.xz.tmp`, que la lecture des captures ignore ;
2. l'archive xz est vérifiée membre par membre (nom, taille, SHA-256) contre l'original ;
3. elle est écrite sur le disque (fsync), renommée en `AAAA-MM-JJ.tar.xz`, puis le
   `.tar.gz` est supprimé (sauf `--keep-original`).

Chaque conversion se fait sous le verrou exclusif du dossier (voir snapshot_lock) : la
collecte et l'agrégation ne voient jamais les deux archives d'une même journée.
Une journée qui a déjà son `.tar.xz` n'est pas touchée.

Usage :
    python3 scripts/recompress_archives.py [--input-dir DOSSIER] [--dry-run] [--keep-original]
"""

import argparse
import hashlib
import os
import sys
import tarfile
import tempfile
from pathlib import Path

try:
    from scripts.collect_tcl_passages import ARCHIVE_PRESET, ARCHIVE_SUFFIX, LEGACY_ARCHIVE_SUFFIX, fsync_path
    from scripts.env_files import load_env_files, sources_dir
    from scripts.snapshot_lock import snapshot_directory_lock
except ImportError:  # lancement direct : python3 scripts/recompress_archives.py
    from collect_tcl_passages import ARCHIVE_PRESET, ARCHIVE_SUFFIX, LEGACY_ARCHIVE_SUFFIX, fsync_path
    from env_files import load_env_files, sources_dir
    from snapshot_lock import snapshot_directory_lock


def _member_digests(archive_path: Path) -> list[tuple[str, int, str | None]]:
    """(nom, taille, SHA-256 du contenu) de chaque membre, dans l'ordre de l'archive."""
    digests = []
    with tarfile.open(archive_path, "r:*") as archive:
        for member in archive:
            digest = None
            if member.isfile():
                content = archive.extractfile(member)
                if content is None:
                    raise tarfile.TarError(f"Membre illisible : {archive_path}:{member.name}")
                sha256 = hashlib.sha256()
                with content:
                    while chunk := content.read(1024 * 1024):
                        sha256.update(chunk)
                digest = sha256.hexdigest()
            digests.append((member.name, member.size, digest))
    return digests


def xz_path_for(gz_path: Path) -> Path:
    return gz_path.with_name(gz_path.name[: -len(LEGACY_ARCHIVE_SUFFIX)] + ARCHIVE_SUFFIX)


def recompress_archive(gz_path: Path, keep_original: bool = False) -> Path:
    """Convertit une archive .tar.gz en .tar.xz vérifiée ; renvoie le chemin de la .tar.xz."""
    xz_path = xz_path_for(gz_path)
    if xz_path.exists():
        raise FileExistsError(f"{xz_path} existe déjà : {gz_path} n'est pas converti")

    with tempfile.NamedTemporaryFile(
        dir=gz_path.parent, prefix=f".{xz_path.name}.", suffix=".tmp", delete=False,
    ) as temporary:
        temp_path = Path(temporary.name)
    try:
        with tarfile.open(gz_path, "r:gz") as source, tarfile.open(
            temp_path, "w:xz", preset=ARCHIVE_PRESET
        ) as destination:
            for member in source:
                content = source.extractfile(member) if member.isfile() else None
                destination.addfile(member, content)
        if _member_digests(temp_path) != _member_digests(gz_path):
            raise tarfile.TarError(f"Vérification échouée : {temp_path} diffère de {gz_path}")
        # Mêmes droits que l'original (le fichier temporaire est créé en 0600).
        os.chmod(temp_path, gz_path.stat().st_mode & 0o777)
        fsync_path(temp_path)
        temp_path.replace(xz_path)
        fsync_path(xz_path.parent)
    finally:
        temp_path.unlink(missing_ok=True)

    if not keep_original:
        gz_path.unlink()
        fsync_path(gz_path.parent)
    return xz_path


def find_legacy_archives(input_dir: Path) -> list[Path]:
    return sorted(
        path for path in input_dir.rglob(f"*{LEGACY_ARCHIVE_SUFFIX}")
        if path.is_file() and not path.name.startswith(".")
    )


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:,.0f} Mo".replace(",", " ")


def main() -> int:
    parser = argparse.ArgumentParser(description="Recompresse les archives .tar.gz en .tar.xz.")
    parser.add_argument(
        "--input-dir", type=Path, default=None,
        help="Dossier des captures, sous-dossiers compris (défaut : TCL_DATA_DIR, sinon data)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Liste les archives sans rien modifier")
    parser.add_argument(
        "--keep-original", action="store_true",
        help="Garde les .tar.gz après conversion (à supprimer à la main : les deux formats d'une "
             "même journée ne doivent pas coexister lors d'une agrégation)",
    )
    args = parser.parse_args()
    load_env_files()
    input_dir = args.input_dir or sources_dir()

    archives = find_legacy_archives(input_dir)
    if not archives:
        print(f"Aucune archive .tar.gz dans {input_dir}.")
        return 0
    total_before = sum(path.stat().st_size for path in archives)
    print(f"{len(archives)} archive(s) .tar.gz dans {input_dir} ({_megabytes(total_before)}).")
    if args.dry_run:
        for path in archives:
            state = "  (déjà en .tar.xz : ignorée)" if xz_path_for(path).exists() else ""
            print(f"  {path.relative_to(input_dir)} : {_megabytes(path.stat().st_size)}{state}")
        return 0

    converted_before, total_after, failures = 0, 0, 0
    for index, gz_path in enumerate(archives, start=1):
        size_before = gz_path.stat().st_size
        try:
            with snapshot_directory_lock(input_dir, exclusive=True):
                xz_path = recompress_archive(gz_path, keep_original=args.keep_original)
        except (OSError, tarfile.TarError, EOFError) as error:
            failures += 1
            print(f"❌ [{index}/{len(archives)}] {gz_path.name} : {error}", file=sys.stderr)
            continue
        size_after = xz_path.stat().st_size
        converted_before += size_before
        total_after += size_after
        print(
            f"✓ [{index}/{len(archives)}] {gz_path.name} → {xz_path.name} : "
            f"{_megabytes(size_before)} → {_megabytes(size_after)}",
            flush=True,
        )

    converted = len(archives) - failures
    print(f"{converted} archive(s) convertie(s), {failures} échec(s) : "
          f"{_megabytes(converted_before)} → {_megabytes(total_after)}.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
