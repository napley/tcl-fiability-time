import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DETOUR_COLOR, DRIFT_COLORS, splitDetours, straightShape, toTripShape, traceConnectors, trimDetour, tripMapData } from './tripShape.ts';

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

// Carte : données GeoJSON (tracé coloré comme la liste des arrêts, arrêts colorés par leur retard).
const stop = (position: number, lon: number | null, delay: number | null) => ({
  position,
  stop_id: `3000${position}`,
  stop_name: `Arrêt ${position}`,
  stop_lat: lon === null ? null : 45.76,
  stop_lon: lon,
  scheduled_sec: 36_000 + position * 120,
  delay_sec: delay,
  drift_sec: null,
});
const shape = {
  route: 'wfs' as const,
  segments: [
    { coordinates: [[4.83, 45.76], [4.835, 45.76]] as [number, number][], on_route: true },
    { coordinates: [[4.835, 45.76], [4.84, 45.76]] as [number, number][], on_route: false },
    { coordinates: [[4.84, 45.76], [4.845, 45.76]] as [number, number][], on_route: true },
  ],
};

test('tronçons colorés comme la liste, pointillés hors du tracé ou non desservis', () => {
  const stops = [stop(0, 4.83, 60), stop(1, 4.835, 120), stop(2, 4.84, null), stop(3, 4.845, 400)];
  const classes = [null, 'is-steady', 'is-unknown', 'is-bad'] as const;
  const data = tripMapData(stops, shape, [...classes], { first: 0, last: 2 });
  const lines = data.lines.features.map((feature) => feature.properties);
  assert.deepEqual(lines.map((line) => line.color), [DRIFT_COLORS['is-steady'], DRIFT_COLORS['is-unknown'], DRIFT_COLORS['is-unserved']]);
  assert.deepEqual(lines.map((line) => line.dashed), [false, true, true]);
  const points = data.points.features.map((feature) => feature.properties);
  assert.deepEqual(points.map((point) => point.index), [0, 1, 2, 3]);
  assert.deepEqual(points.map((point) => point.state), ['known', 'known', 'undated', 'unserved']);
  assert.equal(points[0].color, '#22c55e');
  assert.deepEqual(data.bounds, [[4.83, 45.76], [4.845, 45.76]]);
});

test('carte dézoomée : terminus et arrêts en retard mis en avant', () => {
  // Plus de 5 min : en retard (delayStatus) ; un arrêt non desservi ne l'est jamais.
  const stops = [stop(0, 4.83, 400), stop(1, 4.835, 301), stop(2, 4.84, 300), stop(3, 4.845, null), stop(4, 4.85, 400), stop(5, 4.855, 60)];
  const data = tripMapData(stops, straightShape(stops), stops.map(() => null), { first: 0, last: 3 });
  assert.deepEqual(data.points.features.map((feature) => feature.properties.rank),
    ['terminus', 'late', 'minor', 'minor', 'minor', 'terminus']);
});

test('arrêt sans coordonnées : pas de pastille, tracé gardé', () => {
  const stops = [stop(0, 4.83, 60), stop(1, null, 120), stop(2, 4.84, 90), stop(3, 4.845, 100)];
  const data = tripMapData(stops, shape, [null, 'is-steady', 'is-steady', 'is-steady'], { first: 0, last: 3 });
  assert.deepEqual(data.points.features.map((feature) => feature.properties.index), [0, 2, 3]);
  assert.equal(data.lines.features.length, 3);
});

test('sans tracé calculé : arrêts reliés en ligne droite', () => {
  const stops = [stop(0, 4.83, 60), stop(1, 4.835, null), stop(2, 4.84, 90)];
  const straight = straightShape(stops);
  assert.equal(straight.route, 'segments-droits');
  assert.deepEqual(straight.segments, [
    { coordinates: [[4.83, 45.76], [4.835, 45.76]], on_route: false },
    { coordinates: [[4.835, 45.76], [4.84, 45.76]], on_route: false },
  ]);
  // Un arrêt sans coordonnées : pas de tronçon inventé, rien à dessiner.
  assert.deepEqual(straightShape([stop(0, 4.83, 60), stop(1, null, 60)]), { route: null, segments: [] });
});

