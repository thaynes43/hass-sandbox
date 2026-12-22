import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { chosenTitle, isPicked, pickOf, titleFacts, type MoviePick } from '../src/core/movie-title.ts'
import type { MovieEntry, MovieRow } from '../src/core/movie-view.ts'
import { parseEntry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

const FACTS = {
  subtitle: 'Opens Jan 9', certification: 'PG-13', genres: 'Drama, Mystery', director: 'A. B. Sample', tagline: 'Every tide turns.',
  released: '2031-01-09', tmdb: '7.4', imdb: '10.0', critics: '91', audience: '58', revenue: '120400000', showing: 'yes',
}

function row(title: string, patch: Partial<MovieRow> = {}): MovieRow {
  return { category: 'in_theaters', title, year: '2031', runtime: '118', ...patch }
}

/** An entry as the wire parser makes it, so a refresh here is what a refresh is on the display. */
function sensor(movieRows: readonly unknown[], state = 'ok', movieCategories = ['in_theaters', 'plex_movies', 'plex_shows', 'coming_soon']): MovieEntry {
  const entry = parseEntry('a', { label: 'Test a', group: 'movies', kind: 'sensor', state, attributes: {}, movieRows, movieCategories }, new Set(['movies']))
  assert.ok(entry)
  return entry
}

test('a choice names one row in its own category, across remakes and shared titles', () => {
  const rows = [row('Harbor', { year: '1990' }), row('Harbor'), row('Harbor', { category: 'plex_movies' }), row('Tide')]
  for (const each of rows) {
    const chosen = chosenTitle([sensor(rows)], pickOf(each))
    assert.deepEqual(chosen.row, each)
    assert.equal(chosen.reported, true)
    assert.deepEqual(rows.filter((other) => isPicked(other, chosen)), [each])
  }
  assert.equal(chosenTitle([sensor(rows)], pickOf(rows[2])).shelf, 'Movies on Plex')
  assert.equal(isPicked(rows[0], null), false)
})

test('a remake left alone on its shelf never replaces a removed selection', () => {
  const original = row('Harbor', { year: '1990' })
  const remake = row('Harbor')
  const pick = pickOf(original)
  assert.deepEqual(chosenTitle([sensor([original, remake])], pick).row, original)
  const chosen = chosenTitle([sensor([remake])], pick)
  assert.deepEqual(chosen, { shelf: 'In theaters', row: null, reported: true })
  assert.equal(isPicked(remake, chosen), false)
})

test('a refresh that reorders or updates the list keeps the choice and reads its new facts', () => {
  const pick = pickOf(row('Harbor'))
  const next = [row('Tide'), row('Harbor', { runtime: '121', details: { director: 'C. Sample' } })]
  assert.deepEqual(chosenTitle([sensor(next)], pick).row, next[1])
  // A year filled in later is the same title. Two candidates are not guessed between.
  const late = pickOf(row('Harbor', { year: '' }))
  assert.equal(chosenTitle([sensor(next)], late).row?.year, '2031')
  assert.equal(chosenTitle([sensor([row('Harbor'), row('Harbor', { year: '1990' })])], late).row, null)
})

test('a title that left the list is told apart from a list that is not reported', () => {
  const pick = pickOf(row('Harbor'))
  const gone = { shelf: 'In theaters', row: null, reported: true }
  const silent = { ...gone, reported: false }
  assert.deepEqual(chosenTitle([sensor([row('Tide')])], pick), gone)
  // The same title on another shelf is not the chosen one.
  assert.deepEqual(chosenTitle([sensor([row('Harbor', { category: 'coming_soon' })])], pick), gone)
  assert.deepEqual(chosenTitle([sensor([row('Tide')], 'partial', ['plex_shows'])], pick), silent)
  for (const state of ['error', 'unavailable', 'unknown']) assert.deepEqual(chosenTitle([sensor([row('Harbor')], state)], pick), silent)
  assert.deepEqual(chosenTitle([], pick), silent)
  // It is found again when the list returns.
  assert.equal(chosenTitle([sensor([row('Harbor')])], pick).row?.title, 'Harbor')
})

test('the facts read as the Home Assistant card words them', () => {
  assert.deepEqual(titleFacts(row('Harbor', { details: FACTS })), {
    ratings: [{ label: 'TMDb', value: '7.4' }, { label: 'IMDb', value: '10.0' }, { label: 'RT critics', value: '91%' }, { label: 'RT audience', value: '58%' }],
    lines: ['PG-13 · 1h 58m · Drama, Mystery', 'Dir. A. B. Sample · Jan 9, 2031 · $120M box office', 'Opens Jan 9'],
    tagline: 'Every tide turns.',
    showing: true,
  })
  const lines = (patch: Partial<MovieRow>) => titleFacts(row('Harbor', { year: '', runtime: '', ...patch })).lines
  assert.deepEqual([lines({ runtime: '45' }), lines({ runtime: '120' }), lines({ year: '2031' })], [['45m'], ['2h'], ['2031']])
  const box = (revenue: string) => lines({ details: { revenue } })[0]
  assert.deepEqual(['950', '999499999', '999500000', '2300000000'].map(box),
    ['$950 box office', '$999M box office', '$1.0B box office', '$2.3B box office'])
})

test('a missing or malformed fact is left out, and nothing is invented for it', () => {
  const none = { ratings: [], lines: [], tagline: '', showing: false }
  const bare = { year: '', runtime: '' }
  assert.deepEqual(titleFacts(row('Harbor', bare)), none)
  const bad = { released: '2031-02-30', tmdb: '74', imdb: 'high', critics: '101', audience: '0', revenue: '-5', showing: 'true' }
  assert.deepEqual(titleFacts(row('Harbor', { ...bare, details: bad })), none)
})

const view = readFileSync(new URL('../src/views/MovieDetail.svelte', import.meta.url), 'utf8')
const CHOICE = '$state.raw<MoviePick | null>(null)'

/** The view's own server render with a title already open. The image, icon and fact card are stand-ins. */
async function drawn(entries: readonly MovieEntry[], pick: MoviePick | null): Promise<string> {
  assert.ok(view.includes(CHOICE))
  const source = view.replace(CHOICE, `$state.raw<MoviePick | null>(${JSON.stringify(pick)})`)
  const { js } = compile(source, { filename: 'MovieDetail.svelte', generate: 'server' })
  const code = js.code
    .replace(/import (\w+) from '[^']*\/(\w+)\.svelte'/g, (_, name: string, file: string) => `const ${name} = (out) => out.push('[${file}]')`)
    .replace(/from '(svelte[^']*)'/g, (_, name: string) => `from '${import.meta.resolve(name)}'`)
    .replace(/from '(\.\.\/core\/[^']*)'/g, (_, name: string) => `from '${new URL(name, new URL('../src/views/', import.meta.url)).href}'`)
  const module = await import(`data:text/javascript,${encodeURIComponent(code)}`) as { default: Component<{ entries: readonly MovieEntry[]; now: number }> }
  return render(module.default, { props: { entries, now: 0 } }).body.replaceAll(/<!--[^>]*-->/g, '')
}

