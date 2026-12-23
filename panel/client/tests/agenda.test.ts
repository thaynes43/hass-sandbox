import assert from 'node:assert/strict'
import { env } from 'node:process'
import test from 'node:test'
import { homeAgenda, previewCue, readEvent } from '../src/core/agenda.ts'
import { hasCalendarReadings, weekAgenda } from '../src/core/agenda-week.ts'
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

function dayKeys(entries: readonly Entry[], now: number): Record<string, string[]> {
  const days: Record<string, string[]> = {}
  for (const day of weekAgenda(entries, now).days) {
    if (day.items.length > 0) days[day.iso] = day.items.map(({ entry }) => entry.key)
  }
  return days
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
    assert.deepEqual(dayKeys(entries, MONDAY), { '2026-12-07': ['e1', 'e2', 'e3'], '2026-12-08': ['e4'] })
  })
})

test('B: a day that starts after four events stays in the detail', () => {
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
    // The Wednesday event is listed only in the detail agenda.
    assert.deepEqual(dayKeys(entries, MONDAY), {
      '2026-12-07': ['a_mon'],
      '2026-12-08': ['b_tue', 'c_tue', 'd_tue_late'],
      '2026-12-09': ['e_wed'],
    })
    const tuesday = weekAgenda(entries, MONDAY).days[1]
    assert.equal(tuesday.name, 'Tomorrow')
    assert.equal(tuesday.date, 'Tue, Dec 8')
    assert.equal(tuesday.items[2].when, '8:30 PM – 9:30 PM')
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
    const days = dayKeys(entries, MONDAY)
    assert.deepEqual(days['2026-12-08'], tuesday)
    assert.deepEqual(days['2026-12-09'], ['z_wed'])
    const allDay = weekAgenda(entries, MONDAY).days[1].items[0]
    assert.deepEqual([allDay.when, allDay.span], ['All day', ''])

    // West of New York the same date still names the same day.
    inZone('Pacific/Honolulu', () => {
      assert.deepEqual(dayKeys(calendar({ b_all_day: model.b_all_day }), MONDAY), { '2026-12-08': ['b_all_day'] })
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
    assert.equal(hasCalendarReadings(none), true)
    const week = weekAgenda(none, MONDAY)
    assert.equal(week.days.length, 7)
    assert.equal(week.events, 0)
    assert.equal(week.summary, 'No events reported for these seven days')
    assert.equal(week.caution, '1 calendar is unavailable, so its events are not shown')
    assert.deepEqual(week.empty.map(({ key }) => key), ['a'])
    assert.deepEqual(week.others.map(({ key }) => key), ['b'])
  })
})

test('an old feed without calendar readings keeps the generic detail', () => {
  const sensors = calendar({
    a: reading({ kind: 'sensor', state: 'Made-up text' }),
    b: reading({ kind: 'calendar', state: 'unavailable' }),
    c: reading({ kind: 'calendar', state: null }),
  })
  assert.equal(hasCalendarReadings(sensors), false)
  // Home names the calendars it cannot read, instead of listing them as events.
  assert.equal(homeAgenda(sensors, MONDAY)?.down, 'Family, Family')
  assert.equal(homeAgenda(calendar({ a: reading({ kind: 'sensor', state: 'Made-up text' }) }), MONDAY), null)
  assert.equal(hasCalendarReadings([]), false)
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
    const week = weekAgenda(entries, MONDAY)
    assert.deepEqual(dayKeys(entries, MONDAY), {
      '2026-12-07': ['a_trip', 'c_now', 'd_untimed', 'e_done'],
      '2026-12-08': ['a_trip', 'b_night'],
      '2026-12-09': ['b_night'],
    })
    const [trip, meeting, untimed, done] = week.days[0].items
    assert.deepEqual([trip.when, trip.span, trip.state, trip.first], ['All day', 'Sun, Dec 6 – Tue, Dec 8', 'now', true])
    assert.deepEqual([meeting.when, meeting.state, meeting.tone], ['7:30 AM – 9:00 AM', 'now', 'on'])
    assert.deepEqual([untimed.when, untimed.title, untimed.source], ['Now', 'School', ''])
    assert.deepEqual([done.when, done.state], ['6:00 AM – 7:00 AM', 'ended'])
    assert.equal(week.days[1].items[0].first, false)
    assert.deepEqual(week.days[1].items.map(({ when }) => when), ['All day', 'From 10:00 PM'])
    assert.deepEqual([week.days[2].items[0].when, week.days[2].items[0].span], ['Until 12:00 AM', 'Tue, Dec 8 – Wed, Dec 9'])
    // An event that is over before today is kept as a reading, not placed on a day.
    assert.deepEqual(week.others.map(({ key }) => key), ['f_past'])
    assert.equal(week.events, 5)

    // On since last night with no end: retain the reported start even though yesterday is off screen.
    const since = weekAgenda(calendar({ a: reading({ state: 'on', message: 'Made-up stay', start: '2026-12-06T21:00:00-05:00' }) }), MONDAY).days[0].items[0]
    assert.deepEqual([since.when, since.span, since.state], ['Now', 'Sun, Dec 6 9:00 PM', 'now'])

    // Home lists what is on now first and leaves out what is over.
    assert.deepEqual(homeKeys(entries, MONDAY), ['a_trip', 'c_now', 'd_untimed', 'b_night'])
    // What is running says how long it still runs. The night ends at midnight, so it has no second day.
    assert.deepEqual(homeDays(entries, MONDAY), ['Mon 7: until Tue, until 9 AM, Now', 'Tue 8: 10 PM – Wed 12 AM'])
    assert.equal(homeAgenda(entries, MONDAY)?.events, 4)
  })
})

