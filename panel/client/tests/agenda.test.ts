import assert from 'node:assert/strict'
import { env } from 'node:process'
import test from 'node:test'
import { homeAgenda, previewCue, readEvent } from '../src/core/agenda.ts'
import { readView, type Entry } from '../src/core/view-model.ts'

// Every event here is made up. The household's time zone is America/New_York.
const ZONE = 'America/New_York'

function inZone<T>(zone: string, run: () => T): T {
  const previous = env.TZ
  try {
    env.TZ = zone
    return run()
  } finally {
    if (previous === undefined) delete env.TZ
    else env.TZ = previous
  }
}

interface Shape {
  state?: string | null
  message?: string
  start?: string
  end?: string
  label?: string
  kind?: string
}

function reading({ state = 'off', message, start, end, label = 'Family', kind = 'calendar' }: Shape) {
  const attributes: Record<string, string> = {}
  if (message !== undefined) attributes.message = message
  if (start !== undefined) attributes.start_time = start
  if (end !== undefined) attributes.end_time = end
  return { label, group: 'calendar', kind, state, attributes }
}

function calendar(model: Record<string, ReturnType<typeof reading>>): readonly Entry[] {
  return readView('home', model).byGroup.calendar ?? []
}

function homeKeys(entries: readonly Entry[], now: number): string[] {
  return homeRows(entries, now).map(({ entry }) => entry.key)
}

function homeRows(entries: readonly Entry[], now: number) {
  return homeAgenda(entries, now)?.days.flatMap(({ rows }) => rows) ?? []
}

/** Each day on Home with its rows, as `Tue 8: 10 AM, All day`. */
function homeDays(entries: readonly Entry[], now: number): string[] {
  return homeAgenda(entries, now)?.days.map(({ name, number, rows }) => `${name} ${number}: ${rows.map(({ when }) => when).join(', ')}`) ?? []
}

// Monday 7 December 2026, 8:00 in New York.
const MONDAY = Date.parse('2026-12-07T13:00:00Z')

test('A: a further day is started while fewer than four events are listed', () => {
  inZone(ZONE, () => {
    const entries = calendar({
      e1: reading({ message: 'Made-up breakfast', start: '2026-12-07T14:00:00Z', end: '2026-12-07T15:00:00Z' }),
      e2: reading({ message: 'Made-up lesson', start: '2026-12-07T20:00:00Z', end: '2026-12-07T21:00:00Z' }),
      e3: reading({ message: 'Made-up dinner', start: '2026-12-07T23:00:00Z', end: '2026-12-08T00:00:00Z' }),
      e4: reading({ message: 'Made-up errand', start: '2026-12-08T15:00:00Z' }),
    })
    const home = homeAgenda(entries, MONDAY)
    assert.ok(home)
    assert.deepEqual(homeKeys(entries, MONDAY), ['e1', 'e2', 'e3', 'e4'])
    assert.deepEqual(home.days.map(({ iso, today }) => [iso, today]), [['2026-12-07', true], ['2026-12-08', false]])
    // Each day is named once, and an event says when it ends.
    assert.deepEqual(homeDays(entries, MONDAY), ['Mon 7: 9 – 10 AM, 3 – 4 PM, 6 – 7 PM', 'Tue 8: 10 AM'])
    assert.deepEqual(homeRows(entries, MONDAY).map(({ short, at }) => [short, at]), [['9 AM', 0], ['3 PM', 1], ['6 PM', 2], ['10 AM', 3]])
    assert.equal(previewCue(home, 4), 'Open')
    assert.equal(previewCue(home, 2), '2 more this week')
  })
})