const pane = (html: string) => /<section class="card chosen[^]*?<\/section>/.exec(html)?.[0] ?? null
const pressed = (html: string) => [...html.matchAll(/aria-pressed="true"[^>]*>[^]*?data-testid="movie-row"[^>]*>([^<]*)</g)].map((match) => match[1])

test('every listed title is a button, and none is open until one is chosen', async () => {
  const html = await drawn([sensor([row('Harbor'), row('Tide', { category: 'plex_shows' })])], null)
  assert.equal(pane(html), null)
  assert.equal(html.match(/<button type="button" class="film[^>]*aria-pressed="false"/g)?.length, 2)
  assert.deepEqual(pressed(html), [])
})

test('the open title shows its poster, facts and Back above the shelves, with only its own film marked', async () => {
  const art = '0123456789abcdef01234567'
  const html = await drawn([sensor([row('Tide', { art }), row('Harbor', { art, details: FACTS })])], pickOf(row('Harbor')))
  const open = pane(html)
  assert.ok(open)
  assert.deepEqual(pressed(html), ['Harbor'])
  for (const text of ['Back to titles', '[Poster]', 'Harbor</h2>', 'In theaters</p>', 'IMDb 10.0', 'PG-13 · 1h 58m', 'Dir. A. B. Sample', '“Every tide turns.”', 'A local theater lists showtimes.']) {
    assert.ok(open.includes(text), text)
  }
  assert.ok(html.indexOf('movie-back') < html.indexOf('movie-shelf-in_theaters'))
  const plain = pane(await drawn([sensor([row('Harbor')])], pickOf(row('Harbor'))))
  assert.ok(plain)
  assert.doesNotMatch(plain, /\[Poster\]|theater lists|“|undefined|NaN|ratings/)
})

test('Back stays when the open title or its list goes away, and no old fact is left behind', async () => {
  const pick = pickOf(row('Harbor', { details: FACTS }))
  for (const [entries, said] of [
    [[sensor([row('Tide')])], 'This title is no longer listed.'],
    [[sensor([row('Harbor')], 'error')], 'This list is not reported right now.'],
    [[], 'This list is not reported right now.'],
  ] as const) {
    const html = await drawn(entries, pick)
    const open = pane(html)
    assert.ok(open)
    assert.ok(open.includes(said), said)
    assert.ok(open.includes('data-testid="movie-back"'))
    assert.doesNotMatch(open, /Harbor|PG-13|\[Poster\]/)
    assert.deepEqual(pressed(html), [])
  }
})
