import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  formatMedianDelay,
  frenchDate,
  lineSummarySentences,
  onTimeShare,
  summaryDescription,
  summaryPeriod,
  type LineSummaryData,
} from './lineSummary.ts';

const base: LineSummaryData = {
  lineId: 'C13',
  firstDate: '2026-12-09',
  lastDate: '2026-12-15',
  dayCount: 7,
  plannedTrips: 1450,
  arrivalTrips: 1200,
  onTimeTrips: 1044,
  gpsArrivalTrips: 960,
  medianEndDelaySec: 72,
  directions: ['Grange Blanche', 'Montessuy Gutenberg'],
};

test('frenchDate', () => {
  assert.equal(frenchDate('2026-12-01'), '1er décembre 2026');
  assert.equal(frenchDate('2026-12-15'), '15 décembre 2026');
});

test('summaryPeriod : même mois, mois différents, années différentes, un jour', () => {
  assert.equal(summaryPeriod(base), 'du 9 au 15 décembre 2026');
  assert.equal(summaryPeriod({ ...base, firstDate: '2026-11-28' }), 'du 28 novembre au 15 décembre 2026');
  assert.equal(
    summaryPeriod({ ...base, firstDate: '2026-12-28', lastDate: '2027-01-03' }),
    'du 28 décembre 2026 au 3 janvier 2027',
  );
  assert.equal(summaryPeriod({ ...base, firstDate: '2026-12-15', dayCount: 1 }), 'le 15 décembre 2026');
});

test('formatMedianDelay', () => {
  assert.equal(formatMedianDelay(72), '1,2 min de retard');
  assert.equal(formatMedianDelay(-90), '1,5 min d’avance');
  assert.equal(formatMedianDelay(2), 'à l’heure');
});

test('onTimeShare : seuil minimal d’arrivées', () => {
  assert.equal(onTimeShare(base), 0.87);
  assert.equal(onTimeShare({ ...base, arrivalTrips: 19, onTimeTrips: 19 }), null);
});

test('lineSummarySentences : ligne suivie', () => {
  assert.deepEqual(lineSummarySentences(base), [
    'Sur les 7 dernières journées calculées (du 9 au 15 décembre 2026) : 1 450 courses prévues, 1 200 avec une arrivée mesurée ou estimée.',
    '87 % des arrivées à ±5 min de l’horaire prévu, 1,2 min de retard en médiane ; 80 % de ces arrivées mesurées par GPS.',
    'Terminus : Grange Blanche, Montessuy Gutenberg.',
  ]);
});

test('lineSummarySentences : sans arrivées ni GPS ni terminus', () => {
  const sentences = lineSummarySentences({
    ...base, dayCount: 1, firstDate: '2026-12-15', arrivalTrips: 0, onTimeTrips: 0,
    gpsArrivalTrips: 0, medianEndDelaySec: null, directions: [],
  });
  assert.equal(sentences.length, 2);
  assert.equal(
    sentences[0],
    'Sur la dernière journée calculée (le 15 décembre 2026) : 1 450 courses prévues, 0 avec une arrivée mesurée ou estimée.',
  );
  assert.equal(sentences[1], 'Trop peu d’arrivées connues pour donner une ponctualité.');
});

test('summaryDescription', () => {
  assert.equal(summaryDescription(base), '87 % des arrivées à ±5 min sur les 7 dernières journées.');
  assert.equal(summaryDescription({ ...base, arrivalTrips: 5 }), null);
});
