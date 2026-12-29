"""Passages mesurés par la position des véhicules (flux SIRI Lite Vehicle Monitoring).

V2 (doc/archives/plan-v2.md) : le départ et l'arrivée d'une course se datent par ses
positions GPS successives, là où le flux des passages n'a que des estimations `E`
biaisées au départ (le départ réel est 2 à 3 min plus tard en médiane, constat du
08/12/2026 sur T1, T2, 115 et C13 ; au terminus, `E` et les positions concordent).

- **départ** : sortie d'un rayon de 250 m autour du premier arrêt (le véhicule attend
  souvent à l'écart du poteau ; la traversée du rayon ajoute environ 30 s, valeur
  gardée telle quelle, du même ordre que la précision des relevés) ;
- **arrêt intermédiaire** : relevé le plus proche de l'arrêt, à moins de 80 m
  (`gps_passage`, contrôle `make compare-positions`) ; pour les retards à chaque arrêt
  d'une course (V3, `measured_stop_delays`), passage interpolé le long du parcours ;
- **terminus** : entrée dans un rayon de 150 m.
  Si la trace de la course ne l'atteint jamais, les relevés du même véhicule publiés
  ensuite sous une autre course de la même ligne prennent le relais (`relayed_arrival`) ;
  si elle s'arrête en approche, les derniers mètres sont complétés (`approach_arrival`).

Un passage est daté au milieu des deux relevés qui l'encadrent (±30 s à 60 s
d'intervalle), jamais au-delà de 3 min d'écart (5 min pour l'arrivée de
`measured_endpoints`, `MAX_ARRIVAL_GAP`). Les identifiants de course encodent
`@` en `_x0040_` ; le jour vient de `DataFrameRef` (jour du calendrier GTFS).
"""

import bisect
import itertools
import json
import lzma
import math
import re
import sys
import tarfile
from array import array
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scripts.aggregation.constants import (
    GPS_FALLBACK_BUS_CORRECTION_SEC,
    GPS_FALLBACK_WINDOW,
    PARIS_TIMEZONE,
    is_bus_route_type,
)
from scripts.aggregation.journeys import trip_stop_schedule
from scripts.aggregation.service_dates import (
    gtfs_calendar_date_for_service_date,
    normalize_gtfs_trip_id,
    service_date_for_departure,
)
from scripts.shape_matching import Projection, match_pattern, to_xy

DEPARTURE_RADIUS_M = 250
STOP_RADIUS_M = 80
TERMINUS_RADIUS_M = 150
MAX_GAP = timedelta(minutes=3)
# Entrée dans le rayon du terminus à plus de cette distance de lui le long des arrêts :
# passage en milieu de course d'une ligne en boucle, pas l'arrivée (`arrival_track`).
EARLY_TERMINUS_PASS_M = 1000
# Arrivée mesurée (`measured_endpoints`) : la datation au milieu des deux relevés se trompe
# au plus de la moitié de l'écart, quelle que soit l'approche (bouchon ou non). Simulation
# du 08/12/2026 (relevés retirés d'arrivées mesurées à 1 min près) : erreur médiane 90 s,
# P90 120 s pour 4 à 5 min d'écart, contre 46 % au-delà de 2 min pour 5 à 6 min (décision
# du 09/12/2026). Les départs et `compare_positions` gardent MAX_GAP.
MAX_ARRIVAL_GAP = timedelta(minutes=5)
# Arrivée en approche (`approach_arrival`) : les trams (une position par minute) quittent
# souvent le flux à 150-500 m du terminus et y reviennent 6 à 10 min plus tard sous la course
# suivante. Les derniers mètres sont comptés à APPROACH_SPEED_MPS. Contrôle sur les 17 et
# 18/12/2026 (arrivées mesurées, relevé précédent pris comme dernier) : 1 071 arrivées de tram,
# erreur médiane +14 s, 90 % à 35 s au plus ; autres lignes +1 s et 26 s.
APPROACH_RADIUS_M = 500
APPROACH_SPEED_MPS = 5
# Avance minimale entre les deux derniers relevés : un véhicule arrêté n'est pas en approche.
APPROACH_MIN_STEP_M = 30
# Dernière position répétée telle quelle avant la perte du véhicule (220 vers Givors, 17/12/2026) :
# admise jusqu'à cette durée (557 arrivées vérifiées, 90 % à 28 s au plus) ; au-delà, véhicule arrêté.
APPROACH_MAX_REPEAT = timedelta(seconds=90)
# Arrivée par relais datée à plus de ce délai du dernier relevé : l'approche est plus précise.
RELAY_PRECISE_DELAY = timedelta(minutes=1)

VEHICLE_FILE = re.compile(r"(\d{8}T\d{6})\.\d+Z\.vm\.json(\.xz)?$")
VEHICLE_ARCHIVE = re.compile(r"(\d{4}-\d{2}-\d{2})\.vm\.tar(\.xz)?$")
DATA_FRAME_DAY = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})")
LINE_REF = re.compile(r"::([^:]+):")

Point = tuple[float, float]


def distance_m(a: Point, b: Point) -> float:
    """Distance approchée en mètres (projection équirectangulaire, suffisante à l'échelle d'une ville)."""
    dlat = math.radians(b[0] - a[0])
    dlon = math.radians(b[1] - a[1]) * math.cos(math.radians(a[0]))
    return 6_371_000 * math.hypot(dlat, dlon)


def _midpoint(before: datetime, after: datetime, max_gap: timedelta = MAX_GAP) -> datetime | None:
    return before + (after - before) / 2 if after - before <= max_gap else None


def gps_departure(track: list[tuple[datetime, Point]], stop: Point) -> datetime | None:
    """Sortie du rayon de départ, après au moins un relevé à l'intérieur."""
    for index in range(1, len(track)):
        if distance_m(stop, track[index][1]) > DEPARTURE_RADIUS_M:
            if distance_m(stop, track[index - 1][1]) <= DEPARTURE_RADIUS_M:
                return _midpoint(track[index - 1][0], track[index][0])
            return None  # vu pour la première fois déjà hors du rayon
    return None


def gps_passage(track: list[tuple[datetime, Point]], stop: Point) -> datetime | None:
    """Relevé le plus proche de l'arrêt, s'il en est à moins de STOP_RADIUS_M."""
    if not track:
        return None
    moment, closest = min(((t, distance_m(stop, p)) for t, p in track), key=lambda item: item[1])
    return moment if closest <= STOP_RADIUS_M else None


def gps_arrival(
    track: list[tuple[datetime, Point]], stop: Point, max_gap: timedelta = MAX_GAP,
) -> datetime | None:
    """Entrée dans le rayon du terminus, après au moins un relevé à l'extérieur,
    au plus `max_gap` entre les deux relevés."""
    for index in range(1, len(track)):
        if distance_m(stop, track[index][1]) <= TERMINUS_RADIUS_M:
            if distance_m(stop, track[index - 1][1]) > TERMINUS_RADIUS_M:
                return _midpoint(track[index - 1][0], track[index][0], max_gap)
            return None
    return None


def vehicle_positions(document: dict) -> Iterator[tuple[str, str, date, datetime, Point]]:
    """(ligne, course GTFS, jour du calendrier GTFS, heure de Paris sans fuseau, position)."""
    for line, trip, day, moment, point, _ in vehicle_activities(document):
        yield line, trip, day, moment, point


def vehicle_activities(document: dict) -> Iterator[tuple[str, str, date, datetime, Point, str]]:
    """Comme `vehicle_positions`, avec l'identifiant du véhicule (`VehicleRef`, chaîne vide sans)."""
    try:
        deliveries = document["Siri"]["ServiceDelivery"]["VehicleMonitoringDelivery"]
    except (KeyError, TypeError):
        return
    for delivery in deliveries:
        for activity in delivery.get("VehicleActivity") or []:
            journey = activity.get("MonitoredVehicleJourney") or {}
            frame = journey.get("FramedVehicleJourneyRef") or {}
            ref = str(frame.get("DatedVehicleJourneyRef", ""))
            day = DATA_FRAME_DAY.search(str((frame.get("DataFrameRef") or {}).get("value", "")))
            line = LINE_REF.search(str((journey.get("LineRef") or {}).get("value", "")))
            location = journey.get("VehicleLocation") or {}
            recorded = str(activity.get("RecordedAtTime", ""))
            if "::" not in ref or not day or not line or location.get("Latitude") is None:
                continue
            try:
                moment = datetime.fromisoformat(recorded[:19]).replace(tzinfo=timezone.utc)
                point = (float(location["Latitude"]), float(location["Longitude"]))
            except (ValueError, TypeError, KeyError):
                continue
            trip = normalize_gtfs_trip_id(ref.split("::", 1)[1].rsplit(":", 1)[0])
            vehicle = str((journey.get("VehicleRef") or {}).get("value", "") or "")
            yield (
                line.group(1), trip, date(*map(int, day.groups())),
                moment.astimezone(PARIS_TIMEZONE).replace(tzinfo=None), point, vehicle,
            )


