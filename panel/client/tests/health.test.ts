import assert from 'node:assert/strict'
import { env } from 'node:process'
import test from 'node:test'
import { planCard } from '../src/core/card.ts'
import { clockText, describe, readView, type EntryCache } from '../src/core/view-model.ts'

const timestamp = '2031-12-31 23:58:00'
const at = new Date(2031, 11, 31, 23, 58).getTime()

const reported = (now: number) => `Last reported ${clockText(timestamp, now)}`

function dateReading(state: string | null, group = 'health') {
  return { label: 'Test reading', group, kind: 'input_datetime', state, attributes: {} }
}

function describeHealth(state: string | null, now: number) {
  const view = readView('home', { sample: dateReading(state) })
  return describe(view.entries[0], now)
}

test('the Health timestamp uses the supplied clock and is stale only beyond 180 seconds', () => {
  assert.equal(describeHealth(timestamp, at).value, '0s ago')
  assert.equal(describeHealth(timestamp, at + 179_999).value, '2m ago')
  assert.deepEqual(describeHealth(timestamp, at + 180_000), {
    title: 'Test reading', value: '3m ago', detail: reported(at + 180_000), tone: 'idle',
  })
  assert.deepEqual(describeHealth(timestamp, at + 180_001), {
    title: 'Test reading', value: 'Stale · 3m', detail: reported(at + 180_001), tone: 'on',
  })
  // A time of day as everywhere else on the panel, with the weekday once it is not today's.
  assert.match(describeHealth(timestamp, at + 60_000).detail, /^Last reported 11:58\sPM$/)
  assert.match(describeHealth(timestamp, at + 180_001).detail, /^Last reported Wed,? 11:58\sPM$/)
  assert.equal(describeHealth(timestamp, at + 2 * 3600_000).value, 'Stale · 2h')
  assert.equal(describeHealth(timestamp, at + 3 * 86_400_000).value, 'Stale · 3d')
})

test('the timestamp is local wall time and an impossible time in a DST gap is unknown', () => {
  const previousZone = env.TZ
  try {
    env.TZ = 'America/New_York'
    const now = Date.parse('2031-01-01T05:04:00Z')
    assert.equal(describeHealth('2030-12-31 23:59:00', now).value, 'Stale · 5m')
    assert.equal(describeHealth('2031-03-09 02:30:00', Date.parse('2031-03-10T00:00:00Z')).value, 'Unknown')
  } finally {
    if (previousZone === undefined) delete env.TZ
    else env.TZ = previousZone
  }
})

test('bad or future timestamps fail unknown and unavailable states keep their wording', () => {
  for (const state of [
    '', 'garbled', '2031-02-29 12:00:00', '2031-04-31 12:00:00', '2031-12-30 24:00:00',
    '2031-12-30 21:60:00', '2031-12-30 21:00:60', '2031-12-31', '23:58:00',
    '2031-12-31T23:58:00', '2031-12-31 23:58:00Z', `${timestamp}\n`, '2032-01-01 00:00:00', 'unknown',
  ]) {
    assert.deepEqual(describeHealth(state, at), { title: 'Test reading', value: 'Unknown', detail: '', tone: 'na' }, state)
  }
  for (const state of [null, 'unavailable']) {
    assert.deepEqual(describeHealth(state, at), { title: 'Test reading', value: 'Unavailable', detail: '', tone: 'na' })
  }
  assert.equal(describeHealth(timestamp, at - 5001).value, 'Unknown')
})

test('small clock differences show a bounded age without claiming a past heartbeat', () => {
  for (const skew of [1, 1000, 5000]) {
    assert.deepEqual(describeHealth(timestamp, at - skew), {
      title: 'Test reading', value: 'Within 5s', detail: reported(at - skew), tone: 'idle',
    })
  }
})

