"""Messages de progression des commandes qui lisent les archives quotidiennes.

Une archive se lit en 30 s environ (décompression xz) : sans message pendant
plusieurs minutes, une session SSH inactive peut se fermer et interrompre la commande.
"""

from collections.abc import Iterator, Sequence
from pathlib import Path


def with_archive_progress(archive_paths: Sequence[Path], label: str = "Archive") -> Iterator[Path]:
    """Parcourt `archive_paths` en annonçant chacune (`  Archive 3/37 : 2026-12-05.tar.xz`)."""
    total = len(archive_paths)
    for index, archive_path in enumerate(archive_paths, start=1):
        print(f"  {label} {index}/{total} : {archive_path.name}", flush=True)
        yield archive_path