def iter_vehicle_documents(
    directory: Path,
    day_from: date,
    day_to: date,
    window: tuple[datetime, datetime] | None = None,
) -> Iterator[dict]:
    """Instantanés des positions (archives `.vm.tar.xz`, anciennes `.vm.tar`, fichiers du jour).

    `day_from`, `day_to` : jours UTC des fichiers ; `window` (UTC sans fuseau, bornes
    incluses) écarte d'après leur nom, sans les lire, les instantanés hors de la fenêtre.
    """
    def wanted(name: str) -> bool:
        match = VEHICLE_FILE.search(name)
        if not match:
            return False
        moment = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S")
        if not day_from <= moment.date() <= day_to:
            return False
        return window is None or window[0] <= moment <= window[1]

    for path in sorted(directory.glob("*.vm.tar*")):
        match = VEHICLE_ARCHIVE.match(path.name)
        if not match or not day_from <= date.fromisoformat(match.group(1)) <= day_to:
            continue
        print(f"  Positions : {path.name}", flush=True)
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                if member.isfile() and wanted(member.name):
                    handle = archive.extractfile(member)
                    if handle is not None:
                        yield _vehicle_document(member.name, handle.read())
    for path in sorted(directory.glob("*.vm.json.xz")):
        if wanted(path.name):
            yield _vehicle_document(path.name, path.read_bytes())


def _vehicle_document(name: str, content: bytes) -> dict:
    try:
        return json.loads(lzma.decompress(content) if name.endswith(".xz") else content)
    except (lzma.LZMAError, json.JSONDecodeError):
        print(f"⚠ Instantané illisible ignoré : {name}", file=sys.stderr)
        return {}



# Garde-fous des mesures (décision du 08/12/2026) : un même véhicule apparaît parfois
# sous la course suivante (doc/api-donnees-grand-lyon.md, section 5). Hors de ces bornes,
# la mesure est écartée au profit de l'estimation du flux.
MEASURED_START_DELAY_RANGE = (-5 * 60, 90 * 60)
MEASURED_END_DELAY_RANGE = (-20 * 60, 120 * 60)


def relayed_arrival(
    track: list[tuple[datetime, Point]], relay: list[tuple[datetime, Point]], stop: Point,
) -> datetime | None:
    """Arrivée datée sur les relevés du même véhicule publiés sous sa course suivante.

    Seulement si la trace de la course n'a jamais atteint le rayon du terminus : le flux
    des véhicules passe parfois à la course suivante avant le terminus (constat du
    08/12/2026). Même règle que l'arrivée de `measured_endpoints` (entrée dans le rayon,
    au plus `MAX_ARRIVAL_GAP` entre les deux relevés), à partir du dernier relevé de la course.
    """
    if not track or not relay or any(distance_m(stop, point) <= TERMINUS_RADIUS_M for _, point in track):
        return None
    return gps_arrival(
        [track[-1]] + [record for record in relay if record[0] > track[-1][0]], stop, MAX_ARRIVAL_GAP,
    )


def arrival_track(
    track: list[tuple[datetime, Point]], stop_ids, coordinates: dict[str, Point],
) -> list[tuple[datetime, Point]]:
    """Relevés où chercher l'arrivée (`gps_arrival`) : sans les entrées dans le rayon du
    terminus faites en milieu de course.

    Une ligne en boucle peut frôler son terminus en route (88 du 10/12/2026 : terminus à 110 m
    de Pav. Urgences, desservi 15 min plus tôt). Une entrée est écartée si le relevé qui la
    fait est situé (`locate_track` : progression monotone, vitesse bornée) à plus de
    `EARLY_TERMINUS_PASS_M` du terminus le long des arrêts ; la recherche reprend après elle.
    Relevé non situé : entrée gardée, comme avant.
    """
    points = [coordinates.get(stop_id) for stop_id in stop_ids]
    terminus = points[-1]
    if terminus is None or not track or distance_m(terminus, track[0][1]) <= TERMINUS_RADIUS_M:
        return track
    lengths = [distance_m(a, b) if a is not None and b is not None else 0.0 for a, b in zip(points, points[1:])]
    total = sum(lengths)
    offsets = [sum(lengths[:index]) for index in range(len(lengths))]
    located = None
    start = 0
    for index in range(1, len(track)):
        if not (distance_m(terminus, track[index][1]) <= TERMINUS_RADIUS_M < distance_m(terminus, track[index - 1][1])):
            continue
        if located is None:
            located = locate_track(track, points)
        item = located[index]
        if item is None or total - (offsets[item[2]] + item[3] * lengths[item[2]]) <= EARLY_TERMINUS_PASS_M:
            return track[max(index - 1, start):]
        start = index
    return track[start:]


def approach_arrival(
    track: list[tuple[datetime, Point]], stop_ids, coordinates: dict[str, Point],
) -> datetime | None:
    """Arrivée d'une course dont la trace s'arrête en approche du terminus, sans l'atteindre.

    Le dernier relevé est à APPROACH_RADIUS_M au plus du terminus, s'en est rapproché depuis le
    précédent (MAX_GAP au plus entre les deux ; dernière position répétée admise pendant
    APPROACH_MAX_REPEAT) et se situe en fin de parcours (`locate_track` :
    une ligne en boucle peut frôler son terminus en route). L'entrée dans le rayon du terminus
    est datée en comptant la distance restante à APPROACH_SPEED_MPS (70 s au plus).
    """
    points = [coordinates.get(stop_id) for stop_id in stop_ids]
    terminus = points[-1]
    if terminus is None or len(track) < 2:
        return None
    moment, last = track[-1]
    index = len(track) - 1
    while index > 0 and track[index - 1][1] == last:
        index -= 1
    reached = track[index][0]  # première fois à la dernière position
    if index == 0 or moment - reached > APPROACH_MAX_REPEAT:
        return None
    before, previous = track[index - 1]
    distance = distance_m(terminus, last)
    if (
        not TERMINUS_RADIUS_M < distance <= APPROACH_RADIUS_M
        or distance_m(terminus, previous) - distance < APPROACH_MIN_STEP_M
        or reached - before > MAX_GAP
        or any(distance_m(terminus, point) <= TERMINUS_RADIUS_M for _, point in track)
    ):
        return None
    item = locate_track(track, points)[-1]
    if item is None:
        return None
    lengths = [distance_m(a, b) if a is not None and b is not None else 0.0 for a, b in zip(points, points[1:])]
    if sum(lengths[item[2]:]) - item[3] * lengths[item[2]] > EARLY_TERMINUS_PASS_M:
        return None
    return moment + timedelta(seconds=(distance - TERMINUS_RADIUS_M) / APPROACH_SPEED_MPS)