test('B: a day that starts after four events is only counted', () => {
  inZone(ZONE, () => {
    const entries = calendar({
      a_mon: reading({ message: 'Made-up Monday', start: '2026-12-07T17:00:00Z', end: '2026-12-07T18:00:00Z' }),
      b_tue: reading({ message: 'Made-up Tuesday one', start: '2026-12-08T14:00:00Z', end: '2026-12-08T15:00:00Z' }),
      c_tue: reading({ message: 'Made-up Tuesday two', start: '2026-12-08T19:00:00Z', end: '2026-12-08T20:00:00Z' }),
      // 01:30 UTC on Wednesday is 8:30 PM on Tuesday in New York.
      d_tue_late: reading({ message: 'Made-up Tuesday late', start: '2026-12-09T01:30:00Z', end: '2026-12-09T02:30:00Z' }),
      e_wed: reading({ message: 'Made-up Wednesday', start: '2026-12-09T15:00:00Z', end: '2026-12-09T16:00:00Z' }),
    })
    const home = homeAgenda(entries, MONDAY)
    assert.ok(home)
    assert.deepEqual(homeKeys(entries, MONDAY), ['a_mon', 'b_tue', 'c_tue', 'd_tue_late'])
    assert.deepEqual(homeDays(entries, MONDAY), ['Mon 7: 12 – 1 PM', 'Tue 8: 9 – 10 AM, 2 – 3 PM, 8:30 – 9:30 PM'])
    assert.equal(previewCue(home, home.rows), '1 more this week')
  })
})

test('C: Home lists a started day to its end, however busy', () => {
  inZone(ZONE, () => {
    const model: Record<string, ReturnType<typeof reading>> = {
      a_mon: reading({ message: 'Made-up Monday', start: '2026-12-07T17:00:00Z' }),
      // A date alone is not midnight UTC, which would be Monday evening here.
      b_all_day: reading({ message: 'Made-up day off', start: '2026-12-08', end: '2026-12-09' }),
      z_wed: reading({ message: 'Made-up Wednesday', start: '2026-12-09 09:00:00' }),
    }
    for (let hour = 0; hour < 8; hour += 1) {
      model[`c_tue_${hour}`] = reading({ message: `Made-up Tuesday ${hour}`, start: `2026-12-08 ${String(9 + hour).padStart(2, '0')}:00:00` })
    }
    const entries = calendar(model)
    const home = homeAgenda(entries, MONDAY)
    const tuesday = ['b_all_day', ...Array.from({ length: 8 }, (_, hour) => `c_tue_${hour}`)]
    assert.ok(home)
    assert.deepEqual(homeKeys(entries, MONDAY), ['a_mon', ...tuesday])
    assert.equal(homeRows(entries, MONDAY)[1].when, 'All day')
    assert.deepEqual(home.days.map(({ iso }) => iso), ['2026-12-07', '2026-12-08'])
    assert.deepEqual([home.rows, home.events], [10, 11])
    // The count follows the rows that fit, so nothing hidden goes unsaid.
    assert.equal(previewCue(home, 7), '4 more this week')
    assert.equal(previewCue(home, 0), '11 more this week')

    // West of New York the same date still names the same day.
    inZone('Pacific/Honolulu', () => {
      assert.deepEqual(homeDays(calendar({ b_all_day: model.b_all_day }), MONDAY), ['Tue 8: All day'])
    })
  })
})

test('fewer than four events are all listed, and an empty week or a lost calendar is said in words', () => {
  inZone(ZONE, () => {
    const two = calendar({
      a: reading({ message: 'Made-up one', start: '2026-12-08T15:00:00Z' }),
      b: reading({ message: 'Made-up two', start: '2026-12-11T15:00:00Z' }),
    })
    assert.deepEqual(homeKeys(two, MONDAY), ['a', 'b'])
    assert.equal(homeAgenda(two, MONDAY)?.events, 2)

    const quiet = homeAgenda(calendar({ a: reading({ label: 'Family' }), b: reading({ label: 'Holidays' }) }), MONDAY)
    assert.deepEqual([quiet?.days, quiet?.down, quiet?.events], [[], '', 0])

    const none = calendar({ a: reading({ label: 'Family' }), b: reading({ label: 'School', state: 'unavailable' }) })
    assert.equal(homeAgenda(none, MONDAY)?.down, 'School')
    assert.equal(previewCue(homeAgenda(none, MONDAY)!, 0), 'Open')
  })
})

