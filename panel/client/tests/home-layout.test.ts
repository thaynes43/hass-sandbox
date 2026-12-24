import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import {
  EVERYDAY_LAYOUT,
  layoutKey,
  leadingPlaces,
  loadOrder,
  type StorageLike,
} from '../src/core/layout.ts'
import { resetOrder, saveOrder, swapSlots } from '../src/core/layout-change.ts'

const V2 = ['notifications', 'weather', 'countdown', 'calendar', 'music', 'movies', 'photos', 'garage', 'locks', 'climate', 'cameras', 'health', 'board']
const V3 = ['weather', 'calendar', 'notifications', 'cameras', 'garage', 'locks', 'music', 'movies', 'climate', 'photos', 'health', 'board']
const V5 = ['weather', 'notifications', 'health', 'garage', 'locks', 'cameras', 'climate', 'board', 'calendar', 'movies', 'photos', 'music']
const CONNECT = ['weather', 'music', 'notifications', 'garage', 'locks', 'cameras', 'climate', 'board', 'calendar', 'movies', 'photos', 'health']

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')

function memory(): StorageLike & { data: Map<string, string> } {
  const data = new Map<string, string>()
  return {
    data,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => void data.set(key, value),
    removeItem: (key) => void data.delete(key),
  }
}

test('UniFi Connect Home keeps twelve movable groups and three fixed groups', () => {
  const order = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  assert.deepEqual(order, CONNECT)
  assert.deepEqual([...order].sort(), [...V5].sort())
  assert.deepEqual(EVERYDAY_LAYOUT.fixed.map((slot) => slot.id), ['timers', 'lunch', 'schedule'])
  assert.deepEqual(EVERYDAY_LAYOUT.slots.map((slot) => slot.label), [
    'Weather', 'Music', 'Notifications', 'Garage', 'Locks', 'Cameras', 'Climate', 'Vestaboard', 'Calendar', 'Movies', 'Photos', 'Health',
  ])
})

test('only exact old defaults migrate, preserving customized displays and any new explicit return to a prior order', () => {
  const storage = memory()
  const key = layoutKey('d1', EVERYDAY_LAYOUT.id)
  assert.equal(key, 'panel.layout.d1.everyday')
  const load = () => loadOrder(storage, 'd1', EVERYDAY_LAYOUT)
  assert.deepEqual(load(), CONNECT)
  for (const order of [V2, V3, V5, CONNECT]) {
    storage.setItem(key, JSON.stringify({ v: 1, order }))
    assert.deepEqual(load(), CONNECT)
    const custom = swapSlots(order, 'garage', 'health')
    storage.setItem(key, JSON.stringify({ v: 1, order: custom }))
    assert.deepEqual(load(), custom.filter((id) => id !== 'countdown'))
  }
  assert.equal(saveOrder(storage, 'd1', EVERYDAY_LAYOUT, V5), true)
  assert.deepEqual(load(), V5)
  assert.deepEqual(resetOrder(storage, 'd1', EVERYDAY_LAYOUT), CONNECT)
  assert.equal(storage.data.has(key), false)
  assert.deepEqual(load(), CONNECT)
})

test('each movable place has a column and a fit, in reading order, and the fixed groups follow column two', () => {
  const { places, keep, slots } = EVERYDAY_LAYOUT
  assert.equal(places.length, slots.length)
  assert.deepEqual(places.map((place) => place.column), [1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 4, 4])
  assert.deepEqual(places.map((place) => place.fit), [
    'lead', 'regular', 'regular', 'compact', 'half', 'half', 'compact', 'regular', 'regular', 'regular', 'portrait', 'regular',
  ])
  assert.deepEqual(keep, { column: 2, fit: 'snug' })
  assert.equal(leadingPlaces(EVERYDAY_LAYOUT), 7)
})

