import assert from 'node:assert/strict'
import { env } from 'node:process'
import test, { after } from 'node:test'
import type { Entry, ViewData } from '../src/core/view-model.ts'

// When a garage cover last changed (OP1292). Every key, label, state and time below is made up.

// The clock formats are built when the module loads, so the zone is set before it is imported.
const ZONE = 'America/New_York'
const previousZone = env.TZ
env.TZ = ZONE
after(() => {
  if (previousZone === undefined) delete env.TZ
  else env.TZ = previousZone
})
const { attributeRows } = await import('../src/core/attribute-rows.ts')
const { describe, readView } = await import('../src/core/view-model.ts')
const { accessView } = await import('../src/core/access-sheet.ts')

const timeText = (at: number): string => new Intl.DateTimeFormat(undefined, { timeZone: ZONE, hour: 'numeric', minute: '2-digit' }).format(at)
const dayText = (at: number): string =>
  new Intl.DateTimeFormat(undefined, { timeZone: ZONE, weekday: 'short', hour: 'numeric', minute: '2-digit' }).format(at)

/** 9:30 in the morning on 6 May 2031 in New York. */
const NOW = Date.UTC(2031, 4, 6, 13, 30)
/** 8:05 that morning in New York. */
const CHANGED = '2031-05-06T12:05:09Z'
const CHANGED_AT = Date.UTC(2031, 4, 6, 12, 5, 9)
const ROW = 'Last changed'

type Raw = Record<string, unknown>

function cover(state: unknown = 'closed', changed: unknown = CHANGED, more: Raw = {}): Raw {
  return { label: 'Sample door', group: 'garage', kind: 'cover', state, attributes: { device_class: 'garage', last_changed: changed }, ...more }
}

function read(model: Record<string, Raw>, viewId = 'home'): ViewData {
  return readView(viewId, model)
}

function only(raw: Raw, viewId = 'home'): Entry {
  const view = read({ a01: raw }, viewId)
  assert.equal(view.skipped, 0)
  assert.equal(view.entries.length, 1)
  return view.entries[0]
}

function rowNames(entry: Entry, now = NOW): string[] {
  return attributeRows(entry, now).map(([name]) => name)
}

