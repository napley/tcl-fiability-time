/**
 * Tracé d'une course pour la carte (V4). Exécuté tel quel par `node --test` : imports
 * d'exécution relatifs avec leur extension, alias « @/ » réservé aux types.
 */
import { delayStatus, STATUS_COLORS } from './delays.ts';
import type { DriftClass } from './tripStops.ts';
import type { TripDetour, TripShapeResponse, TripShapeSegment, TripStop } from '@/types';

/** Ligne de `pattern_shapes` lue par la route (JSONB décodé par le pilote). */
export interface PatternShapeRow {
  gid: string | null;
  segments: unknown;
}

function isCoordinate(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2
    && typeof value[0] === 'number' && typeof value[1] === 'number'
    && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 90;
}

function isSegment(value: unknown): value is TripShapeSegment {
  if (typeof value !== 'object' || value === null) return false;
  const { coordinates, on_route: onRoute } = value as Record<string, unknown>;
  return typeof onRoute === 'boolean' && Array.isArray(coordinates)
    && coordinates.length >= 2 && coordinates.every(isCoordinate);
}

/**
 * Tracé d'une course pour la carte (V4) d'après sa ligne de `pattern_shapes` : un tronçon par
 * paire d'arrêts (`stopCount` arrêts). Tronçons mal formés ou en nombre différent des arrêts :
 * pas de tracé, plutôt qu'une carte décalée de la liste des arrêts.
 */
export function toTripShape(row: PatternShapeRow | undefined, stopCount: number): TripShapeResponse {
  const empty: TripShapeResponse = { route: null, segments: [] };
  if (!row || !Array.isArray(row.segments)) return empty;
  const segments: unknown[] = row.segments;
  if (segments.length !== stopCount - 1 || !segments.every(isSegment)) return empty;
  return { route: row.gid === null ? 'segments-droits' : 'wfs', segments: segments as TripShapeSegment[] };
}

/**
 * Repli sans tracé calculé (`route` null) : arrêts reliés en ligne droite, signalés comme tels.
 * Un arrêt sans coordonnées : pas de tracé (aucun tronçon inventé).
 */
export function straightShape(stops: Pick<TripStop, 'stop_lat' | 'stop_lon'>[]): TripShapeResponse {
  const points = stops.map((stop) => (stop.stop_lat === null || stop.stop_lon === null
    ? null : [stop.stop_lon, stop.stop_lat] as [number, number]));
  if (points.length < 2 || points.some((point) => point === null)) return { route: null, segments: [] };
  const known = points as [number, number][];
  return {
    route: 'segments-droits',
    segments: known.slice(1).map((point, index) => ({ coordinates: [known[index], point], on_route: false })),
  };
}

/** Couleur d'un tronçon : mêmes teintes que le trait de la liste des arrêts (`.trip-stop-line`). */
export const DRIFT_COLORS: Record<DriftClass | 'is-unserved', string> = {
  'is-recovered': '#3b82f6',
  'is-steady': '#22c55e',
  'is-slow': '#f97316',
  'is-bad': '#ef4444',
  // Plus foncé que dans la liste : lisible sur le fond de carte.
  'is-unknown': '#94a3b8',
  'is-unserved': '#cbd5e1',
};

type Coordinate = [number, number];

/** Trajet relevé par GPS hors du tracé officiel : violet, distinct des couleurs de dérive. */
export const DETOUR_COLOR = '#7c3aed';

/**
 * Écart qui ne remplace que des tronçons déjà hors du tracé officiel (arrêts reliés en ligne
 * droite) : le tracé officiel ne passe pas par ces arrêts, la trace GPS suit la rue desservie.
 * Ce n'est pas un écart à montrer, mais le meilleur tracé de ces tronçons.
 */
export function replacesApproximateOnly(detour: TripDetour, shape: TripShapeResponse): boolean {
  if (detour.to > shape.segments.length) return false;
  return shape.segments.slice(detour.from, detour.to).every((segment) => !segment.on_route);
}

/**
 * Hors du tracé officiel au-delà de cette distance (`SEARCH_RADIUS_M`, scripts/shape_matching.py).
 * Sert aussi à dire qu'une trace passe par un arrêt : entre deux positions (30 s), le trait
 * droit coupe les virages et peut passer à 100 m d'un arrêt desservi.
 */
