import assert from 'node:assert/strict';
import { test } from 'node:test';
import { earlyShare, earlyStatus, formatAdvance, formatEarlyShare, groupEarlyStops } from './earlyPassages.ts';

test('earlyShare : assez de passages mesurés', () => {
  assert.equal(earlyShare({ passages: 1000, earlyPassages: 90 }), 0.09);
  assert.equal(earlyShare({ passages: 299, earlyPassages: 90 }), null);
});

test('part et avance affichées', () => {
  assert.deepEqual([0, 0.004, 0.09].map(formatEarlyShare), ['0 %', '< 1 %', '9 %']);
  assert.deepEqual([0.049, 0.05, 0.1].map(earlyStatus), ['vert', 'orange', 'rouge']);
  assert.equal(formatAdvance(-168), '2,8 min');
  assert.equal(formatAdvance(-120), '2,0 min');
});

test('groupEarlyStops : arrêts souvent en avance, les plus touchés d’abord', () => {
  const row = (stop_id: string, passages: number, early_passages: number, direction_id = 'Charmilles') => (
    { direction_id, stop_id, stop_name: `Arrêt ${stop_id}`, passages, early_passages, delay_sec: early_passages ? -200 : null });
  const groups = groupEarlyStops([
    row('a', 100, 20), row('b', 100, 60), row('c', 100, 9), row('d', 29, 29), row('e', 40, 0), row('f', 50, 5, 'Tarare'),
  ]);
  assert.deepEqual(groups.map(({ direction_id, stops }) => [direction_id, stops.map(({ stop_id, share }) => [stop_id, share])]), [
    ['Charmilles', [['b', 0.6], ['a', 0.2]]],
    ['Tarare', [['f', 0.1]]],
  ]);
  assert.equal(groupEarlyStops(Array.from({ length: 8 }, (_, index) => row(String(index), 40, 20)))[0].stops.length, 5);
});
