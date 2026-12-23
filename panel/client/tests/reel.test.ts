import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import { GLANCE_MS, HOLD_MS, SHELF_ROWS, SHELVES, movieGlance, movieTurn, populatedShelves, type MovieEntry, type MovieRow, type ShelfHold } from '../src/core/movie-view.ts'
import { swipeStep } from '../src/core/notice-view.ts'
import type { Entry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

// The component receives intact rows. Compare just the displayed fields on
// different pages so these timing tests remain independent of poster metadata.
function preview(...args: Parameters<typeof movieGlance>) {
  const page = movieGlance(...args)
  return page && { label: page.label, titles: page.rows.map(row => row.title), page: page.page, pages: page.pages }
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
  return preview(entries, now, 4)?.label ?? null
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
  const titles = (room: number, entries = FULL): string[] | undefined => preview(entries, 0, room)?.titles
  const first = rows('in_theaters', 4).map((row) => row.title)
  assert.deepEqual(titles(4), first)
  assert.deepEqual(titles(3), first)
  assert.deepEqual(titles(2), first.slice(0, 1))
  assert.deepEqual(titles(5), first.slice(0, 3))
  assert.deepEqual(titles(7), first.slice(0, 3))
  assert.deepEqual(titles(1), first.slice(0, 1))
  assert.deepEqual(titles(0), first.slice(0, 1))
  // A short shelf lists what it has and nothing is made up to fill the card.
  const short = [sensor([...rows('in_theaters', 1), ...rows('plex_movies', 2)])]
  assert.deepEqual(preview(short, 0, 4), { label: THEATERS, titles: ['Sample in_theaters 1'], page: 0, pages: 1 })
  assert.deepEqual(preview(short, GLANCE_MS, 4), { label: MOVIES, titles: ['Sample plex_movies 1', 'Sample plex_movies 2'], page: 0, pages: 1 })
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
    for (const now of [0, 14_999, 15_000, 1_924_000_000_000]) assert.equal(preview(entries, now, 4), null)
  }
})

test('a clock that is not a usable time still shows a reported shelf and never throws', () => {
  for (const now of [Number.NaN, -1, -15_001, Number.POSITIVE_INFINITY]) assert.equal(labelAt(FULL, now), THEATERS)
})

test('the preview reads the entries it is handed and changes none of them', () => {
  const list = Object.freeze(rows('plex_shows', 3).map((row) => Object.freeze(row)))
  const entries = Object.freeze([Object.freeze(sensor(list))])
  assert.deepEqual(preview(entries, 0, 3), { label: SHOWS, titles: list.map(row => row.title), page: 0, pages: 1 })
  // New rows are read the next time, and the earlier answer is not kept.
  assert.deepEqual(preview([sensor(rows('coming_soon', 1))], 0, 3), { label: SOON, titles: ['Sample coming_soon 1'], page: 0, pages: 1 })
  assert.equal(preview([sensor()], 0, 3), null)
  assert.equal(list.length, 3)
})

const source = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const markup = source.replace(/<script[\s\S]*?<\/script>/, '')

const carousel = readFileSync(new URL('../src/views/MovieGlance.svelte', import.meta.url), 'utf8')

