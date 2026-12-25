import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import postcss from 'postcss'
import { compile } from 'svelte/compiler'
import { movieMeta } from '../src/core/movie-title.ts'
import { SHELF_ROWS, SHELVES, movieShelves, type MovieEntry, type MovieRow } from '../src/core/movie-view.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { describe, type Entry } from '../src/core/view-model.ts'
import { assertFactCard, factCard, facts } from './fact-card-source.ts'

// Every value below is made up for the test. Nothing here is household data.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
const ORDER = ['in_theaters', 'plex_movies', 'plex_shows', 'coming_soon']

function row(category: string, title: string, year = '2031', runtime = '95'): MovieRow {
  return { category, title, year, runtime }
}

function sensor(key: string, movieRows?: unknown, patch: Partial<Entry> = {}): MovieEntry {
  const entry: Entry = { key, label: `Test ${key}`, group: 'movies', kind: 'sensor', state: '3', attributes: { sample_count: 3 }, ...patch }
  return movieRows === undefined ? entry : ({ ...entry, movieRows } as MovieEntry)
}

function titles(entries: readonly MovieEntry[]): (string[] | null)[] {
  return movieShelves(entries).map((shelf) => shelf.rows && shelf.rows.map((item) => item.title))
}

test('the four shelves are always there, in the published order, with a readable name each', () => {
  assert.deepEqual(SHELVES.map(([id]) => id), ORDER)
  for (const entries of [[], [sensor('a')], [sensor('a', [])], [sensor('a', [row('plex_shows', 'Sample show')])]]) {
    const shelves = movieShelves(entries)
    assert.deepEqual(shelves.map((shelf) => shelf.id), ORDER)
    assert.ok(shelves.every((shelf) => shelf.label.trim() !== '' && !shelf.label.includes('_')))
  }
  assert.equal(new Set(SHELVES.map(([, label]) => label)).size, 4)
})

test('no list is told apart from an empty one, and neither invents a title', () => {
  assert.deepEqual(titles([sensor('d', [], { movieCategories: ['plex_shows'] })]), [null, null, [], null])
  // No sensor reports a list: every shelf is null. A sensor reports none: every shelf is empty.
  assert.deepEqual(titles([]), [null, null, null, null])
  assert.deepEqual(titles([sensor('a'), sensor('b', undefined, { state: null })]), [null, null, null, null])
  assert.deepEqual(titles([sensor('a', [])]), [[], [], [], []])
  // A field that is not a list is no list.
  assert.deepEqual(titles([sensor('a', 'Sample'), sensor('b', { length: 1 })]), [null, null, null, null])
})

test('sparse categories keep their shelf and every row lands on its own category in publisher order', () => {
  const rows = [row('coming_soon', 'Sample C1'), row('in_theaters', 'Sample T1'), row('coming_soon', 'Sample C2'), row('in_theaters', 'Sample T2')]
  assert.deepEqual(titles([sensor('a', rows)]), [['Sample T1', 'Sample T2'], [], [], ['Sample C1', 'Sample C2']])
  // The same title in two categories, and twice in one, is listed each time.
  const twice = [row('plex_movies', 'Sample'), row('plex_shows', 'Sample'), row('plex_movies', 'Sample')]
  assert.deepEqual(titles([sensor('a', twice)]), [[], ['Sample', 'Sample'], ['Sample'], []])
})

test('a shelf holds at most twenty titles and a row of an unknown category has no shelf', () => {
  assert.equal(SHELF_ROWS, 20)
  const many = Array.from({ length: 24 }, (_, at) => row('plex_movies', `Sample ${at + 1}`))
  const [, movies, shows] = movieShelves([sensor('a', [...many, row('plex_shows', 'Sample show'), row('archive', 'Sample other')])])
  assert.deepEqual(movies.rows?.map((item) => item.title), many.slice(0, 20).map((item) => item.title))
  assert.deepEqual(shows.rows?.map((item) => item.title), ['Sample show'])
  assert.equal(movieShelves([sensor('a', [row('archive', 'Sample other')])]).every((shelf) => shelf.rows?.length === 0), true)
})

