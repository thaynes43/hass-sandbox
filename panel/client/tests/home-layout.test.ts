import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import {
  EVERYDAY_LAYOUT,
  layoutKey,
  leadingPlaces,
  loadOrder,
  resetOrder,
  saveOrder,
  swapSlots,
  type StorageLike,
} from '../src/core/layout.ts'

// The default order before the kitchen Home (layout version 3), kept here as a saved order would hold it.
const BEFORE = ['weather', 'calendar', 'notifications', 'cameras', 'garage', 'locks', 'music', 'movies', 'climate', 'photos', 'health', 'board']
const AFTER = ['weather', 'music', 'notifications', 'garage', 'locks', 'cameras', 'climate', 'board', 'calendar', 'movies', 'photos', 'health']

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

test('the default Home order follows the kitchen dashboard, with the same twelve movable and three fixed groups', () => {
  const order = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  assert.notDeepEqual(BEFORE, AFTER)
  assert.deepEqual(order, AFTER)
  assert.deepEqual([...order].sort(), [...BEFORE].sort())
  assert.deepEqual(EVERYDAY_LAYOUT.fixed.map((slot) => slot.id), ['timers', 'lunch', 'schedule'])
  assert.deepEqual(EVERYDAY_LAYOUT.slots.map((slot) => slot.label), [
    'Weather', 'Music', 'Notifications', 'Garage', 'Locks', 'Cameras', 'Climate', 'Board', 'Calendar', 'Movies', 'Photos', 'Health',
  ])
})

test('an order saved before the change still loads as saved, a swap is kept, and reset gives the new default', () => {
  const storage = memory()
  const key = layoutKey('d1', EVERYDAY_LAYOUT.id)
  assert.equal(key, 'panel.layout.d1.everyday')
  // No preference: the new default.
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), AFTER)
  // A preference written by the earlier client, in its stored format.
  storage.setItem(key, JSON.stringify({ v: 1, order: BEFORE }))
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), BEFORE)
  // A swap on the new default is saved and read back unchanged.
  const swapped = swapSlots(AFTER, 'garage', 'health')
  assert.equal(swapped[3], 'health')
  assert.equal(swapped[11], 'garage')
  assert.equal(saveOrder(storage, 'd1', EVERYDAY_LAYOUT, swapped), true)
  assert.deepEqual(JSON.parse(storage.data.get(key)!), { v: 1, order: swapped })
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), swapped)
  assert.deepEqual(resetOrder(storage, 'd1', EVERYDAY_LAYOUT), AFTER)
  assert.equal(storage.data.has(key), false)
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), AFTER)
})

test('each movable place has a column and a fit, in reading order, and the fixed groups follow column two', () => {
  const { places, keep, slots } = EVERYDAY_LAYOUT
  assert.equal(places.length, slots.length)
  assert.deepEqual(places.map((place) => place.column), [1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 4, 4])
  assert.deepEqual(places.map((place) => place.fit), [
    'lead', 'regular', 'regular', 'compact', 'half', 'half', 'snug', 'regular', 'regular', 'regular', 'portrait', 'regular',
  ])
  assert.deepEqual(keep, { column: 2, fit: 'snug' })
  assert.equal(leadingPlaces(EVERYDAY_LAYOUT), 7)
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
