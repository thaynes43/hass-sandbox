import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { StorageLike } from '../src/core/layout.ts'
import {
  loadRoomPreference,
  moveRoomEntry,
  moveRoomSection,
  resetRoomPreference,
  resolveRoomPreference,
  roomOrderKey,
  roomSections,
  saveRoomPreference,
  toggleRoomEntry,
  toggleRoomSummary,
  type RoomSection,
} from '../src/core/room-order.ts'

const ROOM = 'rooms/study-foyer'
const sections: readonly RoomSection[] = [
  { id: 'lights', label: 'Lighting', entries: [{ key: 'a', label: 'Desk lamp' }, { key: 'b', label: 'Ceiling light' }] },
  { id: 'comfort', label: 'Comfort', entries: [{ key: 'c', label: 'Temperature' }, { key: 'd', label: 'Humidity' }], hiddenByDefault: ['d'] },
  { id: 'empty', label: 'Empty heading', entries: [] },
]

function memory(): StorageLike & { data: Map<string, string> } {
  const data = new Map<string, string>()
  return {
    data,
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { data.set(key, value) },
    removeItem: key => { data.delete(key) },
  }
}

const defaults = () => resolveRoomPreference(ROOM, sections, null)

test('reference sections preserve labels and offer hidden reference entries in the editor', () => {
  const preference = defaults()
  assert.deepEqual(preference, { v: 1, room: ROOM, order: ['a', 'b', 'c', 'd'], hidden: ['d'] })
  assert.deepEqual(roomSections(sections, preference).map(section => [section.id, section.entries.map(entry => entry.key)]), [
    ['lights', ['a', 'b']], ['comfort', ['c']],
  ])
  const editor = roomSections(sections, preference, true)
  assert.deepEqual(editor[1].entries.map(entry => entry.key), ['c', 'd'])
  assert.equal(editor[0].label, 'Lighting')
  assert.equal(editor[0].entries[0], sections[0].entries[0])
})

test('entry and heading moves stay in bounds, preserve visibility, and leave inputs unchanged', () => {
  const original = defaults()
  const reversed = moveRoomEntry(ROOM, sections, original, 'b', -1)
  assert.deepEqual(reversed.order, ['b', 'a', 'c', 'd'])
  assert.deepEqual(original, defaults())
  assert.deepEqual(moveRoomEntry(ROOM, sections, reversed, 'b', -1), reversed)
  assert.deepEqual(moveRoomEntry(ROOM, sections, reversed, 'a', 1), reversed)
  assert.deepEqual(moveRoomEntry(ROOM, sections, reversed, 'missing', -1), reversed)
  const moved = moveRoomSection(ROOM, sections, reversed, 'comfort', -1)
  assert.deepEqual(moved.order, ['c', 'd', 'b', 'a'])
  assert.deepEqual(roomSections(sections, moved).map(section => section.id), ['comfort', 'lights'])
  assert.deepEqual(moved.hidden, ['d'])
  assert.deepEqual(moveRoomSection(ROOM, sections, moved, 'comfort', -1), moved)
  assert.deepEqual(moveRoomSection(ROOM, sections, moved, 'missing', 1), moved)
})

test('show hidden defaults, hide whole sections and recover every row without losing order', () => {
  let preference = toggleRoomEntry(ROOM, sections, defaults(), 'd')
  assert.deepEqual(preference.hidden, [])
  preference = moveRoomEntry(ROOM, sections, preference, 'd', -1)
  assert.deepEqual(roomSections(sections, preference)[1].entries.map(entry => entry.key), ['d', 'c'])
  preference = toggleRoomEntry(ROOM, sections, preference, 'a')
  preference = toggleRoomEntry(ROOM, sections, preference, 'b')
  assert.deepEqual(roomSections(sections, preference).map(section => section.id), ['comfort'])
  assert.equal(roomSections(sections, preference, true)[0].entries.length, 2)
  assert.deepEqual(toggleRoomEntry(ROOM, sections, preference, 'missing'), preference)
  preference = toggleRoomEntry(ROOM, sections, preference, 'a')
  assert.deepEqual(roomSections(sections, preference)[0].entries.map(entry => entry.key), ['a'])
})

test('reconciliation discards removed and duplicate keys, adopts new reference visibility and retains shown choices', () => {
  const saved = { v: 1, room: ROOM, order: ['b', 'a', 'd', 'c', 'removed', 'b', 7], hidden: ['a', 'removed', false] }
  const changed: RoomSection[] = [
    { ...sections[0], entries: [{ key: 'a', label: 'Renamed' }, { key: 'e', label: 'New visible' }] },
    { ...sections[1], entries: [...sections[1].entries, { key: 'f', label: 'New hidden' }], hiddenByDefault: ['d', 'f'] },
  ]
  const preference = resolveRoomPreference(ROOM, changed, saved)
  assert.deepEqual(preference, { v: 1, room: ROOM, order: ['a', 'e', 'd', 'c', 'f'], hidden: ['a', 'f'] })
  assert.equal(roomSections(changed, preference, true)[0].entries[0].label, 'Renamed')
  assert.deepEqual(resolveRoomPreference(ROOM, changed, preference), preference)
})

