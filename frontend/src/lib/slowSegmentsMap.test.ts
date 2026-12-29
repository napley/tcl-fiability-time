import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  bestLabelBox,
  densify,
  dotBox,
  isLoop,
  lineLength,
  branchDirections,
  lineMapEnds,
  lineMapSections,
  sectionKey,
  sectionSpeed,
  slowMapData,
  speedColor,
  speedMapData,
  type LinePatternRow,
} from './slowSegmentsMap.ts';
import type { SlowSegment, SlowSegmentGroup } from '@/types';

const segment = (from: number, to: number, onRoute = true) => ({
  coordinates: [[4.8 + from / 100, 45.7], [4.8 + to / 100, 45.7 + to / 1000]], on_route: onRoute,
});
const pattern = (stops: number[], tripCount: number): LinePatternRow => ({
  stop_ids: stops.map(String),
  start_name: `A${stops[0]}`,
  end_name: `A${stops.at(-1)}`,
  trip_count: tripCount,
  gid: '1',
  segments: stops.slice(1).map((stop, index) => segment(stops[index], stop)),
});
const slow = (from: number, to: number, evening: number): SlowSegment => ({
  from_stop_id: String(from), to_stop_id: String(to), from_name: `A${from}`, to_name: `A${to}`,
  trip_count: 100, mean_sec: 50, morning_sec: null, evening_sec: evening, worst_sec: null,
});
const group: SlowSegmentGroup = { direction_id: 'Cuire', segments: [slow(2, 3, 250), slow(7, 8, 90)] };
const listed = new Set(group.segments.map(sectionKey));
const keys = (sections: { from_stop_id: string; to_stop_id: string }[]) => (
  sections.map((section) => `${section.from_stop_id}-${section.to_stop_id}`));

test('lineMapSections : motifs courants, plus les tronçons lents des motifs rares', () => {
  const sections = lineMapSections([pattern([1, 2, 3], 97), pattern([2, 3, 4], 60), pattern([6, 7, 8, 9], 2)], listed);
  assert.deepEqual(keys(sections), ['1-2', '2-3', '3-4', '7-8']);
});

test('lineMapSections : tracé en nombre différent des arrêts, motif ignoré', () => {
  const broken = { ...pattern([1, 2, 3], 97), segments: [segment(1, 2)] };
  assert.deepEqual(lineMapSections([broken], listed), []);
});

test('lineMapEnds : bouts du motif le plus fréquent au tracé valide', () => {
  const broken = { ...pattern([5, 6], 200), segments: [] };
  const { start, end } = lineMapEnds([broken, pattern([1, 2, 3], 97), pattern([2, 3, 4], 60)]);
  assert.equal(start?.name, 'A1');
  assert.deepEqual(start?.coordinates, segment(1, 2).coordinates[0]);
  assert.equal(end?.name, 'A3');
  assert.deepEqual(end?.coordinates, segment(2, 3).coordinates[1]);
  assert.deepEqual(lineMapEnds([]), { start: null, other_starts: [], end: null });
});

test('lineMapEnds : départ de chaque branche, sans les courses partielles ni les motifs rares', () => {
  const names = (...patterns: LinePatternRow[]) => lineMapEnds(patterns).other_starts.map(({ name }) => name);
  // 8 rejoint la ligne à 3 (branche) ; 2 est un arrêt de la ligne (course partielle) ; 9 est trop rare.
  assert.deepEqual(names(pattern([1, 2, 3, 4], 60), pattern([8, 3, 4], 30), pattern([2, 3, 4], 8), pattern([9, 3, 4], 2)), ['A8']);
  // Même lieu sous un autre arrêt (quai voisin) : pas une branche.
  assert.deepEqual(names(pattern([1, 2, 3], 60), { ...pattern([7, 2, 3], 30), start_name: 'A1' }), []);
});

test('branchDirections : terminus d’une branche dessinée, pas celui d’une course partielle', () => {
  const to = (direction_id: string, stops: number[], tripCount: number) => ({ ...pattern(stops, tripCount), direction_id });
  const patterns = [
    to('A4', [1, 2, 3, 4], 50), to('A1', [4, 3, 2, 1], 45), to('A4', [8, 3, 4], 5), to('A8', [4, 3, 8], 5), to('A2', [4, 3, 2], 1),
  ];
  assert.deepEqual(branchDirections(patterns, ['A4', 'A1']), ['A8']);
  assert.deepEqual(branchDirections(patterns.slice(0, 2), ['A4', 'A1']), []);
});

test('bestLabelBox : hors des boutons, dans la carte et à côté du tracé', () => {
  const size = { width: 140, height: 22 };
  const canvas = { width: 660, height: 380 };
  const controls = { left: 610, top: 0, right: 660, bottom: 110 };
  // Bout en haut à droite, près des boutons : vers la gauche.
  assert.deepEqual(bestLabelBox({ x: 600, y: 60 }, size, canvas, [], [controls]), { left: 460, top: 28, right: 600, bottom: 50 });
  // Tracé qui repart en dessous : au-dessus ; au-dessus : en dessous.
  assert.equal(bestLabelBox({ x: 30, y: 310 }, size, canvas, [{ x: 60, y: 325 }, { x: 90, y: 330 }], []).bottom, 300);
  assert.equal(bestLabelBox({ x: 30, y: 310 }, size, canvas, [{ x: 60, y: 290 }, { x: 90, y: 285 }], []).top, 320);
});