def measured_endpoints(
    track: list[tuple[datetime, Point]],
    stops: tuple[tuple[str, ...], list[int], list[int]],
    coordinates: dict[str, Point],
    calendar_day: date,
    relay: list[tuple[datetime, Point]] = (),
    approach: bool = True,
) -> dict:
    """Retards au départ et à l'arrivée mesurés par GPS, en secondes.

    `stops` : arrêts de la course avec heures d'arrivée et de départ prévues (GTFS),
    `calendar_day` : jour du calendrier GTFS de la course, `relay` : relevés du même
    véhicule sous sa course suivante (`relayed_arrival`, arrivée seulement), `approach` :
    arrivée complétée si la trace s'arrête en approche (`approach_arrival`), à exclure pour un
    demi-tour. Renvoie
    `{"start_delay_sec", "end_delay_sec", "rejected", "relayed", "approached"}` : une valeur vaut None
    si elle n'est pas datable ou hors des garde-fous ; `rejected` nomme les mesures
    écartées (`depart`, `arrivee`) pour le résumé du pipeline ; `relayed` indique une
    arrivée datée par relais, `approached` une arrivée datée en approche.
    """
    stop_ids, arrivals, departures = stops
    midnight = datetime.combine(calendar_day, datetime.min.time())
    track = sorted(track)
    result = {"start_delay_sec": None, "end_delay_sec": None, "rejected": [], "relayed": False,
              "approached": False}
    if len(stop_ids) < 2:
        return result

    first, last = coordinates.get(stop_ids[0]), coordinates.get(stop_ids[-1])
    departed = gps_departure(track, first) if first else None
    arrived = gps_arrival(track, last, MAX_ARRIVAL_GAP) if last else None
    relayed = approached = False
    if arrived is None and last:
        arrived = relayed_arrival(track, sorted(relay), last)
        relayed = arrived is not None
        if approach and (arrived is None or arrived - track[-1][0] > RELAY_PRECISE_DELAY):
            approaching = approach_arrival(track, stop_ids, coordinates)
            if approaching is not None:
                arrived, relayed, approached = approaching, False, True
    # Entrée dans le rayon du terminus avant le départ : véhicule qui finit sa course précédente.
    if departed is not None and arrived is not None and departed >= arrived:
        result["rejected"] = ["depart", "arrivee"]
        return result
    if arrived is not None and not relayed and not approached:
        # Ligne en boucle : entrée en milieu de course écartée (`arrival_track`).
        arrived = gps_arrival(arrival_track(track, stop_ids, coordinates), last, MAX_ARRIVAL_GAP)

    for key, label, moment, scheduled_sec, (low, high) in (
        ("start_delay_sec", "depart", departed, departures[0], MEASURED_START_DELAY_RANGE),
        ("end_delay_sec", "arrivee", arrived, arrivals[-1], MEASURED_END_DELAY_RANGE),
    ):
        if moment is None:
            continue
        delay = round((moment - (midnight + timedelta(seconds=scheduled_sec))).total_seconds())
        if low <= delay <= high:
            result[key] = delay
        else:
            result["rejected"].append(label)
    result["relayed"] = relayed and result["end_delay_sec"] is not None
    result["approached"] = approached and result["end_delay_sec"] is not None
    return result


# Repli GPS (`gps_fallback_arrival`) : parcours approché par des segments droits entre arrêts
# consécutifs ; un relevé à plus de GPS_OFF_ROUTE_M de tout segment est hors parcours. Parmi
# les segments à au plus GPS_ORDER_TOLERANCE_M du plus proche, le premier l'emporte (une
# ligne qui repasse près d'un arrêt déjà desservi ne fait pas sauter la progression).
GPS_OFF_ROUTE_M = 150
GPS_ORDER_TOLERANCE_M = 30
# Avance maximale entre deux relevés situés, le long des arrêts (108 km/h, au-delà de toute
# vitesse commerciale TCL) : écarte un relevé isolé projeté loin en avant.
GPS_MAX_SPEED_MPS = 30
# Trajet le plus cohérent (`_consistent_track`) : cherché quand le placement relevé par relevé en
# laisse au moins GPS_RETRY_UNLOCATED hors parcours, et retenu s'il en explique autant de plus.
# Mesuré sur les 17 et 18/12/2026 : sur 774 passages déplacés de plus d'une minute et vérifiables,
# 703 plus proches du moment où le véhicule frôle l'arrêt, 13 plus éloignés.
GPS_RETRY_UNLOCATED = 2
# Coût d'un relevé laissé hors parcours (m), coût par mètre avancé (à égalité, l'endroit le moins
# avancé l'emporte) et nombre de trajets suivis de front.
GPS_UNLOCATED_COST_M = GPS_OFF_ROUTE_M
GPS_ADVANCE_COST = 0.01
GPS_KEPT_PATHS = 8


def _project(point: Point, a: Point, b: Point) -> tuple[float, float]:
    """(distance en m, fraction 0..1) du point projeté sur le segment a-b (plan local)."""
    k = math.cos(math.radians(a[0]))
    ax, ay, bx, by = a[1] * k, a[0], b[1] * k, b[0]
    px, py = point[1] * k, point[0]
    dx, dy = bx - ax, by - ay
    norm = dx * dx + dy * dy
    fraction = 0.0 if norm == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / norm))
    projected = (a[0] + fraction * (b[0] - a[0]), a[1] + fraction * (b[1] - a[1]))
    return distance_m(point, projected), fraction


def _consistent_track(
    track: list[tuple[datetime, Point]], stop_points: list[Point | None], lengths: list[float], offsets: list[float],
) -> list[tuple[datetime, Point, int, float] | None]:
    """Placement de l'ensemble des relevés qui s'écarte le moins du parcours (programmation
    dynamique), sous les contraintes de `locate_track` : progression monotone, avance bornée.

    Coût : distance de chaque relevé à son segment, GPS_UNLOCATED_COST_M par relevé hors parcours.
    Sur une boucle, se placer trop tôt sur la branche du retour laisse les relevés suivants hors
    parcours : ce trajet perd contre celui qui suit la boucle.
    """
    segments = len(stop_points) - 1
    # Trajet : (coût, segment, abscisse, heure, chaîne (rang du relevé, segment, fraction, précédent)).
    paths: list[tuple] = []
    unlocated = 0.0
    for rank, (moment, point) in enumerate(track):
        reach = [
            path[2] + GPS_MAX_SPEED_MPS * max((moment - path[3]).total_seconds(), 0) + GPS_OFF_ROUTE_M
            for path in paths
        ]
        # Un trajet peut toujours commencer à ce relevé (les précédents restant hors parcours).
        found = []
        for index in range(segments):
            if stop_points[index] is None or stop_points[index + 1] is None:
                continue
            distance, fraction = _project(point, stop_points[index], stop_points[index + 1])
            if distance > GPS_OFF_ROUTE_M:
                continue
            offset = offsets[index] + fraction * lengths[index]
            cost, chain = unlocated + GPS_ADVANCE_COST * offset, None
            for path, limit in zip(paths, reach):
                if path[1] <= index and offset <= limit:
                    candidate = path[0] + GPS_ADVANCE_COST * max(0.0, offset - path[2])
                    if candidate < cost:
                        cost, chain = candidate, path[4]
            found.append((cost + distance, index, offset, moment, (rank, index, fraction, chain)))
        paths = [(path[0] + GPS_UNLOCATED_COST_M, *path[1:]) for path in paths] + found
        paths = sorted(paths, key=lambda path: path[0])[:GPS_KEPT_PATHS]
        unlocated += GPS_UNLOCATED_COST_M
    located: list[tuple[datetime, Point, int, float] | None] = [None] * len(track)
    chain = paths[0][4] if paths else None
    while chain is not None:
        rank, index, fraction, chain = chain
        located[rank] = (*track[rank], index, fraction)
    return located


def _placement_cost(
    track: list[tuple[datetime, Point]], stop_points: list[Point | None],
    located: list[tuple[datetime, Point, int, float] | None],
) -> float:
    return sum(
        GPS_UNLOCATED_COST_M if found is None
        else _project(point, stop_points[found[2]], stop_points[found[2] + 1])[0]
        for (_, point), found in zip(track, located)
    )