test('Home names the calendars it cannot read, and a group without a calendar is no agenda', () => {
  const sensors = calendar({
    a: reading({ kind: 'sensor', state: 'Made-up text' }),
    b: reading({ kind: 'calendar', state: 'unavailable' }),
    c: reading({ kind: 'calendar', state: null }),
  })
  assert.equal(homeAgenda(sensors, MONDAY)?.down, 'Family, Family')
  assert.equal(homeAgenda(calendar({ a: reading({ kind: 'sensor', state: 'Made-up text' }) }), MONDAY), null)
})

test('all-day, ongoing and multi-day events use an exclusive end', () => {
  inZone(ZONE, () => {
    const entries = calendar({
      // Sunday through Tuesday: the end date itself is not part of it.
      a_trip: reading({ state: 'on', message: 'Made-up trip', start: '2026-12-06', end: '2026-12-09' }),
      // Overnight, ending exactly at local midnight on Thursday.
      b_night: reading({ message: 'Made-up overnight', start: '2026-12-08T22:00:00-05:00', end: '2026-12-10T00:00:00-05:00' }),
      c_now: reading({ state: 'on', message: 'Made-up meeting', start: '2026-12-07T12:30:00Z', end: '2026-12-07T14:00:00Z' }),
      d_untimed: reading({ state: 'on', label: 'School' }),
      e_done: reading({ message: 'Made-up early', start: '2026-12-07T11:00:00Z', end: '2026-12-07T12:00:00Z' }),
      f_past: reading({ message: 'Made-up last week', start: '2026-12-01', end: '2026-12-02' }),
    })
    // Home lists what is on now first and leaves out what is over.
    assert.deepEqual(homeKeys(entries, MONDAY), ['a_trip', 'c_now', 'd_untimed', 'b_night'])
    // What is running says how long it still runs. The night ends at midnight, so it has no second day.
    assert.deepEqual(homeDays(entries, MONDAY), ['Mon 7: until Tue, until 9 AM, Now', 'Tue 8: 10 PM – Wed 12 AM'])
    assert.equal(homeAgenda(entries, MONDAY)?.events, 4)
  })
})

test('events stay on their local day across both daylight saving changes', () => {
  inZone(ZONE, () => {
    // Clocks go forward on Sunday 14 March 2027.
    const spring = Date.parse('2027-03-13T15:00:00Z')
    const forward = calendar({
      a_before: reading({ message: 'Made-up before', start: '2027-03-14T06:30:00Z' }),
      b_after: reading({ message: 'Made-up after', start: '2027-03-14T07:30:00Z' }),
      c_day: reading({ message: 'Made-up short day', start: '2027-03-14', end: '2027-03-15' }),
      d_late: reading({ message: 'Made-up late', start: '2027-03-15T03:30:00Z' }),
      e_next: reading({ message: 'Made-up Monday', start: '2027-03-15T04:30:00Z' }),
    })
    assert.deepEqual(homeDays(forward, spring), ['Sun 14: All day, 1:30 AM, 3:30 AM, 11:30 PM'])
    assert.deepEqual(homeKeys(forward, spring), ['c_day', 'a_before', 'b_after', 'd_late'])

    // Clocks go back on Sunday 1 November 2026, so 1:30 AM happens twice.
    const autumn = Date.parse('2026-10-31T15:00:00Z')
    const back = calendar({
      a_first: reading({ message: 'Made-up first', start: '2026-11-01T05:30:00Z' }),
      b_second: reading({ message: 'Made-up second', start: '2026-11-01T06:30:00Z' }),
      c_day: reading({ message: 'Made-up long day', start: '2026-11-01', end: '2026-11-02' }),
      d_last: reading({ message: 'Made-up last', start: '2026-11-02T04:59:00Z' }),
      e_next: reading({ message: 'Made-up Monday', start: '2026-11-02T05:00:00Z' }),
    })
    assert.deepEqual(homeKeys(back, autumn), ['c_day', 'a_first', 'b_second', 'd_last'])
    assert.deepEqual(homeDays(back, autumn), ['Sun 1: All day, 1:30 AM, 1:30 AM, 11:59 PM'])
  })
})

