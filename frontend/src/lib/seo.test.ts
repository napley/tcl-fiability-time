import assert from 'node:assert/strict';
import { test } from 'node:test';
import { groupLines, lineDescription, lineParam, linePath, lineTitle, pageHeading, siteUrl } from './seo.ts';

test('siteUrl : adresse normalisée sans barre finale', () => {
  assert.equal(siteUrl('https://tcl.example.org/'), 'https://tcl.example.org');
  assert.equal(siteUrl('  https://example.org/tcl//  '), 'https://example.org/tcl');
  assert.equal(siteUrl('http://192.168.1.10:3000'), 'http://192.168.1.10:3000');
});

test('siteUrl : absente ou invalide → null', () => {
  assert.equal(siteUrl(undefined), null);
  assert.equal(siteUrl(''), null);
  assert.equal(siteUrl('   '), null);
  assert.equal(siteUrl('tcl.example.org'), null);
  assert.equal(siteUrl('ftp://tcl.example.org'), null);
  assert.equal(siteUrl('javascript:alert(1)'), null);
});

test('lineParam : identifiants réels acceptés', () => {
  for (const line of ['T1', 'C13', 'JD808', 'NAVI1', 'RX', 'TB11', '86']) {
    assert.equal(lineParam(line), line);
  }
  assert.equal(lineParam(' C13 '), 'C13');
  assert.equal(lineParam(['C3', 'T1']), 'C3');
});

test('lineParam : valeurs refusées', () => {
  assert.equal(lineParam(undefined), null);
  assert.equal(lineParam(''), null);
  assert.equal(lineParam([]), null);
  assert.equal(lineParam('C13<script>'), null);
  assert.equal(lineParam('C 13'), null);
  assert.equal(lineParam('A'.repeat(13)), null);
});

test('linePath : chemin canonique', () => {
  assert.equal(linePath(null), '/');
  assert.equal(linePath('C13'), '/?line=C13');
});

test('titre et description portent la ligne', () => {
  assert.match(lineTitle('C13'), /^Ligne C13 : /);
  assert.match(lineDescription('T1'), /^Ligne T1 des transports en commun lyonnais \(TCL\) : ponctualité heure par heure/);
  assert.match(lineDescription('T1', '87 % des arrivées à l’heure.'), /\(TCL\) : 87 % des arrivées à l’heure\. Ponctualité heure par heure/);
});

test('pageHeading : titre principal propre à chaque ligne', () => {
  assert.equal(pageHeading('C25'), 'Ligne C25 à Lyon : est-elle à l’heure ?');
  assert.equal(pageHeading(null), 'À Lyon, votre ligne est-elle à l’heure ?');
});

test('groupLines : trams, lignes C, autres, en ordre numérique', () => {
  assert.deepEqual(groupLines(['102', '31', 'C13', 'C2', 'C20EX', 'RX', 'T1', 'TB11', 'T7']), [
    { label: 'Trams', lineIds: ['T1', 'T7'] },
    { label: 'Lignes C', lineIds: ['C2', 'C13', 'C20EX'] },
    { label: 'Autres lignes', lineIds: ['31', '102', 'RX', 'TB11'] },
  ]);
  assert.deepEqual(groupLines(['T1']), [{ label: 'Trams', lineIds: ['T1'] }]);
  assert.deepEqual(groupLines([]), []);
});