test('Home keeps the stale warning in the compact Health card and detail keeps the original order', () => {
  const model = {
    a_sample: { ...dateReading('27'), kind: 'sensor' },
    b_sample: { ...dateReading('off'), kind: 'binary_sensor' },
    c_sample: dateReading(timestamp),
    d_sample: { ...dateReading('refill'), kind: 'input_text' },
  }
  const now = at + 4 * 60_000
  const view = readView('home', model)
  const group = view.byGroup.health
  const compact = planCard(group, 2, 22)
  assert.deepEqual([compact.tall, compact.rows.length, compact.hidden], [false, 1, 3])
  const reading = describe(compact.rows[0].entry, now)
  assert.equal(reading.glance ?? reading.value, 'Stale · 4m')
  const middle = planCard(group, 3, 32)
  assert.equal(describe(middle.rows[0].entry, now).value, 'Stale · 4m')
  const roomy = planCard(group, 8, 22)
  assert.equal(roomy.tall, true)
  assert.deepEqual(roomy.rows.map(({ entry }) => entry.key), ['c_sample', 'a_sample', 'b_sample', 'd_sample'])
  assert.deepEqual(group.map(({ key }) => key), Object.keys(model))
  assert.deepEqual(group.map((entry) => describe(entry, now).value), ['27', 'Off', 'Stale · 4m', 'Refill'])
  assert.equal(describe(group[2], now).detail, reported(now))
  assert.equal(describe(view.entries[2], now).detail, reported(now))
})

test('only a sole typed Health datetime is treated as a heartbeat, including after a diff', () => {
  const now = at + 4 * 60_000
  const first = { ...dateReading(timestamp), label: 'Another test reading' }
  const ambiguous = {
    a_sample: { ...dateReading('27'), kind: 'sensor' },
    b_sample: first,
    c_sample: dateReading(null),
    d_sample: dateReading(timestamp, 'weather'),
  }
  const cache: EntryCache = new WeakMap()
  const initial = readView('home', ambiguous, cache)
  const unchanged = ['27', timestamp, 'Unavailable', timestamp]
  assert.deepEqual(initial.entries.map((entry) => describe(entry, now).value), unchanged)
  assert.deepEqual(planCard(initial.byGroup.health, 2, 22).rows.map(({ entry }) => entry.key), ['a_sample'])
  const sole = readView('home', { b_sample: first, d_sample: ambiguous.d_sample }, cache)
  assert.deepEqual(sole.entries.map((entry) => describe(entry, now).value), ['Stale · 4m', timestamp])
  const ambiguousAgain = readView('home', ambiguous, cache)
  assert.deepEqual(ambiguousAgain.entries.map((entry) => describe(entry, now).value), unchanged)
  assert.deepEqual(sole.entries.map((entry) => describe(entry, now).value), ['Stale · 4m', timestamp])
})

test('a repeated wall time cannot prove a precise age after the clock turns back', () => {
  const previousZone = env.TZ
  try {
    env.TZ = 'America/New_York'
    const stamp = '2026-11-01 01:35:00'
    const first = Date.parse('2026-11-01T01:35:00-04:00')
    const second = Date.parse('2026-11-01T01:35:00-05:00')
    assert.equal(describeHealth(stamp, first + 2000).value, '2s ago')
    assert.equal(describeHealth(stamp, second - 5001).value, 'Stale · 59m')
    assert.equal(describeHealth(stamp, second - 5000).value, 'Unknown')
    assert.equal(describeHealth(stamp, second + 2000).value, 'Unknown')
    assert.equal(describeHealth(stamp, second + 180_000).value, 'Unknown')
    assert.equal(describeHealth(stamp, second + 180_001).value, 'Stale')
    assert.equal(describeHealth('2026-11-01 00:35:00', second).value, 'Stale · 2h')
    assert.equal(describeHealth('2026-11-01 02:00:00', second + 1500_000).value, '0s ago')

    env.TZ = 'Australia/Lord_Howe'
    const halfHour = Date.parse('2026-04-05T01:45:00+10:30')
    assert.equal(describeHealth('2026-04-05 01:45:00', halfHour + 2000).value, 'Unknown')
    assert.equal(describeHealth('2026-04-05 01:15:00', halfHour).value, 'Stale · 1h')
  } finally {
    if (previousZone === undefined) delete env.TZ
    else env.TZ = previousZone
  }
})
