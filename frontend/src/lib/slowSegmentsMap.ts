/**
 * Carte des tronçons où une ligne perd du temps vers un terminus : tracé officiel et tronçons lents. Exécuté tel
 * quel par `node --test` : imports d'exécution relatifs avec leur extension.
 */
import { sectionTimes, worstMean, type SegmentRow } from './slowSegments.ts';
import { DRIFT_COLORS, toTripShape, type PatternShapeRow } from './tripShape.ts';
import { driftClass } from './tripStops.ts';
import type { EarlyStop, LineMapEnd, LineMapSection, SectionTimes, SlowSegment, SlowSegmentGroup } from '@/types';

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

/** Clé d'un arrêt en avance choisi dans la liste ou sur la carte, distincte de `sectionKey`. */
export const earlyStopKey = (stopId: string) => `arret:${stopId}`;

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

/** Suite d'arrêts vers un terminus et nombre de courses, du plus fréquent au plus rare. */
export type StopPattern = Pick<LinePatternRow, 'stop_ids' | 'start_name' | 'end_name' | 'trip_count'>;

/**
 * Motifs qui ouvrent une autre branche vers le même terminus : motif courant dont le premier arrêt
 * est absent des motifs plus fréquents (une course partielle part d'un arrêt de la ligne : pas une
 * branche), une fois par nom de départ.
 */
export function branchPatterns<T extends StopPattern>(patterns: T[]): T[] {
  const total = patterns.reduce((sum, pattern) => sum + pattern.trip_count, 0);
  const known = new Set<string>();
  const names = new Set<string>();
  return patterns.filter((pattern, index) => {
    const branch = index > 0
      && pattern.trip_count >= total * LINE_MAP_MIN_PATTERN_SHARE
      && !known.has(pattern.stop_ids[0])
      && !names.has(pattern.start_name);
    pattern.stop_ids.forEach((stopId) => known.add(stopId));
    if (index === 0 || branch) names.add(pattern.start_name);
    return branch;
  });
}

/**
 * Terminus au bout d'une branche dessinée vers un terminus principal (120 : St Fortunat, 5 courses
 * par jour) : la carte de l'autre sens nomme ce lieu, il a donc aussi son bloc.
 */
export function branchDirections(patterns: (StopPattern & { direction_id: string })[], main: string[]): string[] {
  const starts = new Set(main.flatMap((directionId) => (
    branchPatterns(patterns.filter((pattern) => pattern.direction_id === directionId)).map(({ start_name }) => start_name))));
  const ends = new Map<string, string>(); // terminus -> dernier arrêt de son motif le plus fréquent
  for (const { direction_id, end_name } of patterns) if (!ends.has(direction_id)) ends.set(direction_id, end_name);
  return [...ends].flatMap(([directionId, endName]) => (
    !main.includes(directionId) && starts.has(endName) ? [directionId] : []));
}

/** Bouts du motif le plus fréquent au tracé valide, pour situer le sens de circulation, et départs des autres branches. */
export function lineMapEnds(
  patterns: LinePatternRow[],
): { start: LineMapEnd | null; other_starts: LineMapEnd[]; end: LineMapEnd | null } {
  const traced = patterns.flatMap((pattern) => {
    const { segments } = toTripShape(pattern, pattern.stop_ids.length);
    return segments.length === 0 ? [] : [{ ...pattern, traced: segments }];
  });
  if (traced.length === 0) return { start: null, other_starts: [], end: null };
  const startOf = ({ start_name, traced: segments }: (typeof traced)[number]): LineMapEnd => (
    { name: start_name, coordinates: segments[0].coordinates[0] });
  const [first] = traced;
  return {
    start: startOf(first),
    other_starts: branchPatterns(traced).map(startOf),
    end: { name: first.end_name, coordinates: first.traced[first.traced.length - 1].coordinates.at(-1) as Coordinate },
  };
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
 * moyenne (`slow`), le pire dessiné en dernier, leurs extrémités (`ends`) et les arrêts souvent en
 * avance (`early`), placés au bout du tronçon qui en part ou y arrive.
 */
export function slowMapData(sections: LineMapSection[], group: SlowSegmentGroup, earlyStops: EarlyStop[] = []) {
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
    early: {
      type: 'FeatureCollection' as const,
      features: earlyStops.flatMap(({ stop_id }) => {
        const coordinates = sections.find((section) => section.from_stop_id === stop_id)?.coordinates[0]
          ?? sections.find((section) => section.to_stop_id === stop_id)?.coordinates.at(-1);
        return coordinates ? [{
          type: 'Feature' as const,
          geometry: { type: 'Point' as const, coordinates },
          properties: { key: earlyStopKey(stop_id) },
        }] : [];
      }),
    },
    bounds: sectionBounds(sections),
    approximate: sections.some((section) => !section.on_route),
  };
}