test('écart au tracé : tronçons remplacés en pointillés gris, trace GPS à part', () => {
  const stops = [stop(0, 4.83, 60), stop(1, 4.835, 120), stop(2, 4.84, 150), stop(3, 4.845, 160)];
  const classes = [null, 'is-steady', 'is-steady', 'is-steady'] as const;
  const range = { first: 0, last: 3 };
  const detour = { from: 0, to: 2, points: [[4.831, 45.76], [4.836, 45.75], [4.841, 45.76]] as [number, number][] };
  const data = tripMapData(stops, shape, [...classes], range, [detour]);
  const lines = data.lines.features.map((feature) => feature.properties);
  assert.deepEqual(lines.map((line) => line.dashed), [true, true, false]);
  assert.deepEqual(lines.map((line) => line.color),
    [DRIFT_COLORS['is-unserved'], DRIFT_COLORS['is-unserved'], DRIFT_COLORS['is-steady']]);
  assert.deepEqual(data.detours.features, [{
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: detour.points },
    properties: { from: 0, to: 2 },
  }]);
  assert.deepEqual(data.gpsPoints.features.map((point) => [point.geometry.coordinates, point.properties.color]),
    detour.points.map((point) => [point, DETOUR_COLOR]));
  // Cadrage : la trace GPS compte (45,75 au sud des arrêts).
  assert.deepEqual(data.bounds, [[4.83, 45.75], [4.845, 45.76]]);
  assert.equal(DETOUR_COLOR, '#7c3aed');
});

test('sans écart : carte inchangée', () => {
  const stops = [stop(0, 4.83, 60), stop(1, 4.835, 120), stop(2, 4.84, 150), stop(3, 4.845, 160)];
  const classes = [null, 'is-steady', 'is-slow', 'is-bad'] as const;
  const range = { first: 0, last: 3 };
  const without = tripMapData(stops, shape, [...classes], range);
  assert.deepEqual(tripMapData(stops, shape, [...classes], range, []), without);
  assert.deepEqual(without.detours.features, []);
  assert.deepEqual(without.gpsPoints.features, []);
});

test('écart qui ne remplace que des lignes droites : trace GPS à leur place, sans violet', () => {
  const stops = [stop(0, 4.83, 60), stop(1, 4.835, 120), stop(2, 4.84, 150), stop(3, 4.845, 160)];
  const classes = [null, 'is-steady', 'is-slow', 'is-steady'] as const;
  const range = { first: 0, last: 3 };
  // Tronçon 1 (arrêts 1 → 2) hors du tracé WFS : ligne droite, que la trace GPS remplace.
  const gps = { from: 1, to: 2, points: [[4.835, 45.76], [4.8375, 45.762], [4.84, 45.76]] as [number, number][] };
  const data = tripMapData(stops, shape, [...classes], range, [gps]);
  assert.deepEqual(data.detours.features, []);
  const lines = data.lines.features;
  assert.deepEqual(lines.map((line) => line.properties.index), [0, 2, 1]);
  assert.deepEqual(lines[2].geometry.coordinates, gps.points);
  assert.equal(lines[2].properties.color, DRIFT_COLORS['is-slow']);
  assert.equal(lines[2].properties.dashed, false);
  assert.equal(data.approximate, false);
  assert.equal(data.gpsRouted, true);
  assert.deepEqual(data.gpsPoints.features.map((point) => point.properties.color), gps.points.map(() => DRIFT_COLORS['is-slow']));
  assert.deepEqual(splitDetours([gps], shape), { real: [], gpsRoute: [gps] });
});

test('écart sur un tronçon suivi et une ligne droite : écart montré', () => {
  const detour = { from: 0, to: 2, points: [[4.83, 45.76], [4.84, 45.76]] as [number, number][] };
  assert.deepEqual(splitDetours([detour], shape), { real: [detour], gpsRoute: [] });
  // Rangs au-delà du tracé (tracé absent) : montré tel quel.
  assert.deepEqual(splitDetours([detour], { route: null, segments: [] }), { real: [detour], gpsRoute: [] });
});

// C25 du 27/12/2026 à Saint-Priest : le tracé officiel ne passe pas par Louis Braille ni par
// St Priest Ménival ; la première position revenue sur le tracé est 10 m après Centre Sportif.
const saintPriest = {
  route: 'wfs' as const,
  segments: [
    { coordinates: [[4.94114, 45.694115], [4.946405, 45.694292]] as [number, number][], on_route: true },
    { coordinates: [[4.946405, 45.694292], [4.949795, 45.695953]] as [number, number][], on_route: false },
    { coordinates: [[4.949795, 45.695953], [4.953224, 45.695679]] as [number, number][], on_route: false },
    { coordinates: [[4.953224, 45.695679], [4.957267, 45.694875]] as [number, number][], on_route: false },
    { coordinates: [[4.957267, 45.694875], [4.957485, 45.693017]] as [number, number][], on_route: true },
  ],
};
const saintPriestDetour = {
  from: 1,
  to: 5,
  points: [[4.947134, 45.69483], [4.949679, 45.69595], [4.950383, 45.6959], [4.952942, 45.69569],
    [4.953275, 45.69567], [4.957266, 45.69478]] as [number, number][],
};

