import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isAudienceAuthorized } from './audienceAuth.ts';

const basic = (credentials: string) => `Basic ${Buffer.from(credentials, 'utf8').toString('base64')}`;

test('accès : bon mot de passe, quel que soit le nom d\'utilisateur', () => {
  assert.equal(isAudienceAuthorized(basic('moi:s3cret:avec:deux-points'), 's3cret:avec:deux-points'), true);
  assert.equal(isAudienceAuthorized(basic(':s3cret'), 's3cret'), true);
  assert.equal(isAudienceAuthorized(basic('é:mot de passe accentué'), 'mot de passe accentué'), true);
});

test('accès refusé : sans en-tête, mauvais mot de passe, en-tête mal formé', () => {
  assert.equal(isAudienceAuthorized(null, 's3cret'), false);
  assert.equal(isAudienceAuthorized(basic('moi:autre'), 's3cret'), false);
  assert.equal(isAudienceAuthorized(basic('moi:s3cret '), 's3cret'), false);
  assert.equal(isAudienceAuthorized(basic('s3cret'), 's3cret'), false);
  assert.equal(isAudienceAuthorized('Bearer s3cret', 's3cret'), false);
  assert.equal(isAudienceAuthorized('Basic ###', 's3cret'), false);
});

test('mot de passe attendu vide : toujours refusé', () => {
  assert.equal(isAudienceAuthorized(basic('moi:'), ''), false);
  assert.equal(isAudienceAuthorized(basic(':'), ''), false);
});
