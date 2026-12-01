"""Verrou partagé entre la collecte (archivage) et l'agrégation (lecture).

L'archivage quotidien regroupe les JSON d'une journée dans une archive puis les
supprime : il prend le verrou en exclusif. L'agrégation le prend en partagé
pendant toute sa lecture, pour ne jamais voir des fichiers en cours de
déplacement. La collecte elle-même (écriture atomique) n'en a pas besoin.
"""

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_FILENAME = ".snapshots.lock"


@contextmanager
def snapshot_directory_lock(directory: Path, exclusive: bool) -> Iterator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / LOCK_FILENAME).open("a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
