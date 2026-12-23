import assert from 'node:assert/strict'
import { env } from 'node:process'
import test from 'node:test'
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
  const view = readView('home', model)

  assert.deepEqual(view.byGroup.calendar.map(({ key }) => key), [
    'h_active', 'f_active', 'j_undated', 'e_tie', 'g_tie', 'c_upcoming', 'a_unknown', 'b_malformed', 'd_unavailable',
    'i_missing', 'k_invalid_clock', 'l_invalid_offset', 'm_invalid_date_only', 'n_numeric', 'o_invalid_state',
  ])
  assert.deepEqual(view.entries.map(({ key }) => key), Object.keys(model))
  assert.deepEqual(view.byGroup.schedule.map(({ key }) => key), ['p_schedule', 'q_schedule'])
  assert.equal(view.skipped, 0)
})

test('calendar compares offset instants with floating times and dates in the panel time zone', () => {
  const model = {
    a_floating: calendar('off', '2031-12-14 01:00:00'),
    b_utc: calendar('off', '2031-12-14T08:30:00Z'),
    c_all_day: calendar('off', '2031-12-14'),
    d_offset: calendar('off', '2031-12-14T09:30:00+02:00'),
    e_offset: calendar('off', '2031-12-14T01:00:00-08:00'),
  }
  const keys = () => readView('home', model).byGroup.calendar.map(({ key }) => key)
  const previousZone = env.TZ
  try {
    env.TZ = 'UTC'
    assert.deepEqual(keys(), ['c_all_day', 'a_floating', 'd_offset', 'b_utc', 'e_offset'])

    env.TZ = 'America/Los_Angeles'
    assert.deepEqual(keys(), ['d_offset', 'c_all_day', 'b_utc', 'a_floating', 'e_offset'])
  } finally {
    if (previousZone === undefined) delete env.TZ
    else env.TZ = previousZone
  }
})

test('calendar displays unreadable starts as sent and preserves all-day dates and availability', () => {
  const invalid = '2031-02-29T08:00:00Z'
  const now = Date.parse('2031-03-01T08:00:00Z')
  const { entries } = readView('home', {
    invalid: calendar('off', invalid),
    date_only: calendar('off', '2031-12-14'),
    no_start: calendar('off', '  '),
    active: calendar('on'),
    unavailable: calendar('unavailable', '2031-03-01T08:00:00Z'),
  })
  assert.deepEqual(entries.map((entry) => sheetReading(entry, now).value), [
    'Now', '2031-12-14', invalid, 'No start reported', 'Unavailable',
  ])
  assert.deepEqual(attributeRows(entries[2], now), [['Starts', invalid]])
})
