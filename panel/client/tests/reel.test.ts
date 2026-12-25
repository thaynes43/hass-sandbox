import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import { GLANCE_MS, HOLD_MS, SHELF_ROWS, SHELVES, movieGlance, populatedShelves, titlesShown, turnShelf, type MovieEntry, type MovieRow, type ShelfHold } from '../src/core/movie-view.ts'
import type { Entry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

// The component receives intact rows. Compare just the names, so these timing
// tests remain independent of poster metadata.
function preview(...args: Parameters<typeof movieGlance>) {
  const page = movieGlance(...args)
  return page && { label: page.shelf.label, titles: page.shelf.rows?.map(row => row.title), held: page.held }
}

const LABELS = SHELVES.map(([, label]) => label)
const [THEATERS, MOVIES, SHOWS, SOON] = LABELS

function rows(category: string, count: number): MovieRow[] {
  return Array.from({ length: count }, (_, at) => ({ category, title: `Sample ${category} ${at + 1}`, year: '2031', runtime: '95' }))
}

function sensor(movieRows?: readonly MovieRow[], patch: Partial<Entry> = {}): MovieEntry {
  const entry: Entry = { key: 'a', label: 'Test a', group: 'movies', kind: 'sensor', state: 'ok', attributes: {}, ...patch }
  return movieRows === undefined ? entry : { ...entry, movieRows }
}

/** Four shelves with four titles each. */
const FULL = [sensor(SHELVES.flatMap(([id]) => rows(id, 4)))]

function labelAt(entries: readonly MovieEntry[], now: number): string | null {
  return preview(entries, now)?.label ?? null
}

test('one shelf shows for fifteen seconds of the clock and the next takes over on the boundary', () => {
  assert.equal(GLANCE_MS, 15_000)
  assert.equal(labelAt(FULL, 0), THEATERS)
  assert.equal(labelAt(FULL, 14_999), THEATERS)
  assert.equal(labelAt(FULL, 15_000), MOVIES)
  assert.equal(labelAt(FULL, 29_999), MOVIES)
  assert.equal(labelAt(FULL, 30_000), SHOWS)
  assert.equal(labelAt(FULL, 45_000), SOON)
})

test('the shelves follow the published order and the first follows the last', () => {
  assert.deepEqual([0, 1, 2, 3, 4, 5, 6, 7, 8].map((step) => labelAt(FULL, step * GLANCE_MS)), [...LABELS, ...LABELS, THEATERS])
  assert.equal(labelAt(FULL, 59_999), SOON)
  assert.equal(labelAt(FULL, 60_000), THEATERS)
})

test('the shelf at any time is the count of fifteen-second steps since the epoch, modulo the shelves with titles', () => {
  const start = new Date(2031, 0, 6, 12, 0, 7).getTime()
  for (const now of [start, start + 8_000, start + 61_000, start + 3_600_000]) {
    assert.equal(labelAt(FULL, now), LABELS[Math.floor(now / 15_000) % 4])
  }
  // The same time gives the same shelf: nothing is counted or kept between calls.
  assert.equal(labelAt(FULL, start), labelAt(FULL, start))
})

test('a shelf with no reported title is skipped, whether it is empty or not reported at all', () => {
  const sparse = [sensor([...rows('in_theaters', 2), ...rows('coming_soon', 1)])]
  assert.deepEqual([0, 1, 2, 3, 4].map((step) => labelAt(sparse, step * GLANCE_MS)), [THEATERS, SOON, THEATERS, SOON, THEATERS])
  // Three with titles: the turn is taken modulo three.
  const three = [sensor([...rows('plex_movies', 1), ...rows('plex_shows', 1), ...rows('coming_soon', 1)])]
  assert.deepEqual([0, 1, 2, 3].map((step) => labelAt(three, step * GLANCE_MS)), [MOVIES, SHOWS, SOON, MOVIES])
  // A category the sensor does not report has no shelf to show, even when a row names it.
  const unreported = [sensor([...rows('in_theaters', 2), ...rows('plex_shows', 2)], { movieCategories: ['plex_shows'] })]
  assert.deepEqual([0, 1, 2].map((step) => labelAt(unreported, step * GLANCE_MS)), [SHOWS, SHOWS, SHOWS])
  // One shelf alone stays put.
  const one = [sensor(rows('plex_movies', 5))]
  assert.deepEqual([0, 1, 7].map((step) => labelAt(one, step * GLANCE_MS)), [MOVIES, MOVIES, MOVIES])
})

test('regular places show four posters, tall places three larger posters and compact places one title', () => {
  assert.deepEqual([0, 1, 2, 3, 4, 5, 7].map(titlesShown), [1, 1, 1, 4, 4, 3, 3])
})

test('the card is handed every title of its shelf in order, and nothing is made up to fill it', () => {
  const full = rows('plex_movies', SHELF_ROWS)
  assert.deepEqual(movieGlance([sensor(full)], 0)?.shelf.rows, full)
  const short = [sensor([...rows('in_theaters', 1), ...rows('plex_movies', 2)])]
  assert.deepEqual(preview(short, 0)?.titles, ['Sample in_theaters 1'])
  assert.deepEqual(preview(short, GLANCE_MS)?.titles, ['Sample plex_movies 1', 'Sample plex_movies 2'])
})

test('without a reported title there is no preview at any time', () => {
  const none: (readonly MovieEntry[])[] = [
    [],
    [sensor()],
    [sensor(undefined, { state: null })],
    [sensor([])],
    [sensor([], { movieCategories: ['plex_shows'] })],
    [sensor(rows('in_theaters', 2), { movieCategories: [] })],
    [sensor([{ category: 'archive', title: 'Sample other', year: '', runtime: '' }])],
  ]
  for (const entries of none) {
    for (const now of [0, 14_999, 15_000, 1_924_000_000_000]) assert.equal(preview(entries, now), null)
  }
})

test('a clock that is not a usable time still shows a reported shelf and never throws', () => {
  for (const now of [Number.NaN, -1, -15_001, Number.POSITIVE_INFINITY]) assert.equal(labelAt(FULL, now), THEATERS)
})

test('the preview reads the entries it is handed and changes none of them', () => {
  const list = Object.freeze(rows('plex_shows', 3).map((row) => Object.freeze(row)))
  const entries = Object.freeze([Object.freeze(sensor(list))])
  assert.deepEqual(preview(entries, 0), { label: SHOWS, titles: list.map(row => row.title), held: false })
  // New rows are read the next time, and the earlier answer is not kept.
  assert.deepEqual(preview([sensor(rows('coming_soon', 1))], 0), { label: SOON, titles: ['Sample coming_soon 1'], held: false })
  assert.equal(preview([sensor()], 0), null)
  assert.equal(list.length, 3)
})

const source = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const markup = source.replace(/<script[\s\S]*?<\/script>/g, '')

const carousel = readFileSync(new URL('../src/views/MovieGlance.svelte', import.meta.url), 'utf8')

test('the Home card uses the shared clock and native sibling buttons outside Arrange', () => {
  for (const [file, code] of [['GroupCard', source], ['MovieGlance', carousel]]) {
    assert.deepEqual(compile(code, { filename: file + '.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [])
  }
  // A sheet, a room and the picker cover the card. The shelf outlives the card, which leaves the page behind a room.
  assert.match(source, /<script module lang="ts">[^<]*const turn: ShelfTurn = \{ time: 0, next: 0 \}\s*<\/script>/)
  assert.match(source, /\n {2}if \(untrack\(\(\) => group\) === 'movies'\) turn\.next = 0\n {2}const movieTime = \$derived\.by\(\(\) => \{\s*void held\s*return turnShelf\(turn, \$now, !!\$detail \|\| \$themeOpen \|\| \$route\.kind !== 'home'\)\s*\}\)/)
  assert.ok(source.includes("group === 'movies' ? movieGlance(entries, movieTime, held) : null"))
  assert.match(markup, /\{:else if movies && !\$arrange.on\}\s*<MovieGlance data-testid="movie-glance"[^]*?\{:else\}\s*<button/)
  assert.ok(carousel.includes('aria-label="All movies and shows" onclick={() => open()}>'))
  assert.ok(carousel.includes("{#each rows as movie (movie.year + '/' + movie.title)}"))
  assert.ok(carousel.includes('<Poster revision={movie.art} />'))
  assert.ok(carousel.includes("{#if movie.details?.subtitle}<span>{movie.details.subtitle.replace('Added ', '')}</span>{/if}"))
  assert.ok(carousel.includes('<Icon name={each.icon} />{each.tab}'))
  assert.ok(carousel.includes('onclick={() => open(movie)}'))
  assert.ok(carousel.includes("detail.set({ title: 'Media & Movies', group: 'movies', movie })"))
  assert.ok(carousel.includes('onclick={() => hold(each.label)}'))
  assert.ok(carousel.includes('aria-pressed={each.id === shelf.id}'))
  assert.ok(carousel.includes('aria-label="Previous titles" aria-disabled={!at} onclick={event => go(-1, event.currentTarget)}'))
  assert.ok(carousel.includes('aria-label="Next titles" aria-disabled={at + show >= rows.length} onclick={event => go(1, event.currentTarget)}'))
  // The space around the posters still opens the library.
  assert.ok(carousel.includes("if (!(event.target as globalThis.Element).closest('button, .ask')) open()"))
  // One wait, for the posters of the next shelf.
  assert.equal(carousel.match(/setTimeout/g)?.length, 1)
  assert.doesNotMatch(carousel, /setInterval|fetch\(|callService|cardRequest|href|style=|url\(|\{@html/)
})

test('no shelf is passed over: the card starts at the first and goes on to the next, whatever covered it', () => {
  const turn = { time: 0, next: 0 }
  const seen = (seconds: number, covered = false) => labelAt(FULL, turnShelf(turn, seconds * 1000, covered))
  // It opens late in a slot of the clock. The first shelf has its whole turn, and each boundary after it brings the next.
  assert.deepEqual([44, 45, 59, 60, 60.5, 74, 75, 90, 105, 120].map(at => seen(at)),
    [THEATERS, THEATERS, THEATERS, MOVIES, MOVIES, MOVIES, SHOWS, SOON, THEATERS, MOVIES])
  // Under a sheet it stays, however long. After it closes it stays for one whole turn, and the shelf after it is next.
  assert.deepEqual([121, 135, 400].map(at => seen(at, true)), [MOVIES, MOVIES, MOVIES])
  assert.deepEqual([401, 405, 419, 420, 434, 435].map(at => seen(at)), [MOVIES, MOVIES, MOVIES, SHOWS, SHOWS, SOON])
  // A clock that jumps ahead turns it once, not by as many shelves as it missed.
  assert.deepEqual([4000, 4004, 4005].map(at => seen(at)), [THEATERS, THEATERS, MOVIES])
})

test('after a touch the shelf stays for at least thirty seconds, and the one after it follows', () => {
  assert.match(source, new RegExp(String.raw`function hold\(label: string\) \{
    turn\.time = movies!\.shelves\.findIndex\(shelf => shelf\.label === label\) \* GLANCE_MS
    turn\.next = Math\.floor\(movieDeadline\(\) / GLANCE_MS\) \+ 1
    held = \{ label, until: turn\.time \+ GLANCE_MS \}
  \}`))
  // What the card does with a touch on Shows at 61 s, read at each boundary.
  const turn = { time: 2 * GLANCE_MS, next: Math.floor((61_000 + HOLD_MS) / GLANCE_MS) + 1 }
  const hold: ShelfHold = { label: SHOWS, until: turn.time + GLANCE_MS }
  assert.deepEqual([61, 75, 90, 91, 105, 120].map(at => {
    const page = movieGlance(FULL, turnShelf(turn, at * 1000, false), hold)
    return [page?.shelf.label, page?.held]
  }), [[SHOWS, true], [SHOWS, true], [SHOWS, true], [SHOWS, true], [SOON, false], [THEATERS, false]])
})

test('a touched category stays for thirty seconds of the clock, then yields to it', () => {
  assert.equal(HOLD_MS, 30_000)
  const page = movieGlance(FULL, 0)
  assert.deepEqual(page?.shelves.map(shelf => shelf.tab), ['Theaters', 'Movies', 'Shows', 'Soon'])
  assert.deepEqual(page?.shelves.map(shelf => shelf.icon), ['movies', 'plex', 'plex', 'calendar-clock'])
  for (const shelf of page?.shelves ?? []) {
    const hold = { label: shelf.label, until: HOLD_MS }
    // The clock passes a turn and the shelf stays.
    for (const now of [0, GLANCE_MS, HOLD_MS - 1]) assert.deepEqual(movieGlance(FULL, now, hold)?.shelf, shelf)
    assert.equal(movieGlance(FULL, HOLD_MS - 1, hold)?.held, true)
    for (const now of [HOLD_MS, 45_000, 75_000]) assert.deepEqual(movieGlance(FULL, now, hold), movieGlance(FULL, now))
  }
  const sparse = movieGlance([sensor(rows('plex_shows', 2))], 0)
  assert.deepEqual(sparse?.shelves.map(shelf => shelf.tab), ['Shows'])
})

test('a hold on a list that went away, or that names no shelf, leaves the turn to the clock', () => {
  const hold: ShelfHold = { label: THEATERS, until: HOLD_MS }
  const gone = [sensor([...rows('plex_movies', 2), ...rows('coming_soon', 1)])]
  const unreported = [sensor([...rows('in_theaters', 7), ...rows('plex_shows', 2)], { movieCategories: ['plex_shows'] })]
  for (const entries of [gone, unreported]) {
    for (const now of [0, GLANCE_MS]) assert.deepEqual(movieGlance(entries, now, hold), movieGlance(entries, now))
  }
  // It is held again if it comes back while the hold lasts.
  assert.equal(preview(FULL, GLANCE_MS, hold)?.label, THEATERS)
  for (const bad of [{ label: 'Sample', until: HOLD_MS }, { label: THEATERS, until: Number.NaN }, { label: THEATERS, until: 0 }]) {
    assert.deepEqual(movieGlance(FULL, GLANCE_MS, bad), movieGlance(FULL, GLANCE_MS))
  }
  for (const entries of [[], [sensor()], [sensor([])]]) assert.equal(movieGlance(entries, 0, hold), null)
})

test('the card adds no clock, timer, request or action and still opens the detail on a tap', () => {
  assert.doesNotMatch(source, /Date\.now|setTimeout|setInterval|requestAnimationFrame|\bfetch\b|callService|import\((?!'\.\/TimerAlarm\.svelte'\))/)
  assert.equal(markup.match(/<button\b/g)?.length, 1)
  assert.equal(source.match(/\bonclick=/g)?.length, 1)
  assert.ok(source.includes('if (entries.length > 0) detail.set({ title, group, from: target })'))
  // The usual rows are still the last branch, so a card without titles reads as it did.
  assert.ok(markup.includes('{#each plan.rows as row (row.entry.key)}'))
  assert.ok(markup.includes('<span class="reading muted">Nothing reported</span>'))
})

test('only reported, populated shelves in the first listing drive rotation', () => {
  assert.equal(populatedShelves(FULL).length, 4)
  assert.equal(populatedShelves([sensor([]), ...FULL]).length, 0)
  assert.equal(populatedShelves([sensor(rows('archive', 1))]).length, 0)
  assert.equal(populatedShelves([sensor(rows('in_theaters', 2), { movieCategories: [] })]).length, 0)
  assert.equal(populatedShelves([sensor(rows('in_theaters', 2))]).length, 1)
})

test('the row scrolls natively under the finger, and a touch holds the shelf before it can turn', () => {
  const script = source.slice(0, source.lastIndexOf('</script>'))
  // Native scrolling: no touch handler to swallow a swipe, and the page behind never moves with it.
  assert.doesNotMatch(carousel, /ontouch|touchstart|touchmove|touchend/)
  for (const rule of ['scroll-snap-type: x mandatory', 'scroll-snap-align: start', 'overscroll-behavior-x: contain', 'touch-action: pan-x']) assert.ok(carousel.includes(rule), rule)
  assert.ok(carousel.includes('onpointerdown={() => hold(shelf.label)}'))
  assert.match(markup, /<MovieGlance [^>]*\{hold\} \/>/)
  // The arrow keys and the arrows share one path. The frame around the cards turns none of them.
  assert.ok(carousel.includes('const step = arrowStep(event)') && carousel.includes('go(step)'))
  assert.doesNotMatch(source, /swipeStep|keyStep|arrowStep|ontouch/)
  assert.ok(script.includes('if ($arrange.on) pickGroup(group)'))
  // The hold lives in the card alone: no store, storage or address is written.
  assert.ok(script.includes('let held: ShelfHold | null = $state.raw(null)'))
  const writes = /localStorage|sessionStorage|location\.|history\.|\.set\((?!\{ title(?:: label, group(?:, boardInfo: true)?|, group, from: target) \}\))/
  assert.doesNotMatch(source, writes)
  // The tapped element may go along, and nothing else.
  for (const other of ['from: entries', 'from: target.dataset', 'from: target, key: group', 'movie: target']) {
    assert.match(source.replace('group, from: target }', `group, ${other} }`), writes, other)
  }
})

test('the next posters are here before a turn, and a turn waits for them', () => {
  assert.ok(carousel.includes('movies.held || late === due || first(next).every(art => $held.has(art))'))
  // The wait is short, starts once for each shelf that is due, and ends with it.
  assert.match(carousel, /\$effect\(\(\) => \{\s*late = ''\s*if \(id === due\) return\s*const timer = setTimeout\(\(\) => late = due, 3000\)\s*return \(\) => clearTimeout\(timer\)\s*\}\)/)
  assert.ok(carousel.includes('[...artOf(rows, at, show * 2), ...movies.shelves.flatMap(first)]'))
  // Nothing is asked for behind a locked screen, the theme picker or a room, or without a live session, and a refused display keeps nothing.
  assert.ok(carousel.includes("$foreground && !$themeOpen && $live.phase === 'live' && $live.viewId === 'home' && $live.requestedViewId === 'home' && $live.available && !$live.stale"))
  assert.ok(carousel.includes('if ($live.denied) posters.clear()'))
  const poster = readFileSync(new URL('../src/views/Poster.svelte', import.meta.url), 'utf8')
  assert.match(poster, /decoding="sync"/)
  assert.match(poster, /aspect-ratio: 2 \/ 3/)
  assert.match(poster, /object-fit: contain/)
})

test('the place in the row survives the clock, and a title that moves to the front is shown', () => {
  // Not `shelf.id` itself: the shelf is rebuilt at every tick, which would forget the page.
  assert.match(carousel, /const id = \$derived\(shelf\.id\)\s+\$effect\.pre\(\(\) => \{\s+void id\s+at = aim = 0\s+\}\)/)
  // Only the first title counts. A touch renews the hold, and must not send a row back that an arrow just started.
  assert.match(carousel, /\$effect\(\(\) => \{\s*void lead\s+if \(!aim && !untrack\(\(\) => at\)\) row\?\.scrollTo\(0, 0\)\s*\}\)/)
})

test('dismissing from Home is offered only to a display with grants, and asks on the poster it names', () => {
  // Both the cross and the question need the same grants, and the question one title of this shelf.
  assert.ok(carousel.includes("const may = $derived(room > 2 && $homeActs)"))
  assert.equal(carousel.match(/VITE_PANEL_CONTROLS === '1' && may\b/g)?.length, 2)
  assert.ok(carousel.includes('const asking = $derived(rows.find(row => name(row) === asked))'))
  assert.ok(carousel.includes("const name = (movie: MovieRow) => shelf.id + movie.year + '/' + movie.title"))
  const ask = readFileSync(new URL('../src/views/MovieDismiss.svelte', import.meta.url), 'utf8')
  assert.deepEqual(compile(ask, { filename: 'MovieDismiss.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [])
  // The title is fixed when the question opens, and its key is looked up for exactly that title.
  assert.ok(ask.includes('const title = movie\n'))
  assert.ok(ask.includes('titleOf(await requests?.read() ?? null, title)?.key'))
  assert.ok(ask.includes("await requests.write({ op: 'dismiss', key })"))
  assert.equal(ask.match(/requests\.write/g)?.length, 1)
  // Keep comes first and holds the focus, so a second tap on the cross cannot confirm.
  assert.ok(ask.indexOf('movie-tile-keep') < ask.indexOf('movie-tile-yes') && ask.includes('keep.focus('))
})
