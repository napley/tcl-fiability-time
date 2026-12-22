import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  toDetours,
  driftClass,
  driftLabel,
  formatTripDuration,
  segmentClasses,
  servedRange,
  stopDrifts,
  withDrifts,
  type TripStopRow,
} from './tripStops.ts';

// Arrêts au format de la route /api/trips/stops (identifiants GTFS TCL, horaires depuis minuit).
const row = (position: number, stopId: string, scheduled: string, delay: number | null): TripStopRow => {
  const [hours, minutes] = scheduled.split(':').map(Number);
  return {
    position,
    stop_id: stopId,
    stop_name: `Arrêt ${stopId}`,
    stop_lat: 45.76,
    stop_lon: 4.83,
    scheduled_sec: hours * 3600 + minutes * 60,
    delay_sec: delay,
  };
};

const course = (delays: (number | null)[], stopIds?: string[]) => withDrifts(delays.map(
  (delay, index) => row(index, stopIds?.[index] ?? String(30000 + index), `08:${String(4 + 2 * index).padStart(2, '0')}`, delay),
));

// Fiche d'une course (champs de trip_journeys utiles au trajet modifié).
const journey = (overrides: Partial<Parameters<typeof servedRange>[1]> = {}) => ({
  route_modified: false,
  served_start_offset_sec: 0,
  start_delay_stop_id: '30000',
  end_delay_stop_id: '30007',
  end_stop_id: '30007',
  end_delay_source: 'mesure' as const,
  ...overrides,
});

test('dérive : retard moins retard du dernier arrêt connu, un arrêt inconnu au milieu', () => {
  const stops = course([120, 150, null, 330, 300]);
  assert.deepEqual(stops.map((stop) => stop.drift_sec), [null, 30, null, 180, -30]);
});

test('dérive : nulle au premier arrêt connu, même s’il n’est pas le premier arrêt', () => {
  const stops = course([null, null, 60, 90]);
  assert.deepEqual(stops.map((stop) => stop.drift_sec), [null, null, null, 30]);
});

test('dérive : un retard inconnu n’est jamais pris pour 0', () => {
  const stops = course([null, 240]);
  assert.equal(stops[1].drift_sec, null);
});

test('seuils de dérive aux bornes', () => {
  assert.equal(driftClass(-61), 'is-recovered');
  assert.equal(driftClass(-60), 'is-steady');
  assert.equal(driftClass(0), 'is-steady');
  assert.equal(driftClass(60), 'is-steady');
  assert.equal(driftClass(61), 'is-slow');
  assert.equal(driftClass(180), 'is-slow');
  assert.equal(driftClass(181), 'is-bad');
  assert.equal(driftClass(null), 'is-unknown');
});

test('dérive en clair seulement au-delà d’une minute', () => {
  assert.equal(driftLabel(60), null);
  assert.equal(driftLabel(-60), null);
  assert.equal(driftLabel(61), '▲ +1 min');
  assert.equal(driftLabel(185), '▲ +3 min');
  assert.equal(driftLabel(-61), '▼ −1 min rattrapée');
  assert.equal(driftLabel(-125), '▼ −2 min rattrapées');
  assert.equal(driftLabel(null), null);
});

test('course mesurée : premier tronçon depuis le départ mesuré affiché neutre', () => {
  // Départ daté à la sortie du rayon de 250 m : +150 s, puis +90 s interpolés au 2e arrêt.
  const stops = course([150, 90, 200]);
  const drifts = stopDrifts(stops, 'mesure');
  assert.equal(drifts[1].biased, true);
  assert.equal(drifts[1].className, 'is-unknown');
  assert.equal(drifts[1].label, null);
  assert.equal(drifts[2].biased, false);
  assert.equal(drifts[2].className, 'is-slow');
  assert.equal(drifts[2].label, '▲ +2 min');
});

test('course mesurée : premier tronçon neutre même à travers un arrêt non daté', () => {
  const drifts = stopDrifts(course([150, null, 60, 70]), 'mesure');
  assert.equal(drifts[2].biased, true);
  assert.equal(drifts[2].from, 0);
  assert.equal(drifts[3].biased, false);
});

test('course mesurée sans départ daté : aucun tronçon neutre', () => {
  const drifts = stopDrifts(course([null, 90, 300]), 'mesure');
  assert.deepEqual(drifts.map((drift) => drift.biased), [false, false, false]);
  assert.equal(drifts[2].className, 'is-bad');
});

test('départ en cours de route : tronçon neutre depuis le premier arrêt desservi', () => {
  const drifts = stopDrifts(course([null, null, 48, -75, -16]), 'mesure', 2);
  assert.deepEqual(drifts.map((drift) => drift.biased), [false, false, false, true, false]);
  assert.equal(drifts[3].className, 'is-unknown');
  assert.equal(drifts[4].className, 'is-steady');
});