def locate_track(
    track: list[tuple[datetime, Point]], stop_points: list[Point | None],
) -> list[tuple[datetime, Point, int, float] | None]:
    """Situe chaque relevé sur le parcours : (heure, position, rang du segment, fraction), ou
    None hors du parcours.

    Progression monotone : jamais avant le segment du relevé précédent. Avance bornée : depuis
    le dernier relevé situé, au plus `GPS_MAX_SPEED_MPS` × écart de temps + `GPS_OFF_ROUTE_M`,
    en distance le long des arrêts ; sinon un relevé isolé projeté loin en avant (segment voisin
    d'un autre tronçon) figerait la progression. Un segment dont un arrêt n'a pas de coordonnées
    compte pour une longueur nulle (avance non bornée sur lui).

    Un relevé placé trop tôt sur la branche du retour d'une boucle (110 vers Gare de Vaise) fige
    la progression et laisse les suivants hors parcours : si au moins `GPS_RETRY_UNLOCATED` le
    sont, le trajet le plus cohérent (`_consistent_track`) le remplace s'il est nettement meilleur.
    """
    lengths = [
        distance_m(a, b) if a is not None and b is not None else 0.0
        for a, b in zip(stop_points, stop_points[1:])
    ]
    offsets = [0.0]
    for length in lengths:
        offsets.append(offsets[-1] + length)
    current = 0
    previous: tuple[datetime, float] | None = None  # (heure, distance parcourue) du dernier relevé situé
    located: list[tuple[datetime, Point, int, float] | None] = []
    for moment, point in track:
        limit = (
            previous[1] + GPS_MAX_SPEED_MPS * max((moment - previous[0]).total_seconds(), 0) + GPS_OFF_ROUTE_M
            if previous is not None else math.inf
        )
        # Abscisses croissantes : au-delà du premier segment qui commence après `limit`, aucun
        # n'est atteignable ; inutile de projeter le relevé sur le reste du parcours.
        end = bisect.bisect_right(offsets, limit, lo=current, hi=len(stop_points) - 1)
        candidates = [
            (index, distance, fraction)
            for index in range(current, end)
            if stop_points[index] is not None and stop_points[index + 1] is not None
            for distance, fraction in [_project(point, stop_points[index], stop_points[index + 1])]
            if offsets[index] + fraction * lengths[index] <= limit
        ]
        best = min((distance for _, distance, _ in candidates), default=None)
        if best is None or best > GPS_OFF_ROUTE_M:
            located.append(None)
            continue
        index, _, fraction = next(c for c in candidates if c[1] <= best + GPS_ORDER_TOLERANCE_M)
        current = index
        previous = (moment, offsets[index] + fraction * lengths[index])
        located.append((moment, point, index, fraction))
    first = next((rank for rank, found in enumerate(located) if found is not None), None)
    if first is None or sum(found is None for found in located[first:]) < GPS_RETRY_UNLOCATED:
        return located
    consistent = _consistent_track(track, stop_points, lengths, offsets)
    gain = _placement_cost(track, stop_points, located) - _placement_cost(track, stop_points, consistent)
    return consistent if gain >= GPS_RETRY_UNLOCATED * GPS_UNLOCATED_COST_M else located


def gps_fallback_arrival(
    track: list[tuple[datetime, Point]],
    stops: tuple[tuple[str, ...], list[int], list[int]],
    coordinates: dict[str, Point],
    calendar_day: date,
    departed: datetime | None = None,
    correction_sec: int = 0,
) -> dict | None:
    """Arrivée estimée d'après le point le plus avancé de la course sur le parcours (repli GPS).

    Retard = heure du relevé − horaire prévu interpolé à cet endroit (départ prévu de l'arrêt
    du segment + fraction × durée prévue du segment), supposé conservé jusqu'au terminus, plus
    `correction_sec` (biais des bus, `GPS_FALLBACK_BUS_CORRECTION_SEC`).

    Seuls comptent les relevés postérieurs à la sortie du rayon de départ (ligne en boucle :
    le véhicule attend au terminus, qui est aussi le premier arrêt). Rien :
    - si la trace est ensuite entrée dans le rayon du terminus (`TERMINUS_RADIUS_M`) : arrivée
      non datable (relevés trop espacés, boucle), le dernier relevé serait une attente au
      terminus, comptée à tort comme du retard ;
    - avec un départ mesuré (`departed`), si le relevé ne lui est pas postérieur ; sans départ
      mesuré, si le relevé n'est pas postérieur au départ prévu ou reste sur le premier
      segment (véhicule peut-être pas encore parti) ;
    - si le temps prévu restant dépasse `GPS_FALLBACK_WINDOW`, ou si le retard sort des
      garde-fous de l'arrivée mesurée.
    Renvoie `{"end_delay_sec", "lead_sec", "stop_id"}` (`stop_id` : arrêt suivant le relevé,
    fin du segment) ou None.
    """
    stop_ids, arrivals, departures = stops
    if len(stop_ids) < 2:
        return None
    stop_points = [coordinates.get(stop_id) for stop_id in stop_ids]
    first, last = stop_points[0], stop_points[-1]
    midnight = datetime.combine(calendar_day, datetime.min.time())
    track = sorted(track)
    if first is not None:
        track = list(itertools.dropwhile(
            lambda record: distance_m(first, record[1]) <= DEPARTURE_RADIUS_M, track,
        ))
    if last is not None and any(distance_m(last, point) <= TERMINUS_RADIUS_M for _, point in track):
        return None
    scheduled_departure = midnight + timedelta(seconds=departures[0])
    located = [found for found in locate_track(track, stop_points) if found is not None]
    if departed is not None and first is not None:
        located = [
            found for found in located
            if found[2] > 0 or distance_m(first, found[1]) > DEPARTURE_RADIUS_M
        ]
    if located:
        # Point le plus avancé, atteint le plus tôt : le flux garde parfois le véhicule sous
        # la course bien après (C8 du 11/12/2026, prévue 19:08-19:57, relevés jusqu'à 21:04) ;
        # un relevé plus tard sans progression ne date pas le passage.
        found = max(located, key=lambda record: (record[2], record[3]))
        moment, point, index, fraction = found
        if departed is not None:
            if moment <= departed:
                return None
        elif index == 0 or moment <= scheduled_departure:
            return None
        scheduled = departures[index] + fraction * (arrivals[index + 1] - departures[index])
        lead = arrivals[-1] - scheduled
        if lead > GPS_FALLBACK_WINDOW.total_seconds():
            return None
        delay = round((moment - midnight).total_seconds() - scheduled) + correction_sec
        low, high = MEASURED_END_DELAY_RANGE
        if not low <= delay <= high:
            return None
        return {"end_delay_sec": delay, "lead_sec": round(lead), "stop_id": stop_ids[index + 1]}
    return None


# Retards à chaque arrêt (V3, doc/archives/plan-v3.md, décision 2) : un arrêt intermédiaire est daté au
# moment où le véhicule arrive à STOP_APPROACH_M de l'arrêt, le long du parcours ; la marge
# évite de dater à son redépart un véhicule arrêté quelques mètres avant le poteau.
STOP_APPROACH_M = 30


def measured_stop_delays(
    track: list[tuple[datetime, Point]],
    stops: tuple[tuple[str, ...], list[int], list[int]],
    coordinates: dict[str, Point],
    calendar_day: date,
) -> list[int | None]:
    """Retard d'arrivée mesuré par GPS à chaque arrêt intermédiaire de la course (None si non daté).

    Un élément par arrêt de `stops` ; le premier et le dernier valent toujours None (départ et
    arrivée viennent de la fiche, `measured_endpoints`). Les relevés sont situés sur le parcours
    (`locate_track`, segments droits entre les arrêts qui ont des coordonnées) ; abscisse = début
    du segment + fraction × longueur. Passage à l'arrêt k = moment où l'abscisse atteint celle de
    l'arrêt moins `STOP_APPROACH_M`, interpolé linéairement entre les deux relevés situés qui
    encadrent ce seuil, s'ils sont à `MAX_GAP` au plus l'un de l'autre. Retard = passage −
    arrivée prévue (secondes depuis le minuit de `calendar_day`, jour du calendrier GTFS) ; hors
    de `MEASURED_END_DELAY_RANGE`, écarté. Arrêt sans coordonnées : non daté.

    Relevés antérieurs au premier relevé dans le rayon de départ (`DEPARTURE_RADIUS_M`) écartés :
    le véhicule finit parfois sa course précédente sous l'identifiant de celle-ci.
    """
    stop_ids, arrivals, _ = stops
    delays: list[int | None] = [None] * len(stop_ids)
    if len(stop_ids) < 3:
        return delays
    # Parcours réduit aux arrêts qui ont des coordonnées (rang d'origine de chacun).
    ranks = [rank for rank, stop_id in enumerate(stop_ids) if stop_id in coordinates]
    points = [coordinates[stop_ids[rank]] for rank in ranks]
    if len(points) < 2:
        return delays
    offsets = [0.0]
    for a, b in zip(points, points[1:]):
        offsets.append(offsets[-1] + distance_m(a, b))
    track = sorted(track)
    first = coordinates.get(stop_ids[0])
    if first is not None:
        start = next(
            (index for index, (_, point) in enumerate(track) if distance_m(first, point) <= DEPARTURE_RADIUS_M),
            0,
        )
        track = track[start:]
    progress = []
    for found in locate_track(track, points):
        if found is None:
            continue
        moment, point, index, fraction = found
        if fraction >= 1.0 and index + 2 < len(points):
            # `locate_track` garde le premier segment à GPS_ORDER_TOLERANCE_M près : un relevé
            # quelques mètres après un arrêt reste au bout du segment précédent. Son abscisse
            # vient alors du segment suivant (projection nulle s'il est encore avant l'arrêt).
            index, fraction = index + 1, _project(point, points[index + 1], points[index + 2])[1]
        progress.append((moment, offsets[index] + fraction * (offsets[index + 1] - offsets[index])))
    if len(progress) < 2:
        return delays
    # Abscisse maximale atteinte à chaque relevé : le premier relevé au-delà d'un seuil est
    # précédé d'un relevé en deçà (les petits reculs d'un relevé à l'autre ne comptent pas).
    reached = list(itertools.accumulate((distance for _, distance in progress), max))
    midnight = datetime.combine(calendar_day, datetime.min.time())
    low, high = MEASURED_END_DELAY_RANGE
    for position, rank in enumerate(ranks):
        if rank == 0 or rank == len(stop_ids) - 1:
            continue
        threshold = offsets[position] - STOP_APPROACH_M
        index = bisect.bisect_left(reached, threshold)
        if index == 0 or index == len(progress):
            continue  # vu pour la première fois déjà au-delà, ou jamais arrivé
        (before, s_before), (after, s_after) = progress[index - 1], progress[index]
        if after - before > MAX_GAP or s_after <= s_before:
            continue
        moment = before + (after - before) * ((threshold - s_before) / (s_after - s_before))
        delay = round((moment - midnight).total_seconds() - arrivals[rank])
        if low <= delay <= high:
            delays[rank] = delay
    return delays