test('an update replaces the listed events by key', () => {
  inZone(ZONE, () => {
    const before = {
      a: reading({ message: 'Made-up one', start: '2026-12-07T17:00:00Z' }),
      b: reading({ message: 'Made-up two', start: '2026-12-08T17:00:00Z' }),
    }
    assert.deepEqual(homeKeys(calendar(before), MONDAY), ['a', 'b'])
    // The gateway sends the calendar again: one event moved, one gone, two new.
    const after = {
      a: reading({ message: 'Made-up one', start: '2026-12-10T17:00:00Z' }),
      c: reading({ message: 'Made-up three', start: '2026-12-07T15:00:00Z' }),
      d: reading({ message: 'Made-up four', start: '2026-12-07T16:00:00Z' }),
    }
    const entries = calendar(after)
    assert.deepEqual(homeKeys(entries, MONDAY), ['c', 'd', 'a'])
    assert.deepEqual(homeDays(entries, MONDAY), ['Mon 7: 10 AM, 11 AM', 'Thu 10: 12 PM'])
    // The same readings an hour and a half later: the first is still listed, since no end says it is over.
    assert.deepEqual(homeKeys(entries, MONDAY + 5_400_000), ['c', 'd', 'a'])
    // The next day both are over and only the moved event is to come.
    assert.deepEqual(homeKeys(entries, MONDAY + 86_400_000), ['a'])
  })
})

test('malformed and partial readings are kept as readings and never invented as events', () => {
  inZone(ZONE, () => {
    const entries = calendar({
      a_good: reading({ message: 'Made-up good', start: '2026-12-08T15:00:00Z', end: 'not a time' }),
      b_bad_start: reading({ message: 'Made-up bad start', start: '2026-02-30T08:00:00Z' }),
      c_backwards: reading({ message: 'Made-up backwards', start: '2026-12-09T15:00:00Z', end: '2026-12-09T14:00:00Z' }),
      d_down: reading({ label: 'School', state: 'unavailable', message: 'Made-up stale', start: '2026-12-08T15:00:00Z' }),
      e_unknown: reading({ label: 'Work', state: 'unknown' }),
      f_empty: reading({ label: 'Birthdays' }),
      g_odd_state: reading({ state: 'idle', start: '2026-12-08T15:00:00Z' }),
      h_sensor: reading({ kind: 'sensor', state: 'Made-up text' }),
    })
    // An end that cannot be read, or is not after the start, is left out, not guessed.
    assert.deepEqual(homeDays(entries, MONDAY), ['Tue 8: 10 AM', 'Wed 9: 10 AM'])

    // Home flags other readings without letting them displace events.
    const home = homeAgenda(entries, MONDAY)
    assert.ok(home)
    assert.deepEqual(homeKeys(entries, MONDAY), ['a_good', 'c_backwards'])
    assert.equal(home.down.split(', ').length, 2)
    assert.equal(previewCue(home, 2), 'Open')
    assert.equal(previewCue(home, 1), '1+ more this week')
    assert.equal(readEvent(entries.find(({ key }) => key === 'd_down') as Entry, MONDAY), null)
  })
})

