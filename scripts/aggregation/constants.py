"""Constantes partagées : fuseau, début de journée de service, fraîcheur des observations."""

from datetime import timedelta
from zoneinfo import ZoneInfo


MAX_TERMINAL_UPDATE_AGE = timedelta(minutes=10)
MAX_TERMINAL_UPDATE_FUTURE_SKEW = timedelta(minutes=2)
PARIS_TIMEZONE = ZoneInfo("Europe/Paris")
SERVICE_DAY_START_SECONDS = 3 * 3600 + 60
ON_TIME_DEPARTURE_MAX_DELAY_SEC = 120