test('the Home card uses the shared clock and native sibling buttons outside Arrange', () => {
  for (const [file, code] of [['GroupCard', source], ['MovieGlance', carousel]]) {
    assert.deepEqual(compile(code, { filename: file + '.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [])
  }
  assert.ok(source.includes("if (group === 'movies' && !$detail && !$themeOpen) movieTime = $now"))
  assert.ok(source.includes("group === 'movies' ? movieGlance(entries, movieTime, room, held) : null"))
  assert.match(markup, /\{:else if movies && !\$arrange.on\}\s*<MovieGlance data-testid="movie-glance"[^]*?\{:else\}\s*<button/)
  assert.ok(carousel.includes('aria-label="All movies and shows" onclick={() => show()}>Media &amp; Movies</button>'))
  assert.ok(carousel.includes("{#each movies.rows as row (row.year + '/' + row.title)}"))
  assert.ok(carousel.includes('{#if row.art}<Photo art revision={row.art} />{/if}'))
  assert.ok(carousel.includes('{row.details?.subtitle}'))
  assert.ok(carousel.includes('<Icon name={shelf.icon} />{shelf.tab}'))
  assert.ok(carousel.includes('onclick={() => show(row)}'))
  assert.ok(carousel.includes("detail.set({ title: 'Media & Movies', group: 'movies', movie })"))
  assert.ok(carousel.includes('onclick={() => select(shelf.label)}'))
  assert.ok(carousel.includes('aria-pressed={shelf.label === movies.label}'))
  assert.ok(carousel.includes('aria-label="Previous titles" disabled={!movies.page} onclick={event => turn(-1, event)}'))
  assert.ok(carousel.includes('aria-label="Next titles" disabled={movies.page === movies.pages - 1} onclick={event => turn(1, event)}'))
  assert.ok(markup.includes('select={label => held = { label, page: 0, until: movieDeadline() }}'))
  assert.ok(source.includes('if (button) return button.click()'))
  assert.doesNotMatch(carousel, /setTimeout|setInterval|fetch\(|callService|cardRequest|href|style=|url\(|\{@html/)
})

test('each named category starts on its own first page, holds, then yields to the clock', () => {
  const page = movieGlance(FULL, 0, 4)
  assert.deepEqual(page?.shelves.map(shelf => shelf.tab), ['Theaters', 'Movies', 'Shows', 'Soon'])
  assert.deepEqual(page?.shelves.map(shelf => shelf.icon), ['movies', 'plex', 'plex', 'calendar-clock'])
  for (const shelf of page?.shelves ?? []) {
    const hold = { label: shelf.label, page: 0, until: HOLD_MS }
    const manual = movieGlance(FULL, HOLD_MS - 1, 4, hold)
    assert.deepEqual(manual?.rows, shelf.rows)
    assert.equal(movieGlance(FULL, HOLD_MS, 4, hold)?.label, SHOWS)
  }
  const sparse = movieGlance([sensor(rows('plex_shows', 2))], 0, 4)
  assert.deepEqual(sparse?.shelves.map(shelf => shelf.tab), ['Shows'])
})

test('the card adds no clock, timer, request or action and still opens the detail on a tap', () => {
  assert.doesNotMatch(source, /Date\.now|setTimeout|setInterval|requestAnimationFrame|\bfetch\b|callService|import\((?!'\.\/TimerAlarm\.svelte'\))/)
  assert.equal(markup.match(/<button\b/g)?.length, 1)
  assert.equal(source.match(/\bonclick=/g)?.length, 1)
  assert.ok(source.includes('if (entries.length > 0) detail.set({ title: label, group })'))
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

// Paging. A step is 1 for the next page and -1 for the one before, as a swipe or an arrow key gives it.

/** Ten titles on the first shelf and five on each other one. */
const LONG = [sensor([...rows('in_theaters', 10), ...SHELVES.slice(1).flatMap(([id]) => rows(id, 5))])]
const numbers = (titles: readonly string[] | undefined): number[] => (titles ?? []).map((title) => Number(title.split(' ').at(-1)))

/** Steps taken one after another at one clock time, and what the card then shows. */
function after(entries: readonly MovieEntry[], now: number, room: number, steps: readonly number[], hold: ShelfHold | null = null) {
  for (const step of steps) hold = movieTurn(entries, now, room, hold, step)
  return { hold, glance: preview(entries, now, room, hold) }
}

test('a step shows the next or the previous page of the shelf on show, by the titles the card has room for', () => {
  // Stop with the last poster at the right edge, even for an incomplete final page.
  assert.deepEqual(numbers(preview(LONG, 0, 4)?.titles), [1, 2, 3, 4])
  assert.equal(preview(LONG, 0, 4)?.pages, 3)
  assert.deepEqual(numbers(after(LONG, 0, 4, [1]).glance?.titles), [5, 6, 7, 8])
  assert.deepEqual(numbers(after(LONG, 0, 4, [1, 1]).glance?.titles), [7, 8, 9, 10])
  assert.deepEqual(numbers(after(LONG, 0, 4, [1, 1, -1]).glance?.titles), [5, 6, 7, 8])
  assert.deepEqual(numbers(after(LONG, 0, 5, [1]).glance?.titles), [4, 5, 6])
  assert.equal(after(LONG, 0, 5, [1]).glance?.pages, 4)
  assert.deepEqual(numbers(after(LONG, 0, 2, [1, 1]).glance?.titles), [3])
  assert.equal(after(LONG, 0, 2, [1, 1]).glance?.pages, 10)
  // The shelf does not change: every page is of the shelf that was on show.
  for (const steps of [[1], [1, 1], [1, 1, 1, 1], [-1]]) assert.equal(after(LONG, 0, 4, steps).glance?.label, THEATERS)
  const second = after(LONG, GLANCE_MS, 3, [1]).glance
  assert.deepEqual([second?.label, numbers(second?.titles), second?.page, second?.pages], [MOVIES, [2, 3, 4, 5], 1, 2])
})

test('a step past the first or the last page stays on that page', () => {
  assert.deepEqual(after(LONG, 0, 4, [-1]).glance, { ...preview(LONG, 0, 4) })
  assert.equal(after(LONG, 0, 4, [-1, -1, -1]).hold?.page, 0)
  const end = after(LONG, 0, 4, [1, 1, 1, 1, 1])
  assert.deepEqual([end.hold?.page, numbers(end.glance?.titles)], [2, [7, 8, 9, 10]])
  // One step back from the end is the page before it, however many steps ran into the end.
  assert.deepEqual(numbers(after(LONG, 0, 4, [1, 1, 1, 1, 1, -1]).glance?.titles), [5, 6, 7, 8])
  // A shelf of one page has nowhere to go, and still holds.
  const one = [sensor(rows('plex_movies', 2))]
  assert.deepEqual(after(one, 0, 4, [1]).hold, { label: MOVIES, page: 0, until: HOLD_MS })
  assert.deepEqual(after(one, 0, 4, [-1]).glance, { label: MOVIES, titles: ['Sample plex_movies 1', 'Sample plex_movies 2'], page: 0, pages: 1 })
})

test('every published title is reachable in order and the final page stays full', () => {
  for (const [room, size] of [[2, 1], [4, 4], [6, 3]]) {
    for (let count = 1; count <= SHELF_ROWS; count++) {
      const sourceRows = rows('plex_movies', count)
      const entries = [sensor(sourceRows)]
      const seen = new Set<MovieRow>()
      for (let page = 0; page < Math.ceil(count / size); page++) {
        const glance = movieGlance(entries, 0, room, { label: MOVIES, page, until: HOLD_MS })
        assert.ok(glance)
        assert.equal(glance.page, page)
        assert.equal(glance.rows.length, Math.min(count, size))
        for (const row of glance.rows) seen.add(row)
      }
      assert.deepEqual([...seen], sourceRows)
    }
  }
})

test('the paged shelf stays for thirty seconds of the clock and the turns then go on as before', () => {
  assert.equal(HOLD_MS, 30_000)
  const start = 14_000
  const hold = movieTurn(LONG, start, 4, null, 1)
  assert.deepEqual(hold, { label: THEATERS, page: 1, until: start + HOLD_MS })
  // The clock passes two turns and the shelf and its page stay.
  for (const now of [start, 15_000, 30_000, start + HOLD_MS - 1]) {
    const glance = preview(LONG, now, 4, hold)
    assert.deepEqual([glance?.label, glance?.page, numbers(glance?.titles)], [THEATERS, 1, [5, 6, 7, 8]])
  }
  // At thirty seconds the clock chooses again, exactly as it does without a hold, from the first page.
  for (const now of [start + HOLD_MS, 45_000, 60_000, 75_000]) assert.deepEqual(preview(LONG, now, 4, hold), preview(LONG, now, 4))
  // A later step counts the thirty seconds again, from that step and on the shelf still held.
  const again = movieTurn(LONG, start + 20_000, 4, hold, 1)
  assert.deepEqual(again, { label: THEATERS, page: 2, until: start + 20_000 + HOLD_MS })
  assert.equal(preview(LONG, start + HOLD_MS + 5_000, 4, again)?.label, THEATERS)
  // A step after the hold has ended starts from what the clock shows then.
  assert.deepEqual(movieTurn(LONG, 45_000, 4, hold, 1), { label: SOON, page: 1, until: 45_000 + HOLD_MS })
  // No hold, or a null one, is the plain preview.
  assert.deepEqual(preview(LONG, start, 4, null), preview(LONG, start, 4))
})

test('a hold on titles that changed or went away shows what is reported now', () => {
  const hold: ShelfHold = { label: THEATERS, page: 2, until: HOLD_MS }
  // Fewer titles: the last page that still exists.
  const fewer = [sensor([...rows('in_theaters', 5), ...rows('plex_movies', 2)])]
  assert.deepEqual(preview(fewer, 0, 4, hold), { label: THEATERS, titles: rows('in_theaters', 5).slice(1).map(row => row.title), page: 1, pages: 2 })
  assert.deepEqual(movieTurn(fewer, 0, 4, hold, -1), { label: THEATERS, page: 0, until: HOLD_MS })
  // A card moved to a place with fewer or more rows pages by its new count.
  assert.deepEqual(numbers(preview(LONG, 0, 2, hold)?.titles), [3])
  assert.deepEqual(numbers(preview(LONG, 0, 7, hold)?.titles), [7, 8, 9])
  // The held shelf lists nothing, or is not reported: the clock chooses among the rest.
  const gone = [sensor([...rows('plex_movies', 2), ...rows('coming_soon', 1)])]
  const unreported = [sensor([...rows('in_theaters', 7), ...rows('plex_shows', 2)], { movieCategories: ['plex_shows'] })]
  for (const entries of [gone, unreported]) {
    for (const now of [0, GLANCE_MS]) assert.deepEqual(preview(entries, now, 4, hold), preview(entries, now, 4))
  }
  assert.deepEqual(movieTurn(gone, 0, 4, hold, 1), { label: MOVIES, page: 0, until: HOLD_MS })
  // It is held again if it comes back while the hold lasts.
  assert.equal(preview(LONG, GLANCE_MS, 4, hold)?.label, THEATERS)
  // No title at all: no preview and no hold, at any step.
  for (const entries of [[], [sensor()], [sensor([])], [sensor(undefined, { state: null })]]) {
    assert.equal(preview(entries, 0, 4, hold), null)
    for (const step of [-1, 0, 1]) assert.equal(movieTurn(entries, 0, 4, hold, step), null)
  }
})

test('a hold or a clock that is not usable never throws and falls back to the first page or the plain turns', () => {
  for (const page of [Number.NaN, -3, 1.5, Number.POSITIVE_INFINITY]) {
    const glance = preview(LONG, 0, 4, { label: THEATERS, page, until: HOLD_MS })
    assert.equal(glance?.label, THEATERS)
    assert.ok(glance.titles.length > 0 && Number.isInteger(glance.page) && glance.page >= 0 && glance.page < glance.pages)
  }
  assert.deepEqual(numbers(preview(LONG, 0, 4, { label: THEATERS, page: 1.5, until: HOLD_MS })?.titles), [5, 6, 7, 8])
  // A name that is no shelf, or an end that is not a time, holds nothing.
  for (const hold of [{ label: 'Sample', page: 1, until: HOLD_MS }, { label: THEATERS, page: 1, until: Number.NaN }, { label: THEATERS, page: 1, until: 0 }]) {
    assert.deepEqual(preview(LONG, GLANCE_MS, 4, hold), preview(LONG, GLANCE_MS, 4))
  }
  // Without a usable clock the reported shelf still shows, and a step holds nothing.
  for (const now of [Number.NaN, Number.POSITIVE_INFINITY]) {
    const hold = movieTurn(LONG, now, 4, null, 1)
    assert.equal(preview(LONG, now, 4, hold)?.label, THEATERS)
    assert.deepEqual(preview(LONG, now, 4, hold)?.page, 0)
  }
  // The entries and the hold are read and not changed.
  const frozen = Object.freeze({ label: THEATERS, page: 1, until: HOLD_MS })
  assert.deepEqual(movieTurn(Object.freeze([...LONG]), 0, 4, frozen, 1), { label: THEATERS, page: 2, until: HOLD_MS })
  assert.deepEqual(frozen, { label: THEATERS, page: 1, until: HOLD_MS })
})

test('only a clear sideways swipe is a step, so a tap, a short drag or a scroll pages nothing', () => {
  assert.deepEqual([swipeStep(-80, 0), swipeStep(80, 10)], [1, -1])
  for (const [dx, dy] of [[0, 0], [6, 2], [-40, 0], [-80, 60], [0, -120], [Number.NaN, 0]]) assert.equal(swipeStep(dx ?? 0, dy ?? 0), 0)
})

test('the carousel shares the other paging cards’ swipe, arrow key and tap paths', () => {
  const script = /<script[\s\S]*?<\/script>/.exec(source)?.[0] ?? ''
  const button = /<button\b[\s\S]*?\n>/.exec(markup)?.[0] ?? ''
  assert.ok(carousel.includes('ontouchstart={press} ontouchend={release} ontouchcancel={cancel}'))
  assert.ok(carousel.includes('onkeydown={event => turn(keyStep(event), event)}'))
  assert.ok(button.includes('onkeydown={(event) => turn(keyStep(event), event)}'))
  assert.ok(button.includes('ontouchstart={press}') && button.includes('ontouchend={release}'))
  assert.deepEqual([...markup.matchAll(/\bon[a-z]+=/g)].map((match) => match[0]).sort(), [
    'onclick=', 'oncontextmenu=', 'onkeydown=', 'onpointercancel=', 'onpointerdown=', 'onpointerleave=',
    'onpointerup=', 'ontouchcancel=', 'ontouchend=', 'ontouchstart=',
  ])
  assert.match(script, /function boardInfo[^{]*\{[^}]*\}\): void \{\s*if \(group !== 'board' \|\| \$arrange.on \|\| !entries.length\) return/)
  // One place turns the page: only a card with something to turn, never while arranging, and with the clock
  // every card shares. What a swipe set out to turn is the shelf's name here, before anything of another card.
  assert.ok(script.includes('const mark = $derived(movies?.label ?? countdownMark(reel) ?? noticeMark(notice))'))
  assert.ok(script.includes('if (!step || mark === undefined || $arrange.on) return'))
  assert.equal(script.match(/movieTurn\(/g)?.length, 1)
  assert.ok(script.includes('held = movieTurn(entries, $now, room, held, step, movieDeadline())'))
  assert.ok(script.includes('const dx = at.clientX - start.x, dy = at.clientY - start.y'))
  assert.ok(script.includes('swipeStep(dx, dy)'))
  assert.match(script, /event\.cancelable && mark === start\.label && !\$arrange\.on && Math\.hypot\(dx, dy\) < 9\) \{\s+event\.preventDefault\(\)\s+tap\(event\)/)
  assert.ok(script.includes('if (event.cancelable) event.preventDefault()'))
  assert.ok(script.includes('? { x: at.clientX, y: at.clientY, label: mark, id: at.identifier } : undefined'))
  assert.ok(script.includes('if (mark === start.label) turn(step, event)'))
  assert.ok(script.includes('if ($arrange.on) pickGroup(group)'))
  // The hold lives in the card alone: no store, storage or address is written.
  assert.ok(script.includes('let held: ShelfHold | null = $state.raw(null)'))
  assert.doesNotMatch(source, /localStorage|sessionStorage|location\.|history\.|\.set\((?!\{ title: label, group(?:, boardInfo: true)? \}\))/)
})

test('expiry starts at the gesture even with an older displayed clock sample', () => {
  const until = 14_900 + HOLD_MS
  const held = movieTurn(LONG, 0, 4, null, 1, until)
  assert.equal(preview(LONG, until - 1, 4, held)?.page, 1)
  assert.equal(preview(LONG, until, 4, held)?.page, 0)
})
