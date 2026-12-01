"""Lecture des champs d'un passage : dates, temps d'attente, fraîcheur, type estimé/théorique."""

from datetime import datetime, timezone
from functools import lru_cache

from scripts.aggregation.constants import (
    MAX_TERMINAL_UPDATE_AGE,
    MAX_TERMINAL_UPDATE_FUTURE_SKEW,
    PARIS_TIMEZONE,
)


def parse_waiting_time(delay_str: str) -> int | None:
    """
    Parse le champ `delaipassage`, qui est un **temps d'attente** affiché aux
    voyageurs (`heurepassage` − heure de génération du flux), pas un retard :
    - "22 min" → passage dans 22 minutes
    - "Proche" → passage dans moins d'une minute (0)
    - "23h34" → passage dans une heure ou plus, affiché en heure (None)

    Sert uniquement à reconnaître un passage exploitable ; le retard se calcule
    en comparant `heurepassage` à l'horaire GTFS.
    Retourne le temps d'attente en secondes, ou None si la valeur n'est pas exploitable.
    """
    if not isinstance(delay_str, str):
        return None
    delay_str = delay_str.strip()

    # Format "Proche" → passage imminent
    if delay_str == "Proche":
        return 0

    # Format "X min" ou "Xmin"
    if "min" in delay_str:
        try:
            minutes = int(delay_str.replace("min", "").strip())
            return minutes * 60
        except ValueError:
            return None

    # Format "XhYY" (passage dans plus d'une heure) ou valeur invalide
    return None

@lru_cache(maxsize=262_144)
def _parse_iso_datetime(value: str) -> datetime | None:
    """Parse ISO avec cache : les mêmes horodatages reviennent à chaque capture."""
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

def parse_passage_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if not isinstance(value, str):
        return None
    parsed = _parse_iso_datetime(value)
    if parsed is None:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed

def _parse_datetime_with_timezone(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    return _parse_iso_datetime(value)

def terminal_observation_time(passage: dict) -> datetime | None:
    """Return the capture time when the source update is known to be fresh."""
    snapshot_value = passage.get("_snapshot_time")
    update_value = passage.get("last_update_fme")
    try:
        return _fresh_observation_time(snapshot_value, update_value)
    except TypeError:  # valeur non hashable : pas d'observation exploitable
        return None

@lru_cache(maxsize=65_536)
def _fresh_observation_time(snapshot_value, update_value) -> datetime | None:
    snapshot_time = _parse_datetime_with_timezone(snapshot_value)
    source_update = _parse_datetime_with_timezone(update_value)
    if snapshot_time is None or source_update is None:
        return None

    # Snapshot names are UTC (`...Z`); naive source update values are local TCL time.
    if snapshot_time.tzinfo is None:
        snapshot_time = snapshot_time.replace(tzinfo=timezone.utc)
    snapshot_local = snapshot_time.astimezone(PARIS_TIMEZONE)
    if source_update.tzinfo is None:
        source_update = source_update.replace(tzinfo=PARIS_TIMEZONE)
    else:
        source_update = source_update.astimezone(PARIS_TIMEZONE)

    update_age = snapshot_local - source_update
    if update_age < -MAX_TERMINAL_UPDATE_FUTURE_SKEW or update_age > MAX_TERMINAL_UPDATE_AGE:
        return None
    return snapshot_local.replace(tzinfo=None)

def is_theoretical_passage(passage: dict) -> bool:
    """`type` = "T" : horaire théorique, sans estimation temps réel."""
    return str(passage.get("type", "")).strip().upper() == "T"

def is_usable_journey_observation(passage: dict) -> bool:
    return (
        not is_theoretical_passage(passage)
        and parse_passage_datetime(passage.get("heurepassage")) is not None
        and terminal_observation_time(passage) is not None
    )