const OFF_ROUTE_M = 150;

/** Point le plus proche sur une ligne : distance en mètres, rang du segment et position sur lui (0 à 1). */
function nearestOnLine([lon, lat]: Coordinate, line: Coordinate[]): { distance: number; leg: number; ratio: number } {
  const metersPerLat = 111_195;
  const metersPerLon = metersPerLat * Math.cos((lat * Math.PI) / 180);
  let best = { distance: Infinity, leg: 0, ratio: 0 };
  for (let leg = 0; leg + 1 < line.length; leg += 1) {
    const ax = (line[leg][0] - lon) * metersPerLon;
    const ay = (line[leg][1] - lat) * metersPerLat;
    const dx = (line[leg + 1][0] - line[leg][0]) * metersPerLon;
    const dy = (line[leg + 1][1] - line[leg][1]) * metersPerLat;
    const squared = dx * dx + dy * dy;
    const ratio = squared === 0 ? 0 : Math.min(1, Math.max(0, -(ax * dx + ay * dy) / squared));
    const distance = Math.hypot(ax + ratio * dx, ay + ratio * dy);
    if (distance < best.distance) best = { distance, leg, ratio };
  }
  return best;
}

/**
 * Écart sans les tronçons de bout que le véhicule a suivis. Le calcul prolonge l'écart jusqu'à
 * l'arrêt qui suit le premier relevé revenu sur le tracé : ce relevé peut être juste après un
 * arrêt desservi, et le tronçon suivant, suivi normalement, passerait pour quitté. Un tronçon
 * de bout du tracé officiel est retiré si la trace passe par son arrêt côté écart et n'a aucune
 * position hors du tracé au-delà ; la trace s'arrête alors à la position qui suit cet arrêt.
 */
export function trimDetour(detour: TripDetour, shape: TripShapeResponse): TripDetour {
  if (detour.to > shape.segments.length) return detour;
  const official = shape.segments.filter((segment) => segment.on_route);
  const off = detour.points.map((point) => (
    official.every((segment) => nearestOnLine(point, segment.coordinates).distance > OFF_ROUTE_M)));
  const firstOff = off.indexOf(true);
  const lastOff = off.lastIndexOf(true);
  if (firstOff === -1) return detour;
  let { from, to } = detour;
  let firstPoint = 0;
  let lastPoint = detour.points.length - 1;
  while (to - from > 1 && shape.segments[to - 1].on_route) {
    const { distance, leg } = nearestOnLine(shape.segments[to - 1].coordinates[0], detour.points);
    if (distance > OFF_ROUTE_M || leg < lastOff) break;
    to -= 1;
    lastPoint = Math.min(lastPoint, leg + 1);
  }
  while (to - from > 1 && shape.segments[from].on_route) {
    const { distance, leg } = nearestOnLine(shape.segments[from].coordinates.at(-1)!, detour.points);
    if (distance > OFF_ROUTE_M || leg >= firstOff) break;
    from += 1;
    firstPoint = leg;
  }
  return { from, to, points: detour.points.slice(firstPoint, lastPoint + 1) };
}

/** En dessous, la trace GPS touche l'arrêt : pas de raccord à dessiner. */
const JOINED_M = 30;

/**
 * Raccords en ligne droite entre une trace GPS qui remplace des tronçons et les arrêts qui les
 * bornent, quand elle commence après le premier ou finit avant le second (positions manquantes) :
 * sans eux, la carte aurait un trou. Une trace qui dépasse l'arrêt n'en a pas besoin.
 */
export function traceConnectors(detour: TripDetour, shape: TripShapeResponse): Coordinate[][] {
  const { points } = detour;
  const start = shape.segments[detour.from].coordinates[0];
  const end = shape.segments[detour.to - 1].coordinates.at(-1)!;
  const connectors: Coordinate[][] = [];
  const atStart = nearestOnLine(start, points);
  if (atStart.distance > JOINED_M && atStart.leg === 0 && atStart.ratio === 0) connectors.push([start, points[0]]);
  const atEnd = nearestOnLine(end, points);
  if (atEnd.distance > JOINED_M && atEnd.leg === points.length - 2 && atEnd.ratio === 1) connectors.push([points.at(-1)!, end]);
  return connectors;
}