test('course estimée : premier tronçon coloré normalement', () => {
  const drifts = stopDrifts(course([0, -90]), 'estimation');
  assert.equal(drifts[1].biased, false);
  assert.equal(drifts[1].className, 'is-recovered');
});

test('traits entre arrêts : couleur de la dérive suivante sur tout le tronçon', () => {
  const stops = course([null, 0, null, 240, 250, null]);
  const classes = segmentClasses(stopDrifts(stops, 'estimation'), stops);
  assert.deepEqual(classes, [null, 'is-unknown', 'is-bad', 'is-bad', 'is-steady', 'is-unknown']);
});

test('traits : premier tronçon d’une course mesurée neutre', () => {
  const stops = course([150, 40, 50]);
  assert.deepEqual(segmentClasses(stopDrifts(stops, 'mesure'), stops), [null, 'is-unknown', 'is-steady']);
});

test('trajet modifié côté arrivée : arrêts après le dernier desservi', () => {
  const stops = course([60, 90, 120, 180, null, null, null, null]);
  const range = servedRange(stops, journey({
    route_modified: true,
    end_delay_stop_id: '30003',
    end_delay_source: 'mesure',
  }));
  assert.deepEqual(range, { first: 0, last: 3 });
});

test('trajet modifié côté départ : arrêts avant le premier desservi', () => {
  const stops = course([null, null, 240, 260, 300, 310, 330, 360]);
  const range = servedRange(stops, journey({
    route_modified: true,
    served_start_offset_sec: 240,
    start_delay_stop_id: '30002',
  }));
  assert.deepEqual(range, { first: 2, last: 7 });
});

test('trajet modifié : une arrivée estimée près du terminus n’est pas une fin avant le terminus', () => {
  const stops = course([60, 90, 120, null]);
  const range = servedRange(stops, journey({
    route_modified: true,
    served_start_offset_sec: 0,
    end_delay_stop_id: '30002',
    end_delay_source: 'estimation',
  }));
  assert.deepEqual(range, { first: 0, last: 3 });
});

test('trajet normal : tous les arrêts desservis', () => {
  const stops = course([60, null, 120]);
  assert.deepEqual(servedRange(stops, journey({ end_delay_stop_id: '30001', end_stop_id: '30002' })), { first: 0, last: 2 });
});

test('boucle : même arrêt à deux rangs, dérives et partie desservie par rang', () => {
  // Ligne en boucle : 30000 aux rangs 0 et 5 ; demi-tour au second passage de 30002 (rangs 2 et 4).
  const ids = ['30000', '30001', '30002', '30003', '30002', '30000'];
  const stops = course([60, 120, 150, 200, null, null], ids);
  assert.deepEqual(stops.map((stop) => stop.drift_sec), [null, 60, 30, 50, null, null]);
  const range = servedRange(stops, journey({
    route_modified: true,
    end_delay_stop_id: '30002',
    end_stop_id: '30000',
    end_delay_source: 'mesure',
  }));
  // Le rang 2 laisserait le retard connu du rang 3 hors de la partie desservie.
  assert.deepEqual(range, { first: 0, last: 4 });
});

test('durée d’un trajet arrondie à la minute, en heures au-delà d’une heure', () => {
  assert.equal(formatTripDuration(2640), '44 min'); // 115 de 13:40 le 16/12, durée prévue
  assert.equal(formatTripDuration(1359), '23 min'); // 22 min 39 s
  assert.equal(formatTripDuration(3900), '1 h 05');
  assert.equal(formatTripDuration(7200), '2 h 00');
  assert.equal(formatTripDuration(20), '0 min');
  assert.equal(formatTripDuration(null), '—');
});

// Écarts au tracé au format réel de la colonne `detours` (scripts/aggregation/positions.py).
const detour = { from: 3, to: 6, points: [[4.8159, 45.7298], [4.8172, 45.7311], [4.8190, 45.7322]] };

test('écarts au tracé : repris tels quels s’ils sont bien formés', () => {
  assert.deepEqual(toDetours([detour], 10), [detour]);
  assert.deepEqual(toDetours(null, 10), []);
  assert.deepEqual(toDetours('pas un tableau', 10), []);
});

test('écart mal formé écarté seul', () => {
  const broken = [
    { ...detour, to: 10 }, // rang hors de la course (10 arrêts : 0 à 9)
    { ...detour, from: -1 },
    { ...detour, from: 6, to: 6 },
    { ...detour, from: 7, to: 6 },
    { ...detour, from: 1.5 },
    { ...detour, points: [[4.81, 45.72]] },
    { ...detour, points: [[4.81, 45.72], [200, 45.73]] },
    { ...detour, points: [[4.81, 45.72], ['4.82', 45.73]] },
    { ...detour, points: [[4.81, 45.72], [4.82]] },
    null,
  ];
  assert.deepEqual(toDetours([...broken, detour], 10), [detour]);
});
