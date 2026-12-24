import assert from 'node:assert/strict'
import test from 'node:test'
import { describe, isCountingDown, readView, type ViewData } from '../src/core/view-model.ts'
import { populatedShelves } from '../src/core/movie-view.ts'
import { ringing } from '../src/core/timer-chime.ts'

// The gateway sends each field only on the reading it belongs to, whole, bounded and safe to show. Its
// test_home_wire.py and test_school_wire.py hold that contract, with every rule this client once checked
// again. What is left here is the guard: one bad row costs itself at most, and never the rest of Home.

const day = { date: '2026-12-14', said: 'Sunny, high 32°', high: '32°' }
const sky = { value: '30°', detail: '', days: [day] }
const note = { text: 'Plain text', active: true }
const row = { label: 'Test', group: 'health', kind: 'sensor', state: 'ok', attributes: {} }

test('a reading keeps the fields it was sent, under the same names, and one without them has none', () => {
  const sent = {
    a_weather: { ...row, group: 'weather', kind: 'weather', sky, old: 'Updated 6 AM' },
    b_notices: { ...row, group: 'notifications', notices: [note], notificationPaused: true },
    c_ring: { ...row, group: 'timers', kind: 'input_boolean', timerSlot: 1 },
    d_plain: row,
  }
  const { entries, skipped } = readView('home', sent)
  assert.equal(skipped, 0)
  assert.deepEqual(entries, Object.entries(sent).map(([key, raw]) => ({ key, raw, ...raw })))
})

test('a reading Home Assistant calls unknown says so and has no value', () => {
  const [entry] = readView('home', { a: { ...row, state: null, unknown: true } }).entries
  assert.deepEqual([entry.state, describe(entry, 0).value, describe(entry, 0).tone], ['unknown', 'Unknown', 'na'])
})

test('a row without a plain key, or that is no row at all, is left out', () => {
  for (const key of ['', 'A', '1a', 'a-b', 'a.b', '../a', 'a/b', 'a?b', 'a%2f', 'a'.repeat(41), '__proto__x', 'ä']) {
    assert.deepEqual([readView('home', { [key]: row }).entries, readView('home', { [key]: row }).skipped], [[], 1], key)
  }
  for (const raw of [null, 5, 'x', [row], { ...row, attributes: null }, { ...row, attributes: [1] }]) {
    assert.equal(readView('home', { a: raw }).skipped, 1, JSON.stringify(raw))
  }
})

test('a row that names no group, or a group nobody has, is left out', () => {
  // The last three are names every plain object answers to.
  for (const group of ['', 'Weather', 'weather ', 'kitchen', 5, null, undefined, ['weather'], 'toString', 'constructor', '__proto__']) {
    const view = readView('home', { a: row, bad: { ...row, group } })
    assert.deepEqual([view.entries.map(({ key }) => key), view.skipped], [['a'], 1], String(group))
  }
})

test('a row whose name, kind or state is no text is left out', () => {
  for (const field of ['label', 'kind', 'state']) {
    for (const value of [undefined, 5, true, {}, ['x']]) {
      assert.equal(readView('home', { bad: { ...row, [field]: value } }).skipped, 1, `${field} ${JSON.stringify(value)}`)
    }
  }
  assert.equal(readView('home', { a: { ...row, state: null } }).skipped, 0, 'null is a reading that is not there')
})

