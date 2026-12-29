import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  delaysAt,
  delayText,
  formatLostTime,
  formatExtraTime,
  formatRunTime,
  groupSlowdowns,
  groupSlowSegments,
  hasRoundedSchedule,
  isComparable,
  isPeak,
  isPublicHoliday,
  isSchoolHoliday,
  mainDirections,
  peakHours,
  slowSegmentDates,
  quietHeadline,
  slowSegmentsHeadline,
  slowdownsHeadline,
  withMainDirections,
  worstMoment,
  type DelayRow,
  type SegmentRow,
} from './slowSegments.ts';

const base: SegmentRow = {
  direction_id: 'Grange Blanche',
  direction_ids: ['Grange Blanche'],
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
  worst_count: 0,
  worst_sec: null,
  rounded_count: 1033,
  calm_count: 229,
  calm_run_sec: 138,
  morning_run_sec: 214,
  evening_run_sec: 450,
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

test('quietHeadline : sans tronçon retenu, les arrêts en avance sont dits', () => {
  assert.equal(quietHeadline(0), 'Aucun point noir marqué.');
  assert.equal(quietHeadline(1), 'Aucun tronçon lent, mais elle passe souvent en avance à 1 arrêt.');
  assert.equal(quietHeadline(5), 'Aucun tronçon lent, mais elle passe souvent en avance à 5 arrêts.');
});

test('slowSegmentsHeadline : pire tronçon de tous les terminus, avec son moment', () => {
  const headline = (...rows: SegmentRow[]) => slowSegmentsHeadline(groupSlowSegments(rows));
  const morning = { ...base, direction_id: 'Montessuy Gutenberg', from_name: 'A', to_name: 'B', morning_sec: 300 };
  assert.equal(headline(base), 'La Villette → Rouget de Lisle, +3,6 min de 16 h à 19 h');
  assert.equal(headline(base, morning), 'A → B, +5,0 min de 7 h à 9 h');
  assert.equal(headline({ ...base, evening_count: 0, evening_sec: null }), 'La Villette → Rouget de Lisle, +1,9 min sur la journée');
  assert.equal(headline(), null);
});

test('pire moment hors pointe : tronçon retenu et nommé avec ses heures', () => {
  const midday = { ...base, mean_sec: 40, morning_sec: 20, evening_sec: 30, worst_count: 30, worst_sec: 72 };
  const groups = groupSlowSegments([midday]);
  assert.equal(slowSegmentsHeadline(groups, { from: 11, to: 14 }), 'La Villette → Rouget de Lisle, +1,2 min de 11 h à 14 h');
  assert.deepEqual(groupSlowSegments([{ ...midday, worst_count: 29 }]), []);
});

const delay = (direction_id: string | null, moment: number, start_sec: number, end_sec: number, trip_count = 60): DelayRow => (
  { direction_id, moment, start_sec, end_sec, trip_count });

test('worstMoment : pire retard médian de la ligne entière, assez mesuré', () => {
  const rows = [
    delay(null, 0, 100, 160), delay(null, 1, 130, 90), delay(null, 3, 250, 450), delay(null, 5, 240, 260),
    delay(null, 6, 200, 900, 29), delay('Jean Macé', 5, 240, 800),
  ];
  assert.deepEqual(worstMoment(rows), { from: 11, to: 14 });
  assert.deepEqual(worstMoment([delay(null, 0, 0, 200)]), { from: 0, to: 7 });
  assert.deepEqual(worstMoment([delay(null, 6, 0, 200)]), { from: 19, to: 24 });
  assert.equal(worstMoment([delay(null, 3, 0, 60)]), null);
  assert.equal(worstMoment([]), null);
  assert.equal(isPeak({ from: 16, to: 19 }), true);
  assert.equal(isPeak({ from: 11, to: 14 }), false);
});

test('peakHours : bouts de la journée', () => {
  assert.deepEqual([{ from: 0, to: 7 }, { from: 11, to: 14 }, { from: 19, to: 24 }].map(peakHours),
    ['avant 7 h', 'de 11 h à 14 h', 'après 19 h']);
});

test('delaysAt : terminus principaux assez mesurés, au moment choisi', () => {
  const rows = [
    delay(null, 3, 250, 450), delay('St-Genis', 3, 318, 528), delay('Jean Macé', 3, 196, 386), delay('Jean Macé', 5, 1, 2),
    delay('Dépôt', 3, 0, 0), delay('Oullins', 3, 0, 0, 29),
  ];
  assert.deepEqual(delaysAt(rows, { from: 11, to: 14 }, ['Jean Macé', 'St-Genis', 'Oullins']), [
    { direction_id: 'Jean Macé', start_sec: 196, end_sec: 386 },
    { direction_id: 'St-Genis', start_sec: 318, end_sec: 528 },
  ]);
  assert.deepEqual(delaysAt(rows, null, ['Jean Macé']), []);
});

test('delayText : retard diffus, déjà là au départ, ou pris sur les tronçons listés', () => {
  const at = (start_sec: number, end_sec: number) => ({ direction_id: 'St-Genis', start_sec, end_sec });
  const none = { direction_id: 'St-Genis', segments: [], empty: { kind: 'none' as const } };
  assert.equal(delayText(at(318, 528), none),
    '5,3 min de retard au départ, 8,8 min de retard à l’arrivée. Le retard s’accumule tout au long du trajet.');
  assert.equal(delayText(at(318, 528), { direction_id: 'St-Genis', segments: [] }),
    '5,3 min de retard au départ, 8,8 min de retard à l’arrivée.');
  assert.equal(delayText(at(240, 270), none),
    '4,0 min de retard au départ, 4,5 min de retard à l’arrivée. L’essentiel du retard est déjà là au départ.');
  assert.equal(delayText(at(0, 30), none), 'à l’heure au départ, 0,5 min de retard à l’arrivée.');
});

test('groupSlowdowns : au moins 45 s et 30 % de plus qu’aux heures calmes', () => {
  const rows: SegmentRow[] = [
    { ...base, from_name: 'assez long, trop peu en part', calm_run_sec: 200, morning_run_sec: 200, evening_run_sec: 250 },
    { ...base, from_name: 'forte part, trop court', calm_run_sec: 58, morning_run_sec: 59, evening_run_sec: 93 },
    { ...base, from_name: 'Tissot', calm_run_sec: 100, morning_run_sec: 164, evening_run_sec: 156 },
    { ...base, from_name: 'heures calmes trop rares', calm_count: 19 },
    { ...base, from_name: 'soir trop rare', evening_count: 29, morning_run_sec: 140 },
    base,
  ];
  const [group] = groupSlowdowns(rows);
  assert.deepEqual(group.segments.map((segment) => segment.from_name), ['La Villette', 'Tissot']);
  assert.equal(slowdownsHeadline([group]), 'La Villette → Rouget de Lisle, 7 min 30 s de 16 h à 19 h au lieu de 2 min 20 s');
  assert.equal(slowdownsHeadline(groupSlowdowns([rows[2]])), 'Tissot → Rouget de Lisle, 2 min 40 s de 7 h à 9 h au lieu de 1 min 40 s');
  assert.equal(slowdownsHeadline([]), null);
});

test('mainDirections : au moins 10 % des courses mesurées', () => {
  assert.deepEqual(mainDirections([
    { direction_id: 'Grange Blanche', trip_count: 1000 },
    { direction_id: 'Montessuy Gutenberg', trip_count: 980 },
    { direction_id: 'Croix-Rousse', trip_count: 60 },
  ]), ['Grange Blanche', 'Montessuy Gutenberg']);
  assert.deepEqual(mainDirections([]), []);
});

test('withMainDirections : terminus sans tronçon retenu, avec la raison', () => {
  const common = { ...base, direction_ids: ['Grange Blanche', 'Part-Dieu'] };
  const steady = {
    ...base, direction_id: 'Montessuy', direction_ids: ['Montessuy'], from_stop_id: '8', to_stop_id: '9', evening_run_sec: 140, morning_run_sec: 140,
  };
  const rare = { ...steady, direction_id: 'Cuire', direction_ids: ['Cuire'], from_stop_id: '10', calm_count: 3 };
  const rows = [common, steady, rare];
  const groups = withMainDirections(
    groupSlowdowns(rows), ['Grange Blanche', 'Montessuy', 'Part-Dieu', 'Cuire'], rows, isComparable,
  );
  assert.deepEqual(groups.map((group) => [group.direction_id, group.segments.length, group.empty]), [
    ['Cuire', 0, { kind: 'insufficient' }],
    ['Grange Blanche', 1, undefined],
    ['Montessuy', 0, { kind: 'none' }],
    ['Part-Dieu', 0, { kind: 'shared', direction_id: 'Grange Blanche' }],
  ]);
});

test('hasRoundedSchedule : bus à la minute, tram à la seconde', () => {
  assert.equal(hasRoundedSchedule([base]), true);
  assert.equal(hasRoundedSchedule([{ ...base, rounded_count: 31 }]), false);
  assert.equal(hasRoundedSchedule([]), false);
});

test('formatRunTime', () => {
  assert.deepEqual([450, 138, 118, 52, null].map(formatRunTime), ['7 min 30 s', '2 min 20 s', '2 min', '50 s', '—']);
});

test('formatExtraTime : écart entre les temps affichés, arrondis à 10 s', () => {
  assert.equal(formatExtraTime(170, 230), '+1 min');
  assert.equal(formatExtraTime(138, 450), '+5 min 10 s');
  assert.equal(formatExtraTime(64, 116), '+1 min');
});

test('formatLostTime', () => {
  assert.equal(formatLostTime(111), '+1,9 min');
  assert.equal(formatLostTime(-24), '−0,4 min');
  assert.equal(formatLostTime(-1), '0,0 min');
  assert.equal(formatLostTime(null), '—');
});
