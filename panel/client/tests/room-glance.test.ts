import assert from 'node:assert/strict'
import test from 'node:test'
import { staleNotice } from '../src/core/status.ts'
import { roomGlance } from '../src/core/room-glance.ts'
import { readView, type EntryCache } from '../src/core/view-model.ts'

// Synthetic gateway entries. The display label deliberately says nothing useful.
function fact(glanceOrder: number, glanceLabel: string, kind: string, state: string | null, attributes = {}, group = 'sensors') {
  return { glanceOrder, glanceLabel, kind, state, attributes, group, label: 'Other room' }
}

function meter(order: number, name: string, state: string, device_class: string, unit_of_measurement: string) {
  return fact(order, name, 'sensor', state, { device_class, unit_of_measurement })
}

function texts(room: string, model: Record<string, unknown>, cache?: EntryCache) {
  return roomGlance(readView('rooms/' + room, model, cache).entries).map(item => item.text)
}

test('Primary keeps individual readings in gateway order, separate from other temperatures and targets', () => {
  const model = {
    a: fact(6, 'Closet', 'binary_sensor', 'on', { device_class: 'opening' }),
    b: meter(4, 'Bath RH', '58', 'humidity', '%'),
    c: meter(2, 'Bedroom CO2', '695', 'carbon_dioxide', 'ppm'),
    d: meter(3, 'Bath', '20.6', 'temperature', '°C'),
    e: meter(1, 'Bedroom', '71.26', 'temperature', '°F'),
    f: meter(5, 'Bath VOC', '123', 'volatile_organic_compounds_parts', 'ppb'),
    g: { ...meter(0, 'Target', '85', 'temperature', '°F'), label: 'Bedroom temperature' },
  }
  const cache: EntryCache = new WeakMap()
  const expected = ['Bedroom 71°F', 'Bedroom CO2 695 ppm', 'Bath 20.6°C', 'Bath RH 58%', 'Bath VOC 123 ppb', 'Closet Open']
  assert.deepEqual(texts('primary', model, cache), expected)
  const changed = { ...model, a: { ...model.a, state: 'off' }, c: { ...model.c, state: '800' } }
  assert.deepEqual(texts('primary', changed, cache), expected.with(1, 'Bedroom CO2 800 ppm').with(5, 'Closet Closed'))
  const view = readView('rooms/primary', changed, cache)
  assert.equal(view.byGroup.sensors.length, 7)
  assert.deepEqual(view.entries.map(e => e.key), Object.keys(model))
})

test("a room reads in the Connect card's words, one heading per group", () => {
  const say = (order: number, glanceText: string, kind: string, state: string | null, attributes = {}, group = 'sensors') =>
    ({ ...fact(order, `Plain name ${order}`, kind, state, attributes, group), glanceText })
  const lux = { device_class: 'illuminance', unit_of_measurement: 'lx' }
  const warmth = { device_class: 'temperature', unit_of_measurement: '°F' }
  const model = {
    a: say(1, 'Hall: {}', 'sensor', '73', lux),
    // The gateway names the state: neither "Clear" nor "Off" is left to a guess from the device class.
    b: say(2, 'Hall: Vacant', 'binary_sensor', 'off', { device_class: 'occupancy' }),
    c: say(3, 'Hall: Shade {}', 'cover', 'open', { device_class: 'shade' }, 'covers'),
    d: say(4, 'Yard: {}', 'sensor', '27.1', warmth),
    e: say(5, 'Yard: {} Hum', 'sensor', '52.6', { device_class: 'humidity', unit_of_measurement: '%' }),
    f: say(6, 'Yard: Daylight', 'binary_sensor', 'off'),
    g: say(7, 'Yard: Lamp {}', 'light', 'on', {}, 'lights'),
    h: say(8, 'Yard: Spa Connected', 'binary_sensor', 'on'),
    i: say(9, 'Laundry: Washer Ready', 'sensor', 'Ready'),
  }
  assert.deepEqual(texts('entrance', model), ['Hall 73 lx', 'Vacant', 'Shade Open', 'Yard 27°F', '53% Hum', 'Daylight',
    'Lamp On', 'Spa Connected', 'Laundry Washer Ready'])
  const items = roomGlance(readView('rooms/entrance', model).entries)
  assert.deepEqual(items.map(item => item.head), ['Hall', undefined, undefined, 'Yard', undefined, undefined, undefined, undefined, 'Laundry'])
  assert.deepEqual(items.map(item => item.group), ['Hall', 'Hall', 'Hall', ...Array(5).fill('Yard'), 'Laundry'])
  assert.deepEqual(items.map(item => item.tone), ['idle', 'idle', 'idle', 'idle', 'idle', 'idle', 'warm', 'idle', 'idle'])
  // The heading moves to the next reading when the first is hidden or missing, and a missing one names itself.
  const rest = Object.fromEntries(Object.entries(model).filter(([key]) => key !== 'a'))
  assert.deepEqual(texts('entrance', rest).slice(0, 2), ['Hall Vacant', 'Shade Open'])
  assert.deepEqual(texts('entrance', { a: { ...model.a, state: null }, b: { ...model.b, state: null, unknown: true, glanceText: 'Hall: {}' }, c: model.c }),
    ['Plain name 1 Unavailable', 'Plain name 2 Unknown', 'Hall Shade Open'])
  for (const glanceText of [7, null, '', 'Hall', 'hall: {}', 'Hall: <b>', 'Hall: ' + 'A'.repeat(41)]) {
    assert.deepEqual(texts('entrance', { a: { ...model.a, glanceText } }), ['Plain name 1 73 lx'])
  }
})