test('changing title data is read again each time and never changes the input', () => {
  const first = Object.freeze([Object.freeze(row('in_theaters', 'Sample one')), Object.freeze(row('plex_shows', 'Sample two'))])
  const entry = Object.freeze(sensor('a', first))
  assert.deepEqual(titles([entry]), [['Sample one'], [], ['Sample two'], []])
  assert.deepEqual(titles([sensor('a', [row('plex_shows', 'Sample three'), row('coming_soon', 'Sample four')])]), [[], [], ['Sample three'], ['Sample four']])
  assert.deepEqual(titles([sensor('a', [])]), [[], [], [], []])
  assert.deepEqual(titles([sensor('a')]), [null, null, null, null])
  // The first reading still gives the first answer: nothing was kept between calls.
  assert.deepEqual(titles([entry]), [['Sample one'], [], ['Sample two'], []])
})

test('only one sensor supplies the list: the first that carries one, and a second list is not merged', () => {
  const plain = sensor('a')
  const list = sensor('b', [row('in_theaters', 'Sample B')])
  const other = sensor('c', [row('in_theaters', 'Sample C'), row('coming_soon', 'Sample C2')])
  assert.deepEqual(titles([plain, list, other]), [['Sample B'], [], [], []])
  assert.deepEqual(titles([other, list]), [['Sample C'], [], [], ['Sample C2']])
  // An empty list is still the list: a later one does not fill it in.
  assert.deepEqual(titles([sensor('d', []), list]), [[], [], [], []])
})

test('the year and the runtime are shown only when known', () => {
  assert.equal(movieMeta(row('plex_movies', 'Sample', '2031', '95')), '2031 · 95 min')
  assert.equal(movieMeta(row('plex_movies', 'Sample', '2031', '')), '2031')
  assert.equal(movieMeta(row('plex_shows', 'Sample', '', '45')), '45 min')
  assert.equal(movieMeta(row('coming_soon', 'Sample', '', '')), '')
})

test('every source sensor keeps its own reading beside the shelves', () => {
  const entries = [
    sensor('a', [row('in_theaters', 'Sample')], { attributes: { percentage: 3, message: 'Sample note' }, facts: [['Speed', '3%'], ['Message', 'Sample note']] }),
    sensor('b', undefined, { state: null }),
    sensor('c', undefined, { state: '0', attributes: {} }),
  ]
  // The list changes nothing in what the shared reading and attribute rows say about its sensor.
  const bare = { ...entries[0] } as { movieRows?: unknown }
  delete bare.movieRows
  assert.deepEqual(describe(entries[0], NOW), describe(bare as Entry, NOW))
  assert.deepEqual(attributeRows(entries[0], NOW), attributeRows(bare as Entry, NOW))
  assert.equal(attributeRows(entries[0], NOW).length, 2)
  assert.equal(describe(entries[1], NOW).tone, 'na')
  assert.deepEqual(attributeRows(entries[2], NOW), [])
})

const file = new URL('../src/views/MovieDetail.svelte', import.meta.url)
const source = readFileSync(file, 'utf8')

