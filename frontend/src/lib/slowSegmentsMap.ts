/**
 * Carte des tronçons où une ligne perd du temps vers un terminus : tracé officiel et tronçons lents. Exécuté tel
 * quel par `node --test` : imports d'exécution relatifs avec leur extension.
 */
import { sectionTimes, worstMean, type SegmentRow } from './slowSegments.ts';
import { DRIFT_COLORS, toTripShape, type PatternShapeRow } from './tripShape.ts';
import { driftClass } from './tripStops.ts';
import type { LineMapEnd, LineMapSection, SectionTimes, SlowSegment, SlowSegmentGroup } from '@/types';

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

export type { Section };

export function sectionKey({ from_stop_id, to_stop_id }: Section): string {
  return `${from_stop_id}|${to_stop_id}`;
}

/**
 * Tronçons à dessiner, une fois chacun : ceux des motifs courants et tous les tronçons de la liste
 * (`listed`, clés `sectionKey`), même d'un motif rare. Un tronçon commun prend le tracé du motif le plus fréquent (`patterns`
 * du plus fréquent au plus rare). Motif au tracé mal formé : ignoré.
 */
export function lineMapSections(patterns: LinePatternRow[], listed: Set<string>, rows: SegmentRow[] = []): LineMapSection[] {
  const total = patterns.reduce((sum, pattern) => sum + pattern.trip_count, 0);
  const times = new Map(rows.map((row) => [sectionKey(row), sectionTimes(row)]));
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
      if (!sections.has(key) && (common || listed.has(key))) {
        sections.set(key, { ...section, times: times.get(key) ?? null });
      };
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
    route: { type: 'FeatureCollection' as const, features: sections.map((section) => line(section, { key: sectionKey(section) })) },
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

export type LabelCorner = 'bottom-left' | 'bottom-right' | 'top-left' | 'top-right';
/** Rectangle à l'écran, en pixels. */
export interface ScreenBox { left: number; top: number; right: number; bottom: number }

/** Entre un bout de ligne et son étiquette : laisse voir le point ou la pastille de l'arrêt. */
export const LABEL_GAP_PX = 10;
const CORNERS: LabelCorner[] = ['bottom-left', 'bottom-right', 'top-left', 'top-right'];

/** Place prise par une étiquette accrochée à `point` par ce coin (`bottom-left` : au-dessus, vers la droite). */
export function labelBox(point: { x: number; y: number }, size: { width: number; height: number }, corner: LabelCorner): ScreenBox {
  const left = corner.endsWith('left') ? point.x : point.x - size.width;
  const top = corner.startsWith('bottom') ? point.y - LABEL_GAP_PX - size.height : point.y + LABEL_GAP_PX;
  return { left, top, right: left + size.width, bottom: top + size.height };
}

/**
 * Tracé à l'écran avec un point tous les `step` pixels au plus : un long trait droit n'a que ses
 * deux bouts, et une étiquette posée en son milieu passerait pour dégagée.
 */
export function densify(line: { x: number; y: number }[], step = 6): { x: number; y: number }[] {
  return line.flatMap((point, index) => {
    const next = line[index + 1];
    if (!next) return [point];
    const count = Math.max(1, Math.ceil(Math.hypot(next.x - point.x, next.y - point.y) / step));
    return Array.from({ length: count }, (_, rank) => ({
      x: point.x + ((next.x - point.x) * rank) / count,
      y: point.y + ((next.y - point.y) * rank) / count,
    }));
  });
}

/**
 * Côté le plus dégagé pour l'étiquette d'un bout de ligne : dans la carte, hors des boutons et
 * de l'autre étiquette (`reserved`), puis en couvrant le moins possible du tracé.
 */
export function bestLabelCorner(
  point: { x: number; y: number },
  size: { width: number; height: number },
  canvas: { width: number; height: number },
  route: { x: number; y: number }[],
  reserved: ScreenBox[],
): LabelCorner {
  const cost = (corner: LabelCorner) => {
    const box = labelBox(point, size, corner);
    const outside = Math.max(0, -box.left) + Math.max(0, -box.top)
      + Math.max(0, box.right - canvas.width) + Math.max(0, box.bottom - canvas.height);
    const blocked = reserved.filter((other) => box.left < other.right && box.right > other.left
      && box.top < other.bottom && box.bottom > other.top).length;
    const covered = route.filter(({ x, y }) => x > box.left && x < box.right && y > box.top && y < box.bottom).length;
    return (outside > 0 ? 1e6 + outside : 0) + blocked * 1e5 + covered;
  };
  return CORNERS.reduce((best, corner) => (cost(corner) < cost(best) ? corner : best));
}

export type SpeedMoment = 'calm' | 'morning' | 'evening';
export const NO_SPEED_COLOR = '#cbd5e1';
/** Classes de vitesse réelle, arrêts compris (km/h, borne supérieure exclue). */
export const SPEED_CLASSES = [
  { below: 6, color: '#b91c1c', label: 'moins de 6 km/h' },
  { below: 10, color: '#f97316', label: '6 à 10 km/h' },
  { below: 15, color: '#eab308', label: '10 à 15 km/h' },
  { below: 25, color: '#22c55e', label: '15 à 25 km/h' },
  { below: Infinity, color: '#0284c7', label: '25 km/h et plus' },
] as const;

/** Longueur d'un tracé en mètres (approximation plane, exacte à cette échelle). */
export function lineLength(line: Coordinate[]): number {
  return line.slice(1).reduce((sum, [lon, lat], index) => {
    const [fromLon, fromLat] = line[index];
    return sum + 111_195 * Math.hypot(lat - fromLat, (lon - fromLon) * Math.cos((lat * Math.PI) / 180));
  }, 0);
}

/** Vitesse réelle d'un tronçon le long du tracé, en km/h ; null sans temps mesuré. */
export function sectionSpeed(section: LineMapSection, moment: SpeedMoment): number | null {
  const times: SectionTimes | null = section.times;
  const seconds = times?.[`${moment}_sec`] ?? null;
  return seconds === null || seconds <= 0 ? null : (lineLength(section.coordinates) / seconds) * 3.6;
}

export function speedColor(speed: number | null): string {
  return speed === null ? NO_SPEED_COLOR : SPEED_CLASSES.find(({ below }) => speed < below)?.color ?? NO_SPEED_COLOR;
}

/** Données de la carte des vitesses : chaque tronçon porte sa couleur aux trois moments ; `slow` : ceux de la liste. */
export function speedMapData(sections: LineMapSection[], listed: Set<string>) {
  const features = sections.map((section) => ({
    type: 'Feature' as const,
    geometry: { type: 'LineString' as const, coordinates: section.coordinates },
    properties: {
      key: sectionKey(section),
      dashed: !section.on_route,
      calm: speedColor(sectionSpeed(section, 'calm')),
      morning: speedColor(sectionSpeed(section, 'morning')),
      evening: speedColor(sectionSpeed(section, 'evening')),
    },
  }));
  return {
    route: { type: 'FeatureCollection' as const, features },
    slow: { type: 'FeatureCollection' as const, features: features.filter(({ properties }) => listed.has(properties.key)) },
    bounds: sectionBounds(sections),
    approximate: sections.some((section) => !section.on_route),
  };
}
