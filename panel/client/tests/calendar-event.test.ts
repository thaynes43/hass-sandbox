import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compile } from 'svelte/compiler'
import { eventDetail, weekAgenda } from '../src/core/agenda-week.ts'
import { parseEntry, type Entry } from '../src/core/view-model.ts'

// Every event here is made up. Monday 14 December 2026, 10:00 in New York.
const NOW = Date.parse('2026-12-14T15:00:00Z')

function entry(attributes: Record<string, unknown>, state: string | null = 'off'): Entry {
  const parsed = parseEntry('made_up', { label: 'Test calendar', group: 'calendar', kind: 'calendar', state, attributes }, new Set(['calendar']))
  assert.ok(parsed)
  return parsed
}

function facts(attributes: Record<string, unknown>, state?: string | null, now = NOW): Record<string, string> {
  const detail = eventDetail(entry(attributes, state), now)
  assert.ok(detail)
  return Object.fromEntries(detail.rows)
}

test('a timed event shows its calendar, start, end, length and repeat mark', () => {
  const reading = entry({ message: 'Practice', start_time: '2026-12-15T17:30:00-05:00', end_time: '2026-12-15T19:00:00-05:00', recurring: true })
  assert.deepEqual(eventDetail(reading, NOW), {
    title: 'Practice',
    status: 'Upcoming',
    rows: [
      ['Calendar', 'Test calendar'],
      ['Starts', 'Tuesday, December 15, 2026 · 5:30 PM'],
      ['Ends', 'Tuesday, December 15, 2026 · 7:00 PM'],
      ['Length', '1 h 30 min'],
      ['Repeats', 'Repeating event'],
    ],
  })
  assert.equal(weekAgenda([reading], NOW).days[1].items[0].recurring, true)
  assert.equal(eventDetail(reading, Date.parse('2026-12-15T23:00:00Z'))?.status, 'Now')
  assert.equal(eventDetail(reading, Date.parse('2026-12-16T01:00:00Z'))?.status, 'Ended')
})

test('an all-day end is the last day covered, across a year edge', () => {
  assert.equal(facts({ start_time: '2026-12-15', end_time: '2026-12-16' }).Ends, 'Tuesday, December 15, 2026 · All day')
  const trip = facts({ start_time: '2026-12-30', end_time: '2027-01-02' })
  assert.deepEqual([trip.Starts, trip.Ends, trip.Length], [
    'Wednesday, December 30, 2026 · All day', 'Friday, January 1, 2027 · All day', '3 days',
  ])
})

test('length is elapsed time on both nights that change the clocks', () => {
  assert.equal(facts({ start_time: '2026-03-08T01:00:00-05:00', end_time: '2026-03-08T04:00:00-04:00' }).Length, '2 h')
  assert.equal(facts({ start_time: '2026-11-01T01:00:00-04:00', end_time: '2026-11-01T03:00:00-05:00' }).Length, '3 h')
})

test('missing and malformed times are named, never guessed', () => {
  const start_time = '2026-12-15T09:00:00-05:00'
  const start = 'Tuesday, December 15, 2026 · 9:00 AM'
  for (const [end_time, shown] of [
    [undefined, 'Not reported'], ['  ', 'Not reported'], [start_time, start],
    ['2026-12-15T08:00:00-05:00', 'Not readable'], ['2026-02-30T08:00:00Z', 'Not readable'], [7, 'Not readable'],
  ] as const) {
    const rows = facts(end_time === undefined ? { start_time } : { start_time, end_time })
    assert.deepEqual([rows.Starts, rows.Ends, rows.Length], [start, shown, undefined], String(end_time))
  }
  assert.equal(facts({ message: 'On now' }, 'on').Starts, 'Not reported')
  assert.equal(facts({ start_time: '2026-02-30' }, 'on').Starts, 'Not readable')
  for (const recurring of [false, 'true', 1, 'FREQ=DAILY']) {
    assert.equal(facts({ start_time, recurring }).Repeats, undefined, String(recurring))
  }
})

test('an unavailable, unknown, empty or overflow reading has no event to open', () => {
  const start_time = '2026-12-15T09:00:00-05:00'
  for (const state of ['unavailable', 'unknown', 'idle', null]) assert.equal(eventDetail(entry({ start_time }, state), NOW), null, String(state))
  assert.equal(eventDetail(entry({}), NOW), null)
  assert.equal(eventDetail(entry({ message: '4 more this week' }), NOW), null)
})

test('only named fields reach the event view, and it holds no action on a calendar', () => {
  const extra = { description: 'Made-up note', location: 'Made-up place', uid: 'made-up', rrule: 'FREQ=DAILY' }
  const text = JSON.stringify(eventDetail(entry({ start_time: '2026-12-15', ...extra }), NOW))
  for (const value of Object.values(extra)) assert.ok(!text.includes(value), value)
  for (const name of ['CalendarAgenda', 'CalendarEvent']) {
    const source = readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')
    assert.deepEqual(compile(source, { filename: `${name}.svelte`, generate: 'client' }).warnings, [])
    assert.doesNotMatch(source, /@html|<a\b|fetch\(|sendGranted|callService/)
  }
})