test('a garage cover in a state of its own shows when it last changed as a local time', () => {
  for (const state of ['open', 'closed', 'opening', 'closing']) {
    const entry = only(cover(state))
    assert.equal(entry.attributes.last_changed, CHANGED, state)
    assert.deepEqual(
      attributeRows(entry, NOW),
      [
        [ROW, timeText(CHANGED_AT)],
        ['Type', 'Garage'],
      ],
      state,
    )
  }
  // The device class is not what earns the row: the kind and the group are.
  const plain = only({ label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', attributes: { last_changed: CHANGED } })
  assert.deepEqual(attributeRows(plain, NOW), [[ROW, timeText(CHANGED_AT)]])
  // The first and the last second the gateway can send are both real times.
  for (const edge of ['2000-01-01T00:00:00Z', '2099-12-31T23:59:59Z', '2032-02-29T23:59:59Z']) {
    assert.equal(only(cover('open', edge)).attributes.last_changed, edge, edge)
  }
})

test('the time is a detail row only: the reading and the tile say what they said without it', () => {
  const withTime = only(cover('open'))
  const without = only({ label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', attributes: { device_class: 'garage' } })
  assert.deepEqual(describe(withTime, NOW), describe(without, NOW))

  const [tile] = accessView([withTime], NOW).tiles
  const [bare] = accessView([without], NOW).tiles
  assert.deepEqual(tile.rows, attributeRows(withTime, NOW))
  assert.deepEqual(
    [tile.status, tile.value, tile.lines, tile.tone, tile.flag, tile.note],
    [bare.status, bare.value, bare.lines, bare.tone, bare.flag, bare.note],
  )
  assert.deepEqual(bare.rows, [['Type', 'Garage']])
})

test('the weekday is added when the change was on another local day, across midnight, a year and a clock change', () => {
  const shown = (changed: string, now: number): string => {
    const rows = attributeRows(only(cover('closed', changed)), now)
    assert.equal(rows[0][0], ROW)
    return rows[0][1]
  }

  // 11:59:59 at night on 5 May in New York is already 6 May in UTC.
  const late = '2031-05-06T03:59:59Z'
  const lateAt = Date.UTC(2031, 4, 6, 3, 59, 59)
  assert.notEqual(timeText(lateAt), dayText(lateAt))
  // Half a second later it is still the same local day: the time alone.
  assert.equal(shown(late, lateAt + 500), timeText(lateAt))
  // At local midnight it was yesterday: the weekday is added.
  assert.equal(shown(late, lateAt + 1000), dayText(lateAt))
  assert.equal(shown(late, lateAt + 1000 + 86_400_000 * 7), dayText(lateAt))

  // A change at local midnight reads as today until the next midnight.
  const midnight = '2031-05-06T04:00:00Z'
  const midnightAt = Date.UTC(2031, 4, 6, 4)
  assert.equal(shown(midnight, midnightAt), timeText(midnightAt))
  assert.equal(shown(midnight, midnightAt + 86_399_999), timeText(midnightAt))
  assert.equal(shown(midnight, midnightAt + 86_400_000), dayText(midnightAt))
  // A display whose clock is a day behind does not call it today either.
  assert.equal(shown(midnight, midnightAt - 1), dayText(midnightAt))

  // The last second of the year, read one second into the next.
  const yearEnd = '2032-01-01T04:59:59Z'
  const yearEndAt = Date.UTC(2032, 0, 1, 4, 59, 59)
  assert.equal(shown(yearEnd, yearEndAt), timeText(yearEndAt))
  assert.equal(shown(yearEnd, yearEndAt + 1000), dayText(yearEndAt))

  // The hour that repeats when the clocks go back on 2 November 2031 is one local day.
  const repeated = '2031-11-02T05:30:00Z'
  const repeatedAt = Date.UTC(2031, 10, 2, 5, 30)
  assert.equal(shown(repeated, repeatedAt + 3_600_000), timeText(repeatedAt))
  // That day is 25 hours long: 24 hours after its midnight is still the same day.
  const longDay = '2031-11-02T04:00:00Z'
  const longDayAt = Date.UTC(2031, 10, 2, 4)
  assert.equal(shown(longDay, longDayAt + 86_400_000), timeText(longDayAt))
  assert.equal(shown(longDay, longDayAt + 90_000_000), dayText(longDayAt))

  // What is shown is never the text that was sent.
  for (const now of [lateAt + 500, lateAt + 1000]) assert.doesNotMatch(shown(late, now), /\d{4}-\d\d|T\d\d:|Z$/)
})

test('a time that is not exactly one real UTC second is dropped, and the door reads as before', () => {
  const malformed: unknown[] = [
    '1999-12-31T23:59:59Z',
    '2100-01-01T00:00:00Z',
    '',
    ' ',
    'garbage',
    'unavailable',
    'unknown',
    'None',
    'null',
    '0',
    '1935835509',
    '2031-05-06',
    '2031-05-06T12:05Z',
    '2031-05-06T12:05:09',
    '2031-05-06 12:05:09Z',
    '2031-05-06 12:05:09',
    '2031-05-06t12:05:09Z',
    '2031-05-06T12:05:09z',
    '2031-05-06T12:05:09.000Z',
    '2031-05-06T12:05:09.5Z',
    '2031-05-06T12:05:09+00:00',
    '2031-05-06T08:05:09-04:00',
    '2031-05-06T12:05:09ZZ',
    'Z2031-05-06T12:05:09',
    ' 2031-05-06T12:05:09Z',
    '2031-05-06T12:05:09Z ',
    '2031-05-06T12:05:09Z\n',
    '2031-5-6T12:05:09Z',
    '31-05-06T12:05:09Z',
    '+002031-05-06T12:05:09Z',
    '-000001-05-06T12:05:09Z',
    '+012000-01-01T00:00:00Z',
    '+275760-09-13T00:00:00Z',
    '2031-00-06T12:05:09Z',
    '2031-13-06T12:05:09Z',
    '2031-05-00T12:05:09Z',
    '2031-05-32T12:05:09Z',
    '2031-02-29T12:05:09Z',
    '2031-02-30T12:05:09Z',
    '2031-04-31T12:05:09Z',
    '2031-05-06T24:00:00Z',
    '2031-05-06T12:60:09Z',
    '2031-05-06T12:05:60Z',
    'Tue May 06 2031 12:05:09 GMT+0000',
    'Tue, 06 May 2031 12:05:09 GMT',
    `${CHANGED}${'0'.repeat(600)}`,
    1935835509,
    1935835509.75,
    0,
    -1,
    Number.NaN,
    Number.POSITIVE_INFINITY,
    true,
    false,
    null,
    [CHANGED],
    { value: CHANGED },
    { last_changed: CHANGED },
  ]
  for (const value of malformed) {
    const entry = only(cover('open', value))
    const name = JSON.stringify(value) ?? String(value)
    assert.equal('last_changed' in entry.attributes, false, name)
    assert.deepEqual(attributeRows(entry, NOW), [['Type', 'Garage']], name)
    assert.equal(entry.state, 'open', name)
  }
  // An absent time is the ordinary case.
  const absent = only({ label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', attributes: { device_class: 'garage' } })
  assert.deepEqual(attributeRows(absent, NOW), [['Type', 'Garage']])
})

test('a cover that is unavailable, unknown or in no state of its own shows no time', () => {
  for (const state of [null, 'unavailable', 'unknown', '', ' ', 'garbage', 'Open', 'OPEN', 'open ', ' closed', 'opened', 'close', 'stopped', 'on', 'off', CHANGED]) {
    const entry = only(cover(state))
    assert.equal('last_changed' in entry.attributes, false, String(state))
    assert.deepEqual(rowNames(entry), ['Type'], String(state))
  }
  // An entity the gateway could not read carries no attributes at all.
  const unread = only(cover(null, CHANGED, { unknown: true }))
  assert.equal(unread.state, 'unknown')
  assert.deepEqual(attributeRows(unread, NOW), [])

  // The same door loses its time when it stops answering, and gets it back with its state.
  const [open] = accessView([only(cover('open'))], NOW).tiles
  assert.deepEqual([open.status, open.rows.map(([name]) => name)], ['open', [ROW, 'Type']])
  const [gone] = accessView([only(cover('unavailable'))], NOW).tiles
  assert.deepEqual([gone.status, gone.value, gone.rows.map(([name]) => name)], ['unavailable', 'Unavailable', ['Type']])
  const [odd] = accessView([only(cover('garbage'))], NOW).tiles
  assert.deepEqual([odd.status, odd.value, odd.rows.map(([name]) => name)], ['unknown', 'Unknown', ['Type']])
})

test('only a cover in the Home garage group shows the time', () => {
  const others: [kind: string, group: string, state: string, attributes: Raw][] = [
    ['lock', 'garage', 'locked', {}],
    ['binary_sensor', 'garage', 'off', { device_class: 'garage_door' }],
    ['sensor', 'garage', 'closed', {}],
    ['switch', 'garage', 'open', {}],
    ['input_text', 'garage', 'closed', {}],
    ['covers', 'garage', 'closed', {}],
    ['Cover', 'garage', 'closed', {}],
    ['cover', 'locks', 'closed', { device_class: 'garage' }],
    ['cover', 'climate', 'closed', { device_class: 'garage' }],
    ['cover', 'cameras', 'closed', { device_class: 'garage' }],
    ['cover', 'health', 'closed', { device_class: 'garage' }],
    ['lock', 'garage', 'locked', {}],
    ['lock', 'locks', 'open', {}],
    ['timer', 'timers', 'idle', {}],
    ['calendar', 'calendar', 'off', {}],
  ]
  for (const [kind, group, state, attributes] of others) {
    const entry = only({ label: 'Sample', group, kind, state, attributes: { ...attributes, last_changed: CHANGED } })
    const name = `${kind} in ${group}`
    assert.equal('last_changed' in entry.attributes, false, name)
    assert.equal(rowNames(entry).includes(ROW), false, name)
    assert.equal(JSON.stringify([attributeRows(entry, NOW), describe(entry, NOW)]).includes('2031'), false, name)
  }

  // A room has no garage group, and a cover in its own covers group shows no time.
  const room = read({ a01: cover('open'), a02: { ...cover('open'), group: 'covers' } }, 'sample-room')
  assert.equal(room.skipped, 1)
  assert.deepEqual(
    room.entries.map((entry) => [entry.key, entry.group, rowNames(entry)]),
    [['a02', 'covers', ['Type']]],
  )
})

test('no other field stands in for the time, and one door never borrows another entry’s', () => {
  const stamps = { lc: 1935835509, lu: 1935835509.5, last_changed: CHANGED, last_updated: CHANGED, last_reported: CHANGED, receivedAt: CHANGED }
  const attributes = {
    device_class: 'garage',
    lc: 1935835509,
    lu: 1935835509,
    last_updated: CHANGED,
    last_reported: CHANGED,
    lastChanged: CHANGED,
    'last-changed': CHANGED,
    Last_changed: CHANGED,
    attributes: { last_changed: CHANGED },
  }
  const entry = only({ label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', ...stamps, attributes })
  assert.deepEqual(entry.attributes, { device_class: 'garage' })
  assert.deepEqual(attributeRows(entry, NOW), [['Type', 'Garage']])

  // Each door keeps its own time or none, whatever its neighbors carry.
  const other = '2031-05-05T22:15:00Z'
  const view = read({
    a01: cover('closed'),
    a02: { label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', attributes: { device_class: 'garage' } },
    a03: cover('open', 'garbage'),
    a04: cover('unavailable'),
    a05: cover('closing', other),
    a06: { label: 'Sample sensor', group: 'garage', kind: 'binary_sensor', state: 'on', attributes: { device_class: 'garage_door', last_changed: CHANGED } },
  })
  assert.equal(view.skipped, 0)
  assert.deepEqual(
    view.byGroup.garage.map((door) => [door.key, attributeRows(door, NOW).find(([name]) => name === ROW)?.[1] ?? null]),
    [
      ['a01', timeText(CHANGED_AT)],
      ['a02', null],
      ['a03', null],
      ['a04', null],
      ['a05', dayText(Date.UTC(2031, 4, 5, 22, 15))],
      ['a06', null],
    ],
  )
})
