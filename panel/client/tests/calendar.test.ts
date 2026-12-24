import assert from 'node:assert/strict'
import { env } from 'node:process'
import test from 'node:test'
import { readEvents } from '../src/core/agenda.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { sheetReading } from '../src/core/sheet-words.ts'
import { readView } from '../src/core/view-model.ts'

function calendar(state: string | null, start?: string | number) {
  return {
    label: 'Test calendar',
    group: 'calendar',
    kind: 'calendar',
    state,
    attributes: start === undefined ? {} : { start_time: start },
  }
}

// Home and the sheet put the calendars in order themselves, from the readings as they came.
const order = (model: Record<string, object>, now: number) => {
  const view = readView('home', model)
  assert.equal(view.skipped, 0)
  assert.deepEqual(view.entries.map(({ key }) => key), Object.keys(model))
  const { events, empty, others } = readEvents(view.byGroup.calendar, now)
  return { events: events.map(({ entry }) => entry.key), rest: [...empty, ...others].map(({ key }) => key) }
}

test('calendar keeps current readings first and preserves every source and tie', () => {
  const model = {
    a_unknown: calendar('unknown', '2020-01-01'),
    b_malformed: calendar('off', '2031-02-29T08:00:00Z'),
    c_upcoming: calendar('off', '2032-02-29T08:00:00Z'),
    d_unavailable: calendar('unavailable', '2020-01-01'),
    e_tie: calendar('off', '2031-03-01T08:00:00Z'),
    f_active: calendar('on', '2031-04-01T08:00:00Z'),
    g_tie: calendar('off', '2031-03-01T09:00:00+0100'),
    h_active: calendar('on', '2031-02-01T08:00:00Z'),
    i_missing: calendar(null),
    j_undated: calendar('on'),
    k_invalid_clock: calendar('off', '2031-03-01T24:00:00Z'),
    l_invalid_offset: calendar('off', '2031-03-01T08:00:00+24:00'),
    m_invalid_date_only: calendar('off', '2031-02-30'),
    n_numeric: calendar('off', 1),
    o_invalid_state: calendar('idle', '2020-01-01'),
    p_schedule: { ...calendar('off', '2031-12-14'), group: 'schedule' },
    q_schedule: { ...calendar('on', '2031-01-01'), group: 'schedule' },
  }
  assert.deepEqual(order(model, Date.parse('2031-01-15T12:00:00Z')), {
    events: ['h_active', 'f_active', 'j_undated', 'e_tie', 'g_tie', 'c_upcoming'],
    rest: ['a_unknown', 'b_malformed', 'd_unavailable', 'i_missing', 'k_invalid_clock', 'l_invalid_offset', 'm_invalid_date_only', 'n_numeric', 'o_invalid_state'],
  })
  assert.deepEqual(readView('home', model).byGroup.schedule.map(({ key }) => key), ['p_schedule', 'q_schedule'])
})

test('of two events at one time, the one its calendar reports as on goes first', () => {
  const during = { end_time: '2031-03-01T10:00:00Z', start_time: '2031-03-01T08:00:00Z' }
  const model = { a: { ...calendar('off'), attributes: during }, b: { ...calendar('on'), attributes: during } }
  for (const now of ['2031-03-01T07:00:00Z', '2031-03-01T09:00:00Z']) assert.deepEqual(order(model, Date.parse(now)).events, ['b', 'a'], now)
})

test('calendar compares offset instants with floating times and dates in the household time zone', () => {
  const model = {
    a_floating: calendar('off', '2031-12-14 01:00:00'),
    b_utc: calendar('off', '2031-12-14T08:30:00Z'),
    c_all_day: calendar('off', '2031-12-14'),
    d_offset: calendar('off', '2031-12-14T09:30:00+02:00'),
    e_offset: calendar('off', '2031-12-14T01:00:00-08:00'),
  }
  const previousZone = env.TZ
  try {
    for (const zone of ['America/New_York', 'UTC', 'America/Los_Angeles']) {
      env.TZ = zone
      assert.deepEqual(order(model, Date.parse('2031-12-01T12:00:00Z')).events, ['c_all_day', 'a_floating', 'd_offset', 'b_utc', 'e_offset'], zone)
    }
  } finally {
    if (previousZone === undefined) delete env.TZ
    else env.TZ = previousZone
  }
})

test('calendar displays unreadable starts as sent and preserves all-day dates and availability', () => {
  const invalid = '2031-02-29T08:00:00Z'
  const now = Date.parse('2031-03-01T08:00:00Z')
  const { byGroup } = readView('home', {
    invalid: { ...calendar('off', invalid), facts: [['Starts', invalid]] },
    date_only: calendar('off', '2031-12-14'),
    no_start: calendar('off', '  '),
    active: calendar('on'),
    unavailable: calendar('unavailable', '2031-03-01T08:00:00Z'),
  })
  const words = Object.fromEntries(byGroup.calendar.map((entry) => [entry.key, sheetReading(entry, now).value]))
  assert.deepEqual(words, {
    active: 'Now', date_only: '2031-12-14', invalid, no_start: 'No start reported', unavailable: 'Unavailable',
  })
  assert.deepEqual(attributeRows(byGroup.calendar.find(({ key }) => key === 'invalid')!, now), [['Starts', invalid]])
})
