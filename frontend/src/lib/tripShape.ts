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

export interface TripMapPoint {
  type: 'Feature';
  geometry: { type: 'Point'; coordinates: Coordinate };
  properties: { index: number; name: string; color: string; state: TripMapStopState };
}

export interface TripMapData {
  lines: { type: 'FeatureCollection'; features: TripMapLine[] };
  points: { type: 'FeatureCollection'; features: TripMapPoint[] };
  /** Trajets relevés par GPS hors du tracé officiel, dessinés au-dessus des tronçons. */
  detours: { type: 'FeatureCollection'; features: TripMapDetour[] };
  /** Coin sud-ouest et nord-est de tout ce qui est dessiné (cadrage), null si rien. */
  bounds: [Coordinate, Coordinate] | null;
}

/**
 * Données GeoJSON de la carte d'une course : le tronçon `k` relie les arrêts `k` et `k + 1`,
 * coloré par la dérive de l'arrêt `k + 1` (`segments`, comme la liste) ; pointillé hors du
 * tracé WFS ou s'il touche un arrêt non desservi (`range`). Écart au tracé (`detours`) : les
 * tronçons qu'il remplace en pointillés gris (tracé officiel non suivi), la trace GPS en trait
 * plein violet. Arrêts sans coordonnées : pas de pastille.
 */
export function tripMapData(
  stops: TripStop[],
  shape: TripShapeResponse,
  segments: (DriftClass | null)[],
  range: { first: number; last: number },
  detours: TripDetour[] = [],
): TripMapData {
  const served = (index: number) => index >= range.first && index <= range.last;
  const bypassed = (index: number) => detours.some((detour) => index >= detour.from && index < detour.to);
  const lines: TripMapLine[] = shape.segments.map((segment, index) => {
    const unserved = !served(index) || !served(index + 1) || bypassed(index);
    const driftClass = unserved ? 'is-unserved' : segments[index + 1] ?? 'is-unknown';
    return {
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: segment.coordinates },
      properties: { index, color: DRIFT_COLORS[driftClass], dashed: unserved || !segment.on_route },
    };
  });
  const detourLines: TripMapDetour[] = detours.map((detour) => ({
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: detour.points },
    properties: { from: detour.from, to: detour.to },
  }));
  const points: TripMapPoint[] = [];
  stops.forEach((stop, index) => {
    if (stop.stop_lat === null || stop.stop_lon === null) return;
    const state: TripMapStopState = !served(index) ? 'unserved' : stop.delay_sec === null ? 'undated' : 'known';
    points.push({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [stop.stop_lon, stop.stop_lat] },
      properties: {
        index,
        name: stop.stop_name,
        state,
        color: state === 'known' ? STATUS_COLORS[delayStatus(stop.delay_sec)] : '#ffffff',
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