# Tronçons déviés (doc/archives/plan-deviations.md) : relevés comparés au tracé WFS rapproché de la
# course (`shape_matching.match_pattern`), pas aux segments droits entre arrêts, qui s'écartent
# de la voie dans les courbes entre arrêts éloignés (25 % des courses suivies marquées déviées
# le 09/12/2026, trams compris ; 5 % avec le tracé). Hors parcours : à plus de
# `SEARCH_RADIUS_M` (150 m) du tracé ; au moins DETOUR_MIN_POINTS relevés consécutifs (un relevé
# isolé peut être une imprécision du GPS). Bus seulement : un tram ou un train ne quitte pas ses
# voies, et le tracé grossier de certaines lignes (Rhônexpress) ferait de fausses déviations.
DETOUR_MIN_POINTS = 2
# Recul toléré le long du tracé d'un relevé à l'autre (arrêt, imprécision du GPS) ; au-delà, le
# relevé est sur une autre partie du tracé (boucle) et n'est pas un repère.
DETOUR_BACKTRACK_M = 50
# Comme `shape_matching._ORDER_TOLERANCE_M` : parmi les positions presque aussi proches, la
# première le long du tracé.
DETOUR_ORDER_TOLERANCE_M = 15
# Relevés sur le tracé gardés entre l'arrêt et l'écart : pas ceux d'un véhicule arrêté.
DETOUR_MIN_STEP_M = 15


def _lonlat(point: Point) -> list[float]:
    return [round(point[1], 6), round(point[0], 6)]


def detect_detours(
    track: list[tuple[datetime, Point]],
    stop_ids: tuple[str, ...],
    coordinates: dict[str, Point],
    first: int,
    last: int,
    projection: Projection,
) -> list[dict]:
    """Portions de la partie desservie (rangs `first` à `last`) où le véhicule a quitté le tracé.

    `projection` : arrêts de la course projetés sur le tracé WFS retenu (`match_pattern`), une
    position par arrêt de `stop_ids` (None : arrêt hors du tracé). Relevés antérieurs au rayon
    de départ du premier arrêt desservi écartés (fin de la course précédente du véhicule).
    Chaque relevé est situé le long du tracé sans reculer de plus de `DETOUR_BACKTRACK_M` ; à
    plus de `SEARCH_RADIUS_M` du tracé, il est hors parcours. Déviation : au moins
    `DETOUR_MIN_POINTS` relevés hors parcours consécutifs, encadrés par un relevé situé avant et
    un après, dans la partie desservie ; une suite non encadrée (avant le départ, après la fin
    de la trace) est une attente ou un trajet vers le dépôt.

    Renvoie `[{"from": rang, "to": rang, "points": [[lon, lat], ...]}]` dans l'ordre du parcours :
    de l'arrêt `from` (dernier avant le relevé situé avant) à l'arrêt `to` (premier après le
    relevé situé après), rangs dans `stop_ids` ; points relevés entre ces deux arrêts, y compris
    ceux encore sur le tracé : la carte remplace ces tronçons entiers par la trace. Déviations
    dont les tronçons se touchent : fusionnées.
    """
    shape = projection.shape
    served = [(rank, position) for rank in range(first, last + 1)
              if (position := projection.positions[rank]) is not None]
    if len(served) < 2:
        return []
    track = sorted(track)
    first_point = coordinates.get(stop_ids[first])
    if first_point is not None:
        start = next((index for index, (_, point) in enumerate(track)
                      if distance_m(first_point, point) <= DEPARTURE_RADIUS_M), None)
        if start is None:
            return []
        track = track[start:]

    def along(position: float) -> float:
        return shape.length - position if projection.reversed else position

    # Relevés retenus : position GPS, position le long du tracé (None : hors parcours).
    kept: list[tuple[Point, float | None]] = []
    # Écarts : rangs des arrêts `from` et `to`, indices dans `kept` des relevés situés avant et après.
    found: list[list[int]] = []
    before: float | None = None  # position le long du tracé du dernier relevé situé
    run: list[Point] = []
    reached = -math.inf
    for _, point in track:
        candidates = [(distance, along(position))
                      for distance, position in shape.candidates(to_xy(point[1], point[0]))]
        if not candidates:
            if before is not None:
                run.append(point)
            continue
        ahead = [(distance, position) for distance, position in candidates
                 if position >= reached - DETOUR_BACKTRACK_M]
        if not ahead:
            continue  # près du tracé, mais sur une partie déjà parcourue : ni déviation ni repère
        nearest = min(distance for distance, _ in ahead)
        position = min(position for distance, position in ahead if distance <= nearest + DETOUR_ORDER_TOLERANCE_M)
        if len(run) >= DETOUR_MIN_POINTS and before is not None \
                and before < served[-1][1] and position > served[0][1]:
            start_rank = max((rank for rank, stop in served if stop <= before), default=served[0][0])
            end_rank = min((rank for rank, stop in served if stop >= position and rank > start_rank),
                           default=served[-1][0])
            start = len(kept) - 1
            kept.extend((off_route, None) for off_route in run)
            if found and found[-1][1] >= start_rank:
                found[-1][1] = max(found[-1][1], end_rank)
                found[-1][3] = len(kept)
            else:
                found.append([start_rank, end_rank, start, len(kept)])
        run = []
        kept.append((point, position))
        before = position
        reached = max(reached, position)

    stop_positions = dict(served)
    return [{"from": start_rank, "to": end_rank,
             "points": _detour_points(kept, start, end, stop_positions[start_rank], stop_positions[end_rank])}
            for start_rank, end_rank, start, end in found]


def _detour_points(
    kept: list[tuple[Point, float | None]], start: int, end: int, first_stop: float, last_stop: float,
) -> list[list[float]]:
    """Trace d'un écart (`kept[start:end + 1]`), prolongée des relevés sur le tracé jusqu'aux
    arrêts qui l'encadrent (positions `first_stop` et `last_stop` le long du tracé)."""
    points = [point for point, _ in kept[start:end + 1]]
    for point, position in reversed(kept[:start]):
        if position is None or position < first_stop:
            break
        if distance_m(point, points[0]) >= DETOUR_MIN_STEP_M:
            points.insert(0, point)
    for point, position in kept[end + 1:]:
        if position is None or position > last_stop:
            break
        if distance_m(point, points[-1]) >= DETOUR_MIN_STEP_M:
            points.append(point)
    return [_lonlat(point) for point in points]


def trip_projection(
    gtfs: dict, schedule: dict, stop_ids: tuple[str, ...], coordinates: dict[str, Point],
    shapes_by_line: dict, cache: dict,
) -> Projection | None:
    """Arrêts d'une course de bus projetés sur son tracé WFS (`match_pattern`, comme la carte
    de la V4), mis en cache par ligne et suite d'arrêts ; None hors bus, sans tracé convenable
    ou si un arrêt n'a pas de coordonnées."""
    route = gtfs.get("routes", {}).get(schedule.get("route_id"), {})
    if not is_bus_route_type(route.get("route_type")):
        return None
    line = str(route.get("route_short_name", "")).strip()
    key = (line, stop_ids)
    if key not in cache:
        if any(stop_id not in coordinates for stop_id in stop_ids):
            cache[key] = None
        else:
            points = [to_xy(coordinates[stop_id][1], coordinates[stop_id][0]) for stop_id in stop_ids]
            cache[key] = match_pattern(points, shapes_by_line.get(line, [])).best
    return cache[key]


