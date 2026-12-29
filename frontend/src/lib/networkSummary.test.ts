import assert from 'node:assert/strict';
import { test } from 'node:test';
import { kindSlug, NETWORK_KINDS, networkCard, networkViews, parseKind, rankEarlyLines, rankLines, type NetworkData, type NetworkRow } from './networkSummary.ts';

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
  previousDays: [],
  lines: [line('88', 184), line('T4', 180), line('C3', 120), line('52', 116)],
  early: [],
};

test('rankLines : trop peu d’arrivées ou de courses suivies écartées, jamais dans les deux listes', () => {
  const { best, worst } = rankLines([...data.lines, line('27', 99, 99), line('37', 200, 200, 500)], 2);
  assert.deepEqual(best.map(({ name, percent }) => [name, percent]), [['Bus 88', 92], ['Tram T4', 90]]);
  assert.deepEqual(worst.map(({ name, percent }) => [name, percent]), [['Bus 52', 58], ['Ligne C3', 60]]);
  assert.deepEqual([best[0].status, worst[0].status, best[0].gpsPercent], ['vert', 'rouge', 50]);
});

test('rankLines : ligne aux arrivées surtout estimées écartée, comme la 230 absente du flux GPS', () => {
  const estimated = { ...line('230', 198), gpsArrivalTrips: 0 };
  const mostly = { ...line('115', 196), gpsArrivalTrips: 99 };
  const { best, worst } = rankLines([...data.lines, estimated, mostly], 2);
  assert.deepEqual([...best, ...worst].map(({ lineId }) => lineId), ['88', 'T4', '52', 'C3']);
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
  assert.equal(networkCard({ medianEndDelaySec: null, days: [], previousDays: [], lines: [], early: [] }), null);
});

test('rankLines : lignes peu ponctuelles surtout en avance ou en retard', () => {
  const early = { ...line('217', 120), lateTrips: 5 };
  const { best, worst } = rankLines([line('88', 200), line('T4', 190), early, line('36', 116)], 2);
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

test('rankLines : trop peu de lignes pour deux listes, une seule du plus au moins ponctuel', () => {
  const { best, worst, all } = rankLines([line('T2', 150), line('T1', 190), line('T4', 170)]);
  assert.deepEqual([best, worst], [[], []]);
  assert.deepEqual(all.map(({ name }) => name), ['Tram T1', 'Tram T4', 'Tram T2']);
});

// Du 15 au 28 décembre 2026 : sept jours, puis les sept suivants, tous en vacances.
const dates = Array.from({ length: 14 }, (_, index) => `2026-12-${15 + index}`);
const row = (lineId: string, date: string, onTimeTrips: number, gpsArrivalTrips = 90): NetworkRow => ({
  lineId, date, plannedTrips: 110, arrivalTrips: 100, onTimeTrips, lateTrips: 100 - onTimeTrips, gpsArrivalTrips,
});
const weeks = (lineId: string, before: number, after: number, gpsBefore?: number) => (
  dates.map((date, index) => (index < 7 ? row(lineId, date, before, gpsBefore) : row(lineId, date, after))));

test('networkViews : un bloc par famille, comparé à la semaine précédente', () => {
  const views = networkViews([...weeks('T1', 90, 96), ...weeks('C3', 80, 70), ...weeks('88', 85, 85)], new Map([['trams', 30]]), []);
  assert.deepEqual(views.map(({ kind, card }) => [kind, card.figures[0].value, card.figures[0].trend]), [
    ['all', '84 %', '−1 point par rapport aux 7 jours précédents'],
    ['trams', '96 %', '+6 points par rapport aux 7 jours précédents'],
    ['c-lines', '70 %', '−10 points par rapport aux 7 jours précédents'],
    ['others', '85 %', 'stable par rapport aux 7 jours précédents'],
  ]);
  const { card } = views[1];
  assert.equal(card.figures[0].detail, 'à 5 min près, 0,5 min de retard en médiane');
  assert.deepEqual(card.days.map(({ date, percent, previousPercent }) => [date, percent, previousPercent])[0], ['2026-12-22', 96, 90]);
  assert.equal(card.days.length, 7);
  assert.equal(card.caution,
    'Comparaison à lire avec prudence : 7 jours de vacances scolaires, contre 2 sur les 7 jours précédents.');
});

test('networkViews : pas de comparaison si un jour manque ou si la mesure a changé', () => {
  const trend = (rows: NetworkRow[]) => {
    const [{ card }] = networkViews(rows, new Map(), []);
    return [card.figures[0].trend, card.caution, card.days[0].previousPercent];
  };
  const none = [undefined, null, null];
  assert.deepEqual(trend(weeks('T1', 90, 96).filter(({ date }) => date !== '2026-12-17')), none);
  assert.deepEqual(trend(weeks('T1', 90, 96, 50)), none);
  assert.deepEqual(trend(weeks('T1', 90, 96).slice(7)), none);
  // Lignes jamais suivies (métro) : ni bloc, ni courses prévues en plus.
  const metro = weeks('A', 0, 0).map((item) => ({ ...item, arrivalTrips: 0, onTimeTrips: 0, lateTrips: 0, gpsArrivalTrips: 0 }));
  const [{ card }] = networkViews([...weeks('T1', 90, 96), ...metro], new Map(), []);
  assert.equal(card.figures[1].detail, 'pour 770 courses prévues');
  assert.deepEqual(networkViews([], new Map(), []), []);
});

test('parseKind : famille de l’adresse, toutes les lignes si absente ou inconnue', () => {
  assert.equal(parseKind('trams'), 'trams');
  assert.equal(parseKind('lignes-c'), 'c-lines');
  assert.equal(parseKind(['autres', 'trams']), 'others');
  assert.deepEqual([undefined, '', 'metro', 'all'].map(parseKind), ['all', 'all', 'all', 'all']);
  for (const { id } of NETWORK_KINDS) assert.equal(parseKind(kindSlug(id)), id);
});
