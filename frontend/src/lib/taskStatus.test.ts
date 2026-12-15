import assert from 'node:assert/strict';
import { test } from 'node:test';
import { describeTask, formatAge, type TaskId, type TaskRun } from './taskStatus.ts';

// Heures données en heure de Paris ; décembre = UTC+1.
const paris = (day: string, time: string) => new Date(`2026-12-${day}T${time}:00+01:00`);

const run = (task: TaskId, success: Date | null, extra: Partial<TaskRun> = {}): TaskRun => ({
  task,
  last_success_at: success ? success.toISOString() : null,
  last_attempt_at: success ? success.toISOString() : null,
  last_attempt_ok: success ? true : null,
  ...extra,
});

const ago = (now: Date, seconds: number) => new Date(now.getTime() - seconds * 1000);

test('collecte des annonces : réussie il y a 5 min', () => {
  const now = paris('14', '10:00');
  assert.deepEqual(describeTask('collect', run('collect', ago(now, 300)), now), {
    state: 'ok',
    next: 'en continu, toutes les 2 min',
  });
});

test('collecte des annonces : en retard puis interrompue', () => {
  const now = paris('14', '10:00');
  assert.equal(describeTask('collect', run('collect', ago(now, 11 * 60)), now).state, 'late');
  assert.equal(describeTask('collect', run('collect', ago(now, 31 * 60)), now).state, 'stopped');
});

test('positions des véhicules : en retard après 5 min', () => {
  const now = paris('14', '10:00');
  assert.deepEqual(describeTask('collect-vehicles', run('collect-vehicles', ago(now, 6 * 60)), now), {
    state: 'late',
    next: 'en continu, toutes les 30 s',
  });
});

test('tâche sans enregistrement : inconnue', () => {
  assert.equal(describeTask('collect', undefined, paris('14', '10:00')).state, 'unknown');
  assert.equal(describeTask('aggregate', undefined, paris('14', '10:00')).state, 'unknown');
});

test('calcul réussi aujourd’hui à 05h38, il est 09h00', () => {
  assert.deepEqual(describeTask('aggregate', run('aggregate', paris('14', '05:38')), paris('14', '09:00')), {
    state: 'ok',
    next: 'demain à 05h30',
  });
});

test('calcul en échec à 05h31, il est 09h00', () => {
  const failed = run('aggregate', paris('13', '05:38'), {
    last_attempt_at: paris('14', '05:31').toISOString(),
    last_attempt_ok: false,
  });
  assert.deepEqual(describeTask('aggregate', failed, paris('14', '09:00')), {
    state: 'failed',
    next: 'nouvel essai à 12h00',
  });
});

test('calcul en échec à 12h02, il est 13h00', () => {
  const failed = run('aggregate', paris('13', '05:38'), {
    last_attempt_at: paris('14', '12:02').toISOString(),
    last_attempt_ok: false,
  });
  assert.equal(describeTask('aggregate', failed, paris('14', '13:00')).next, 'prochain essai demain à 05h30');
});

test('dernière réussite hier 05h38, il est 04h00', () => {
  assert.equal(
    describeTask('aggregate', run('aggregate', paris('13', '05:38')), paris('14', '04:00')).next,
    'aujourd’hui à 05h30',
  );
});

test('réussite de plus de 30 h sans échec enregistré : en retard', () => {
  const now = paris('14', '13:00');
  assert.equal(describeTask('aggregate', run('aggregate', paris('12', '05:38')), now).state, 'late');
});

test('tentative sans résultat : en cours puis en échec après 6 h', () => {
  const now = paris('14', '20:00');
  const open = (hours: number) =>
    run('aggregate', paris('14', '05:38'), {
      last_attempt_at: ago(now, hours * 3600).toISOString(),
      last_attempt_ok: null,
    });
  assert.equal(describeTask('aggregate', open(1), now).state, 'running');
  assert.equal(describeTask('aggregate', open(7), now).state, 'failed');
});

test('passage de minuit en heure de Paris', () => {
  const success = run('aggregate', paris('14', '05:38'));
  assert.equal(describeTask('aggregate', success, paris('14', '23:50')).next, 'demain à 05h30');
  assert.equal(describeTask('aggregate', success, paris('15', '00:10')).next, 'aujourd’hui à 05h30');
});

test('formatAge', () => {
  assert.equal(formatAge(40), 'il y a 40 s');
  assert.equal(formatAge(180), 'il y a 3 min');
  assert.equal(formatAge(7500), 'il y a 2 h 05');
  assert.equal(formatAge(172800), 'il y a 2 jours');
});