# Positions d'une date de service, par course : tableau plat [t, lat, lon, t, lat, lon…]
# (t en secondes, heure de Paris sans fuseau) : environ 860 000 positions un jour de
# semaine, trop pour des tuples de datetime.
_EPOCH = datetime(1970, 1, 1)


# Relais (`relayed_arrival`) : relevés du véhicule gardés après la fin de la trace d'une course.
RELAY_WINDOW = timedelta(minutes=30)

# Trajet modifié (constat du 08/12/2026, `detect_turns`) : le véhicule passe à une course de
# la même ligne en sens inverse sans aller au terminus. Les deux relevés qui encadrent le
# changement sont à moins de TURN_MAX_GAP d'intervalle et TURN_MAX_SHIFT_M l'un de l'autre
# (il a tourné sur place), à plus de TURN_MIN_DISTANCE_M du terminus de la course quittée et
# du premier arrêt de la suivante : au-delà, un passage au terminus entre deux relevés (une
# minute) est exclu. Changement dans le même sens : erreur d'étiquette, pas un trajet modifié.
TURN_MAX_GAP = timedelta(minutes=2)
TURN_MAX_SHIFT_M = 300
TURN_MIN_DISTANCE_M = 500
# Demi-tour pendant un trou de relevés (constat du 17/12/2026, bus 2704 de la 115 le 16/12 :
# garé 40 min à l'écart, 17 min sans relevé, puis repris à Gare d'Oullins sous la course
# retour, alors qu'aller au terminus et revenir prenait 55 min prévues). Le trajet prévu
# manquant (du dernier relevé au terminus de la course quittée, puis du premier arrêt de la
# suivante au premier relevé) dure au moins TURN_MIN_MISSING et le trou en représente au plus
# TURN_MAX_GAP_RATIO : le véhicule n'a pas pu faire la boucle. En deçà de 15 min (boucles de
# terminus de la 143 ou de la 140, 4 à 9 min), l'horaire prévu ne suffit pas à l'exclure.
# Point de reprise sur le parcours des deux courses (`GPS_OFF_ROUTE_M`), dernier relevé de la
# course quittée à TURN_MAX_PARKED_M au plus (garé à l'écart ; un véhicule au dépôt, à 4 km,
# est écarté) ; aucun véhicule vu au terminus de la course quittée ni au départ de la suivante
# (erreur d'étiquette).
TURN_MIN_MISSING = timedelta(minutes=15)
TURN_MAX_GAP_RATIO = 0.5
TURN_MAX_PARKED_M = 1000
# Attente avant un demi-tour (constat du 17/12/2026, bus 3343 de la C14 le 14/12 : à l'heure à
# St-Vincent à 19:45, garé 52 min à 100 m de là, puis demi-tour à 146 m de La Feuillée à
# 20:38) : la course se termine quand le véhicule arrive dans la zone de TURN_DWELL_M autour
# du point de demi-tour, s'il y est resté au moins TURN_MIN_DWELL (`turn_dwell`). Relevés gardés
# TURN_DWELL_MARGIN après cette arrivée : l'entrée dans le rayon d'un arrêt peut la suivre de
# peu (C16 du 16/12/2026 : zone atteinte à 13:31:05, rayon de Grange Blanche à 13:31:35).
TURN_DWELL_M = 150
TURN_MIN_DWELL = timedelta(minutes=10)
TURN_DWELL_MARGIN = timedelta(minutes=2)


class VehicleTracks(dict):
    """Positions par course GTFS (`dict`), avec `relays[course]` : relevés du même véhicule
    publiés ensuite sous une autre course de la même ligne (`relayed_arrival`), et
    `turns[course]` : `{"end": point}` (course quittée avant son terminus) et/ou
    `{"start": point}` (course commencée en route), point = (lat, lon) du retournement."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.relays: dict[str, array] = {}
        self.turns: dict[str, dict[str, Point]] = {}


def _route_position(point: Point, stop_points: list[Point | None]) -> tuple[float, int, float] | None:
    """(distance au parcours, rang du segment, fraction) sur le segment le plus proche ; None si
    aucun segment n'a ses deux arrêts géolocalisés."""
    best = None
    for index, (a, b) in enumerate(zip(stop_points, stop_points[1:])):
        if a is None or b is None:
            continue
        distance, fraction = _project(point, a, b)
        if best is None or distance < best[0]:
            best = (distance, index, fraction)
    return best


def _gap_turn(
    left: str, right: str, gap: float, p0: Point, p1: Point, gtfs: dict, schedules: dict,
    coordinates: dict[str, Point],
) -> tuple[Point, Point] | None:
    """Demi-tour pendant un trou de relevés (`TURN_MIN_MISSING`) : (point de fin de la course
    quittée, point de reprise de la suivante), ou None.

    Le premier relevé de la course suivante est sur le parcours des deux courses ; le dernier
    de la course quittée peut s'en écarter de `TURN_MAX_PARKED_M` (bus 2704 garé 40 min à
    590 m du parcours près de Gare d'Oullins) : la course a alors été quittée au point de
    reprise.

    Le véhicule a pu continuer sur la course quittée avant de tourner (rame T4 893 le 15/12 :
    vue à Lénine, reprise 26 min plus tard à Part-Dieu Villette en sens inverse) : la fin est
    le plus avancé des deux relevés sur la course quittée, la reprise le moins avancé sur la
    suivante.
    """
    ids_a, arrivals_a, _ = trip_stop_schedule(gtfs, schedules[left])
    ids_b, arrivals_b, _ = trip_stop_schedule(gtfs, schedules[right])
    points_a = [coordinates.get(stop_id) for stop_id in ids_a]
    points_b = [coordinates.get(stop_id) for stop_id in ids_b]
    on_a = [_route_position(point, points_a) for point in (p0, p1)]
    on_b = [_route_position(point, points_b) for point in (p0, p1)]
    if any(found is None for found in on_a + on_b):
        return None
    if on_a[1][0] > GPS_OFF_ROUTE_M or on_b[1][0] > GPS_OFF_ROUTE_M or on_a[0][0] > TURN_MAX_PARKED_M:
        return None

    def scheduled(arrivals, found) -> float:
        _, index, fraction = found
        return arrivals[index] + fraction * (arrivals[index + 1] - arrivals[index])

    missing = (arrivals_a[-1] - scheduled(arrivals_a, on_a[0])) + (scheduled(arrivals_b, on_b[1]) - arrivals_b[0])
    if missing < TURN_MIN_MISSING.total_seconds() or gap > TURN_MAX_GAP_RATIO * missing:
        return None
    if on_a[0][0] > GPS_OFF_ROUTE_M or on_b[0][0] > GPS_OFF_ROUTE_M:
        return p1, p1  # garé hors du parcours : la course a été quittée là où il l'a reprise
    end = p1 if (on_a[1][1], on_a[1][2]) > (on_a[0][1], on_a[0][2]) else p0
    start = p0 if (on_b[0][1], on_b[0][2]) < (on_b[1][1], on_b[1][2]) else p1
    return end, start


