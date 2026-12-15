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
# Repli GPS (15/12/2026, `positions.gps_fallback_arrival`) : arrivée de dernière chance,
# quand une course suivie par GPS n'a ni arrivée mesurée ni estimation `E`. Retard au
# dernier relevé situé sur le parcours, supposé conservé jusqu'au terminus. Simulé sur
# 4 journées (10, 11, 13 et 14/12/2026) en retirant les derniers relevés d'arrivées
# mesurées : P90 de l'erreur ≈ 2 min à 0–5 min prévues du terminus, 3,4 min à 5–10,
# 3,8 min à 10–15, 4,6 min à 15–20 ; même fenêtre que le repli `E` (ARRIVAL_FALLBACK_WINDOW).
GPS_FALLBACK_WINDOW = timedelta(minutes=20)
# Bus seulement (`BUS_ROUTE_TYPES` : bus, trolleybus et types étendus 7xx du GTFS TCL) : le repli GPS surestime le retard d'environ
# +0,8 min, de façon constante de 0 à 25 min restantes (mêmes 4 journées) ; biais ≈ 0 pour
# le tram. Probablement la marge des horaires en fin de parcours : à revérifier si les
# horaires changent.
GPS_FALLBACK_BUS_CORRECTION_SEC = -48
# `route_type` des bus dans le GTFS TCL (version du 10/12/2026) : 3 (lignes régulières),
# 11 (trolleybus C1, C2, C13, C14, C18) et les types étendus 700 à 799 (713 Junior Direct,
# 711 Pleine Lune N186…, 714, 705, 702), plus 800 (trolleybus, types étendus).
# Tram (0, dont RX et TS), métro (1), funiculaire (7) et navette fluviale (4) : pas de correction.
def is_bus_route_type(route_type) -> bool:
    try:
        value = int(route_type)
    except (TypeError, ValueError):
        return False
    return value in (3, 11, 800) or 700 <= value <= 799