test('stable entry choices follow keys between reference headings without persisting heading identifiers', () => {
  const saved = { ...defaults(), order: ['d', 'c', 'b', 'a'], hidden: ['b'] }
  const regrouped: RoomSection[] = [
    { id: 'new_controls', label: 'Controls', entries: [sections[0].entries[0], sections[1].entries[1]] },
    { id: 'new_readings', label: 'Readings', entries: [sections[0].entries[1], sections[1].entries[0]] },
  ]
  const result = resolveRoomPreference(ROOM, regrouped, saved)
  assert.deepEqual(result.order, ['d', 'a', 'c', 'b'])
  assert.deepEqual(result.hidden, ['b'])
  assert.deepEqual(roomSections(regrouped, result).map(section => section.entries.map(entry => entry.key)), [['d', 'a'], ['c']])
})

test('missing, malformed, unsupported and other-room storage falls back to the reference', () => {
  const storage = memory()
  const key = roomOrderKey('browser', ROOM)
  for (const text of ['', '{oops', 'null', '[]', 'true', '{"v":2,"room":"rooms/study-foyer","order":[],"hidden":[]}',
    '{"v":1,"room":"rooms/primary","order":["d","c","b","a"],"hidden":[]}',
    '{"v":1,"room":"rooms/study-foyer","order":{},"hidden":[]}']) {
    storage.setItem(key, text)
    assert.deepEqual(loadRoomPreference(storage, 'browser', ROOM, sections), defaults(), text)
  }
  assert.deepEqual(loadRoomPreference(null, 'browser', ROOM, sections), defaults())
})

test('storage keeps only available opaque keys, isolated by room and display; reset preserves unrelated choices', () => {
  const storage = memory()
  const preference = { ...defaults(), order: ['b', 'a', 'd', 'c'], hidden: ['a'], names: ['Private name'], readings: ['71°F'] }
  const other = 'rooms/primary'
  storage.setItem('panel.theme', 'theme-choice')
  assert.equal(saveRoomPreference(storage, 'browser', ROOM, sections, preference), true)
  assert.equal(saveRoomPreference(storage, 'browser', other, sections, { ...preference, room: other }), true)
  assert.equal(saveRoomPreference(storage, 'other-display', ROOM, sections, preference), true)
  const text = storage.data.get(roomOrderKey('browser', ROOM))!
  assert.deepEqual(JSON.parse(text), { v: 1, room: ROOM, order: ['b', 'a', 'd', 'c'], hidden: ['a'] })
  assert.ok(!text.includes('Private') && !text.includes('°') && !text.includes('Lighting') && !text.includes('comfort'))
  assert.deepEqual(loadRoomPreference(storage, 'browser', ROOM, sections).order, ['b', 'a', 'd', 'c'])
  assert.deepEqual(resetRoomPreference(storage, 'browser', ROOM, sections), { preference: defaults(), saved: true })
  assert.equal(storage.data.has(roomOrderKey('browser', ROOM)), false)
  assert.equal(storage.data.has(roomOrderKey('browser', other)), true)
  assert.equal(storage.data.has(roomOrderKey('other-display', ROOM)), true)
  assert.equal(storage.data.get('panel.theme'), 'theme-choice')
})

test('storage denial and invalid scopes never prevent local preferences from working', () => {
  const denied: StorageLike = {
    getItem: () => { throw new Error('denied') },
    setItem: () => { throw new Error('denied') },
    removeItem: () => { throw new Error('denied') },
  }
  for (const storage of [null, denied]) {
    assert.deepEqual(loadRoomPreference(storage, 'browser', ROOM, sections), defaults())
    assert.equal(saveRoomPreference(storage, 'browser', ROOM, sections, defaults()), false)
    assert.deepEqual(resetRoomPreference(storage, 'browser', ROOM, sections), { preference: defaults(), saved: false })
  }
  const storage = memory()
  for (const [display, room] of [['invalid/display', ROOM], ['browser', '../private'], ['browser', 'Room label']]) {
    assert.equal(saveRoomPreference(storage, display, room, sections, defaults()), false)
    assert.deepEqual(loadRoomPreference(storage, display, room, sections).order, defaults().order)
  }
  assert.equal(storage.data.size, 0)
})