test("Home's one-line reading does not cut the text of a sheet's cards, which are also called .fact", () => {
  const css = read('../src/styles/kitchen.css').replace(/\/\*[\s\S]*?\*\//g, '')
  const loose = [...css.matchAll(/([^{}]+)\{[^{}]*(?:nowrap|font-)[^{}]*\}/g)].flatMap(([, list]) => list.split(/,(?![^(]*\))/))
    .map((selector) => selector.trim()).filter((selector) => /^\.fact\b/.test(selector))
  assert.deepEqual(loose, [])
  assert.match(read('../src/views/GroupCard.svelte'), /<span class="fact"/)
  assert.match(read('../src/views/FactCard.svelte'), /<article class="card fact"/)
})

test('Home marks every place with a stable index and its fit, and the stylesheet sizes each one on four columns', () => {
  const home = read('../src/views/Home.svelte')
  assert.match(home, /class="place" data-place=\{place\} data-fit=\{fitOf\(place\)\}/)
  assert.match(home, /class="place" data-place="fixed" data-keep=\{slot\.id\} data-fit=\{EVERYDAY_LAYOUT\.keep\.fit\}/)
  assert.match(home, /class="place" data-place=\{LEAD \+ index\} data-fit=\{fitOf\(LEAD \+ index\)\}/)

  const css = read('../src/styles/kitchen.css').replace(/\/\*[\s\S]*?\*\//g, '')
  const areas = new Map([...css.matchAll(/\.home \.place\[data-(place|keep)='([a-z0-9]+)'\] \{ grid-area: (\d+) \/ (\d+) \/ span (\d+) \/ span (\d+); \}/g)]
    .map(([, kind, id, row, column, rows, columns]) => [`${kind}:${id}`, [row, column, rows, columns].map(Number)]))
  const names = [...EVERYDAY_LAYOUT.slots.map((_, place) => `place:${place}`), ...EVERYDAY_LAYOUT.fixed.map((slot) => `keep:${slot.id}`)]
  assert.deepEqual([...areas.keys()].sort(), [...names].sort())

  // Eight half-columns and 48 steps: every cell is covered exactly once.
  assert.match(css, /grid-template-columns: repeat\(8, minmax\(0, 1fr\)\)/)
  assert.match(css, /grid-template-rows: repeat\(48, minmax\(0, 1fr\)\)/)
  const cells = new Map<string, string>()
  for (const [name, [row, column, rows, columns]] of areas) {
    for (let y = row; y < row + rows; y += 1) {
      for (let x = column; x < column + columns; x += 1) {
        assert.equal(cells.get(`${x},${y}`), undefined, `${name} overlaps ${cells.get(`${x},${y}`)}`)
        assert.ok(x >= 1 && x <= 8 && y >= 1 && y <= 48, `${name} leaves the grid`)
        cells.set(`${x},${y}`, name)
      }
    }
  }
  assert.equal(cells.size, 8 * 48)

  // UniFi Connect puts the check badges directly below the photo at the bottom right.
  const area = (slot: string) => areas.get(`place:${CONNECT.indexOf(slot)}`)!
  assert.deepEqual(area('health'), [36, 7, 13, 2])
  assert.deepEqual(area('music'), [19, 1, 10, 2])
  assert.deepEqual(area('notifications'), [29, 1, 20, 2])
  assert.ok(area('music')[2] < area('notifications')[2])

  // A place starts in the column the layout names, and only the two halves take a single half-column.
  EVERYDAY_LAYOUT.places.forEach((place, index) => {
    const [, column, , columns] = areas.get(`place:${index}`)!
    assert.equal(Math.ceil(column / 2), place.column, `place ${index}`)
    assert.equal(columns, place.fit === 'half' ? 1 : 2, `place ${index}`)
  })
  for (const slot of EVERYDAY_LAYOUT.fixed) assert.equal(Math.ceil(areas.get(`keep:${slot.id}`)![1] / 2), EVERYDAY_LAYOUT.keep.column)
  // Reading order within a column is top to bottom.
  const tops = EVERYDAY_LAYOUT.places.map((place, index) => [place.column, areas.get(`place:${index}`)![0]])
  for (let index = 1; index < tops.length; index += 1) {
    if (tops[index][0] === tops[index - 1][0]) assert.ok(tops[index][1] >= tops[index - 1][1], `place ${index}`)
  }
  // The portrait place is close to 3:4 on the 1920 x 1080 content area (about 460 x 836, 12 px gaps).
  const [, , rows] = areas.get('place:10')!
  const height = rows * (836 + 12) / 48 - 12
  assert.ok(Math.abs(460 / height - 3 / 4) < 0.03, `portrait ${460 / height}`)
})

test('a notice or the Arrange bar keeps to the header, whose keys fit it at every height, and the Schedule shows one whole day while arranging', () => {
  const css = read('../src/styles/kitchen.css').replace(/\/\*[\s\S]*?\*\//g, '')
  assert.match(css, /\.frame header \.banner \{ align-self: stretch; min-height: 0; padding-block: 0; \}/)
  // The header row and its keys, as clamp(min, vh, max): the keys inside the bar are never taller than the row.
  const clamp = (text: string) => text.match(/clamp\((\d+)px, ([\d.]+)vh, (\d+)px\)/)!.slice(1).map(Number)
  const [rowMin, rowVh, rowMax] = clamp(css.match(/\.frame \{\n {2}grid-template-rows: (clamp\([^)]*\))/)![1])
  const [keyMin, keyVh, keyMax] = clamp(css.match(/\.frame header \.chip \{ min-height: (clamp\([^)]*\))/)![1])
  for (let height = 600; height <= 1440; height += 10) {
    const row = Math.min(rowMax, Math.max(rowMin, rowVh * height / 100))
    const key = Math.min(keyMax, Math.max(keyMin, keyVh * height / 100))
    assert.ok(key <= row, `${height}: a key of ${key} in a row of ${row}`)
  }
  // Two days do not fit under the heading and its "Stays here" at 720 or 1080 (38 and 65 px for both, measured).
  assert.match(read('../src/views/ScheduleGlance.svelte'), /:global\(\[data-arr\]\) \.rotation-row \+ \.rotation-row \{ display: none; \}/)
  // Beside a connection notice at 1280 the Arrange bar had 271 px and its words read "Tap two…" (measured); the date
  // and "Update ready" (the header's only span.chip) give way while both are there.
  assert.match(css, /\.frame header:has\(\.beside\) :is\(\.date, span\.chip\) \{ display: none; \}/)
})

test('a card that stopped keeps its words and its key inside its place, in the type of the cards beside it', () => {
  const css = read('../src/styles/glance.css').replace(/\/\*[\s\S]*?\*\//g, '')
  // At 1280x720 the tile ran out of every place under 232 px (eight of twelve) and out of the half-width ones by
  // 339 px, and in the dark mode its words lay under the next card (measured). Now it scrolls where a place is short.
  assert.match(css, /\.home \.place > \.stack\.fail \{ gap: 4px; padding: clamp\(8px, 1\.5vh, 16px\); overflow: auto; font: 400 clamp\(13px, min\(1\.02vw, 1\.7vh\), 18px\)\/1\.24 var\(--font\); \}/)
  assert.match(css, /\.home \.place > \.stack\.fail > h2 \{ font: 500 1\.15em\/1\.2 var\(--font\); \}/)
  // The tile is shell/Lost.svelte; a card is never .stack, so the rule reaches no other card on a place.
  assert.match(read('../src/shell/Lost.svelte'), /<div class="card stack fail"/)
  assert.doesNotMatch(read('../src/views/GroupCard.svelte'), /class="card group[^"]*\bstack\b/)
  // The type and the inset are a card's own (app.css .group).
  const app = read('../src/styles/app.css')
  assert.match(app, /--text: clamp\(13px, min\(1\.02vw, 1\.7vh\), 18px\);/)
  assert.match(app, /--pad: clamp\(8px, 1\.5vh, 16px\);/)
})