test('Kitchen reports the actual player state and shade direction even with a retained media title', () => {
  const model = {
    a: meter(1, 'Kitchen', '0', 'illuminance', 'lx'),
    b: fact(2, 'Shade', 'cover', 'opening', { current_position: 60 }, 'covers'),
    c: fact(3, 'Player', 'media_player', 'paused', { media_title: 'Old track' }, 'media'),
  }
  assert.deepEqual(texts('kitchen-dining', model), ['Kitchen 0 lx', 'Shade Opening', 'Player Paused'])
  const changed = { ...model, b: { ...model.b, state: 'closed' }, c: { ...model.c, state: 'playing' } }
  assert.deepEqual(texts('kitchen-dining', changed), ['Kitchen 0 lx', 'Shade Closed', 'Player Playing'])
  assert.deepEqual(texts('kitchen-dining', { c: { ...model.c, state: null, unknown: true } }), ['Player Unknown'])
})

test('Garage keeps both covers and the lock distinct on changes and loss of state', () => {
  const left = fact(1, 'Bay A', 'cover', 'open', {}, 'covers')
  const right = fact(2, 'Bay B', 'cover', 'closed', {}, 'covers')
  const lock = fact(3, 'Side', 'lock', 'locked', {}, 'doors')
  const room = 'driveway-garage'
  assert.deepEqual(texts(room, { left, right, lock }), ['Bay A Open', 'Bay B Closed', 'Side Locked'])
  assert.deepEqual(texts(room, {
    left: { ...left, state: 'closing' }, right: { ...right, state: null }, lock: { ...lock, state: 'jammed' },
  }), ['Bay A Closing', 'Bay B Unavailable', 'Side Jammed'])
  assert.deepEqual(texts(room, { left: { ...left, state: 'stopped' }, lock: { ...lock, state: 'unknown' } }), ['Bay A Unknown', 'Side Unknown'])
})

