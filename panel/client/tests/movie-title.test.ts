import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { chosenTitle, isPicked, pickOf, titleFacts, type MoviePick } from '../src/core/movie-title.ts'
import type { MovieExtra, MovieLists } from '../src/core/movie-actions.ts'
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
  // The gateway sends the lists only while their publisher says that they stand.
  const lists = ['ok', 'partial'].includes(state) && { movieRows, movieCategories }
  const entry = parseEntry('a', { label: 'Test a', group: 'movies', kind: 'sensor', state, attributes: {}, ...lists })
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
    ratings: [
      { label: 'TMDb', value: '7.4', logo: './assets/rating/tmdb/7.4' }, { label: 'IMDb', value: '10.0', logo: './assets/rating/imdb/10.0' },
      { label: 'RT critics', value: '91%', logo: './assets/rating/critics/91' }, { label: 'RT audience', value: '58%', logo: './assets/rating/audience/58' },
    ],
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

// A malformed fact never leaves the gateway: its test_home_wire.py and test_movie_rows.py hold that contract.
test('a missing fact is left out, and nothing is invented for it', () => {
  const none = { ratings: [], lines: [], tagline: '', showing: false }
  const bare = { year: '', runtime: '' }
  assert.deepEqual(titleFacts(row('Harbor', bare)), none)
  assert.deepEqual(titleFacts(row('Harbor', { ...bare, details: {} })), none)
})

const view = readFileSync(new URL('../src/views/MovieDetail.svelte', import.meta.url), 'utf8')

/** What the sheet would hold after its requests. Without it, the sheet is a display that only looks. */
interface Held { held?: MovieLists; extra?: MovieExtra; loading?: boolean; missing?: string; asking?: boolean; note?: string; showHidden?: string; expanded?: string[] }

/** The view's own server render with a title already open. The image, icon, fact card and requests are stand-ins. */
async function drawn(entries: readonly MovieEntry[], pick: MoviePick | null, state: Held = {}, now = 0, controls = true, link: object = { epoch: null }): Promise<string> {
  let source = view.replaceAll('import.meta.env.VITE_PANEL_CONTROLS', controls ? "'1'" : "'0'")
  for (const [name, value] of Object.entries(state)) {
    const start = new RegExp(`(let ${name} = (?:\\$state\\.raw|\\$derived\\(anew)(?:<[^>]*>)?)\\([^)]*\\)`)
    assert.match(source, start)
    source = source.replace(start, (_, head: string) => `${head}(${JSON.stringify(value)})`)
  }
  const { js } = compile(source, { filename: 'MovieDetail.svelte', generate: 'server' })
  const code = js.code
    .replace(/import (\w+) from '[^']*\/(\w+)\.svelte'/g, (_, name: string, file: string) => `const ${name} = (out) => out.push('[${file}]')`)
    .replace(/from '[^']*\/card-actions\.ts'/, () => `from 'data:text/javascript,export const link = { subscribe: run => { run(${JSON.stringify(link)}); return () => {} } }; export const cardRequest = () => { throw new Error() }'`)
    .replace(/from '(svelte[^']*)'/g, (_, name: string) => `from '${import.meta.resolve(name)}'`)
    .replace(/from '(\.\.\/core\/[^']*)'/g, (_, name: string) => `from '${new URL(name, new URL('../src/views/', import.meta.url)).href}'`)
  const module = await import(`data:text/javascript,${encodeURIComponent(code)}`) as { default: Component<{ entries: readonly MovieEntry[]; now: number; initial?: MoviePick }> }
  return render(module.default, { props: { entries, now, initial: pick ?? undefined } }).body.replaceAll(/<!--[^>]*-->/g, '')
}

const pane = (html: string) => /<section class="chosen[^]*?<\/section>/.exec(html)?.[0] ?? null
const pressed = (html: string) => [...html.matchAll(/<button type="button" class="film[^>]*aria-pressed="true"[^>]*>[^]*?data-testid="movie-row"[^>]*>([^<]*)</g)].map((match) => match[1])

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
  for (const text of ['Back to titles', '[Poster]', 'Harbor</h2>', 'In theaters</p>', 'PG-13 · 1h 58m', 'Dir. A. B. Sample', '“Every tide turns.”', 'A local theater lists showtimes.']) {
    assert.ok(open.includes(text), text)
  }
  assert.match(open, /<img src="\.\/assets\/rating\/imdb\/10\.0" alt="IMDb"[^>]*>10\.0<[^]*<img src="\.\/assets\/rating\/audience\/58" alt="RT audience"[^>]*>58%</)
  assert.ok(html.indexOf('movie-back') < html.indexOf('movie-shelf-in_theaters'))
  const plain = pane(await drawn([sensor([row('Harbor')])], pickOf(row('Harbor'))))
  assert.ok(plain)
  assert.doesNotMatch(plain, /\[Poster\]|theater lists|“|undefined|NaN|ratings/)
})