test('a date after the seven days fills Home only where little comes before it', () => {
  inZone(ZONE, () => {
    const entries = calendar({
      a: reading({ message: 'Made-up one', start: '2026-12-07T15:00:00Z' }),
      b: reading({ message: 'Made-up two', start: '2026-12-07T16:00:00Z' }),
      c: reading({ message: 'Made-up three', start: '2026-12-07T17:00:00Z' }),
      d_sunday: reading({ message: 'Made-up Sunday', start: '2026-12-13T17:00:00Z' }),
      e_next_week: reading({ message: 'Made-up next week', start: '2026-12-14T17:00:00Z' }),
      f_holiday: reading({ message: 'Made-up holiday', start: '2026-12-24', end: '2026-12-27' }),
    })
    assert.deepEqual(homeKeys(entries, MONDAY), ['a', 'b', 'c', 'd_sunday'])
    assert.equal(homeAgenda(entries, MONDAY)?.events, 6)

    // With only two events before it, a date past the week is still the third on Home, with its date.
    const few = calendar({
      a: reading({ message: 'Made-up one', start: '2026-12-07T15:00:00Z' }),
      b: reading({ message: 'Made-up two', start: '2026-12-07T16:00:00Z' }),
      f_holiday: reading({ message: 'Made-up holiday', start: '2026-12-24', end: '2026-12-27' }),
    })
    assert.deepEqual(homeDays(few, MONDAY), ['Mon 7: 10 AM, 11 AM', 'Thu 24: until Dec 26'])
  })
})

test('overflow notices are neither empty calendars nor dated events', () => {
  const entries = calendar({
    day: reading({ start: '2026-12-08', message: 'Gathering' }),
    extra: reading({ message: '4 more this week' }),
  })
  const home = homeAgenda(entries, MONDAY)!
  assert.deepEqual([home.events, home.partial, home.down], [1, true, ''])
  assert.equal(previewCue(home, 0), '1+ more this week')
})

test('the days follow New York on a UTC display, including floating local clocks', () => {
  inZone('UTC', () => {
    const arrivals = calendar({
      a: reading({ start: '2026-12-08 19:00:00' }),
      b: reading({ start: '2026-12-09T01:30:00Z' }),
      c: reading({ start: '2026-12-09' }),
    })
    assert.deepEqual(homeDays(arrivals, Date.parse('2026-12-08T02:00:00Z')), ['Tue 8: 7 PM, 8:30 PM', 'Wed 9: All day'])
    const old = calendar({ a: reading({ state: 'on', start: '2026-12-07T11:00Z', end: '2026-12-07T12:00Z' }) })
    assert.equal(readEvent(old[0], MONDAY)?.ended, true)
  })
})

test('household chores follow what people have to be at, and never lead the day', () => {
  inZone(ZONE, () => {
    const entries = calendar({
      a_chore: reading({ label: 'Hot Tub Maintenance', message: 'Made-up water test', start: '2026-12-07', end: '2026-12-08', state: 'on' }),
      b_class: reading({ message: 'Made-up class', start: '2026-12-07T21:45:00Z', end: '2026-12-07T22:30:00Z' }),
      c_off: reading({ message: 'Made-up day off', start: '2026-12-07', end: '2026-12-08', state: 'on' }),
      d_chore: reading({ label: 'Hot Tub Maintenance', message: 'Made-up filters', start: '2026-12-08', end: '2026-12-09' }),
      e_party: reading({ message: 'Made-up party', start: '2026-12-08T23:30:00Z', end: '2026-12-09T01:00:00Z' }),
    })
    assert.deepEqual(homeKeys(entries, MONDAY), ['c_off', 'b_class', 'a_chore', 'e_party', 'd_chore'])
    assert.deepEqual(homeDays(entries, MONDAY), ['Mon 7: All day, 4:45 – 5:30 PM, All day', 'Tue 8: 6:30 – 8 PM, All day'])
  })
})

test('a range names each half day once and keeps both around noon and midnight', () => {
  inZone(ZONE, () => {
    const at = (start: string, end: string) => homeRows(calendar({ a: reading({ start, end }) }), MONDAY)[0].when
    assert.equal(at('2026-12-08T11:00:00-05:00', '2026-12-08T13:15:00-05:00'), '11 AM – 1:15 PM')
    assert.equal(at('2026-12-08T12:00:00-05:00', '2026-12-08T13:30:00-05:00'), '12 – 1:30 PM')
    assert.equal(at('2026-12-08T22:00:00-05:00', '2026-12-09T06:00:00-05:00'), '10 PM – Wed 6 AM')
  })
})