/**
 * Écarts à montrer (`real`) et traces GPS qui remplacent des lignes droites (`gpsRoute`),
 * réduits aux tronçons réellement quittés (`trimDetour`).
 */
export function splitDetours(detours: TripDetour[], shape: TripShapeResponse) {
  const trimmed = detours.map((detour) => trimDetour(detour, shape));
  return {
    real: trimmed.filter((detour) => !replacesApproximateOnly(detour, shape)),
    gpsRoute: trimmed.filter((detour) => replacesApproximateOnly(detour, shape)),
  };
}

export interface TripMapDetour {
  type: 'Feature';
  geometry: { type: 'LineString'; coordinates: Coordinate[] };
  properties: { from: number; to: number };
}

export interface TripMapLine {
  type: 'Feature';
  geometry: { type: 'LineString'; coordinates: Coordinate[] };
  properties: { index: number; color: string; dashed: boolean };
}

/** État d'un arrêt, comme sa pastille dans la liste : retard connu, non daté, non desservi. */
export type TripMapStopState = 'known' | 'undated' | 'unserved';

/**
 * Importance d'un arrêt sur la carte dézoomée (longue ligne) : terminus et arrêts en retard
 * restent visibles, les autres s'effacent pour laisser voir la dérive des tronçons.
 */
export type TripMapStopRank = 'terminus' | 'late' | 'minor';

export interface TripMapPoint {
  type: 'Feature';
  geometry: { type: 'Point'; coordinates: Coordinate };
  properties: { index: number; name: string; color: string; state: TripMapStopState; rank: TripMapStopRank };
}

export interface TripMapGpsPoint {
  type: 'Feature';
  geometry: { type: 'Point'; coordinates: Coordinate };
  properties: { color: string };
}

export interface TripMapData {
  lines: { type: 'FeatureCollection'; features: TripMapLine[] };
  points: { type: 'FeatureCollection'; features: TripMapPoint[] };
  /** Trajets relevés par GPS hors du tracé officiel, dessinés au-dessus des tronçons. */
  detours: { type: 'FeatureCollection'; features: TripMapDetour[] };
  /** Positions GPS des traces (écarts et lignes droites remplacées), couleur de leur trait. */
  gpsPoints: { type: 'FeatureCollection'; features: TripMapGpsPoint[] };
  /** Un tronçon dessiné en ligne droite (pointillé hors du tracé WFS) reste sur la carte. */
  approximate: boolean;
  /** Des lignes droites ont été remplacées par la trace GPS (`replacesApproximateOnly`). */
  gpsRouted: boolean;
  /** Coin sud-ouest et nord-est de tout ce qui est dessiné (cadrage), null si rien. */
  bounds: [Coordinate, Coordinate] | null;
}

/**
 * Données GeoJSON de la carte d'une course : le tronçon `k` relie les arrêts `k` et `k + 1`,
 * coloré par la dérive de l'arrêt `k + 1` (`segments`, comme la liste) ; pointillé hors du
 * tracé WFS ou s'il touche un arrêt non desservi (`range`). Écart au tracé (`detours`) : les
 * tronçons qu'il remplace en pointillés gris (tracé officiel non suivi), la trace GPS en trait
 * plein violet ; s'il ne remplace que des lignes droites, la trace GPS les remplace, dans la
 * couleur de la dérive (gris si les tronçons n'ont pas la même). Arrêts sans coordonnées : pas
 * de pastille.
 */
