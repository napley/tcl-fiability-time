import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  formatLostTime,
  groupSlowSegments,
  isPublicHoliday,
  isSchoolHoliday,
  slowSegmentDates,
  slowSegmentsHeadline,
  type SegmentRow,
} from './slowSegments.ts';

const base: SegmentRow = {
  direction_id: 'Grange Blanche',
  from_stop_id: '1',
  to_stop_id: '2',
  from_name: 'La Villette',
  to_name: 'Rouget de Lisle',
  trip_count: 1033,
  mean_sec: 111,
  morning_count: 120,
  morning_sec: 90,
  evening_count: 200,
  evening_sec: 217,
};

test('slowSegmentDates : du lundi au vendredi, sans Noël ni journée d’avant le 09/12/2026', () => {
  assert.deepEqual(slowSegmentDates('2026-12-27'), [
    '2026-12-09', '2026-12-10', '2026-12-11',
    '2026-12-14', '2026-12-15', '2026-12-16', '2026-12-17', '2026-12-18',
    '2026-12-21', '2026-12-22', '2026-12-23', '2026-12-24',
  ]);
  const march = slowSegmentDates('2027-03-14');
  assert.equal(march.length, 20);
  assert.equal(march[0], '2027-02-15');
  assert.equal(march.at(-1), '2027-03-12');
});

test('isPublicHoliday : dates fixes et fêtes mobiles', () => {
  // Pâques : 28/03/2027 et 16/04/2028.
  for (const date of ['2026-12-25', '2027-01-01', '2027-03-29', '2027-05-06', '2027-05-17', '2028-04-17']) {
    assert.equal(isPublicHoliday(date), true, date);
  }
  assert.equal(isPublicHoliday('2026-12-24'), false);
  assert.equal(isPublicHoliday('2027-03-30'), false);
});

test('isSchoolHoliday : bornes des vacances de Noël', () => {
  assert.equal(isSchoolHoliday('2026-12-18'), false);
  assert.equal(isSchoolHoliday('2026-12-21'), true);
  assert.equal(isSchoolHoliday('2027-01-04'), false);
});

test('groupSlowSegments : seuil d’une minute, dépassé sur la journée ou à une heure de pointe', () => {
  const rows: SegmentRow[] = [
    { ...base, from_name: 'bruit', mean_sec: 60, morning_sec: 60, evening_sec: 60 },
    { ...base, from_name: 'soir', mean_sec: 46, morning_sec: 20, evening_sec: 75 },
    { ...base, from_name: 'soir, trop peu de passages', mean_sec: 46, morning_sec: 20, evening_sec: 300, evening_count: 29 },
    { ...base, from_name: 'trop peu de passages', trip_count: 29 },
    base,
  ];
  const groups = groupSlowSegments(rows);
  assert.equal(groups.length, 1);
  assert.deepEqual(groups[0].segments.map((segment) => segment.from_name), ['La Villette', 'soir']);
});

test('groupSlowSegments : moyenne de pointe masquée sous 30 passages, 5 tronçons par terminus', () => {
  const [group] = groupSlowSegments([{ ...base, morning_count: 12 }]);
  assert.equal(group.segments[0].morning_sec, null);
  assert.equal(group.segments[0].evening_sec, 217);

  const many = Array.from({ length: 8 }, (_, index) => ({ ...base, mean_sec: 220 + index }));
  const groups = groupSlowSegments([...many, { ...base, direction_id: 'Montessuy Gutenberg' }]);
  assert.deepEqual(groups.map((item) => [item.direction_id, item.segments.length]), [
    ['Grange Blanche', 5], ['Montessuy Gutenberg', 1],
  ]);
  assert.equal(groups[0].segments[0].mean_sec, 227);
});

test('slowSegmentsHeadline : pire tronçon de tous les terminus, avec son moment', () => {
  const headline = (...rows: SegmentRow[]) => slowSegmentsHeadline(groupSlowSegments(rows));
  const morning = { ...base, direction_id: 'Montessuy Gutenberg', from_name: 'A', to_name: 'B', morning_sec: 300 };
  assert.equal(headline(base), 'La Villette → Rouget de Lisle, +3,6 min de 16 h à 19 h');
  assert.equal(headline(base, morning), 'A → B, +5,0 min de 7 h à 9 h');
  assert.equal(headline({ ...base, evening_count: 0, evening_sec: null }), 'La Villette → Rouget de Lisle, +1,9 min sur la journée');
  assert.equal(headline(), null);
});

test('formatLostTime', () => {
  assert.equal(formatLostTime(111), '+1,9 min');
  assert.equal(formatLostTime(-24), '−0,4 min');
  assert.equal(formatLostTime(-1), '0,0 min');
  assert.equal(formatLostTime(null), '—');
});
