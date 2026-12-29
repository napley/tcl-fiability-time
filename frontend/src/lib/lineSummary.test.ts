import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  formatMedianDelay,
  frenchDate,
  lineCard,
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
  early: { passages: 0, earlyPassages: 0 },
  directions: [
    { directionId: 'Grange Blanche', plannedTrips: 700, arrivalTrips: 590, route: { stopCount: 29, scheduledSec: 2820, measuredSec: 3010, measuredTrips: 300 } },
    { directionId: 'Montessuy Gutenberg', plannedTrips: 690, arrivalTrips: 580, route: { stopCount: 28, scheduledSec: 2700, measuredSec: 2890, measuredTrips: 280 } },
    { directionId: 'Gare Part-Dieu', plannedTrips: 60, arrivalTrips: 30, route: null },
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

test('lineCard : accroche, chiffres clés et précisions', () => {
  assert.deepEqual(lineCard(base), {
    lineId: 'C13',
    lead: 'La ligne C13 relie Grange Blanche et Montessuy Gutenberg, et arrive le plus souvent à l’heure.',
    figures: [
      { value: '87 %', label: 'des arrivées à l’heure', detail: 'à 5 min près, 1,2 min de retard en médiane', tone: 'orange' },
      { value: '45 à 47 min', label: 'de trajet prévu', detail: '48 à 50 min via GPS, hors abords des terminus' },
      { value: '28 à 29', label: 'arrêts par trajet' },
      { value: '207', label: 'courses par jour', detail: 'en moyenne' },
      { value: '80 %', label: 'des arrivées mesurées par GPS', detail: 'les autres sont estimées' },
    ],
    note: 'Sur les 7 dernières journées calculées, du 9 au 15 décembre 2026 : 1 200 arrivées connues pour '
      + '1 450 courses prévues. Autres terminus de certaines courses : Gare Part-Dieu.',
  });
});

test('lineCard : accroche selon la ponctualité et le mode', () => {
  const lead = (lineId: string, onTimeTrips: number) => lineCard({ ...base, lineId, onTimeTrips }).lead;
  assert.match(lead('88', 1104), /^Le bus 88 relie .*, et arrive presque toujours à l’heure\.$/);
  assert.match(lead('T1', 888), /^Le tramway T1 relie .*, mais n’arrive pas toujours à l’heure\.$/);
  assert.match(lead('T1', 400), /, mais arrive rarement à l’heure\.$/);
});

test('lineCard : trop peu de trajets mesurés, durée prévue seule ; un sens inconnu, ni durée ni arrêts', () => {
  const route = { stopCount: 29, scheduledSec: 2820, measuredSec: 3010, measuredTrips: 19 };
  const [a, b] = base.directions;
  const figures = (directions: typeof base.directions) => lineCard({ ...base, directions }).figures;
  assert.deepEqual(figures([{ ...a, route }, { ...b, route }])[1], { value: '47 min', label: 'de trajet prévu', detail: undefined });
  assert.equal(figures([a, { ...b, route: null }]).some(({ label }) => /trajet/.test(label)), false);
});

test('lineCard : sans arrivées ni terminus', () => {
  assert.deepEqual(lineCard({
    ...base, dayCount: 1, firstDate: '2026-12-15', arrivalTrips: 0, onTimeTrips: 0,
    gpsArrivalTrips: 0, medianEndDelaySec: null, directions: [],
  }), {
    lineId: 'C13',
    lead: 'La ligne C13.',
    figures: [{ value: '1 450', label: 'courses par jour', detail: 'en moyenne' }],
    note: 'Sur la dernière journée calculée, le 15 décembre 2026 : trop peu d’arrivées connues pour donner une ponctualité.',
  });
});

test('summaryDescription', () => {
  assert.equal(summaryDescription(base), '87 % des arrivées à l’heure, à 5 min près, sur les 7 dernières journées.');
  assert.equal(summaryDescription({ ...base, arrivalTrips: 5 }), null);
});

test('lineCard : terminus aux arrivées presque inconnues, comme Debourg sur le T6', () => {
  const [a, b, partial] = base.directions;
  const card = (first: number, second: number) => (
    lineCard({ ...base, directions: [{ ...a, arrivalTrips: first }, { ...b, arrivalTrips: second }, partial] }));
  assert.equal(card(77, 680).caution,
    'Ponctualité connue surtout vers Montessuy Gutenberg : vers Grange Blanche, seulement 11 % des arrivées sont connues.');
  assert.match(card(0, 680).caution ?? '', / : vers Grange Blanche, presque aucune arrivée n’est connue\.$/);
  // Tous les terminus bien suivis, ou aucun : pas de déséquilibre à signaler.
  assert.equal(card(350, 680).caution, undefined);
  assert.equal(card(100, 100).caution, undefined);
  assert.match(summaryDescription({ ...base, directions: [{ ...a, arrivalTrips: 77 }, b] }) ?? '', /^87 % des arrivées connues à l’heure/);
});

test('lineCard : passages en avance, signalés dès 5 %', () => {
  const card = (earlyPassages: number) => lineCard({ ...base, early: { passages: 1000, earlyPassages } });
  assert.deepEqual(card(90).figures[1], {
    value: '9 %', label: 'des passages en avance aux arrêts',
    detail: 'de plus d’1 min', tone: 'orange',
  });
  assert.match(card(90).lead, / Attention, environ un passage sur 11 est en avance\.$/);
  assert.equal(card(20).lead, lineCard(base).lead);
  assert.equal(card(20).figures[1].tone, 'vert');
});