test('Back stays when the open title or its list goes away, and no old fact is left behind', async () => {
  const pick = pickOf(row('Harbor', { details: FACTS }))
  for (const [entries, said] of [
    [[sensor([row('Tide')])], 'This is no longer reported.'],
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

const KEY = '0123456789abcdef01234567'
const LISTS: MovieLists = {
  titles: [{ key: KEY, category: 'in_theaters', title: 'Harbor', year: '2031', liked: true }],
  hidden: [{ key: 'f'.repeat(24), category: 'plex_shows', title: 'Ember', year: '', liked: false, art: KEY, note: 'Added Jan 2' }],
  updated: null, actions: ['detail', 'like', 'dismiss', 'restore', 'refresh'],
}
const EXTRA: MovieExtra = {
  key: KEY, facts: { summary: 'A port town waits.', director: 'D. Sample' },
  showtimes: { note: '', days: [{ date: '2031-01-10', theaters: [{ name: 'Example Cinema', times: ['7:00pm', '9:30pm'] }] }] },
}
const noon = new Date(2031, 0, 10, 12).getTime()
const open = pickOf(row('Harbor'))

test('a display that only looks is offered no command', async () => {
  const html = await drawn([sensor([row('Harbor', { details: FACTS })])], open)
  assert.doesNotMatch(html, /movie-(?:tools|like|dismiss|refresh|hidden|showtimes|shelf-like|shelf-dismiss)|Loading/)
})

test('the viewer keeps title facts and has no commands even with prefilled list data', async () => {
  const html = await drawn([sensor([row('Harbor', { details: FACTS })])], open, { held: LISTS, extra: EXTRA }, noon, false)
  assert.match(html, /PG-13/)
  assert.doesNotMatch(html, /movie-(?:tools|like|dismiss|refresh|hidden|showtimes|shelf-like|shelf-dismiss)|A port town waits/)
  // A condition with a call in it is worked out while the page runs, so the build cannot drop what it guards.
  // `interactive` alone is known to the build, and the viewer's sheet then holds no command at all.
  assert.match(view, /\{#if interactive\}\s*\{#if waiting\}<div class="actions none"><\/div>\s*\{:else if mine && \(can\('like'\) \|\| can\('dismiss'\)\)\}/)
  assert.match(view, /\{#if interactive\}\s*\{@const hidden = /)
  assert.doesNotMatch(view, /interactive && [^}\n]*(?:can|filter)\(/)
})

test('an open title shows its synopsis, its chosen day and its own like', async () => {
  const html = await drawn([sensor([row('Harbor', { details: FACTS }), row('Tide')])], open, { held: LISTS, extra: EXTRA, expanded: ['2031-01-10'] }, noon)
  for (const text of ['A port town waits.', 'Dir. D. Sample', 'PG-13', 'Today · Fri, Jan 10', 'Example Cinema', '9:30pm', 'aria-pressed="true"', 'Hidden titles 1']) {
    assert.ok(html.includes(text), text)
  }
  assert.doesNotMatch(html, /times are not available|Loading|Ember|movie-dismiss-yes/)
  const folded = await drawn([sensor([row('Harbor')])], open, { held: LISTS, extra: EXTRA }, noon)
  assert.ok(folded.includes('Today · Fri, Jan 10') && folded.includes('Example Cinema (2)') && !folded.includes('9:30pm'))
})

test('another title never shows the open answer, and one without a key gets no command', async () => {
  const html = await drawn([sensor([row('Tide')])], pickOf(row('Tide')), { held: LISTS, extra: EXTRA }, noon)
  assert.doesNotMatch(html, /A port town|Example Cinema|movie-like|movie-dismiss/)
})

test('Dismiss asks first, with Keep before it, and hidden titles open to Restore', async () => {
  const html = await drawn([sensor([row('Harbor')])], open, { held: LISTS, asking: true, showHidden: 'plex_shows' })
  assert.ok(html.indexOf('movie-keep') < html.indexOf('movie-dismiss-yes'))
  assert.doesNotMatch(html, /data-testid="movie-(?:like|dismiss)"/)
  assert.ok(html.includes('aria-label="Restore Ember"'))
  // A hidden title is a poster with its line too, once posters are shown at all, and it asks for its own picture.
  const away = (page: string) => /<div class="tile[^"]*" data-art="0123456789abcdef01234567"><div class="film away[^]*?Restore Ember/.exec(page)?.[0] ?? ''
  assert.ok(away(html).includes('Ember<') && away(html).includes('Added Jan 2') && !away(html).includes('[Poster]'))
  const drawnToo = await drawn([sensor([row('Harbor', { art: KEY })])], null, { held: LISTS, showHidden: 'plex_shows' })
  assert.ok(away(drawnToo).includes('[Poster]'))
})

test('waiting and failing for details each say so', async () => {
  const entries = [sensor([row('Harbor', { details: FACTS })])]
  const waiting = await drawn(entries, open, { held: LISTS, loading: true })
  assert.ok(waiting.includes('Loading details…'))
  // What may have to be said about the times has its place already, so that the shelves stay where they are.
  assert.match(waiting, /<p class="[^"]*\bnone\b[^"]*">A local theater/)
  assert.match(view, /\.none \{ visibility: hidden; \}/)
  const failed = await drawn(entries, open, { held: LISTS, missing: 'More details are not available right now.' })
  assert.ok(failed.includes('More details are not available right now.') && failed.includes('The times are not available'))
  assert.doesNotMatch(failed, /class="[^"]*\bnone\b[^"]*">A local theater/)
})

test('only a display that may read details keeps a place for them', async () => {
  const entries = [sensor([row('Harbor', { details: FACTS })])]
  const link = { epoch: 1, phase: 'live', available: true, viewId: 'home', requestedViewId: 'home', grants: ['made-up'] }
  const kept = (html: string) => [/<p class="[^"]*\bnone\b[^"]*"[^>]*>Loading details/.test(html), /<p class="[^"]*\bnone\b[^"]*">A local theater/.test(html)]
  assert.deepEqual(kept(await drawn(entries, open, { held: LISTS }, 0, true, link)), [true, true])
  const without = await drawn(entries, open, { held: { ...LISTS, actions: ['like'] } }, 0, true, link)
  assert.doesNotMatch(without, /Loading details|A local theater/)
  // Before the first answer nobody knows.
  assert.match(await drawn(entries, open, {}, 0, true, link), /Loading details…/)
})

test('an unconfirmed write still says so when the lists cannot be read after it', async () => {
  const html = await drawn([sensor([row('Harbor')])], open, { note: 'Not confirmed. Check the list before trying again.' })
  assert.ok(html.includes('Not confirmed.'))
  assert.doesNotMatch(html, /movie-(?:refresh|hidden|like|dismiss)/)
})

test('the Home choice keeps its year and the catalog marks only the liked edition', async () => {
  const remake = row('Harbor', { year: '2036', details: { certification: 'PG' } })
  const html = await drawn([sensor([row('Harbor'), remake])], pickOf(remake), { held: LISTS })
  assert.match(pane(html) ?? '', /2036/)
  assert.equal(html.match(/aria-label="Liked"/g)?.length, 1)
  assert.doesNotMatch(pane(html) ?? '', /movie-like|movie-dismiss/)
})

test('each title command needs its own permission, including confirmation and restore', async () => {
  const entries = [sensor([row('Harbor')])]
  const held = { ...LISTS, actions: ['detail'] }
  const denied = await drawn(entries, open, { held, asking: true, showHidden: 'plex_shows' })
  assert.doesNotMatch(denied, /movie-like|movie-dismiss|movie-shelf-like|movie-shelf-dismiss|movie-refresh|Restore Ember/)
  const onlyLike = await drawn(entries, open, { held: { ...held, actions: ['like'] } })
  assert.match(onlyLike, /movie-like/)
  assert.doesNotMatch(onlyLike, /movie-dismiss|movie-refresh/)
})

test('the shelf offers actions only on the matching edition, alongside its published subtitle', async () => {
  const entries = [sensor([
    row('Harbor', { art: KEY, details: FACTS }), row('Harbor', { year: '2036' }), row('Tide'),
  ])]
  const html = await drawn(entries, null, { held: LISTS })
  assert.equal(pane(html), null)
  assert.equal(html.match(/data-testid="movie-shelf-like"/g)?.length, 1)
  assert.equal(html.match(/data-testid="movie-shelf-dismiss"/g)?.length, 1)
  assert.match(html, /aria-label="Like Harbor"[^>]*aria-pressed="true"/)
  assert.match(html, /aria-label="Dismiss Harbor"/)
  assert.match(html, /Opens Jan 9/)
  assert.ok(html.indexOf('movie-refresh') > html.indexOf('movie-shelf-coming_soon'))
  assert.doesNotMatch(html, /movie-dismiss-yes/)
  const onlyLike = await drawn(entries, null, { held: { ...LISTS, actions: ['like'] } })
  assert.match(onlyLike, /movie-shelf-like/)
  assert.doesNotMatch(onlyLike, /movie-shelf-dismiss/)
})

test('hidden titles appear with their own category and open only there', async () => {
  const entries = [sensor([row('Harbor')])]
  const html = await drawn(entries, null, { held: LISTS, showHidden: 'plex_shows' })
  assert.match(html, /movie-shelf-plex_shows[^]*movie-hidden[^]*Restore Ember[^]*movie-shelf-coming_soon/)
  const other = await drawn(entries, null, { held: LISTS, showHidden: 'in_theaters' })
  assert.match(other, /Hidden titles 1/)
  assert.doesNotMatch(other, /Restore Ember/)
})
