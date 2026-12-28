"""Rapprochement d'une course et d'un tracé du WFS Grand Lyon (V4, doc/archives/plan-v4.md, étape 3).

Le WFS publie un tracé par variante et sens d'une ligne, sans lien avec les courses du
GTFS. Pour une suite d'arrêts (« motif » de course), on choisit parmi les tracés de la
ligne celui sur lequel les arrêts se projettent au plus près **et dans l'ordre** :

1. **assemblage** : les parties d'une `MultiLineString` sont reliées bout à bout (une
   partie peut être à l'envers), les trous de plus de 50 m sont comptés ;
2. **projection ordonnée** : chaque arrêt est projeté en avançant le long du tracé (jamais
   avant l'arrêt précédent), ce qui gère les boucles et départage les deux sens ;
3. **score** : distance médiane des arrêts au tracé, pénalisée par la distance maximale et
   par la longueur de tracé hors des terminus de la course (une variante plus longue ne
   doit pas l'emporter) ; un tracé de travaux (`type_trace` = `TVX`) n'est retenu que si
   aucun tracé nominal ne convient ;
4. **seuils** : distance médiane sous `MAX_MEDIAN_M`, maximale sous `MAX_DISTANCE_M` pour les
   arrêts projetés, au plus `MAX_OFF_ROUTE_SHARE` des arrêts hors du tracé (reliés
   localement par un segment droit) ; sinon aucun tracé (segments droits entre arrêts) ;
5. **découpage** (`cut_segments`) : un tronçon par paire d'arrêts successifs, portion du
   tracé entre leurs projections, ou segment droit si l'un des deux est hors du tracé.

Coordonnées en longitude, latitude (GeoJSON) ; calculs dans un plan local (projection
équirectangulaire, suffisante à l'échelle de l'agglomération).
"""

import bisect
import json
import lzma
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# Seuils mesurés le 08/12/2026 (make diagnose-shapes) : 15 m / 100 m rejetaient les
# funiculaires (stations à 33-43 m d'un tracé de 4 sommets) et les terminus en gare
# routière (Perrache à 102-111 m du tracé de la 55).
MAX_MEDIAN_M = 40.0
MAX_DISTANCE_M = 150.0
# Arrêts tolérés hors du tracé (plus de SEARCH_RADIUS_M : détour, arrêt déplacé), reliés
# localement par un segment droit ; au-delà, la course n'est pas rapprochée de ce tracé.
MAX_OFF_ROUTE_SHARE = 0.1
GAP_WARNING_M = 50.0
# Au-delà, un arrêt est « loin » du tracé : inutile de chercher plus précisément.
SEARCH_RADIUS_M = 150.0
_CELL_M = 100.0
# Projection ordonnée : parmi les positions possibles, la première dont la distance ne
# dépasse le minimum que de cette marge (évite de sauter une boucle pour gagner 2 m).
_ORDER_TOLERANCE_M = 15.0
_REFERENCE_LATITUDE = 45.75
_EARTH_RADIUS_M = 6_371_000.0
_COS_LAT = math.cos(math.radians(_REFERENCE_LATITUDE))

Point = tuple[float, float]


def to_xy(longitude: float, latitude: float) -> Point:
    """Coordonnées planes locales en mètres."""
    return (math.radians(longitude) * _EARTH_RADIUS_M * _COS_LAT, math.radians(latitude) * _EARTH_RADIUS_M)


def to_lonlat(point: Point) -> Point:
    """Inverse de `to_xy` : longitude, latitude (GeoJSON)."""
    return (math.degrees(point[0] / (_EARTH_RADIUS_M * _COS_LAT)), math.degrees(point[1] / _EARTH_RADIUS_M))


