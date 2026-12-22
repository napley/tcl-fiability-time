import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  audienceSignal,
  createRateLimiter,
  parisDay,
  parseAudienceSignal,
  sendAudienceSignal,
  shouldSendAudience,
} from './audience.ts';

const TODAY = '2026-12-22';

test('visite : ligne facultative, aucune journée gardée', () => {
  assert.deepEqual(parseAudienceSignal({ kind: 'visite' }, TODAY), { kind: 'visite', line: '', date: null });
  assert.deepEqual(parseAudienceSignal({ kind: 'visite', line: 'C25', date: '2026-12-20' }, TODAY),
    { kind: 'visite', line: 'C25', date: null });
});

test('ligne : identifiant obligatoire', () => {
  assert.deepEqual(parseAudienceSignal({ kind: 'ligne', line: 'JD858' }, TODAY), { kind: 'ligne', line: 'JD858', date: null });
  assert.equal(parseAudienceSignal({ kind: 'ligne' }, TODAY), null);
  assert.equal(parseAudienceSignal({ kind: 'ligne', line: '  ' }, TODAY), null);
});

test('journée, course, carte : ligne et journée consultée obligatoires', () => {
  for (const kind of ['journee', 'course', 'carte']) {
    assert.deepEqual(parseAudienceSignal({ kind, line: '115', date: '2026-12-09' }, TODAY), { kind, line: '115', date: '2026-12-09' });
    assert.equal(parseAudienceSignal({ kind, line: '115' }, TODAY), null);
    assert.equal(parseAudienceSignal({ kind, date: '2026-12-09' }, TODAY), null);
  }
});

test('journée consultée : format, calendrier et bornes', () => {
  const signal = (date: unknown) => parseAudienceSignal({ kind: 'course', line: '31', date }, TODAY);
  assert.equal(signal('2026-12-23'), null); // future
  assert.equal(signal('2026-11-30'), null); // avant les données
  assert.equal(signal('2026-02-30'), null);
  assert.equal(signal('2026-12-9'), null);
  assert.equal(signal('2026-12-03T00:00:00.000Z'), null);
  assert.equal(signal(20261209), null);
  assert.notEqual(signal('2026-12-01'), null);
  assert.notEqual(signal(TODAY), null);
});

test('signal refusé : type inconnu, ligne mal formée ou trop longue, corps non objet', () => {
  assert.equal(parseAudienceSignal({ kind: 'clic', line: '31' }, TODAY), null);
  assert.equal(parseAudienceSignal({ kind: 'ligne', line: "31'; DROP" }, TODAY), null);
  assert.equal(parseAudienceSignal({ kind: 'ligne', line: 'L'.repeat(21) }, TODAY), null);
  assert.equal(parseAudienceSignal({ kind: 'ligne', line: 31 }, TODAY), null);
  for (const body of [null, 'visite', ['visite'], 42]) assert.equal(parseAudienceSignal(body, TODAY), null);
});

test('jour du signal en heure de Paris', () => {
  assert.equal(parisDay(new Date('2026-12-21T23:30:00Z')), '2026-12-22'); // 00:30 à Paris
  assert.equal(parisDay(new Date('2026-07-01T21:59:00Z')), '2026-07-01'); // 23:59, heure d'été
});

test('limite de débit par clé et par fenêtre', () => {
  const allow = createRateLimiter(2, 60_000);
  assert.deepEqual([allow('a', 0), allow('a', 1), allow('a', 2), allow('b', 3)], [true, true, false, true]);
  assert.equal(allow('a', 60_000), true); // nouvelle fenêtre
});

test('aucun signal si le navigateur refuse le suivi ou est piloté par un robot', () => {
  assert.equal(shouldSendAudience({}), true);
  assert.equal(shouldSendAudience({ doNotTrack: '0' }), true);
  assert.equal(shouldSendAudience({ globalPrivacyControl: true }), false);
  assert.equal(shouldSendAudience({ doNotTrack: '1' }), false);
  assert.equal(shouldSendAudience({ webdriver: true }), false);
});

test('signal construit depuis un affichage : journée normalisée, ligne obligatoire', () => {
  assert.deepEqual(audienceSignal('visite', ''), { kind: 'visite', line: '', date: null });
  assert.deepEqual(audienceSignal('ligne', ' C25 ', '2026-12-09'), { kind: 'ligne', line: 'C25', date: null });
  assert.deepEqual(audienceSignal('journee', '115', '2026-12-03T00:00:00.000Z'),
    { kind: 'journee', line: '115', date: '2026-12-03' });
  assert.deepEqual(audienceSignal('carte', '31', '2026-12-09'), { kind: 'carte', line: '31', date: '2026-12-09' });
  assert.equal(audienceSignal('ligne', ''), null);
  assert.equal(audienceSignal('course', '31'), null);
  assert.equal(audienceSignal('course', '31', ''), null);
});

test('envoi : rien hors navigateur, ni pour un signal absent', () => {
  assert.doesNotThrow(() => sendAudienceSignal(null));
  assert.doesNotThrow(() => sendAudienceSignal({ kind: 'visite', line: '', date: null }));
});
