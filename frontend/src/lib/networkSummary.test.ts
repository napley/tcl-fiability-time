import assert from 'node:assert/strict';
import { test } from 'node:test';
import { networkCard, rankEarlyLines, rankLines, type NetworkData } from './networkSummary.ts';

const line = (lineId: string, onTimeTrips: number, arrivalTrips = 200, plannedTrips = 220) => ({
  lineId, plannedTrips, arrivalTrips, onTimeTrips, lateTrips: arrivalTrips - onTimeTrips, gpsArrivalTrips: arrivalTrips / 2,
});
const data: NetworkData = {
  medianEndDelaySec: 66,
  days: [
    { date: '2026-12-18', plannedTrips: 11000, arrivalTrips: 10000, onTimeTrips: 9200, lateTrips: 0, gpsArrivalTrips: 8000 },
    { date: '2026-12-21', plannedTrips: 10000, arrivalTrips: 9000, onTimeTrips: 7000, lateTrips: 0, gpsArrivalTrips: 7000 },
    { date: '2026-12-22', plannedTrips: 9000, arrivalTrips: 10, onTimeTrips: 10, lateTrips: 0, gpsArrivalTrips: 0 },
  ],
  lines: [line('88', 184), line('T4', 180), line('C3', 120), line('52', 116)],
  early: [],
};

test('rankLines : trop peu d’arrivées ou de courses suivies écartées, jamais dans les deux listes', () => {
  const { best, worst } = rankLines([...data.lines, line('27', 99, 99), line('37', 200, 200, 500)]);
  assert.deepEqual(best.map(({ name, percent }) => [name, percent]), [['Bus 88', 92], ['Tram T4', 90]]);
  assert.deepEqual(worst.map(({ name, percent }) => [name, percent]), [['Bus 52', 58], ['Ligne C3', 60]]);
  assert.deepEqual([best[0].status, worst[0].status, best[0].gpsPercent], ['vert', 'rouge', 50]);
  assert.deepEqual(rankLines([line('88', 184)]), { best: [], worst: [] });
});

test('networkCard : total, journées et vacances scolaires', () => {
  const card = networkCard(data);
  assert.ok(card);
  assert.equal(card.lead, 'Plus de 8 arrivées sur 10 sont à l’heure.');
  assert.deepEqual(card.figures[0], {
    value: '85 %', label: 'des arrivées à l’heure', detail: 'à 5 min près, 1,1 min de retard en médiane', tone: 'orange',
  });
  assert.deepEqual(card.figures[1], { value: '19 010', label: 'arrivées connues', detail: 'pour 30 000 courses prévues' });
  assert.deepEqual(card.days.map(({ label, percent, status }) => [label, percent, status]), [
    ['ven. 18/12', 92, 'vert'], ['lun. 21/12', 78, 'orange'], ['mar. 22/12', null, 'indisponible'],
  ]);
  assert.match(card.note, /^Journées calculées du 18 au 22 décembre 2026, dont 2 de vacances scolaires\. /);
});

test('networkCard : accroche exacte, et rien sans données', () => {
  const day = { ...data.days[0], arrivalTrips: 1000, gpsArrivalTrips: 0 };
  const lead = (onTimeTrips: number) => networkCard({ ...data, days: [{ ...day, onTimeTrips }] })?.lead;
  assert.equal(lead(800), '8 arrivées sur 10 sont à l’heure.');
  assert.equal(lead(1000), 'Presque toutes les arrivées sont à l’heure.');
  assert.equal(networkCard({ medianEndDelaySec: null, days: [], lines: [], early: [] }), null);
});

test('rankLines : lignes peu ponctuelles surtout en avance ou en retard', () => {
  const early = { ...line('217', 120), lateTrips: 5 };
  const { best, worst } = rankLines([line('88', 200), line('T4', 190), early, line('36', 116)]);
  assert.deepEqual(worst.map(({ lineId, cause }) => [lineId, cause]), [['36', 'surtout en retard'], ['217', 'surtout en avance']]);
  assert.equal(best[0].cause, null);
});

test('rankEarlyLines : dès 5 % des passages, avec assez de mesures', () => {
  const passages = (lineId: string, earlyPassages: number, total = 1000) => ({ lineId, passages: total, earlyPassages });
  assert.deepEqual(rankEarlyLines([passages('52', 70), passages('88', 49), passages('237', 120), passages('220', 100, 200)]), [
    { lineId: '237', name: 'Bus 237', percent: 12, status: 'rouge' },
    { lineId: '52', name: 'Bus 52', percent: 7, status: 'orange' },
  ]);
});
