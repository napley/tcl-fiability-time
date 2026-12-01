"""Constantes partagées : fuseau, fraîcheur des observations, mesure des retards."""

from datetime import timedelta
from zoneinfo import ZoneInfo


MAX_TERMINAL_UPDATE_AGE = timedelta(minutes=10)
MAX_TERMINAL_UPDATE_FUTURE_SKEW = timedelta(minutes=2)
PARIS_TIMEZONE = ZoneInfo("Europe/Paris")
ON_TIME_DEPARTURE_MAX_DELAY_SEC = 120
# Retards au départ et à l'arrivée (voir aggregation/journeys.py) : arrêt de mesure
# à au plus cette durée prévue du terminus, estimation observée au plus 10 min avant
# et 10 min après le passage annoncé (le flux retire un passage 2 à 7 min après son
# heure ; au-delà, l'estimation est périmée).
ENDPOINT_STOP_WINDOW = timedelta(minutes=10)
ENDPOINT_ESTIMATE_MAX_LEAD = timedelta(minutes=10)
ENDPOINT_ESTIMATE_MAX_LAG = timedelta(minutes=10)
