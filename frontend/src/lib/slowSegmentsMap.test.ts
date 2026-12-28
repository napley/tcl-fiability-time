import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bestLabelCorner, labelBox, lineMapEnds, lineMapSections, slowMapData, type LinePatternRow } from './slowSegmentsMap.ts';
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
  trip_count: 100, mean_sec: 50, morning_sec: null, evening_sec: evening,
});
const group: SlowSegmentGroup = { direction_id: 'Cuire', segments: [slow(2, 3, 250), slow(7, 8, 90)] };
const keys = (sections: { from_stop_id: string; to_stop_id: string }[]) => (
  sections.map((section) => `${section.from_stop_id}-${section.to_stop_id}`));

test('lineMapSections : motifs courants, plus les tronçons lents des motifs rares', () => {
  const sections = lineMapSections([pattern([1, 2, 3], 97), pattern([2, 3, 4], 60), pattern([6, 7, 8, 9], 2)], group);
  assert.deepEqual(keys(sections), ['1-2', '2-3', '3-4', '7-8']);
});

test('lineMapSections : tracé en nombre différent des arrêts, motif ignoré', () => {
  const broken = { ...pattern([1, 2, 3], 97), segments: [segment(1, 2)] };
  assert.deepEqual(lineMapSections([broken], group), []);
});

test('lineMapEnds : bouts du motif le plus fréquent au tracé valide', () => {
  const broken = { ...pattern([5, 6], 200), segments: [] };
  const { start, end } = lineMapEnds([broken, pattern([1, 2, 3], 97), pattern([2, 3, 4], 60)]);
  assert.equal(start?.name, 'A1');
  assert.deepEqual(start?.coordinates, segment(1, 2).coordinates[0]);
  assert.equal(end?.name, 'A3');
  assert.deepEqual(end?.coordinates, segment(2, 3).coordinates[1]);
  assert.deepEqual(lineMapEnds([]), { start: null, end: null });
});

test('bestLabelCorner : hors des boutons, dans la carte et à côté du tracé', () => {
  const size = { width: 140, height: 22 };
  const canvas = { width: 660, height: 380 };
  const controls = { left: 610, top: 0, right: 660, bottom: 110 };
  // Bout en haut à droite, près des boutons : vers la gauche.
  assert.equal(bestLabelCorner({ x: 600, y: 60 }, size, canvas, [], [controls]), 'bottom-right');
  // Bout en bas à gauche, tracé qui repart en dessous : au-dessus ; au-dessus : en dessous.
  const below = [{ x: 60, y: 325 }, { x: 90, y: 330 }];
  const above = [{ x: 60, y: 290 }, { x: 90, y: 285 }];
  assert.equal(bestLabelCorner({ x: 30, y: 310 }, size, canvas, below, []), 'bottom-left');
  assert.equal(bestLabelCorner({ x: 30, y: 310 }, size, canvas, above, []), 'top-left');
  assert.deepEqual(labelBox({ x: 30, y: 310 }, size, 'top-left'), { left: 30, top: 317, right: 170, bottom: 339 });
});

test('slowMapData : couleur de la pire moyenne, pire tronçon au-dessus, tronçon sans tracé omis', () => {
  const sections = lineMapSections([pattern([1, 2, 3], 97), pattern([7, 8], 50)], group);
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