def _distance(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def assemble_parts(parts: list[list[Point]]) -> tuple[list[Point], int]:
    """Relie les parties d'un tracé bout à bout ; renvoie (polyligne, nombre de trous > 50 m).

    Départ de la partie dont une extrémité est la plus éloignée des autres parties (bout de
    chaîne), puis ajout de la partie la plus proche, retournée si besoin.
    """
    parts = [part for part in parts if len(part) >= 2]
    if not parts:
        return [], 0
    if len(parts) == 1:
        return list(parts[0]), 0

    def nearest_other(index: int, point: Point) -> float:
        return min(_distance(point, end) for other, part in enumerate(parts) if other != index
                   for end in (part[0], part[-1]))

    start_index, start_reversed = max(
        ((index, reversed_) for index in range(len(parts)) for reversed_ in (False, True)),
        key=lambda item: nearest_other(item[0], parts[item[0]][-1 if item[1] else 0]),
    )
    chain = list(reversed(parts[start_index]) if start_reversed else parts[start_index])
    remaining = set(range(len(parts))) - {start_index}
    gaps = 0
    while remaining:
        tail = chain[-1]
        index, reverse, gap = min(
            ((index, reverse, _distance(tail, parts[index][-1] if reverse else parts[index][0]))
             for index in remaining for reverse in (False, True)),
            key=lambda item: item[2],
        )
        remaining.discard(index)
        gaps += gap > GAP_WARNING_M
        part = list(reversed(parts[index])) if reverse else parts[index]
        chain.extend(part[1:] if gap == 0 else part)
    return chain, gaps


@dataclass
class Shape:
    """Tracé assemblé, avec ses longueurs cumulées et un index spatial des segments."""

    gid: object
    line: str
    trace_type: str | None
    points: list[Point]
    gaps: int = 0
    cumulative: list[float] = field(default_factory=list)
    _grid: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.cumulative = [0.0]
        for index in range(1, len(self.points)):
            self.cumulative.append(self.cumulative[-1] + _distance(self.points[index - 1], self.points[index]))
        grid = defaultdict(list)
        for index in range(len(self.points) - 1):
            (ax, ay), (bx, by) = self.points[index], self.points[index + 1]
            for cx in range(int(min(ax, bx) // _CELL_M), int(max(ax, bx) // _CELL_M) + 1):
                for cy in range(int(min(ay, by) // _CELL_M), int(max(ay, by) // _CELL_M) + 1):
                    grid[(cx, cy)].append(index)
        self._grid = grid

    @property
    def length(self) -> float:
        return self.cumulative[-1] if self.cumulative else 0.0

    def point_at(self, position: float) -> Point:
        """Point du tracé à `position` mètres de son début."""
        position = max(0.0, min(self.length, position))
        index = max(0, min(len(self.points) - 2, bisect.bisect_right(self.cumulative, position) - 1))
        segment = self.cumulative[index + 1] - self.cumulative[index]
        ratio = 0.0 if segment == 0 else (position - self.cumulative[index]) / segment
        (ax, ay), (bx, by) = self.points[index], self.points[index + 1]
        return (ax + ratio * (bx - ax), ay + ratio * (by - ay))

    def between(self, start: float, end: float) -> list[Point]:
        """Portion du tracé de `start` à `end` (start ≤ end), sommets intermédiaires compris."""
        inner = [point for point, position in zip(self.points, self.cumulative) if start < position < end]
        return [self.point_at(start), *inner, self.point_at(end)]

    def candidates(self, point: Point) -> list[tuple[float, float]]:
        """(distance, position le long du tracé) sur chaque segment proche du point."""
        reach = int(SEARCH_RADIUS_M // _CELL_M) + 1
        cx, cy = int(point[0] // _CELL_M), int(point[1] // _CELL_M)
        indexes = {index for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1)
                   for index in self._grid.get((cx + dx, cy + dy), ())}
        result = []
        for index in indexes:
            (ax, ay), (bx, by) = self.points[index], self.points[index + 1]
            dx, dy = bx - ax, by - ay
            squared = dx * dx + dy * dy
            ratio = 0.0 if squared == 0 else max(0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / squared))
            distance = math.hypot(point[0] - ax - ratio * dx, point[1] - ay - ratio * dy)
            if distance <= SEARCH_RADIUS_M:
                segment = self.cumulative[index + 1] - self.cumulative[index]
                result.append((distance, self.cumulative[index] + ratio * segment))
        return result


def shape_from_feature(feature: dict) -> Shape | None:
    """Tracé assemblé d'une entité GeoJSON du WFS (`MultiLineString` ou `LineString`)."""
    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates") or []
    if geometry.get("type") == "LineString":
        coordinates = [coordinates]
    elif geometry.get("type") != "MultiLineString":
        return None
    parts = [[to_xy(lon, lat) for lon, lat, *_ in part] for part in coordinates]
    points, gaps = assemble_parts(parts)
    if len(points) < 2:
        return None
    properties = feature.get("properties") or {}
    return Shape(properties.get("gid"), str(properties.get("ligne") or "").strip(),
                 properties.get("type_trace"), points, gaps)


def read_geojson(path: Path) -> dict:
    """Couche WFS archivée (GeoJSON, compressé en .xz ou non)."""
    content = path.read_bytes()
    return json.loads(lzma.decompress(content) if path.suffix == ".xz" else content)


def load_shapes(paths: list[Path]) -> dict[str, list[Shape]]:
    """Tracés assemblés des couches `paths`, par code de ligne du WFS."""
    by_line: dict[str, list[Shape]] = defaultdict(list)
    for path in paths:
        for feature in read_geojson(path).get("features", []):
            shape = shape_from_feature(feature)
            if shape is not None and shape.line:
                by_line[shape.line].append(shape)
    return by_line


@dataclass
class Projection:
    """Projection ordonnée des arrêts d'une course sur un tracé (sens direct ou inverse)."""

    shape: Shape
    reversed: bool
    distances: list[float | None]          # None : arrêt hors du tracé
    positions: list[float | None]

    @property
    def projected(self) -> list[float]:
        return [distance for distance in self.distances if distance is not None]

    @property
    def off_route(self) -> int:
        return len(self.distances) - len(self.projected)

    @property
    def median(self) -> float:
        return statistics.median(self.projected)

    @property
    def maximum(self) -> float:
        return max(self.projected)

    @property
    def extra_length(self) -> float:
        """Longueur de tracé avant le premier arrêt projeté et après le dernier."""
        known = [position for position in self.positions if position is not None]
        return known[0] + (self.shape.length - known[-1])

    @property
    def score(self) -> float:
        return (self.median + 0.1 * self.maximum + 0.01 * self.extra_length
                + SEARCH_RADIUS_M * self.off_route)

    def acceptable(self) -> bool:
        return (self.median <= MAX_MEDIAN_M and self.maximum <= MAX_DISTANCE_M
                and self.off_route <= MAX_OFF_ROUTE_SHARE * len(self.distances))


def project_ordered(shape: Shape, stops: list[Point], reverse: bool = False) -> Projection | None:
    """Projette les arrêts dans l'ordre le long du tracé.

    Un arrêt sans position possible (trop loin, ou seulement en arrière) est noté hors du
    tracé ; None si plus de `MAX_OFF_ROUTE_SHARE` des arrêts le sont, ou si aucun ne se projette.
    """
    length = shape.length
    distances, positions = [], []
    last = -1.0
    allowed_off_route = int(MAX_OFF_ROUTE_SHARE * len(stops))
    for stop in stops:
        candidates = [(distance, length - position if reverse else position)
                      for distance, position in shape.candidates(stop)]
        candidates = [(distance, position) for distance, position in candidates if position >= last - 1.0]
        if not candidates:
            distances.append(None)
            positions.append(None)
            if distances.count(None) > allowed_off_route:
                return None
            continue
        nearest = min(distance for distance, _ in candidates)
        distance, position = min(
            ((distance, position) for distance, position in candidates if distance <= nearest + _ORDER_TOLERANCE_M),
            key=lambda item: item[1],
        )
        distances.append(distance)
        positions.append(position)
        last = position
    if all(distance is None for distance in distances):
        return None
    return Projection(shape, reverse, distances, positions)


@dataclass
class Match:
    """Résultat du rapprochement d'un motif : tracé retenu (ou None) et second meilleur."""

    best: Projection | None
    runner_up: Projection | None
    candidates: int


def match_pattern(stops: list[Point], shapes: list[Shape]) -> Match:
    """Choisit le tracé d'une suite d'arrêts parmi les tracés candidats de sa ligne."""
    projections = [projection for shape in shapes for reverse in (False, True)
                   if (projection := project_ordered(shape, stops, reverse)) is not None]
    nominal = [projection for projection in projections if projection.shape.trace_type != "TVX"]
    ranked = sorted((projection for projection in nominal if projection.acceptable()), key=lambda p: p.score) \
        or sorted((projection for projection in projections if projection.acceptable()), key=lambda p: p.score)
    everything = sorted(projections, key=lambda p: p.score)
    best = ranked[0] if ranked else None
    runner_up = next((projection for projection in everything
                      if best is not None and projection.shape is not best.shape), None)
    return Match(best, runner_up, len(shapes))


@dataclass
class Segment:
    """Tronçon entre deux arrêts successifs : points dans le plan local, et s'il suit le tracé."""

    points: list[Point]
    on_route: bool


def cut_segments(stops: list[Point], projection: Projection | None) -> list[Segment]:
    """Un tronçon par paire d'arrêts successifs (doc/archives/plan-v4.md, étape 3, point 6).

    Avec un tracé retenu, chaque tronçon suit le tracé de la projection d'un arrêt à celle du
    suivant (ils se suivent donc sans trou) ; un arrêt hors du tracé est relié à ses voisins
    par des segments droits, comme tous les arrêts sans tracé retenu (`projection` None).
    """
    segments = []
    for index in range(len(stops) - 1):
        start = projection.positions[index] if projection else None
        end = projection.positions[index + 1] if projection else None
        if start is None or end is None:
            first = stops[index] if start is None else _projected_point(projection, start)
            last = stops[index + 1] if end is None else _projected_point(projection, end)
            segments.append(Segment([first, last], False))
            continue
        end = max(start, end)  # la projection ordonnée tolère un léger recul (1 m)
        if projection.reversed:
            length = projection.shape.length
            points = list(reversed(projection.shape.between(length - end, length - start)))
        else:
            points = projection.shape.between(start, end)
        segments.append(Segment(points, True))
    return segments


def _projected_point(projection: Projection, position: float) -> Point:
    """Point du tracé à une position comptée dans le sens de la course."""
    shape = projection.shape
    return shape.point_at(shape.length - position if projection.reversed else position)