/** Écart maximal entre le départ et l'arrivée d'une boucle, parfois à deux quais voisins. */
const LOOP_MAX_GAP_M = 150;

/** Ligne qui revient à son point de départ (132, Charbonnières Gare) : même nom, même endroit. */
export function isLoop(start: LineMapEnd | null, end: LineMapEnd | null): boolean {
  return start !== null && end !== null && start.name === end.name
    && lineLength([start.coordinates, end.coordinates]) <= LOOP_MAX_GAP_M;
}

/** Rectangle à l'écran, en pixels. */
export interface ScreenBox { left: number; top: number; right: number; bottom: number }

/** Entre un bout de ligne et son étiquette : laisse voir le point ou la pastille de l'arrêt. */
const LABEL_GAP_PX = 10;
/** Entre l'étiquette et le bord de la carte. */
const EDGE_GAP_PX = 4;

/** Place du point d'un bout de ligne, qu'aucune étiquette ne doit cacher. */
export function dotBox({ x, y }: { x: number; y: number }): ScreenBox {
  const radius = LABEL_GAP_PX - 2;
  return { left: x - radius, top: y - radius, right: x + radius, bottom: y + radius };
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
 * Place la plus dégagée pour l'étiquette d'un bout de ligne : au-dessus, en dessous ou à côté du
 * point, ramenée dans la carte ; hors des boutons, des points et de l'autre étiquette (`reserved`),
 * puis en couvrant le moins possible du tracé (`route`, voir `densify`).
 */
export function bestLabelBox(
  point: { x: number; y: number },
  size: { width: number; height: number },
  canvas: { width: number; height: number },
  route: { x: number; y: number }[],
  reserved: ScreenBox[],
): ScreenBox {
  const { x, y } = point;
  const above = y - LABEL_GAP_PX - size.height;
  const below = y + LABEL_GAP_PX;
  const middle = y - size.height / 2;
  const clamp = (value: number, max: number) => Math.max(EDGE_GAP_PX, Math.min(value, max - EDGE_GAP_PX));
  const boxes = ([
    [x, above], [x - size.width, above], [x, below], [x - size.width, below],
    [x + LABEL_GAP_PX, middle], [x - LABEL_GAP_PX - size.width, middle],
    [x - size.width / 2, above], [x - size.width / 2, below],
  ] as const).map(([wantedLeft, wantedTop]) => {
    const left = clamp(wantedLeft, canvas.width - size.width);
    const top = clamp(wantedTop, canvas.height - size.height);
    return { left, top, right: left + size.width, bottom: top + size.height };
  });
  const cost = (box: ScreenBox) => {
    const blocked = reserved.filter((other) => box.left < other.right && box.right > other.left
      && box.top < other.bottom && box.bottom > other.top).length;
    const covered = route.filter((dot) => dot.x > box.left && dot.x < box.right && dot.y > box.top && dot.y < box.bottom).length;
    return blocked * 1e5 + covered;
  };
  return boxes.reduce((best, box) => (cost(box) < cost(best) ? box : best));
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