def detect_turns(
    records: list[tuple[float, str, Point]], schedules: dict, gtfs: dict, coordinates: dict[str, Point],
    visited: tuple[set[str], set[str]] = (set(), set()),
) -> Iterator[tuple[str, str, Point, Point]]:
    """Retournements d'un véhicule : (course quittée, course suivante, point de fin, point de reprise).

    `records` : relevés du véhicule (t en secondes, course, position), dans l'ordre chronologique.
    `visited` : (courses dont un véhicule a atteint le terminus, courses dont un véhicule a
    été vu au premier arrêt), tous véhicules confondus (`load_vehicle_tracks`) ; ces courses
    ne font pas de demi-tour pendant un trou de relevés (`_gap_turn`).

    Une course dont le véhicule est entré dans le rayon du terminus n'a pas fait demi-tour :
    le flux garde parfois l'ancienne course pendant que le bus repart en sens inverse, et ne
    change d'étiquette que loin du terminus (constat du 11/12/2026 : 22 faux trajets modifiés
    sur 148 le 10/12, dont la C14 `…00401025`, 41 relevés sous la même course après Jean Macé).
    """
    reached: set[str] = set()  # courses dont ce véhicule a atteint le terminus
    termini: dict[str, Point | None] = {}
    reached_any, started_any = visited
    for (t0, left, p0), (t1, right, p1) in zip(records, records[1:]):
        if left not in termini:
            detailed = gtfs.get("trip_stop_times", {}).get(left)
            termini[left] = coordinates.get(detailed[0][-1] if detailed else schedules[left].get("last_stop_id"))
        terminus = termini[left]
        if terminus and distance_m(terminus, p0) <= TERMINUS_RADIUS_M:
            reached.add(left)
        if left == right or left in reached:
            continue
        a, b = schedules[left], schedules[right]
        if a.get("route_id") != b.get("route_id") or a.get("direction_id") == b.get("direction_id"):
            continue
        start = coordinates.get(trip_stop_schedule(gtfs, b)[0][0])
        if not (
            terminus and start
            and distance_m(terminus, p0) > TURN_MIN_DISTANCE_M
            and distance_m(start, p1) > TURN_MIN_DISTANCE_M
        ):
            continue
        if t1 - t0 <= TURN_MAX_GAP.total_seconds() and distance_m(p0, p1) <= TURN_MAX_SHIFT_M:
            yield left, right, p0, p1
        elif left not in reached_any and right not in started_any and (
            found := _gap_turn(left, right, t1 - t0, p0, p1, gtfs, schedules, coordinates)
        ):
            end, resumed = found
            if distance_m(terminus, end) > TURN_MIN_DISTANCE_M and distance_m(start, resumed) > TURN_MIN_DISTANCE_M:
                yield left, right, end, resumed


def _visited_endpoints(
    vehicle_points: dict[str, array], vehicle_trips: dict[str, list[str]], schedules: dict, gtfs: dict,
    coordinates: dict[str, Point],
) -> tuple[set[str], set[str]]:
    """(courses dont un véhicule est entré dans le rayon du terminus, courses dont un véhicule
    a été vu dans le rayon de départ), tous véhicules confondus (voir `detect_turns`)."""
    ends: dict[str, tuple[Point | None, Point | None]] = {}
    reached: set[str] = set()
    started: set[str] = set()
    for vehicle, trips in vehicle_trips.items():
        points = vehicle_points[vehicle]
        for index, trip_id in enumerate(trips):
            if trip_id not in ends:
                detailed = gtfs.get("trip_stop_times", {}).get(trip_id)
                schedule = schedules[trip_id]
                first_id = detailed[0][0] if detailed else schedule.get("first_stop_id")
                last_id = detailed[0][-1] if detailed else schedule.get("last_stop_id")
                ends[trip_id] = (coordinates.get(first_id), coordinates.get(last_id))
            first, last = ends[trip_id]
            point = (points[3 * index + 1], points[3 * index + 2])
            if trip_id not in started and first and distance_m(first, point) <= DEPARTURE_RADIUS_M:
                started.add(trip_id)
            if trip_id not in reached and last and distance_m(last, point) <= TERMINUS_RADIUS_M:
                reached.add(trip_id)
    return reached, started


def load_vehicle_tracks(directory: Path, service_date: date, gtfs: dict) -> VehicleTracks:
    """Positions des courses de la date de service (date civile du départ prévu), par course GTFS.

    Lit les instantanés de la veille 22:00 UTC au lendemain 03:00 UTC (une course de D part
    au plus tôt à 00:00, heure de Paris, et finit avant 03:00 le lendemain). Dossier absent :
    aucune position, sans erreur. Un relevé inchangé d'un instantané à l'autre (même
    `RecordedAtTime`) n'est gardé qu'une fois.

    `relays[course]` : relevés du véhicule qui a publié le dernier relevé de la course,
    dans les `RELAY_WINDOW` suivantes, sous d'autres courses de la même ligne (`route_id`
    du GTFS), jusqu'au premier relevé d'une autre ligne. `turns` : trajets modifiés
    (`detect_turns`) des courses de la date.
    """
    tracks = VehicleTracks()
    if not directory.is_dir():
        return tracks
    schedules = gtfs.get("trip_schedules", {})
    wanted_date = service_date.isoformat()
    window = (
        datetime.combine(service_date - timedelta(days=1), datetime.min.time()) + timedelta(hours=22),
        datetime.combine(service_date + timedelta(days=1), datetime.min.time()) + timedelta(hours=3),
    )
    # Relevés de chaque véhicule, toutes courses connues du GTFS : (t, lat, lon) et course.
    vehicle_points: dict[str, array] = {}
    vehicle_trips: dict[str, list[str]] = {}
    last_records: dict[str, tuple[float, str]] = {}  # course → (t, véhicule) de son dernier relevé
    for document in iter_vehicle_documents(
        directory, service_date - timedelta(days=1), service_date + timedelta(days=1), window,
    ):
        for _, trip_id, calendar_day, moment, (latitude, longitude), vehicle in vehicle_activities(document):
            schedule = schedules.get(trip_id)
            if schedule is None or schedule.get("departure_time_sec") is None:
                continue
            seconds = (moment - _EPOCH).total_seconds()
            if vehicle:
                points = vehicle_points.get(vehicle)
                if points is None:
                    points = vehicle_points[vehicle] = array("d")
                    vehicle_trips[vehicle] = []
                if not (points and points[-3] == seconds and vehicle_trips[vehicle][-1] == trip_id):
                    points.extend((seconds, latitude, longitude))
                    vehicle_trips[vehicle].append(trip_id)
            if service_date_for_departure(calendar_day, schedule["departure_time_sec"]) != wanted_date:
                continue
            if vehicle and seconds >= last_records.get(trip_id, (float("-inf"), ""))[0]:
                last_records[trip_id] = (seconds, vehicle)
            track = tracks.get(trip_id)
            if track is None:
                track = tracks[trip_id] = array("d")
            elif track[-3] == seconds:
                continue
            track.extend((seconds, latitude, longitude))

    ordered = {  # véhicule → indices de ses relevés, dans l'ordre chronologique
        vehicle: sorted(range(len(trips)), key=lambda index, points=vehicle_points[vehicle]: points[3 * index])
        for vehicle, trips in vehicle_trips.items()
    }
    coordinates = stop_coordinates(gtfs)
    visited = _visited_endpoints(vehicle_points, vehicle_trips, schedules, gtfs, coordinates)
    for vehicle, indices in ordered.items():
        points, trips = vehicle_points[vehicle], vehicle_trips[vehicle]
        records = [(points[3 * i], trips[i], (points[3 * i + 1], points[3 * i + 2])) for i in indices]
        for left, right, p0, p1 in detect_turns(records, schedules, gtfs, coordinates, visited):
            if left in tracks:
                tracks.turns.setdefault(left, {})["end"] = p0
            if right in tracks:
                tracks.turns.setdefault(right, {})["start"] = p1
    for trip_id, (last_seconds, vehicle) in last_records.items():
        points, trips = vehicle_points[vehicle], vehicle_trips[vehicle]
        route = schedules[trip_id].get("route_id")
        relay = array("d")
        for index in ordered[vehicle]:
            seconds = points[3 * index]
            if seconds <= last_seconds or trips[index] == trip_id:
                continue
            if seconds > last_seconds + RELAY_WINDOW.total_seconds():
                break
            if schedules[trips[index]].get("route_id") != route:
                break
            relay.extend(points[3 * index:3 * index + 3])
        if relay:
            tracks.relays[trip_id] = relay
    return tracks


def track_points(track: array) -> list[tuple[datetime, Point]]:
    """Positions d'une course (voir load_vehicle_tracks), dans l'ordre chronologique."""
    return sorted(
        (_EPOCH + timedelta(seconds=track[index]), (track[index + 1], track[index + 2]))
        for index in range(0, len(track), 3)
    )


def turn_dwell(
    points: list[tuple[datetime, Point]],
) -> tuple[list[tuple[datetime, Point]], Point] | None:
    """Attente avant le demi-tour d'une course quittée en route : relevés gardés jusqu'à
    TURN_DWELL_MARGIN après l'arrivée du véhicule dans la zone d'attente, et point de cette
    arrivée (nouveau point de retournement), ou None.

    Zone d'attente : derniers relevés consécutifs à TURN_DWELL_M au plus du dernier relevé
    (le demi-tour) ; prise en compte si le véhicule y est resté au moins TURN_MIN_DWELL.
    Sinon l'arrivée et le dernier arrêt desservi se mesureraient au moment de la manœuvre,
    attente comprise (+51 min pour la C14 du 14/12/2026, arrêt suivant compté comme desservi).
    """
    if not points:
        return None
    last_moment, last_point = points[-1]
    index = len(points) - 1
    while index > 0 and distance_m(points[index - 1][1], last_point) <= TURN_DWELL_M:
        index -= 1
    entered, point = points[index]
    if last_moment - entered < TURN_MIN_DWELL:
        return None
    return [record for record in points if record[0] <= entered + TURN_DWELL_MARGIN], point