test('only a complete safe label and integer rank on a room can select a reading', () => {
  const row = fact(12, 'East-wing (2)', 'light', 'on', {}, 'lights')
  assert.deepEqual(texts('front-yard', { row }), ['East-wing (2) On'])
  assert.deepEqual(texts('front-yard', { row: { ...row, glanceLabel: 'A'.repeat(26) } }), ['A'.repeat(26) + ' On'])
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

test('unavailable, unknown and unclassified readings never gain a state or unit from their names', () => {
  const row = fact(1, 'Closet', 'binary_sensor', 'off')
  assert.deepEqual(texts('primary', { row }), ['Closet Off'])
  assert.deepEqual(texts('primary', { row: { ...row, state: null } }), ['Closet Unavailable'])
  const missing = { ...row, state: null, unknown: true }
  assert.deepEqual(texts('primary', { row: missing }), ['Closet Unknown'])
  assert.deepEqual(texts('primary', { row: fact(1, 'Bath RH', 'sensor', '33') }), ['Bath RH 33'])
  assert.deepEqual(texts('primary', {}), [])
  for (const state of ['-1', '102', 'NaN', '', '0x10']) {
    const view = readView('rooms/primary', { a: meter(1, 'Bath', state, 'humidity', '%') })
    assert.deepEqual(roomGlance(view.entries).map(e => [e.text, e.tone]), [['Bath Unknown', 'na']])
  }
})

test('the stale warning stays with retained readings and the summary never claims freshness', () => {
  const viewId = 'rooms/shed'
  const model = { a: fact(1, 'Door', 'binary_sensor', 'off', { device_class: 'door' }) }
  const held = { viewId, model, stale: true, phase: 'offline' as const, denied: false, available: false }
  assert.match(staleNotice(held, viewId) ?? '', /out of date/)
  assert.deepEqual(texts('shed', model), ['Door Closed'])
  assert.equal(staleNotice(held, 'rooms/primary'), null)
})

test('unmarked rooms keep typed access and air readings without classifying display names', () => {
  const plain = { group: 'sensors', kind: 'sensor', state: '100', label: 'CO2 Closet Bedroom', attributes: {} }
  assert.deepEqual(texts('living-room', { a: plain }), [])
  const air = {
    a: { ...plain, attributes: { device_class: 'carbon_dioxide', unit_of_measurement: 'ppm' } },
    b: { ...plain, attributes: { device_class: 'volatile_organic_compounds_parts', unit_of_measurement: 'ppb' } },
    c: { ...plain, attributes: { device_class: 'volatile_organic_compounds', unit_of_measurement: 'µg/m³' } },
  }
  assert.deepEqual(texts('living-room', air), ['CO₂ 100 ppm', 'VOC 100 ppb', 'VOC 100 µg/m³'])
  assert.deepEqual(texts('living-room', { a: { ...air.a, state: '-1' } }), ['CO₂ unknown'])
  assert.deepEqual(texts('driveway-garage', {
    a: { ...plain, kind: 'cover', group: 'covers', label: 'East', state: 'open', attributes: { device_class: 'garage' } },
    b: { ...plain, kind: 'lock', group: 'doors', label: 'West', state: null },
    c: { ...plain, kind: 'cover', group: 'covers', label: 'North', state: null },
  }), ['East Open', 'West Unavailable', 'North Unavailable'])
})

test('the other room summaries follow their own bound values, including zero and nonnumeric states', () => {
  const cases = [
    ['back-yard', fact(1, 'Link', 'binary_sensor', 'off', { device_class: 'connectivity' }), 'Link Disconnected'],
    ['entrance', meter(1, 'Battery', '0', 'battery', '%'), 'Battery 0%'],
    ['cloffice', meter(1, 'Room', '19', 'temperature', '°C'), 'Room 19°C'],
    ['study-foyer', meter(1, 'Upper', '175', 'illuminance', 'lx'), 'Upper 175 lx'],
    ['living-room', meter(1, 'Air VOC', '38', 'volatile_organic_compounds', 'ppb'), 'Air VOC 38 ppb'],
    ['bed-bath-beyond', fact(1, 'Washer', 'sensor', 'end'), 'Washer End'],
  ] as const
  for (const [room, row, expected] of cases) {
    assert.deepEqual(texts(room, { row }), [expected])
    assert.deepEqual(texts(room, { row: { ...row, state: null, attributes: {} } }), [row.glanceLabel + ' Unavailable'])
  }
})

test('all twelve named readings survive the fallback text budget and every bound row stays in its bank', () => {
  const labels = ['Blue room', 'Pink room', 'Kids bath', 'Bath motion', 'Blue occupancy', 'Pink occupancy',
    'Blue closet', 'Pink closet', 'Bath door', 'Landing motion', 'Blue presence', 'Pink presence']
  const model = Object.fromEntries([
    ...labels.map((label, i) => ['item_' + i, fact(i + 1, label, 'binary_sensor', 'on', { device_class: 'occupancy' })]),
    ...Array.from({ length: 57 }, (_, i) => ['extra_' + i, {
      label: 'Other reading ' + i, group: 'sensors', kind: 'sensor', state: '1', attributes: {},
    }]),
  ])
  const view = readView('rooms/kids-bedrooms', model)
  const parts = roomGlance(view.entries)
  assert.deepEqual(parts.map(item => item.text), labels.map(label => label + ' Occupied'))
  assert.ok(parts.map(item => item.text).join(' · ').length > 180)
  assert.equal(view.byGroup.sensors.length, 69)
  assert.equal(view.entries.length, 69)
})

test('maximum length named facts stay bounded individually without omitting later readings', () => {
  const model = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [
    'item_' + i, fact(i + 1, 'W'.repeat(26), 'sensor', 'W'.repeat(100)),
  ]))
  const parts = roomGlance(readView('rooms/primary', model).entries)
  assert.equal(parts.length, 12)
  assert.ok(parts.every(item => item.text.length === 59 && item.text.endsWith('…')))
})

test('unnamed fallback summaries retain their 180 character limit and leave all readings in the bank', () => {
  const model = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [
    'item_' + i, { label: 'Room door ' + i, group: 'doors', kind: 'lock', state: 'unlocked', attributes: {} },
  ]))
  const view = readView('rooms/primary', model)
  const parts = roomGlance(view.entries)
  assert.ok(parts.length > 0 && parts.length < 12)
  assert.ok(parts.map(item => item.text).join(' · ').length <= 180)
  assert.equal(view.byGroup.doors.length, 12)
})