export function tripMapData(
  stops: TripStop[],
  shape: TripShapeResponse,
  segments: (DriftClass | null)[],
  range: { first: number; last: number },
  detours: TripDetour[] = [],
): TripMapData {
  const served = (index: number) => index >= range.first && index <= range.last;
  const { real, gpsRoute } = splitDetours(detours, shape);
  const within = (list: TripDetour[], index: number) => list.some((detour) => index >= detour.from && index < detour.to);
  const segmentClass = (index: number): DriftClass | 'is-unserved' => (
    !served(index) || !served(index + 1) || within(real, index) ? 'is-unserved' : segments[index + 1] ?? 'is-unknown');
  const lines: TripMapLine[] = [];
  shape.segments.forEach((segment, index) => {
    if (within(gpsRoute, index)) return;
    const driftClass = segmentClass(index);
    lines.push({
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: segment.coordinates },
      properties: { index, color: DRIFT_COLORS[driftClass], dashed: driftClass === 'is-unserved' || !segment.on_route },
    });
  });
  let approximate = lines.some((line) => !shape.segments[line.properties.index].on_route);
  // Chaque position relevée en point : seuls les points sont mesurés, le trait les relie en droite.
  const gpsPoints: TripMapGpsPoint[] = [];
  const addGpsPoints = (points: Coordinate[], color: string) => {
    for (const point of points) gpsPoints.push({ type: 'Feature', geometry: { type: 'Point', coordinates: point }, properties: { color } });
  };
  for (const detour of real) addGpsPoints(detour.points, DETOUR_COLOR);
  for (const detour of gpsRoute) {
    const classes = new Set(shape.segments.slice(detour.from, detour.to).map((_, offset) => segmentClass(detour.from + offset)));
    const [only] = classes;
    const driftClass = classes.size === 1 ? only : 'is-unknown';
    addGpsPoints(detour.points, DRIFT_COLORS[driftClass]);
    lines.push({
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: detour.points },
      properties: { index: detour.from, color: DRIFT_COLORS[driftClass], dashed: driftClass === 'is-unserved' },
    });
    for (const coordinates of traceConnectors(detour, shape)) {
      approximate = true;
      lines.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates },
        properties: { index: detour.from, color: DRIFT_COLORS[driftClass], dashed: true },
      });
    }
  }
  const detourLines: TripMapDetour[] = real.map((detour) => ({
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: detour.points },
    properties: { from: detour.from, to: detour.to },
  }));
  const points: TripMapPoint[] = [];
  stops.forEach((stop, index) => {
    if (stop.stop_lat === null || stop.stop_lon === null) return;
    const state: TripMapStopState = !served(index) ? 'unserved' : stop.delay_sec === null ? 'undated' : 'known';
    const status = delayStatus(stop.delay_sec);
    const late = state === 'known' && (status === 'orange' || status === 'rouge');
    const rank: TripMapStopRank = index === 0 || index === stops.length - 1 ? 'terminus' : late ? 'late' : 'minor';
    points.push({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [stop.stop_lon, stop.stop_lat] },
      properties: {
        index,
        name: stop.stop_name,
        state,
        rank,
        color: state === 'known' ? STATUS_COLORS[status] : '#ffffff',
      },
    });
  });
  const all = [
    ...lines.flatMap((line) => line.geometry.coordinates),
    ...detourLines.flatMap((line) => line.geometry.coordinates),
    ...points.map((point) => point.geometry.coordinates),
  ];
  const bounds: TripMapData['bounds'] = all.length === 0 ? null : [
    [Math.min(...all.map(([lon]) => lon)), Math.min(...all.map(([, lat]) => lat))],
    [Math.max(...all.map(([lon]) => lon)), Math.max(...all.map(([, lat]) => lat))],
  ];
  return {
    lines: { type: 'FeatureCollection', features: lines },
    points: { type: 'FeatureCollection', features: points },
    detours: { type: 'FeatureCollection', features: detourLines },
    gpsPoints: { type: 'FeatureCollection', features: gpsPoints },
    approximate,
    gpsRouted: gpsRoute.length > 0,
    bounds,
  };
}

/** Tracé d'une course (route `/api/trips/shape`). */
export async function fetchTripShape(
  params: { lineId: string; serviceDate: string; tripId: string },
  signal: AbortSignal,
): Promise<TripShapeResponse> {
  const query = new URLSearchParams({ line: params.lineId, date: params.serviceDate.slice(0, 10), trip: params.tripId });
  const response = await fetch(`/api/trips/shape?${query.toString()}`, { signal });
  const data = await response.json() as TripShapeResponse | { error?: string };
  if (!response.ok || !('segments' in data) || !Array.isArray(data.segments)) {
    throw new Error('error' in data && data.error ? data.error : 'Impossible de charger le tracé de la course.');
  }
  return data;
}
