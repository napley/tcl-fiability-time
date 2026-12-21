import type { TripShapeResponse, TripShapeSegment } from '@/types';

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
