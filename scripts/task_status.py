"""Enregistre le dernier passage de chaque tâche (table task_runs) pour le bloc « Statut ».

La collecte ne dépend jamais de la base : toute erreur donne False, sans exception,
la connexion a un délai court (2 s) et chaque requête est bornée (STATEMENT_OPTIONS) : une
écriture bloquée par un verrou ne retient pas le collecteur à l'arrêt. Pas de ensure_schema, qui prendrait des verrous
depuis un collecteur : si la table est absente, l'écriture échoue sans effet.
"""
import sys
import time
from datetime import datetime, timezone

TASKS = ("collect", "collect-vehicles", "aggregate")
CONNECT_TIMEOUT = 2
STATEMENT_OPTIONS = "-c statement_timeout=5000 -c lock_timeout=2000"
WARNING_INTERVAL = 3600.0

SUCCESS_UPSERT = """
    INSERT INTO task_runs (task, last_success_at, last_attempt_at, last_attempt_ok)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (task) DO UPDATE SET
        last_success_at = EXCLUDED.last_success_at,
        last_attempt_at = EXCLUDED.last_attempt_at,
        last_attempt_ok = EXCLUDED.last_attempt_ok
"""
ATTEMPT_UPSERT = """
    INSERT INTO task_runs (task, last_attempt_at, last_attempt_ok)
    VALUES (%s, %s, %s)
    ON CONFLICT (task) DO UPDATE SET
        last_attempt_at = EXCLUDED.last_attempt_at,
        last_attempt_ok = EXCLUDED.last_attempt_ok
"""

_last_warning = None


def _warn(error) -> None:
    """Un avertissement par heure au plus, pour ne pas inonder le journal si la base est arrêtée."""
    global _last_warning
    now = time.monotonic()
    if _last_warning is not None and now - _last_warning < WARNING_INTERVAL:
        return
    _last_warning = now
    print(f"⚠ Statut des tâches non enregistré : {type(error).__name__}", file=sys.stderr)


def _write(query, params, config) -> bool:
    try:
        import psycopg

        if config is None:
            try:
                from scripts.import_to_db import database_config
            except ImportError:
                from import_to_db import database_config
            config = database_config()
        with psycopg.connect(**config, connect_timeout=CONNECT_TIMEOUT, options=STATEMENT_OPTIONS) as connection:
            with connection.cursor() as cursor:
                cursor.execute(query, params)
        return True
    except Exception as error:
        _warn(error)
        return False


def record_success(task: str, at: datetime | None = None, config: dict | None = None) -> bool:
    """Enregistre une réussite (qui est aussi la dernière tentative)."""
    at = at or datetime.now(timezone.utc)
    return _write(SUCCESS_UPSERT, (task, at, at, True), config)


def record_attempt(
    task: str, ok: bool | None, at: datetime | None = None, config: dict | None = None
) -> bool:
    """Enregistre une tentative : ok vaut None au démarrage, True ou False à la fin."""
    at = at or datetime.now(timezone.utc)
    return _write(ATTEMPT_UPSERT, (task, at, ok), config)


class ThrottledSuccess:
    """Limite les écritures d'un collecteur : la première immédiate, puis une par min_interval.

    success() écrit en base : l'appelant l'exécute dans son propre thread, jamais dans le cycle de collecte.
    """

    def __init__(self, task: str, min_interval: float = 60.0, recorder=record_success, clock=time.monotonic):
        self.task = task
        self.min_interval = min_interval
        self.recorder = recorder
        self.clock = clock
        self._last = None

    def success(self) -> None:
        now = self.clock()
        if self._last is not None and now - self._last < self.min_interval:
            return
        self._last = now
        self.recorder(self.task)
