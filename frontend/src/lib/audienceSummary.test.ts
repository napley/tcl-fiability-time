import assert from 'node:assert/strict';
import { test } from 'node:test';
import { audienceSummary, shiftDay, type AudienceRow } from './audienceSummary.ts';

const TODAY = '2026-12-22';
const row = (day: string, kind: AudienceRow['kind'], line_id: string, consulted_date: string | null, count: number): AudienceRow =>
  ({ day, kind, line_id, consulted_date, count });

test('jours décalés à travers les mois', () => {
  assert.equal(shiftDay('2026-12-01', -1), '2026-11-30');
  assert.equal(shiftDay('2026-12-22', -29), '2026-11-23');
});

test('visites par jour : 30 jours jusqu\'à aujourd\'hui, jours vides à 0, lignes additionnées', () => {
  const summary = audienceSummary([
    row('2026-12-22', 'visite', '', null, 3),
    row('2026-12-22', 'visite', 'C25', null, 2),
    row('2026-12-20', 'visite', '', null, 4),
    row('2026-11-22', 'visite', '', null, 99), // hors période
  ], TODAY);
  assert.equal(summary.visitsByDay.length, 30);
  assert.deepEqual(summary.visitsByDay[0], { day: '2026-11-23', count: 0 });
  assert.deepEqual(summary.visitsByDay.at(-1), { day: TODAY, count: 5 });
  assert.deepEqual(summary.visitsByDay.at(-3), { day: '2026-12-20', count: 4 });
});

test('totaux sur 7 et 30 jours pour chaque type', () => {
  const summary = audienceSummary([
    row('2026-12-22', 'course', '31', '2026-12-20', 2),
    row('2026-12-16', 'course', '31', '2026-12-15', 5), // 7 jours : du 16 au 22
    row('2026-12-15', 'course', '31', '2026-12-15', 7),
  ], TODAY);
  assert.deepEqual(summary.totals.find((total) => total.kind === 'course'), { kind: 'course', last7: 7, lastPeriod: 14 });
  assert.deepEqual(summary.totals.find((total) => total.kind === 'visite'), { kind: 'visite', last7: 0, lastPeriod: 0 });
  assert.equal(summary.totals.length, 5);
});

test('lignes et journées les plus consultées : contenu seulement, classement stable', () => {
  const summary = audienceSummary([
    row('2026-12-22', 'visite', 'C25', null, 50),
    row('2026-12-22', 'ligne', 'C25', null, 3),
    row('2026-12-21', 'carte', 'C25', '2026-12-19', 1),
    row('2026-12-22', 'ligne', '115', null, 2),
    row('2026-12-22', 'journee', '115', '2026-12-19', 2),
    row('2026-12-22', 'ligne', '31', null, 4),
  ], TODAY);
  assert.deepEqual(summary.topLines.map((line) => [line.line, line.total]), [['115', 4], ['31', 4], ['C25', 4]]);
  assert.deepEqual(summary.topLines[0], { line: '115', ligne: 2, journee: 2, course: 0, carte: 0, total: 4 });
  assert.deepEqual(summary.topDates, [{ date: '2026-12-19', count: 3 }]);
});

test('classements limités à 15 lignes et 10 journées', () => {
  const rows = Array.from({ length: 20 }, (_, index) =>
    row('2026-12-22', 'course', `L${String(index).padStart(2, '0')}`, shiftDay('2026-12-01', index), index + 1));
  const summary = audienceSummary(rows, TODAY);
  assert.equal(summary.topLines.length, 15);
  assert.equal(summary.topLines[0].line, 'L19');
  assert.equal(summary.topDates.length, 10);
  assert.deepEqual(summary.topDates[0], { date: '2026-12-20', count: 20 });
});