test('the week is seven local days across both daylight saving changes', () => {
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
    const week = weekAgenda(forward, spring)
    assert.deepEqual(week.days.map(({ iso }) => iso), [
      '2027-03-13', '2027-03-14', '2027-03-15', '2027-03-16', '2027-03-17', '2027-03-18', '2027-03-19',
    ])
    assert.equal(week.range, 'Sat, Mar 13 – Fri, Mar 19')
    assert.deepEqual(dayKeys(forward, spring), {
      '2027-03-14': ['c_day', 'a_before', 'b_after', 'd_late'],
      '2027-03-15': ['e_next'],
    })
    assert.deepEqual(week.days[1].items.map(({ when }) => when), ['All day', '1:30 AM', '3:30 AM', '11:30 PM'])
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
    assert.deepEqual(dayKeys(back, autumn), {
      '2026-11-01': ['c_day', 'a_first', 'b_second', 'd_last'],
      '2026-11-02': ['e_next'],
    })
    assert.deepEqual(weekAgenda(back, autumn).days[1].items.map(({ when }) => when), ['All day', '1:30 AM', '1:30 AM', '11:59 PM'])
    assert.equal(weekAgenda(back, autumn).days.length, 7)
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
    assert.deepEqual(dayKeys(entries, MONDAY), { '2026-12-07': ['c', 'd'], '2026-12-10': ['a'] })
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
    assert.equal(hasCalendarReadings(entries), true)
    const week = weekAgenda(entries, MONDAY)
    assert.deepEqual(dayKeys(entries, MONDAY), { '2026-12-08': ['a_good'], '2026-12-09': ['c_backwards'] })
    // An end that cannot be read, or is not after the start, is left out, not guessed.
    assert.deepEqual(week.days[1].items.map(({ when }) => when), ['10:00 AM'])
    assert.deepEqual(week.days[2].items.map(({ when }) => when), ['10:00 AM'])
    assert.deepEqual(week.empty.map(({ key }) => key), ['f_empty'])
    assert.deepEqual(new Set(week.others.map(({ key }) => key)), new Set(['b_bad_start', 'd_down', 'e_unknown', 'g_odd_state', 'h_sensor']))
    assert.equal(week.unavailable, 2)
    assert.equal(week.caution, '2 calendars are unavailable, so their events are not shown')
    assert.equal(week.summary, '2 events reported')
    assert.ok(!/complete|all events|every event/i.test(`${week.summary} ${week.caution}`))

    // Every reading is listed exactly once as a first listing.
    const listed = [
      ...week.days.flatMap(({ items }) => items.filter(({ first }) => first).map(({ entry }) => entry.key)),
      ...week.later.map(({ entry }) => entry.key),
      ...week.empty.map(({ key }) => key),
      ...week.others.map(({ key }) => key),
    ]
    assert.deepEqual(listed.sort(), entries.map(({ key }) => key).sort())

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

test('dates after the seven days are in the detail only, under Later', () => {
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
    const week = weekAgenda(entries, MONDAY)
    assert.deepEqual(dayKeys(entries, MONDAY), { '2026-12-07': ['a', 'b', 'c'], '2026-12-13': ['d_sunday'] })
    assert.equal(week.days[6].name, 'Sunday')
    assert.deepEqual(week.later.map(({ entry }) => entry.key), ['e_next_week', 'f_holiday'])
    assert.deepEqual(week.later.map(({ when }) => when), ['Mon, Dec 14 · 12:00 PM', 'Thu, Dec 24 · All day'])
    assert.equal(week.later[1].span, 'Thu, Dec 24 – Sat, Dec 26')
    assert.equal(week.events, 4)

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
  assert.deepEqual(weekAgenda(entries, MONDAY).empty, [])
})

test('the household week follows New York on a UTC display, including floating local clocks', () => {
  inZone('UTC', () => {
    const arrivals = calendar({
      a: reading({ start: '2026-12-08 19:00:00' }),
      b: reading({ start: '2026-12-09T01:30:00Z' }),
      c: reading({ start: '2026-12-09' }),
    })
    const week = weekAgenda(arrivals, Date.parse('2026-12-08T02:00:00Z'))
    assert.equal(week.days[0].iso, '2026-12-07')
    assert.deepEqual(week.days[1].items.map(item => item.when), ['7:00 PM', '8:30 PM'])
    assert.equal(week.days[2].items[0].when, 'All day')
    const old = calendar({ a: reading({ state: 'on', start: '2026-12-07T11:00Z', end: '2026-12-07T12:00Z' }) })
    assert.equal(readEvent(old[0], MONDAY)?.ended, true)
  })
})

test('the first listing of an overnight event includes the offscreen start time', () => {
  const entries = calendar({ night: reading({ state: 'on', start: '2026-12-06T19:00:00-05:00', end: '2026-12-07T09:00:00-05:00' }) })
  const item = weekAgenda(entries, Date.parse('2026-12-07T08:00:00-05:00')).days[0].items[0]
  assert.equal(item.span, 'Sun, Dec 6 7:00 PM – Mon, Dec 7 9:00 AM')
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