def stop_coordinates(gtfs: dict) -> dict[str, Point]:
    """Coordonnées des arrêts du GTFS qui en ont (`stop_lat`, `stop_lon`)."""
    return {
        stop_id: (stop["stop_lat"], stop["stop_lon"])
        for stop_id, stop in gtfs.get("stops", {}).items()
        if "stop_lat" in stop and "stop_lon" in stop
    }


def served_stops(
    stops: tuple[tuple[str, ...], list[int], list[int]], coordinates: dict[str, Point], turn: dict[str, Point],
) -> tuple[int, int]:
    """Rangs du premier et du dernier arrêt desservis : les plus proches des points de
    retournement (`turn`, voir `VehicleTracks.turns`), sinon le premier et le terminus.
    Retournements incohérents (premier arrêt desservi après le dernier) : course entière."""
    stop_ids = stops[0]
    first, last = 0, len(stop_ids) - 1

    def nearest(point: Point) -> int | None:
        ranked = [(distance_m(coordinates[stop_id], point), index)
                  for index, stop_id in enumerate(stop_ids) if stop_id in coordinates]
        return min(ranked)[1] if ranked else None

    if "start" in turn and (index := nearest(turn["start"])) is not None:
        first = index
    if "end" in turn and (index := nearest(turn["end"])) is not None:
        last = index
    return (first, last) if first < last else (0, len(stop_ids) - 1)


def measure_service_date(
    tracks: dict[str, array], gtfs: dict, service_date: date, shapes_by_line: dict | None = None,
) -> tuple[dict, dict]:
    """Départs et arrivées mesurés des courses d'une date de service.

    `tracks` : résultat de `load_vehicle_tracks` (relais d'arrivée lus dans `tracks.relays`,
    trajets modifiés dans `tracks.turns`). Renvoie `(mesures, compteurs)` :
    `mesures[trip_id]` = résultat de `measured_endpoints` pour les courses qui ont au moins
    une extrémité mesurée, un trajet modifié, un repli GPS ou un arrêt daté ; `compteurs` donne le nombre de départs et
    d'arrivées mesurés (dont `arrivees_relais`, datées par relais, et `arrivees_approche`, en approche), de trajets modifiés et
    de mesures écartées par les garde-fous (résumé du pipeline).

    Trajet modifié : départ et arrivée se mesurent aux arrêts réellement desservis, les plus
    proches du point de retournement (`served_stops`) ; le résultat donne ces arrêts
    (`served_start_stop_id`, `served_end_stop_id`, None du côté non modifié), le décalage
    prévu du premier arrêt desservi (`served_start_offset_sec`), la durée prévue restante
    après le dernier (`served_end_lead_sec`) et la durée prévue de la partie desservie
    (`served_duration_sec`).

    Retards à chaque arrêt (V3) : `stop_delays`, un élément par arrêt prévu de la course
    (`measured_stop_delays` aux arrêts intermédiaires, départ et arrivée mesurés aux extrémités
    desservies, None hors de la partie desservie) ; une course dont seul un arrêt intermédiaire
    est daté est gardée (`journeys.apply_measured_endpoints` l'ignore, ses extrémités restent
    celles des estimations).

    Repli GPS : sans arrivée mesurée, et hors trajet modifié côté arrivée, le résultat porte
    `gps_fallback` (`gps_fallback_arrival`), retenu seulement si la course n'a pas non plus
    d'estimation `E` d'arrivée (`journeys.apply_measured_endpoints`). Correction des bus
    (`is_bus_route_type`) : `GPS_FALLBACK_BUS_CORRECTION_SEC`.

    Tronçons déviés : `detours` (`detect_detours` sur la partie desservie, par rapport au tracé
    WFS de la course parmi `shapes_by_line`, tracés par ligne de `shape_matching.load_shapes` ;
    liste vide sans déviation, hors bus, sans tracé convenable ou sans `shapes_by_line`) ; une
    course déviée est gardée même sans autre mesure, sans effet sur la fiche.
    """
    coordinates = stop_coordinates(gtfs)
    schedules = gtfs.get("trip_schedules", {})
    routes = gtfs.get("routes", {})
    relays = getattr(tracks, "relays", {})
    turns = getattr(tracks, "turns", {})
    projections: dict = {}
    measured: dict[str, dict] = {}
    counts = {"departs": 0, "arrivees": 0, "arrivees_relais": 0, "arrivees_approche": 0, "trajets_modifies": 0, "ecartes": 0,
              "courses_deviees": 0}
    for trip_id, track in tracks.items():
        schedule = schedules.get(trip_id)
        if schedule is None or schedule.get("departure_time_sec") is None:
            continue
        calendar_day = gtfs_calendar_date_for_service_date(service_date.isoformat(), schedule["departure_time_sec"])
        stops = trip_stop_schedule(gtfs, schedule)
        turn = turns.get(trip_id, {})
        points = track_points(track)
        if "end" in turn and (dwell := turn_dwell(points)) is not None:
            points, turn = dwell[0], {**turn, "end": dwell[1]}
        first, last = served_stops(stops, coordinates, turn)
        modified = (first, last) != (0, len(stops[0]) - 1)
        served = tuple(column[first:last + 1] for column in stops)
        relay = track_points(relays[trip_id]) if trip_id in relays and "end" not in turn else []
        result = measured_endpoints(points, served, coordinates, calendar_day, relay, approach="end" not in turn)
        if modified:
            stop_ids, arrivals, departures = stops
            result.update(
                served_start_stop_id=stop_ids[first] if first else None,
                served_end_stop_id=stop_ids[last] if last < len(stop_ids) - 1 else None,
                served_start_offset_sec=departures[first] - departures[0],
                served_end_lead_sec=arrivals[-1] - arrivals[last],
                served_duration_sec=arrivals[last] - departures[first],
            )
            counts["trajets_modifies"] += 1
        counts["ecartes"] += len(result["rejected"])
        if (
            result["end_delay_sec"] is None and "arrivee" not in result["rejected"]
            and "end" not in turn and result.get("served_end_stop_id") is None
        ):
            served_departures = served[2]
            departed = (
                datetime.combine(calendar_day, datetime.min.time())
                + timedelta(seconds=served_departures[0] + result["start_delay_sec"])
                if result["start_delay_sec"] is not None else None
            )
            route_type = routes.get(schedule.get("route_id"), {}).get("route_type")
            fallback = gps_fallback_arrival(
                points, served, coordinates, calendar_day, departed,
                GPS_FALLBACK_BUS_CORRECTION_SEC if is_bus_route_type(route_type) else 0,
            )
            if fallback is not None:
                result["gps_fallback"] = fallback
        # Retards à chaque arrêt (V3) : passages interpolés hors extrémités, rien hors de la
        # partie desservie ; aux extrémités desservies, les mesures de la fiche (départ au
        # premier arrêt desservi, arrivée directe ou par relais au dernier ; départ en cours de
        # route : C13 du 16/12/2026, partie de Cuire, son départ manquait à la liste).
        stop_delays = [
            delay if first <= rank <= last else None
            for rank, delay in enumerate(measured_stop_delays(points, stops, coordinates, calendar_day))
        ]
        stop_delays[first] = result["start_delay_sec"]
        stop_delays[last] = result["end_delay_sec"]
        result["stop_delays"] = stop_delays
        # Tronçons déviés (doc/archives/plan-deviations.md) : affichage seulement, aucun retard n'en dépend.
        projection = trip_projection(gtfs, schedule, stops[0], coordinates, shapes_by_line, projections) \
            if shapes_by_line else None
        result["detours"] = detect_detours(points, stops[0], coordinates, first, last, projection) \
            if projection is not None else []
        if (
            result["start_delay_sec"] is None and result["end_delay_sec"] is None
            and not modified and "gps_fallback" not in result
            and all(delay is None for delay in stop_delays)
            and not result["detours"]
        ):
            continue
        counts["courses_deviees"] += bool(result["detours"])
        counts["departs"] += result["start_delay_sec"] is not None
        counts["arrivees"] += result["end_delay_sec"] is not None
        counts["arrivees_relais"] += result["relayed"]
        counts["arrivees_approche"] += result["approached"]
        measured[trip_id] = result
    return measured, counts