test('tronçon suivi après un arrêt desservi : pas un écart (C25)', () => {
  assert.deepEqual(trimDetour(saintPriestDetour, saintPriest), { ...saintPriestDetour, to: 4 });
  const { real, gpsRoute } = splitDetours([saintPriestDetour], saintPriest);
  assert.equal(real.length, 0);
  assert.equal(gpsRoute.length, 1);
});

test('virage coupé entre deux positions : arrêt desservi à 100 m du trait (C25)', () => {
  const official = {
    route: 'wfs' as const,
    segments: [
      { coordinates: [[4.957473, 45.693124], [4.957235, 45.695118]] as [number, number][], on_route: true },
      { coordinates: [[4.957235, 45.695118], [4.952931, 45.695731]] as [number, number][], on_route: false },
    ],
  };
  const detour = { from: 0, to: 2, points: [[4.957483, 45.6934], [4.955108, 45.69558], [4.952803, 45.69574]] as [number, number][] };
  assert.equal(splitDetours([detour], official).real.length, 0);
});

test('même course en sens inverse : premier tronçon suivi retiré', () => {
  const reversed = {
    route: 'wfs' as const,
    segments: saintPriest.segments.map((segment) => ({ ...segment, coordinates: [...segment.coordinates].reverse() })).reverse(),
  };
  const detour = { from: 0, to: 4, points: [...saintPriestDetour.points].reverse() };
  assert.deepEqual(trimDetour(detour, reversed), { ...detour, from: 1 });
});

test('vrai écart entre deux arrêts desservis : gardé, même revenu après le second', () => {
  const official = {
    route: 'wfs' as const,
    segments: [[4.83, 4.84], [4.84, 4.85], [4.85, 4.86]].map(([from, to]) => (
      { coordinates: [[from, 45.76], [to, 45.76]] as [number, number][], on_route: true })),
  };
  // Quitte le tracé après l'arrêt 0 (300 m au nord), revient à l'arrêt 1, relevé suivant 80 m après.
  const detour = { from: 0, to: 2, points: [[4.831, 45.76], [4.833, 45.763], [4.8395, 45.763], [4.84, 45.7602], [4.841, 45.76]] as [number, number][] };
  assert.deepEqual(splitDetours([detour], official).real, [{ ...detour, to: 1 }]);
  // Arrêt 1 non desservi : les deux tronçons restent quittés.
  const skipped = { from: 0, to: 2, points: [[4.831, 45.76], [4.833, 45.763], [4.847, 45.763], [4.849, 45.76]] as [number, number][] };
  assert.deepEqual(splitDetours([skipped], official).real, [skipped]);
});

test('trace commencée après l’arrêt : raccord en pointillés, pas de trou (C25)', () => {
  // Course de 21 h 04 du 27/12/2026 : première position 256 m après Saint-Priest Jules Ferry,
  // la dernière à 24 m de Centre Sportif.
  const detour = {
    from: 1,
    to: 4,
    points: [[4.948834, 45.69602], [4.950958, 45.69583], [4.953876, 45.69562], [4.957242, 45.69509]] as [number, number][],
  };
  assert.deepEqual(traceConnectors(detour, saintPriest), [[[4.946405, 45.694292], [4.948834, 45.69602]]]);
  const stops = [0, 1, 2, 3, 4, 5].map((index) => stop(index, 4.94 + index * 0.003, 60));
  const data = tripMapData(stops, saintPriest, stops.map(() => 'is-steady' as const), { first: 0, last: 5 }, [detour]);
  assert.deepEqual(data.lines.features.filter((line) => line.properties.dashed).map((line) => line.geometry.coordinates),
    [[[4.946405, 45.694292], [4.948834, 45.69602]]]);
  assert.equal(data.approximate, true);
  assert.equal(data.gpsRouted, true);
});

test('trace qui dépasse ses arrêts : aucun raccord', () => {
  const points = [[4.9455, 45.69426], [4.9475, 45.6957], [4.9533, 45.69567], [4.9572, 45.6952], [4.9573, 45.6944]] as [number, number][];
  assert.deepEqual(traceConnectors({ from: 1, to: 4, points }, saintPriest), []);
});

test('tronçon suivi retiré : la trace s’arrête à la position qui suit l’arrêt', () => {
  const points = [...saintPriestDetour.points, [4.95735, 45.6941], [4.95745, 45.6931]] as [number, number][];
  assert.deepEqual(trimDetour({ ...saintPriestDetour, points }, saintPriest), { from: 1, to: 4, points: points.slice(0, 6) });
});
