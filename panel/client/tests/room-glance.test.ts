import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { staleNotice } from '../src/core/status.ts'
import { roomGlance } from '../src/core/room-glance.ts'
import { describe, readView, type EntryCache } from '../src/core/view-model.ts'

// Synthetic gateway entries. The gateway writes the words of a fact (gateway/tests/test_room_glance.py);
// the display label deliberately says nothing useful.
function fact(glanceOrder: number, group: string, text: string, tone = 'idle', kind = 'sensor') {
  const bank = { light: 'lights', cover: 'covers', lock: 'doors', media_player: 'media' }[kind] ?? 'sensors'
  return { glanceOrder, glanceLabel: 'Plain name', glance: { group, text, tone }, kind, state: 'on', attributes: {}, group: bank, label: 'Other room' }
}

function texts(room: string, model: Record<string, unknown>, cache?: EntryCache) {
  return roomGlance(readView('rooms/' + room, model, cache).entries).map(item => item.text)
}

// The gateway's test reads the same file, so the header and the tile say the same of one device.
test('a tile says of a state what the gateway says in the header', () => {
  const words = JSON.parse(readFileSync(new URL('room-words.json', import.meta.url), 'utf8')) as (string | null)[][]
  assert.ok(words.length > 40)
  for (const [kind, state, device_class, unit_of_measurement, value, tone] of words) {
    const attributes = { ...(device_class && { device_class }), ...(unit_of_measurement && { unit_of_measurement }) }
    const group = fact(1, '', '', '', String(kind)).group
    const [entry] = readView('rooms/primary', { row: { kind, state, attributes, group, label: 'Made-up' } }).entries
    const reading = describe(entry, 0)
    assert.deepEqual([reading.value, reading.tone], [value, tone], `${kind} ${state} ${device_class}`)
  }
})

test('named readings stand in gateway order, whatever order their rows come in, and follow each change', () => {
  const model = {
    a: fact(6, 'Closet', 'Open', 'on', 'binary_sensor'),
    b: fact(4, 'Bath', '58% Hum'),
    c: fact(2, 'Bedroom', '695 ppm'),
    d: fact(3, 'Bath', '20.6°C'),
    e: fact(1, 'Bedroom', '71°F'),
    f: fact(5, 'Bath', '123 ppb VOC'),
    g: { ...fact(0, 'Target', '85°F'), label: 'Bedroom temperature' },
  }
  const cache: EntryCache = new WeakMap()
  const expected = ['Bedroom 71°F', '695 ppm', 'Bath 20.6°C', '58% Hum', '123 ppb VOC', 'Closet Open']
  assert.deepEqual(texts('primary', model, cache), expected)
  const changed = { ...model, a: fact(6, 'Closet', 'Closed', 'idle', 'binary_sensor'), c: fact(2, 'Bedroom', '800 ppm') }
  assert.deepEqual(texts('primary', changed, cache), expected.with(1, '800 ppm').with(5, 'Closet Closed'))
  const view = readView('rooms/primary', changed, cache)
  assert.equal(view.byGroup.sensors.length, 7)
  assert.deepEqual(view.entries.map(e => e.key), Object.keys(model))
})

test('one heading stands before the first reading shown of each group', () => {
  const model = {
    a: fact(1, 'Hall', '73 lx'),
    b: fact(2, 'Hall', 'Vacant', 'idle', 'binary_sensor'),
    c: fact(3, 'Hall', 'Shade Open', 'idle', 'cover'),
    d: fact(4, 'Yard', '27°F'),
    e: fact(5, 'Yard', 'Lamp On', 'warm', 'light'),
    f: fact(6, 'Laundry', 'Washer Ready'),
  }
  const items = roomGlance(readView('rooms/entrance', model).entries)
  assert.deepEqual(items, [
    { id: 'fact-a', group: 'Hall', head: 'Hall', text: 'Hall 73 lx', tone: 'idle' },
    { id: 'fact-b', group: 'Hall', text: 'Vacant', tone: 'idle' },
    { id: 'fact-c', group: 'Hall', text: 'Shade Open', tone: 'idle' },
    { id: 'fact-d', group: 'Yard', head: 'Yard', text: 'Yard 27°F', tone: 'idle' },
    { id: 'fact-e', group: 'Yard', text: 'Lamp On', tone: 'warm' },
    { id: 'fact-f', group: 'Laundry', head: 'Laundry', text: 'Laundry Washer Ready', tone: 'idle' },
  ])
  // The heading moves to the next reading when the first is hidden or missing, and a missing one names itself.
  assert.deepEqual(texts('entrance', { b: model.b, c: model.c }), ['Hall Vacant', 'Shade Open'])
  assert.deepEqual(texts('entrance', { a: fact(1, 'Hall', 'Plain name Unavailable', 'na'), b: fact(2, 'Hall', 'Plain name Unknown', 'na'), c: model.c }),
    ['Plain name Unavailable', 'Plain name Unknown', 'Hall Shade Open'])
})

test('only a complete safe label and integer rank on a room can select a reading', () => {
  const row = fact(12, 'East-wing', 'Lamp On', 'warm', 'light')
  assert.deepEqual(texts('front-yard', { row }), ['East-wing Lamp On'])
  const invalid = [
    ...[undefined, null, true, '2', 0, -1, 1.5, 13, NaN].map(glanceOrder => ({ glanceOrder })),
    ...[undefined, null, 1, '', ' ', 'A'.repeat(27), 'A\nB', '<A>', 'a_b', 'a.b', 'A/B', 'A&', 'A\u202e'].map(glanceLabel => ({ glanceLabel })),
  ]
  for (const patch of invalid) {
    const view = readView('rooms/front-yard', { row: { ...row, ...patch } })
    assert.equal(view.entries[0].glanceLabel, undefined)
    assert.equal(view.entries[0].glanceOrder, undefined)
    assert.equal(roomGlance(view.entries)[0].text, '1 of 1 light on')
  }
  const home = readView('home', { row: { ...row, group: 'climate' } })
  assert.equal(home.entries[0].glanceLabel, undefined)
  assert.equal(home.entries[0].glanceOrder, undefined)
  assert.equal(readView('diagnostics', { row }).entries[0]?.glanceOrder, undefined)
})

test('the stale warning stays with retained readings and the summary never claims freshness', () => {
  const viewId = 'rooms/shed'
  const model = { a: fact(1, 'Door', 'Closed', 'idle', 'binary_sensor') }
  const held = { viewId, model, stale: true, phase: 'offline' as const, denied: false, available: false }
  assert.match(staleNotice(held, viewId) ?? '', /out of date/)
  assert.deepEqual(texts('shed', model), ['Door Closed'])
  assert.equal(staleNotice(held, 'rooms/primary'), null)
})

test('all twelve named readings are shown and every bound row stays in its bank', () => {
  const words = Array.from({ length: 12 }, (_, i) => `Reading number ${i + 1} is Occupied`)
  const model = Object.fromEntries([
    ...words.map((text, i) => ['item_' + i, fact(i + 1, 'Kids', text, 'on', 'binary_sensor')]),
    ...Array.from({ length: 57 }, (_, i) => ['extra_' + i, {
      label: 'Other reading ' + i, group: 'sensors', kind: 'sensor', state: '1', attributes: {},
    }]),
  ])
  const view = readView('rooms/kids-bedrooms', model)
  assert.deepEqual(roomGlance(view.entries).map(item => item.text), words.with(0, 'Kids ' + words[0]))
  assert.equal(view.byGroup.sensors.length, 69)
  assert.equal(view.entries.length, 69)
})
