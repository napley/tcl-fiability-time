import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addDays } from './period.ts';
import type { NetworkRow } from './networkSummary.ts';
import { compareWeeks, compareWeeksByKind, formatPoints, lineWeeksPath, parseWeekPair, signedPoints, weekLabel } from './weekComparison.ts';

// Deux semaines d'école sans jour férié, puis la semaine de Noël.
const FIRST = '2027-01-11';
const SECOND = '2027-01-18';
const CHRISTMAS = '2026-12-21';
const rows = (lineId: string, monday: string, onTimeTrips: number, { gps = 90, planned = 110 } = {}): NetworkRow[] => (
  Array.from({ length: 7 }, (_, index) => ({
    lineId, date: addDays(monday, index), plannedTrips: planned, arrivalTrips: 100, onTimeTrips,
    lateTrips: 100 - onTimeTrips, gpsArrivalTrips: gps,
  })));

test('compareWeeks : écart global et par jour, lignes en progrès et en recul', () => {
  const week = [...rows('C3', SECOND, 80), ...rows('88', SECOND, 70), ...rows('T1', SECOND, 91)];
  const other = [...rows('C3', FIRST, 70), ...rows('88', FIRST, 85), ...rows('T1', FIRST, 90)];
  const result = compareWeeks(SECOND, week, FIRST, other);
  assert.deepEqual([result.week.percent, result.other.percent, result.points], [80, 82, -2]);
  assert.deepEqual(result.days[0], { label: 'Lundi', week: 80, other: 82, points: -2 });
  assert.equal(result.days.length, 7);
  // T1 : un point d'écart, non cité.
  assert.deepEqual(result.better, [{ lineId: 'C3', name: 'Ligne C3', before: 70, after: 80, points: 10 }]);
  assert.deepEqual(result.worse, [{ lineId: '88', name: 'Bus 88', before: 85, after: 70, points: -15 }]);
  assert.deepEqual(result.warnings, []);
});

test('compareWeeks : écart d’une petite ligne que le hasard explique, non cité', () => {
  const small = (monday: string, onTimeTrips: number) => rows('52', monday, onTimeTrips)
    .map((row) => ({ ...row, plannedTrips: 20, arrivalTrips: 20, onTimeTrips, gpsArrivalTrips: 18 }));
  const { points, better } = compareWeeks(SECOND, small(SECOND, 16), FIRST, small(FIRST, 15));
  assert.equal(points, 5);
  assert.deepEqual(better, []);
});

test('compareWeeks : vacances, jour férié et offre réduite signalés', () => {
  const { points, warnings } = compareWeeks(CHRISTMAS, rows('T1', CHRISTMAS, 95, { planned: 105 }), FIRST, rows('T1', FIRST, 90, { planned: 140 }));
  assert.equal(points, 5);
  assert.deepEqual(warnings, [
    'Vacances scolaires : 7 jours, contre aucun.', 'Jours fériés : 1 jour, contre aucun.', 'Courses prévues : 25 % de moins.',
  ]);
});

test('compareWeeks : mesure GPS différente ou données absentes, pas d’écart', () => {
  const measured = compareWeeks(SECOND, rows('T1', SECOND, 95), FIRST, rows('T1', FIRST, 70, { gps: 50 }));
  assert.deepEqual([measured.week.percent, measured.other.percent, measured.points], [95, 70, null]);
  assert.ok(measured.days.every(({ points }) => points === null));
  assert.deepEqual([measured.better, measured.worse], [[], []]);
  assert.match(measured.warnings[0], /^Arrivées mesurées par GPS : 90 %, contre 50 %\. /);
  const missing = compareWeeks(SECOND, rows('T1', SECOND, 95), FIRST, []);
  assert.deepEqual([missing.other.percent, missing.points], [null, null]);
  assert.match(missing.warnings[0], /^Trop peu d’arrivées connues/);
});

test('compareWeeksByKind : une comparaison par filtre', () => {
  const { all, trams, 'c-lines': c, others } = compareWeeksByKind(
    SECOND, [...rows('T1', SECOND, 90), ...rows('C3', SECOND, 80)], FIRST, [...rows('T1', FIRST, 80), ...rows('C3', FIRST, 80)]);
  assert.deepEqual([all?.points, trams?.points, c?.points, others?.points], [5, 10, 0, null]);
});

test('libellés', () => {
  assert.equal(weekLabel(CHRISTMAS), 'du 21 au 27 décembre 2026');
  assert.deepEqual([3, -1, 0].map(formatPoints), ['+3 points', '−1 point', 'stable']);
});

test('lineWeeksPath : encart et grille sur les mêmes semaines, relus tels quels', () => {
  const path = lineWeeksPath('76', { week: '2026-12-21', other: '2026-12-14' });
  assert.equal(path, '/?line=76&week=2026-12-21&other=2026-12-14&from=2026-12-21&to=2026-12-27&compare=-7');
  assert.deepEqual(parseWeekPair(path.slice(1)), { week: '2026-12-21', other: '2026-12-14' });
});

test('lineWeeksPath : semaine comparée à une plus récente, grille sur la plus récente', () => {
  assert.equal(lineWeeksPath('T2', { week: '2026-12-07', other: '2026-12-21' }),
    '/?line=T2&week=2026-12-07&other=2026-12-21&from=2026-12-21&to=2026-12-27&compare=-14');
});

test('parseWeekPair : semaines absentes, identiques ou qui ne commencent pas un lundi ignorées', () => {
  for (const search of ['', '?week=2026-12-21', '?week=2026-12-21&other=2026-12-21', '?week=2026-12-22&other=2026-12-14',
    '?week=2026-13-45&other=2026-12-14', '?week=abc&other=2026-12-14']) {
    assert.equal(parseWeekPair(search), null, search);
  }
});

test('signedPoints : sans unité dans les tableaux', () => {
  assert.deepEqual([33, -1, 0].map(signedPoints), ['+33', '−1', '0']);
});
