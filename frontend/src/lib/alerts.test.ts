import assert from 'node:assert/strict';
import { test } from 'node:test';
import { alertCountLabel, alertIcon, isDisruption } from './alerts.ts';

test('isDisruption : information (OTHER_EFFECT, UNKNOWN_EFFECT) ou perturbation', () => {
  assert.equal(isDisruption('SIGNIFICANT_DELAYS'), true);
  assert.equal(isDisruption('OTHER_EFFECT'), false);
  assert.equal(isDisruption(' UNKNOWN_EFFECT '), false);
});

test('alertCountLabel : perturbations et informations comptées à part', () => {
  assert.equal(alertCountLabel({ disruptions: 1, informations: 0 }), '1 perturbation');
  assert.equal(alertCountLabel({ disruptions: 0, informations: 1 }), '1 information');
  assert.equal(alertCountLabel({ disruptions: 2, informations: 3 }), '2 perturbations · 3 informations');
});

test('alertIcon : ⚠️ dès une perturbation, ℹ️ pour des informations seules', () => {
  assert.equal(alertIcon({ disruptions: 1, informations: 2 }), '⚠️');
  assert.equal(alertIcon({ disruptions: 0, informations: 1 }), 'ℹ️');
});