test('bestLabelBox : étiquette large sur une petite carte, jamais coupée ni sur le point', () => {
  const canvas = { width: 270, height: 320 };
  const point = { x: 120, y: 60 };
  const box = bestLabelBox(point, { width: 180, height: 22 }, canvas, [], [dotBox(point), { left: 0, top: 0, right: 115, bottom: 48 }]);
  assert.ok(box.left >= 0 && box.right <= canvas.width && box.top >= 0 && box.bottom <= canvas.height);
  assert.ok(box.top >= point.y + 8 || box.bottom <= point.y - 8);
});

test('isLoop : retour au même endroit, même sur un quai voisin', () => {
  const end = (name: string, lat: number) => ({ name, coordinates: [4.75, lat] as [number, number] });
  assert.equal(isLoop(end('Charbonnières Gare', 45.78), end('Charbonnières Gare', 45.7805)), true);
  // Même nom à 1,1 km, ou deux lieux voisins de noms différents : deux étiquettes.
  assert.equal(isLoop(end('Charbonnières Gare', 45.78), end('Charbonnières Gare', 45.79)), false);
  assert.equal(isLoop(end('Perrache', 45.78), end('Suchet', 45.7805)), false);
  assert.equal(isLoop(null, end('Perrache', 45.78)), false);
});

test('densify : un long trait droit sous l’étiquette est vu', () => {
  assert.deepEqual(densify([{ x: 0, y: 0 }, { x: 12, y: 0 }]), [{ x: 0, y: 0 }, { x: 6, y: 0 }, { x: 12, y: 0 }]);
  assert.deepEqual(densify([]), []);
  // Trait vertical qui passe à droite du bout, sans sommet sous l'étiquette.
  const route = [{ x: 260, y: 100 }, { x: 260, y: 300 }];
  const left = (points: typeof route) => bestLabelBox(
    { x: 200, y: 200 }, { width: 140, height: 22 }, { width: 660, height: 380 }, points, []).left;
  assert.equal(left(route), 200);
  assert.equal(left(densify(route)), 60);
});

test('slowMapData : couleur de la pire moyenne, pire tronçon au-dessus, tronçon sans tracé omis', () => {
  const sections = lineMapSections([pattern([1, 2, 3], 97), pattern([7, 8], 50)], listed);
  const data = slowMapData(sections, { ...group, segments: [...group.segments, slow(20, 21, 400)] });
  assert.equal(data.route.features.length, 3);
  assert.deepEqual(data.slow.features.map(({ properties }) => [properties.key, properties.color]), [
    ['7|8', '#f97316'], ['2|3', '#ef4444'],
  ]);
  assert.equal(data.ends.features.length, 4);
  assert.equal(data.approximate, false);
  assert.ok(data.bounds && data.bounds[0][0] < data.bounds[1][0]);
  assert.equal(slowMapData([], group).bounds, null);
});

test('slowMapData : arrêts en avance placés sur le tracé, hors tracé omis', () => {
  const sections = lineMapSections([pattern([1, 2, 3], 97)], listed);
  const stop = (stop_id: string) => ({ stop_id, stop_name: `A${stop_id}`, share: 0.3, delay_sec: -186 });
  const { early } = slowMapData(sections, group, [stop('2'), stop('3'), stop('42')]);
  assert.deepEqual(early.features.map(({ properties, geometry }) => [properties.key, geometry.coordinates]), [
    ['arret:2', segment(2, 3).coordinates[0]], ['arret:3', segment(2, 3).coordinates[1]],
  ]);
});

test('carte des vitesses : distance du tracé, couleur par moment, gris sans mesure', () => {
  // 0,01° de latitude : 1 112 m.
  const line: [number, number][] = [[4.8, 45.7], [4.8, 45.71]];
  assert.equal(Math.round(lineLength(line)), 1112);
  const times = { from_name: 'A', to_name: 'B', calm_sec: 200, morning_sec: null, evening_sec: 800 };
  const sections = [
    { from_stop_id: '2', to_stop_id: '3', coordinates: line, on_route: true, times },
    { from_stop_id: '3', to_stop_id: '4', coordinates: line, on_route: false, times: null },
  ];
  assert.equal(Math.round(sectionSpeed(sections[0], 'calm') ?? 0), 20);
  assert.equal(sectionSpeed(sections[0], 'morning'), null);
  const data = speedMapData(sections, listed);
  assert.deepEqual(data.route.features[0].properties, {
    key: '2|3', dashed: false, calm: '#22c55e', morning: '#cbd5e1', evening: '#b91c1c',
  });
  assert.deepEqual(data.slow.features.map(({ properties }) => properties.key), ['2|3']);
  assert.equal(data.approximate, true);
  assert.deepEqual([5.9, 6, 24.9, 80].map(speedColor), ['#b91c1c', '#f97316', '#22c55e', '#0284c7']);
});