test('the component compiles clean and keeps its styles to itself', () => {
  const { warnings, css } = compile(source, { filename: 'MovieDetail.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  assert.ok(css?.code, 'it has a scoped style block')
  postcss.parse(css.code).walkRules(rule => {
    for (const selector of rule.selectors) assert.match(selector, /\.svelte-[a-z0-9]+/, `scoped selector: ${selector}`)
  })
  assert.match(css.code, /repeat\(4,\s*minmax\(0,\s*1fr\)\)/)
  assert.match(css.code, /grid-auto-columns:\s*calc\(\(100%\s*\+\s*var\(--gap\)\)\s*\/\s*var\(--columns\)\s*-\s*var\(--gap\)\)/)
  assert.match(css.code, /--columns:\s*14/)
  assert.match(css.code, /--columns:\s*10/)
  assert.match(css.code, /scroll-snap-type:\s*x mandatory/)
})

test('the sheet uses only approved poster revisions, and its only requests are the closed movie commands', () => {
  for (const hook of [
    'data-testid="movie-detail"',
    'data-testid="movie-row"',
    '{#each shelves as shelf (shelf.id)}',
    '{#if illustrated}<Poster revision={row.art} />{/if}',
    'let { entries, now, initial }: { entries: readonly MovieEntry[]; now: number; initial?: MoviePick } = $props()',
  ]) {
    assert.ok(source.includes(hook), `the view keeps ${hook}`)
  }
  assertFactCard(source, /\{#each entries as entry \(entry\.key\)\}\s*<FactCard \{entry\} \{now\} look="title" \/>/)
  assert.match(factCard, /<p class="\{look \?\? \(shown\.note \? 'full' : 'big'\)\}">\{shown\.value\}<\/p>/)
  assert.match(factCard, /\{#if shown\.title !== entry\.label\}\s*<p>\{shown\.title\}<\/p>/)
  assert.match(factCard, /\{#if shown\.detail\}\s*<p class="muted">\{shown\.detail\}<\/p>/)
  assert.match(factCard, /<Facts rows=\{attributeRows\(entry, now\)\} \/>/)
  assert.match(facts, /<dl class="facts">\s*\{#each rows as row \(row\[0\]\)\}\s*<dt class:muted>\{row\[0\]\}<\/dt>\s*<dd>\{row\[1\]\}<\/dd>/)
  const poster = readFileSync(new URL('../src/views/Poster.svelte', import.meta.url), 'utf8')
  assert.match(poster, /const src = \$derived\(revision && \$held\.get\(revision\)\?\.src\)/)
  assert.match(poster, /\{#if src\}<img class="art" \{src\} alt="" decoding="sync" draggable="false" \/>\{:else\}<Icon name="movies" \/>\{\/if\}/)
  assert.doesNotMatch(poster, /fetch\(|setInterval|setTimeout|callService|localStorage|https?:\/\//)
  // Every button is listed here. A write names a fixed command and the gateway's own key, never an ID.
  const inputs = [
    /<button type="button" class="arrow" aria-label=[^\n]+ aria-disabled=\{direction === \(moved\[shelf.id\] \?\? -1\)\}\n\s*onclick=\{event => \{\n\s*event\.currentTarget\.focus\(\{ preventScroll: true \}\)[^\n]*\n\s*lists\[shelf.id\]\.scrollBy\(\{ left: direction \* lists\[shelf.id\]\.clientWidth \}\)\n\s*\}\}>/,
    /<button type="button" class="film" aria-pressed=\{isPicked\(row, chosen\)\} onclick=\{\(\) => open\(row\)\}>/,
    '<button type="button" class="back" data-testid="movie-back" onclick={close}>',
    '<button type="button" data-testid="movie-keep" onclick={() => asking = false}>',
    /<button type="button" class="fail" aria-label="Dismiss \{mine\.title\}" data-testid="movie-dismiss-yes" disabled=\{!!pending\} onclick=\{\(\) => write\('dismiss', mine.key\)\}>/,
    /<button type="button" data-testid="movie-refresh" disabled=\{!!pending\} onclick=\{\(\) => write\('refresh'\)\}>/,
    /<button type="button" aria-label="Restore \{title.title\}" disabled=\{!!pending\} onclick=\{\(\) => write\('restore', title.key\)\}>/,
    /<button type="button" data-testid=\{row \? 'movie-shelf-like' : 'movie-like'\} aria-label=\{row && 'Like ' \+ item.title\}\s+aria-pressed=\{item.liked\} disabled=\{!!pending\} onclick=\{\(\) => write\('like', item.key, !item.liked\)\}>/,
    /<button type="button" data-testid=\{row \? 'movie-shelf-dismiss' : 'movie-dismiss'\} aria-label=\{row && 'Dismiss ' \+ item.title\}\s+disabled=\{!!pending\} onclick=\{\(\) => row \? open\(row, true\) : confirm\(\)\}>/,
    /<button type="button" class="dayhead" aria-expanded=\{openDay\}\s+onclick=\{\(\) => expanded = openDay \? expanded.filter\(d => d !== day.date\) : \[\.\.\.expanded, day.date\]\}>/,
    /<button type="button" class="hidden" data-testid="movie-hidden" aria-expanded=\{showHidden === shelf.id\}\s+onclick=\{\(\) => showHidden = showHidden === shelf.id \? '' : shelf.id\}>/,
    'bind:this={lists[shelf.id]} onscroll={event => along(shelf.id, event.currentTarget)}',
    'bind:this={sheet}',
    // The only picture beside the posters: the logo of a rating, which the gateway serves from its own build.
    '<img src="./assets/rating/{logo}" alt={label} />',
    // What is kept: the open title, the last note, and what is folded or scrolled.
    'let pick = $state.raw<MoviePick | null>(untrack(() => initial ?? null))', "let note = $state.raw('')",
    // The gateway's answers, and what is asked or under way, last as long as the requests of one session.
    'const anew = <T,>(value: T) => (void requests, value)', 'let held = $derived(anew<MovieLists | null>(null))',
    'let extra = $derived(anew<MovieExtra | null>(null))', 'let loading = $derived(anew(false))', "let missing = $derived(anew(''))",
    'let pending = $derived(anew<Write | null>(null))', 'let asking = $derived(anew(false))',
    '$effect(() => requests?.close)',
    'let moved = $state.raw<Record<string, number>>({})', "let showHidden = $state.raw('')", 'let expanded = $state.raw<string[]>([])',
    // Four more effects: see which posters are in view, ask for them, read the lists when the titles change,
    // and the open title when its key is known.
    'let inView = $state.raw<readonly string[]>([])', '$effect(() => posters.want(me, [chosen?.row?.art ?? [], inView].flat()))',
    /\$effect\(\(\) => \{\s*void \[shelves, held, showHidden\]\s*const here[^]*?watch\.observe\(tile\)\s*return \(\) => watch\.disconnect\(\)\s*\}\)/,
    /\$effect\(\(\) => \{\s*void mark\s*untrack\(\(\) => held && void read\(\)\.catch\(\(\) => \{\}\)\)\s*\}\)/,
    /\$effect\(\(\) => \{\s*const key = wanted\s*if \(key\) untrack\(\(\) => void look\(key\)\)\s*\}\)/,
    // The pause before a busy read is asked for its second and last time.
    'movieRequests(cardRequest, $keys.epoch, () => new Promise(resolve => setTimeout(resolve, 1500)))',
  ]
  assert.equal(source.match(/<button /g)?.length, 11)
  assert.equal(source.match(/onclick=/g)?.length, 11)
  const markup = inputs.reduce<string>((text, input) => {
    const rest = text.replace(input, '')
    assert.notEqual(rest, text, `the view keeps ${String(input)}`)
    return rest
  }, source)
  for (const [text, allowedImports] of [
    [markup, ['svelte', '../core/card-actions.ts', '../core/first-read.ts', '../core/movie-actions.ts', '../core/movie-title.ts', '../core/movie-view.ts', '../core/posters.ts', './FactCard.svelte', './FirstRead.svelte', './Poster.svelte', '../shell/Icon.svelte']],
    [factCard, ['./Facts.svelte', '../core/attribute-rows.ts', '../core/sheet-words.ts', '../core/view-model.ts']],
    [facts, []],
  ] as const) {
    assert.doesNotMatch(text, /<(?:img|picture|video|canvas|iframe|a|button|input|select|form)\b/)
    assert.doesNotMatch(text, /\bon[a-z]+=|\$state|\$effect|bind:|style=|url\(/)
    assert.doesNotMatch(text, /\bfetch\b|WebSocket|XMLHttpRequest|setTimeout|setInterval|requestAnimationFrame|localStorage|sessionStorage|callService|location|import\(/)
    const imports = [...text.matchAll(/from '([^']+)'/g)].map((match) => match[1])
    assert.deepEqual(imports, allowedImports)
  }
})

test('the reading module is pure: it imports only the entry type', () => {
  const core = readFileSync(new URL('../src/core/movie-view.ts', import.meta.url), 'utf8')
  assert.deepEqual([...core.matchAll(/^import .*$/gm)].map((match) => match[0]), ["import type { Entry } from './view-model.ts'"])
  assert.doesNotMatch(core, /\bfetch\b|WebSocket|setTimeout|setInterval|Date\.now|localStorage|console\./)
})

test('the request helper names only its own card and keeps nothing outside the sheet', () => {
  const core = readFileSync(new URL('../src/core/movie-actions.ts', import.meta.url), 'utf8')
  assert.deepEqual([...core.matchAll(/^import .*$/gm)].map((match) => match[0]), ["import type { MovieDetails, MovieRow } from './movie-view.ts'"])
  assert.deepEqual([...core.matchAll(/send<T>\(([^)]*)\)/g)].map((match) => match[1]), ["'movie', epoch, body"])
  assert.doesNotMatch(core, /\bfetch\b|WebSocket|setTimeout|setInterval|Date\.now|localStorage|console\.|media_dashboard|script\./)
})