test('only the first available occurrence of a key is editable and raw entity identifiers are rejected', () => {
  const duplicates: RoomSection[] = [
    { id: 'a', label: 'First', entries: [{ key: 'safe_key', label: 'First' }, { key: 'sensor.private', label: 'Raw' }] },
    { id: 'b', label: 'Second', entries: [{ key: 'safe_key', label: 'Duplicate' }, { key: 'other_key', label: 'Other' }] },
  ]
  const preference = resolveRoomPreference(ROOM, duplicates, null)
  assert.deepEqual(preference.order, ['safe_key', 'other_key'])
  assert.deepEqual(roomSections(duplicates, preference).map(section => section.entries.map(entry => entry.label)), [['First'], ['Other']])
})

const summarySections: readonly RoomSection[] = [
  sections[0],
  {
    id: 'readings', label: 'Readings',
    entries: [{ key: 'temperature', label: 'Temperature' }, { key: 'humidity', label: 'Humidity' }],
    hiddenByDefault: ['temperature', 'humidity'], summaryKeys: ['temperature', 'humidity'],
  },
]

test('summary and tile visibility toggle independently and empty muted choices are omitted', () => {
  const initial = resolveRoomPreference(ROOM, summarySections, null)
  assert.equal('muted' in initial, false)
  assert.deepEqual(initial.hidden, ['temperature', 'humidity'])
  const muted = toggleRoomSummary(ROOM, summarySections, initial, 'temperature')
  assert.deepEqual(muted.muted, ['temperature'])
  assert.deepEqual(muted.hidden, initial.hidden)
  const shown = toggleRoomEntry(ROOM, summarySections, muted, 'temperature')
  assert.deepEqual(shown.hidden, ['humidity'])
  assert.deepEqual(shown.muted, ['temperature'])
  const restored = toggleRoomSummary(ROOM, summarySections, shown, 'temperature')
  assert.equal('muted' in restored, false)
  assert.deepEqual(restored.hidden, ['humidity'])
  assert.equal('muted' in initial, false)
  assert.deepEqual(toggleRoomSummary(ROOM, summarySections, muted, 'a'), muted)
  assert.deepEqual(toggleRoomSummary(ROOM, summarySections, muted, 'missing'), muted)
})

test('summary choices survive save, reload and heading moves using only eligible opaque keys', () => {
  const storage = memory()
  let preference = toggleRoomSummary(ROOM, summarySections, resolveRoomPreference(ROOM, summarySections, null), 'humidity')
  preference = moveRoomSection(ROOM, summarySections, preference, 'readings', -1)
  assert.equal(saveRoomPreference(storage, 'browser', ROOM, summarySections, preference), true)
  assert.deepEqual(loadRoomPreference(storage, 'browser', ROOM, summarySections), preference)
  assert.deepEqual(JSON.parse(storage.data.get(roomOrderKey('browser', ROOM))!).muted, ['humidity'])
  const restored = toggleRoomSummary(ROOM, summarySections, preference, 'humidity')
  assert.equal(saveRoomPreference(storage, 'browser', ROOM, summarySections, restored), true)
  assert.equal('muted' in JSON.parse(storage.data.get(roomOrderKey('browser', ROOM))!), false)
})

test('summary reconciliation rejects unknown, removed, invalid and non-summary muted keys', () => {
  const initial = resolveRoomPreference(ROOM, summarySections, null)
  const saved = { ...initial, muted: ['humidity', 'humidity', 'removed', 'sensor.private', 'a', false, 7] }
  assert.deepEqual(resolveRoomPreference(ROOM, summarySections, saved).muted, ['humidity'])
  const noHumidity = summarySections.map(section => ({ ...section, entries: section.entries.filter(entry => entry.key !== 'humidity') }))
  assert.equal('muted' in resolveRoomPreference(ROOM, noHumidity, saved), false)
  const noSummary = summarySections.map(section => ({ ...section, summaryKeys: [] }))
  assert.equal('muted' in resolveRoomPreference(ROOM, noSummary, saved), false)
  assert.equal('muted' in resolveRoomPreference(ROOM, summarySections, { ...initial, muted: 'humidity' }), false)
})

test('staged summary reset leaves storage intact and saved reset restores both visibility defaults', () => {
  const storage = memory()
  const initial = resolveRoomPreference(ROOM, summarySections, null)
  const changed = toggleRoomEntry(ROOM, summarySections,
    toggleRoomSummary(ROOM, summarySections, initial, 'humidity'), 'temperature')
  assert.equal(saveRoomPreference(storage, 'browser', ROOM, summarySections, changed), true)
  const staged = resolveRoomPreference(ROOM, summarySections, null)
  assert.deepEqual(staged, initial)
  assert.deepEqual(loadRoomPreference(storage, 'browser', ROOM, summarySections), changed)
  assert.deepEqual(resetRoomPreference(storage, 'browser', ROOM, summarySections), { preference: initial, saved: true })
  assert.deepEqual(loadRoomPreference(storage, 'browser', ROOM, summarySections), initial)
  assert.equal(storage.data.has(roomOrderKey('browser', ROOM)), false)
})
