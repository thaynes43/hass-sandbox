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

/** The list the gateway makes of a door's two readings. Its test_row_words.py holds the names and the mark. */
function listed(raw: Raw): Raw {
  const { device_class: type, last_changed: changed } = raw.attributes as Raw
  return { ...raw, facts: [...(changed ? [[ROW, changed, 'time']] : []), ...(type ? [['Type', 'Garage']] : [])] }
}

function read(model: Record<string, Raw>, viewId = 'home'): ViewData {
  return readView(viewId, Object.fromEntries(Object.entries(model).map(([key, raw]) => [key, listed(raw)])))
}

function only(raw: Raw, viewId = 'home'): Entry {
  const view = read({ a01: raw }, viewId)
  assert.equal(view.skipped, 0)
  assert.equal(view.entries.length, 1)
  return view.entries[0]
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

// The gateway sends the time as one exact UTC second, only beside a Home garage door in one of these four
// states, and no other field like it: its test_garage_last_changed.py and test_home_wire.py hold that contract.
test('a door without a time reads as before', () => {
  const absent = only({ label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', attributes: { device_class: 'garage' } })
  assert.deepEqual(attributeRows(absent, NOW), [['Type', 'Garage']])
  assert.equal(describe(absent, NOW).value, 'Open')
})

test('a door that stops answering loses its time, and gets it back with its state', () => {
  const without = (state: string | null, more: Raw = {}) => only({ ...cover(state, CHANGED, more), attributes: { device_class: 'garage' } })
  const [open] = accessView([only(cover('open'))], NOW).tiles
  assert.deepEqual([open.status, open.rows.map(([name]) => name)], ['open', [ROW, 'Type']])
  const [gone] = accessView([without(null)], NOW).tiles
  assert.deepEqual([gone.status, gone.value, gone.rows.map(([name]) => name)], ['unavailable', 'Unavailable', ['Type']])
  const [unread] = accessView([only({ ...cover(null, CHANGED, { unknown: true }), attributes: {} })], NOW).tiles
  assert.deepEqual([unread.entry.state, unread.status, unread.value, unread.rows], ['unknown', 'unknown', 'Unknown', []])
  const [odd] = accessView([without('garbage')], NOW).tiles
  assert.deepEqual([odd.status, odd.value, odd.rows.map(([name]) => name)], ['unknown', 'Unknown', ['Type']])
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
  assert.deepEqual(attributeRows(entry, NOW), [['Type', 'Garage']])

  // Each door keeps its own time or none, whatever its neighbors carry.
  const other = '2031-05-05T22:15:00Z'
  const view = read({
    a01: cover('closed'),
    a02: { label: 'Sample door', group: 'garage', kind: 'cover', state: 'open', attributes: { device_class: 'garage' } },
    a04: { ...cover(null), attributes: { device_class: 'garage' } },
    a05: cover('closing', other),
    a06: { label: 'Sample sensor', group: 'garage', kind: 'binary_sensor', state: 'on', attributes: { device_class: 'garage_door' } },
  })
  assert.equal(view.skipped, 0)
  assert.deepEqual(
    view.byGroup.garage.map((door) => [door.key, attributeRows(door, NOW).find(([name]) => name === ROW)?.[1] ?? null]),
    [
      ['a01', timeText(CHANGED_AT)],
      ['a02', null],
      ['a04', null],
      ['a05', dayText(Date.UTC(2031, 4, 5, 22, 15))],
      ['a06', null],
    ],
  )
})
