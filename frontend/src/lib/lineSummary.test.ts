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
  directions: [
    { directionId: 'Grange Blanche', plannedTrips: 700, route: { stopCount: 29, scheduledSec: 2820, measuredSec: 3010, measuredTrips: 300 } },
    { directionId: 'Montessuy Gutenberg', plannedTrips: 690, route: { stopCount: 28, scheduledSec: 2700, measuredSec: 2890, measuredTrips: 280 } },
    { directionId: 'Gare Part-Dieu', plannedTrips: 60, route: null },
  ],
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
  assert.equal(summaryPeriod({ ...base, firstDate: '2026-12-15' }), 'le 15 décembre 2026');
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
    'La ligne C13 relie Grange Blanche et Montessuy Gutenberg. Un trajet dessert 28 à 29 arrêts et dure '
      + '48 à 50 min en réalité, pour 45 à 47 min prévues. Elle compte 207 courses par jour en moyenne, '
      + 'dont certaines vers Gare Part-Dieu.',
    'Sur les 7 dernières journées calculées (du 9 au 15 décembre 2026), 87 % des arrivées sont à l’heure, '
      + 'à 5 min près ; en médiane, 1,2 min de retard.',
    'Ligne suivie par GPS : 1 200 arrivées connues pour 1 450 courses prévues, dont 80 % mesurées par GPS et les autres estimées.',
  ]);
});

test('lineSummarySentences : trop peu de trajets mesurés, horaire seul ; mode de transport', () => {
  const directions = base.directions.slice(0, 2).map((direction) => ({
    ...direction, route: { stopCount: 29, scheduledSec: 2820, measuredSec: 3010, measuredTrips: 19 },
  }));
  const [line, , tracking] = lineSummarySentences({ ...base, lineId: 'T1', gpsArrivalTrips: 0, directions });
  assert.match(line, /^La ligne de tramway T1 relie .* Un trajet dessert 29 arrêts et dure 47 min d’après l’horaire\./);
  assert.match(tracking, /^Pas de suivi GPS sur cette période : /);
});

test('lineSummarySentences : trajet connu dans un seul sens, ni arrêts ni durée', () => {
  const directions = [base.directions[0], { ...base.directions[1], route: null }];
  assert.doesNotMatch(lineSummarySentences({ ...base, directions })[0], /arrêts/);
});

test('lineSummarySentences : sans arrivées ni terminus', () => {
  assert.deepEqual(lineSummarySentences({
    ...base, dayCount: 1, firstDate: '2026-12-15', arrivalTrips: 0, onTimeTrips: 0,
    gpsArrivalTrips: 0, medianEndDelaySec: null, directions: [],
  }), [
    'La ligne C13 compte 1 450 courses par jour en moyenne.',
    'Sur la dernière journée calculée (le 15 décembre 2026), trop peu d’arrivées sont connues pour donner une ponctualité.',
  ]);
});

test('summaryDescription', () => {
  assert.equal(summaryDescription(base), '87 % des arrivées à ±5 min sur les 7 dernières journées.');
  assert.equal(summaryDescription({ ...base, arrivalTrips: 5 }), null);
});
