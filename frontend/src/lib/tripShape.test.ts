import assert from 'node:assert/strict';
import { test } from 'node:test';
import { toTripShape } from './tripShape.ts';

// Ligne de `pattern_shapes` au format réel (scripts/pattern_shapes.py) : JSONB décodé par pg.
const segments = [
  { coordinates: [[4.83, 45.76], [4.8375, 45.7604], [4.835, 45.76]], on_route: true },
  { coordinates: [[4.835, 45.76], [4.84, 45.76]], on_route: false },
];

test('tracé WFS : tronçons repris tels quels', () => {
  const shape = toTripShape({ gid: '3571', segments }, 3);
  assert.equal(shape.route, 'wfs');
  assert.deepEqual(shape.segments, segments);
});

test('sans tracé convenable : segments droits', () => {
  const straight = segments.map((segment) => ({ ...segment, on_route: false }));
  assert.equal(toTripShape({ gid: null, segments: straight }, 3).route, 'segments-droits');
});

test('aucune ligne : pas de tracé', () => {
  assert.deepEqual(toTripShape(undefined, 3), { route: null, segments: [] });
});

test('tronçons incohérents avec les arrêts : pas de tracé plutôt qu’une carte fausse', () => {
  // Un tronçon par paire d'arrêts : 3 arrêts, 2 tronçons.
  assert.equal(toTripShape({ gid: '3571', segments }, 4).route, null);
  const brokenPoint = [{ coordinates: [[4.83, 'x']], on_route: true }, segments[1]];
  assert.equal(toTripShape({ gid: '3571', segments: brokenPoint }, 3).route, null);
  const outOfRange = [{ coordinates: [[200, 45.76], [4.84, 45.76]], on_route: true }, segments[1]];
  assert.equal(toTripShape({ gid: '3571', segments: outOfRange }, 3).route, null);
  assert.equal(toTripShape({ gid: '3571', segments: 'pas un tableau' }, 3).route, null);
});
