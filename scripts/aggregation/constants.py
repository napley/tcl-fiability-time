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
# Arrivée : à défaut d'estimation dans les 10 dernières minutes, repli sur le dernier
# arrêt estimé jusqu'à 20 min avant le terminus. Mesuré le 01/12/2026 sur les courses
# qui ont les deux : écart médian 0, |écart| médian 1,2 min, 90 % sous 3,4 min ;
# couverture des arrivées 63,8 % → 66,8 %. Le terminus Bellecour de la 115, par
# exemple, n'a que l'horaire théorique sur ses 16 dernières minutes.
ARRIVAL_FALLBACK_WINDOW = timedelta(minutes=20)
# Avance au-delà de laquelle une estimation est jugée incohérente. Le 01/12/2026, aucun
# départ estimé entre 10 et 20 min d'avance, mais 71 au-delà (0,65 %) : le flux publie
# parfois une course sous l'identifiant d'une autre course du même véhicule
# (31_31B-024AT_00702008, prévue à 17:38, annoncée à 16:07, l'heure de …_00702002).
# La course garde ses heures publiées, marquée is_suspect, et sort des statistiques.
IMPLAUSIBLE_EARLY_SEC = -20 * 60
ENDPOINT_ESTIMATE_MAX_LEAD = timedelta(minutes=10)
ENDPOINT_ESTIMATE_MAX_LAG = timedelta(minutes=10)
