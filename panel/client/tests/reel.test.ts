import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import { GLANCE_MS, SHELVES, movieGlance, populatedShelves, type MovieEntry, type MovieRow } from '../src/core/movie-view.ts'
import type { Entry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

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
  return movieGlance(entries, now, 4)?.label ?? null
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

test('the card lists one to three titles, in publisher order, as its rows allow', () => {
  const titles = (room: number, entries = FULL): string[] | undefined => movieGlance(entries, 0, room)?.titles
  const first = rows('in_theaters', 4).map((row) => row.title)
  assert.deepEqual(titles(4), first.slice(0, 3))
  assert.deepEqual(titles(3), first.slice(0, 2))
  assert.deepEqual(titles(2), first.slice(0, 1))
  // More rows than three titles are never listed, and one is listed however small the card.
  assert.deepEqual(titles(7), first.slice(0, 3))
  assert.deepEqual(titles(1), first.slice(0, 1))
  assert.deepEqual(titles(0), first.slice(0, 1))
  // A short shelf lists what it has and nothing is made up to fill the card.
  const short = [sensor([...rows('in_theaters', 1), ...rows('plex_movies', 2)])]
  assert.deepEqual(movieGlance(short, 0, 4), { label: THEATERS, titles: ['Sample in_theaters 1'] })
  assert.deepEqual(movieGlance(short, GLANCE_MS, 4), { label: MOVIES, titles: ['Sample plex_movies 1', 'Sample plex_movies 2'] })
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
    for (const now of [0, 14_999, 15_000, 1_924_000_000_000]) assert.equal(movieGlance(entries, now, 4), null)
  }
})

test('a clock that is not a usable time still shows a reported shelf and never throws', () => {
  for (const now of [Number.NaN, -1, -15_001, Number.POSITIVE_INFINITY]) assert.equal(labelAt(FULL, now), THEATERS)
})

test('the preview reads the entries it is handed and changes none of them', () => {
  const list = Object.freeze(rows('plex_shows', 3).map((row) => Object.freeze(row)))
  const entries = Object.freeze([Object.freeze(sensor(list))])
  assert.deepEqual(movieGlance(entries, 0, 3), { label: SHOWS, titles: ['Sample plex_shows 1', 'Sample plex_shows 2'] })
  // New rows are read the next time, and the earlier answer is not kept.
  assert.deepEqual(movieGlance([sensor(rows('coming_soon', 1))], 0, 3), { label: SOON, titles: ['Sample coming_soon 1'] })
  assert.equal(movieGlance([sensor()], 0, 3), null)
  assert.equal(list.length, 3)
})

const source = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const markup = source.replace(/<script[\s\S]*?<\/script>/, '')

test('the Home card reads the preview from the shared clock and wraps it in the agreed hook', () => {
  assert.deepEqual(compile(source, { filename: 'GroupCard.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [])
  assert.ok(source.includes("group === 'movies' ? movieGlance(entries, $now, room) : null"))
  const glance = /\{:else if movies\}\s*(<span data-testid="movie-glance">[\s\S]*?)\{:else\}/.exec(markup)?.[1]
  assert.ok(glance, 'the preview is one branch of the card, before the usual rows')
  assert.ok(glance.includes('{movies.label}'))
  assert.ok(glance.includes('{#each movies.titles as title, at (at)}'))
  assert.ok(glance.includes('{title}'))
  // Text only: spans inside the card's one button, with no picture, action or link of its own.
  assert.deepEqual([...new Set([...glance.matchAll(/<([a-z][\w-]*)/g)].map((tag) => tag[1]))], ['span'])
  assert.doesNotMatch(glance, /\bon[a-z]+=|href|tabindex|role=|style=|url\(|\{@html/)
  assert.equal(source.match(/data-testid="movie-glance"/g)?.length, 1)
})

test('the card adds no clock, timer, request or action and still opens the detail on a tap', () => {
  assert.doesNotMatch(source, /Date\.now|setTimeout|setInterval|requestAnimationFrame|\bfetch\b|callService|import\(/)
  assert.equal(markup.match(/<button\b/g)?.length, 1)
  assert.equal(source.match(/\bonclick=/g)?.length, 1)
  assert.ok(source.includes('else if (entries.length > 0) detail.set({ title: label, group })'))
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
