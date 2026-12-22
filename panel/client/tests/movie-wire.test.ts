import assert from 'node:assert/strict'
import test from 'node:test'
import { parseEntry } from '../src/core/view-model.ts'

test('only known sources, categories and bounded fields become listings', () => {
  const row = { title: 'First snow', category: 'plex_shows', runtime: '30', year: '2026' }
  const parse = (rows: unknown, group = 'movies', state = 'ok', kind = 'sensor') =>
    parseEntry('catalog', { group, kind, state, label: 'Catalog', attributes: {}, movieRows: rows }, new Set([group]))?.movieRows
  const bad = [null, { title: ' ' }, { title: 'x'.repeat(81) }, { category: 'hidden' }, { runtime: '1441' }, { year: 'bad' }]
  const mixed = [{ ...row, extra: 'ignored' }, ...bad.map((fields) => fields === null ? null : { ...row, ...fields })]
  assert.deepEqual(parse(mixed), [row])
  assert.deepEqual(parse([row], 'movies', 'partial'), [row])
  assert.equal(parse([row], 'music'), undefined)
  assert.equal(parse([row], 'movies', 'error'), undefined)
  assert.equal(parse([row], 'movies', 'ok', 'image'), undefined)
  assert.equal(parse(Array(80).fill(row))?.length, 80)
  assert.equal(parse(Array(81).fill(row)), undefined)
})

test('details keep only bounded named text, and a bad one never costs its title', () => {
  const row = { title: 'First snow', category: 'plex_shows', runtime: '30', year: '2026' }
  const parse = (details: unknown) => parseEntry('catalog', {
    group: 'movies', kind: 'sensor', state: 'ok', label: 'Catalog', attributes: {}, movieRows: [{ ...row, details }],
  }, new Set(['movies']))?.movieRows
  assert.deepEqual(parse({ genres: 'Drama', certification: 'PG', tagline: 'x'.repeat(160) }),
    [{ ...row, details: { genres: 'Drama', certification: 'PG', tagline: 'x'.repeat(160) } }])
  assert.deepEqual(parse({ genres: 'Drama', director: 7, tagline: 'x'.repeat(161), subtitle: ' ', poster_path: '/a', tmdb: null }),
    [{ ...row, details: { genres: 'Drama' } }])
  for (const bad of [undefined, null, 'Drama', ['Drama'], 4, {}, { director: {} }]) assert.deepEqual(parse(bad), [row])
})