test('a part of another shape is left out, and its reading stays', () => {
  const countdown = { title: 'Trip', text: '', target: '2031-02-01T00:00:00Z', active: true }
  const school = { when: 'Today', title: 'Made up', text: 'Soup', day: null, icons: ['music'] }
  const card = { today: '2031-01-06', when: '', title: '', flag: '', note: '', rows: [school] }
  const parts: Record<string, [good: unknown, ...bad: unknown[]]> = {
    sky: [sky, [sky], ...[undefined, day, [day, null], [{ ...day, date: 5 }], [{ date: day.date }], [[day]], { length: 1 }].map((days) => ({ ...sky, days })), { ...sky, value: 30 }],
    notices: [[note], note, [note, 'x'], [{ ...note, text: null }], [{}]],
    countdowns: [[countdown], countdown, [{ ...countdown, title: 5 }], [{ ...countdown, text: undefined }], [{ ...countdown, target: null }], [null]],
    schoolCard: [card, [card], { ...card, rows: school }, { ...card, rows: [null] }, { ...card, rows: [{ ...school, icons: 'music' }] }, { ...card, rows: [{ ...school, icons: [5] }] }],
    boardFrame: [' '.repeat(132), 5, [' '], {}],
    boardStatus: [{ source: 'Weather' }, null, [], 'x'],
    details: [{ tilt: 40 }, null, [], 'x', 5],
    said: [{ value: 'Fine', detail: '', tone: 'on' }, null, [], 'x', {}, { value: 5 }, { detail: 'x' }],
  }
  for (const [part, [good, ...bad]] of Object.entries(parts)) {
    assert.deepEqual(readView('home', { a: { ...row, [part]: good } }).entries[0][part as 'sky'], good, part)
    for (const value of [...bad, undefined]) {
      const raw = { ...row, [part]: value }
      const { entries, skipped } = readView('home', { a: raw })
      assert.deepEqual([entries.length, skipped], [1, 0], `${part} ${JSON.stringify(value)}`)
      assert.ok(!(part in entries[0]) && entries[0].state === 'ok', `${part} ${JSON.stringify(value)}`)
      assert.equal((raw as Record<string, unknown>)[part], value, 'the model itself is never changed')
    }
  }
})

const KINDS: Record<string, string> = {
  weather: 'weather', music: 'media_player', locks: 'lock', cameras: 'camera', timers: 'timer', calendar: 'calendar', climate: 'climate', garage: 'cover',
}
const GROUPS = [...Object.keys(KINDS), 'notifications', 'countdown', 'lunch', 'schedule', 'board', 'movies', 'photos', 'health']
const FIELDS = [
  'label', 'group', 'kind', 'state', 'attributes', 'unknown', 'sky', 'more', 'old', 'notices', 'idleArt', 'countdowns', 'movieRows', 'movieCategories',
  'boardFrame', 'boardStatus', 'photoFilter', 'photoRevision', 'photoRail', 'lastFetch', 'schoolCard', 'timerSlot', 'pending', 'cameraName', 'healthReport', 'details', 'said',
]
const BROKEN = [undefined, null, 5, Number.NaN, true, 'x', '', {}, [], [null], [{}], { length: 3 }]

/** All that reads Home outside a card, where nothing else would catch a fault. */
function readsOutside(view: ViewData): void {
  view.entries.some(isCountingDown)
  populatedShelves(view.byGroup.movies ?? [])
  ringing(view, { epoch: 1, viewId: 'home', requestedViewId: 'home', phase: 'live', available: true, stale: false, denied: false, grants: ['x'] })
}

test('one broken field costs its own row at most, wherever it stands', () => {
  let left = 0
  for (const group of GROUPS) {
    for (const field of FIELDS) {
      for (const value of BROKEN) {
        const bad = { ...row, group, kind: KINDS[group] ?? 'sensor', [field]: value }
        const view = readView('home', { a_good: row, bad, z_good: { ...row, group: 'weather' } })
        const name = `${group} ${field} ${JSON.stringify(value)}`
        assert.deepEqual(view.entries.filter(({ key }) => key !== 'bad').map(({ key }) => key), ['a_good', 'z_good'], name)
        assert.equal(view.entries.length + view.skipped, 3, name)
        assert.doesNotThrow(() => readsOutside(view), name)
        // What stays can be put into words at any time, on Home and in a room.
        assert.doesNotThrow(() => view.entries.map((entry) => describe(entry, Date.UTC(2031, 0, 6))), name)
        left += view.skipped
      }
    }
  }
  assert.ok(left > 100, 'some of these really are left out')
  for (const slots of [undefined, null, 5, 'x', {}]) assert.equal(readView('rooms/entrance', { a: row, ringingSlots: slots }).ringingSlots, undefined)
})
