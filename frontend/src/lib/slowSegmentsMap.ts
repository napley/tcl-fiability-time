/**
 * Carte des tronçons où une ligne perd du temps vers un terminus : tracé officiel et tronçons lents. Exécuté tel
 * quel par `node --test` : imports d'exécution relatifs avec leur extension.
 */
import { worstMean } from './slowSegments.ts';
import { DRIFT_COLORS, toTripShape, type PatternShapeRow } from './tripShape.ts';
import { driftClass } from './tripStops.ts';
import type { LineMapEnd, LineMapSection, SlowSegment, SlowSegmentGroup } from '@/types';

/** Motif vers un terminus (suite d'arrêts), nombre de courses et tronçons de `pattern_shapes`. */
export interface LinePatternRow extends PatternShapeRow {
  stop_ids: string[];
  start_name: string;
  end_name: string;
  trip_count: number;
}

/** Motifs plus rares (déviation, service partiel isolé) : hors du tracé dessiné. */
export const LINE_MAP_MIN_PATTERN_SHARE = 0.05;

type Section = Pick<SlowSegment, 'from_stop_id' | 'to_stop_id'>;

export function sectionKey({ from_stop_id, to_stop_id }: Section): string {
  return `${from_stop_id}|${to_stop_id}`;
}

/**
 * Tronçons à dessiner, une fois chacun : ceux des motifs courants et tous les tronçons lents,
 * même d'un motif rare. Un tronçon commun prend le tracé du motif le plus fréquent (`patterns`
 * du plus fréquent au plus rare). Motif au tracé mal formé : ignoré.
 */
export function lineMapSections(patterns: LinePatternRow[], group: SlowSegmentGroup): LineMapSection[] {
  const total = patterns.reduce((sum, pattern) => sum + pattern.trip_count, 0);
  const slow = new Set(group.segments.map(sectionKey));
  const sections = new Map<string, LineMapSection>();
  for (const pattern of patterns) {
    const common = pattern.trip_count >= total * LINE_MAP_MIN_PATTERN_SHARE;
    toTripShape(pattern, pattern.stop_ids.length).segments.forEach((segment, index) => {
      const section = {
        from_stop_id: pattern.stop_ids[index],
        to_stop_id: pattern.stop_ids[index + 1],
        coordinates: segment.coordinates,
        on_route: segment.on_route,
      };
      const key = sectionKey(section);
      if (!sections.has(key) && (common || slow.has(key))) sections.set(key, section);
    });
  }
  return [...sections.values()];
}

/** Départ et arrivée du motif le plus fréquent au tracé valide, pour situer le sens de circulation. */
export function lineMapEnds(patterns: LinePatternRow[]): { start: LineMapEnd | null; end: LineMapEnd | null } {
  for (const pattern of patterns) {
    const { segments } = toTripShape(pattern, pattern.stop_ids.length);
    if (segments.length === 0) continue;
    return {
      start: { name: pattern.start_name, coordinates: segments[0].coordinates[0] },
      end: { name: pattern.end_name, coordinates: segments[segments.length - 1].coordinates.at(-1) as Coordinate },
    };
  }
  return { start: null, end: null };
}

type Coordinate = [number, number];
export type MapBounds = [Coordinate, Coordinate];

export function sectionBounds(sections: LineMapSection[]): MapBounds | null {
  const points = sections.flatMap((section) => section.coordinates);
  if (points.length === 0) return null;
  const bounds: MapBounds = [[...points[0]], [...points[0]]];
  for (const [lon, lat] of points) {
    bounds[0] = [Math.min(bounds[0][0], lon), Math.min(bounds[0][1], lat)];
    bounds[1] = [Math.max(bounds[1][0], lon), Math.max(bounds[1][1], lat)];
  }
  return bounds;
}

/**
 * Données de la carte : tous les tronçons (`route`), les tronçons lents colorés par leur pire
 * moyenne (`slow`), le pire dessiné en dernier, et leurs extrémités (`ends`).
 */
export function slowMapData(sections: LineMapSection[], group: SlowSegmentGroup) {
  const byKey = new Map(sections.map((section) => [sectionKey(section), section]));
  const line = <T extends object>(section: LineMapSection, properties: T) => ({
    type: 'Feature' as const,
    geometry: { type: 'LineString' as const, coordinates: section.coordinates },
    properties: { dashed: !section.on_route, ...properties },
  });
  const slow = [...group.segments]
    .sort((a, b) => worstMean(a) - worstMean(b))
    .flatMap((segment) => {
      const section = byKey.get(sectionKey(segment));
      return section ? [{ section, color: DRIFT_COLORS[driftClass(worstMean(segment))] }] : [];
    });
  return {
    route: { type: 'FeatureCollection' as const, features: sections.map((section) => line(section, {})) },
    slow: {
      type: 'FeatureCollection' as const,
      features: slow.map(({ section, color }) => line(section, { key: sectionKey(section), color })),
    },
    ends: {
      type: 'FeatureCollection' as const,
      features: slow.flatMap(({ section, color }) => [section.coordinates[0], section.coordinates.at(-1) as Coordinate]
        .map((coordinates) => ({
          type: 'Feature' as const,
          geometry: { type: 'Point' as const, coordinates },
          properties: { color },
        }))),
    },
    bounds: sectionBounds(sections),
    approximate: sections.some((section) => !section.on_route),
  };
}
