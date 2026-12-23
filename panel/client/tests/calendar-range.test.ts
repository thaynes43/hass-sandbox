import assert from 'node:assert/strict'
import test from 'node:test'
import {
  cellFit, cellRows, cellTime, customRange, daysOf, deleteText, draft, formFor, monthOf, moveRange, newDate, rangeLabel, when, writeBody,
  type CalendarEvent, type Page,
} from '../src/core/calendar-range.ts'
import { calendarSession } from '../src/core/calendar-session.ts'
import { calendarColor } from '../src/core/calendar-color.ts'

const trip: CalendarEvent = {
  title: 'Trip', start: '2026-03-07', end: '2026-03-09', location: 'Park', notes: '',
  recurring: false, revision: 'first', edit: true, remove: true,
}
const timed = { ...trip, title: 'Train', start: '2026-03-08T01:30:00-05:00', end: '2026-03-08T03:30:00-04:00', revision: 'second' }
const midnight = { ...timed, title: 'Late', end: '2026-03-09T00:00:00-04:00' }
const source = { source: 'one', label: 'First', available: true, create: true, revision: 'month', events: [timed, trip, midnight] }
const page: Page = { ...monthOf('2026-03-31'), today: '2026-03-31', calendars: [source] }

test('month previews fit complete rows and keep household times and source colors', () => {
  assert.deepEqual(cellFit(350, 6), { compact: true, limit: 1 })
  assert.deepEqual(cellFit(380, 6), { compact: true, limit: 2 })
  assert.deepEqual(cellFit(380, 5), { compact: true, limit: 2 })
  assert.deepEqual(cellFit(656, 6), { compact: true, limit: 4 })
  assert.deepEqual(cellFit(680, 5), { compact: false, limit: 4 })
  assert.deepEqual(cellFit(541, 5), { compact: true, limit: 4 })
  assert.equal(cellTime(trip, '2026-03-07'), '')
  assert.equal(cellTime(timed, '2026-03-08'), '1:30am')
  // A night away names its end on the last day and nothing on a day it covers.
  const camp = { ...timed, start: '2026-03-08T18:00:00-04:00', end: '2026-03-10T10:30:00-04:00' }
  assert.deepEqual(['2026-03-08', '2026-03-09', '2026-03-10'].map(day => cellTime(camp, day)), ['6pm', '', 'until 10:30am'])
  assert.equal(cellTime({ ...timed, start: '2026-03-08T12:00:00-04:00' }, '2026-03-08'), '12pm')
  assert.deepEqual(['Family', 'Holidays', 'Hot tub'].map(calendarColor), [2, 5, 6])
  assert.deepEqual(['Our FAMILY', '@account', 'Holiday dates', 'Hot Tub service'].map(calendarColor), [2, 2, 5, 6])
})

test('a long title takes only a line that its day leaves empty', () => {
  const choice = (title: string) => ({ calendar: source, event: { ...trip, title } })
  const long = choice('A made-up title that needs room'), brief = choice('Brief')
  const lines = (events: typeof long[], limit: number) => cellRows(events.map(event => ({ ...event })), limit).map(([, count]) => count)
  assert.deepEqual(lines([long], 3), [2])
  assert.deepEqual(lines([long, long], 3), [2, 1])
  // One free line goes to the title that needs it most, and to a chore only when nobody else can use it.
  assert.deepEqual(lines([choice('A made-up class'), long], 3), [1, 2])
  const chore = { ...long, calendar: { ...source, label: 'Hot tub' } }
  assert.deepEqual(lines([choice('A made-up class'), chore], 3), [2, 1])
  assert.deepEqual(lines([brief, chore], 3), [1, 2])
  assert.deepEqual(lines([brief, long], 3), [1, 2])
  assert.deepEqual(lines([long, long, long], 3), [1, 1, 1])
  assert.deepEqual(lines([long, long, long, long], 3), [1, 1, 1])
  for (let limit = 1; limit < 6; limit++) for (let count = 0; count < 8; count++) {
    assert.ok(lines(Array.from({ length: count }, () => long), limit).reduce((sum, value) => sum + value, 0) <= limit)
  }
})

test('household chores are listed after what people have to be at', () => {
  const chore = { ...trip, title: 'Made-up filters', start: '2026-03-07', end: '2026-03-08' }
  const tub = { ...source, source: 'two', label: 'Hot tub', events: [chore] }
  const evening = { ...timed, title: 'Class', start: '2026-03-07T18:00:00-05:00', end: '2026-03-07T19:00:00-05:00' }
  const both = { ...page, calendars: [tub, { ...source, events: [evening, trip] }] }
  assert.deepEqual(daysOf(both, []).find(day => day.date === '2026-03-07')?.events.map(row => row.event.title), ['Trip', 'Class', 'Made-up filters'])
})

test('month and arbitrary windows cross year, leap and DST boundaries by local date', () => {
  assert.deepEqual(monthOf('2026-12-31', 1), { start: '2026-12-27', end: '2027-02-07' })
  assert.equal(rangeLabel(monthOf('2026-01-01', -1), true), 'December 2025')
  assert.deepEqual(moveRange(monthOf('2028-03-31'), -1, true), { start: '2028-01-30', end: '2028-03-05' })
  // Whole weeks from Sunday, never over the gateway's 42 days, and the arrows never skip or repeat a month.
  for (let at = monthOf('2026-01-01'), month = 0; month < 60; month++, at = moveRange(at, 1, true)) {
    const days = daysOf({ ...page, ...at }, [])
    assert.ok(days.length % 7 === 0 && days.length <= 42)
    assert.equal(new Date(at.start).getUTCDay(), 0)
    assert.deepEqual(moveRange(moveRange(at, 1, true), -1, true), at)
    assert.equal(rangeLabel(at, true), new Date(Date.UTC(2026, month, 1)).toLocaleString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' }))
  }
  assert.deepEqual(customRange('2028-02-29', '2028-02-29'), { start: '2028-02-29', end: '2028-03-01' })
  assert.deepEqual(moveRange(customRange('2026-10-29', '2026-11-04')!, 1, false), { start: '2026-11-05', end: '2026-11-12' })
  assert.ok(customRange('2026-03-01', '2026-04-11'))
  assert.equal(customRange('2026-03-01', '2026-04-12'), undefined)
  assert.equal(customRange('2026-02-29', '2026-03-01'), undefined)
  assert.equal(customRange('2026-03-02', '2026-03-01'), undefined)
})

test('day membership includes earlier events, omits the exclusive end, and preserves separate rows', () => {
  const days = daysOf(page, [])
  assert.equal(days.length, 35)
  assert.deepEqual(days[6].events.map(row => row.event.title), ['Trip'])
  assert.deepEqual(days[7].events.map(row => row.event.title), ['Trip', 'Train', 'Late'])
  assert.deepEqual(days[8].events, [])
  assert.equal(daysOf(page, ['one'])[7].events.length, 0)
  assert.equal(when(trip), 'All day · Sat, Mar 7, 2026 – Sun, Mar 8, 2026')
  const day = { ...trip, end: '2026-03-08' }
  assert.deepEqual([when(day), when(day, '2026-03-07')], ['Sat, Mar 7, 2026 · All day', 'All day'])
  assert.equal(when(trip, '2026-03-07'), 'All day · Sat, Mar 7 – Sun, Mar 8')
  const show = { ...timed, start: '2026-03-10T18:30:00-04:00', end: '2026-03-10T21:30:00-04:00' }
  assert.equal(when(show, '2026-03-10').replaceAll('\u202f', ' '), '6:30 PM – 9:30 PM')
  assert.match(when(timed), /1:30 AM EST – 3:30 AM EDT/)
})

test('a new event starts on the open day, else today, else the first day on view', () => {
  assert.equal(newDate(page, '2026-03-09', '2026-03-31', true), '2026-03-09')
  assert.equal(newDate(page, '', '2026-03-31', true), '2026-03-31')
  const may = { ...page, ...monthOf('2026-05-20') }
  assert.equal(newDate(may, '', '2026-03-31', true), '2026-05-01')
  assert.equal(newDate({ ...page, ...customRange('2026-06-09', '2026-06-12')! }, '', '2026-03-31', false), '2026-06-09')
  // The form it opens can be saved once it has a title.
  for (const [view, date] of [[page, '2026-03-31'], [may, '2026-05-01']] as const) {
    const fields = draft({ ...formFor(newDate(view, '', '2026-03-31', true)), title: 'Made-up class' })
    assert.equal(fields?.start, date)
    assert.equal(writeBody({ ...view, calendars: [source] }, source, undefined, fields)?.op, 'create')
  }
})

test('form converts inclusive all-day dates and keeps Eastern wall times independent of device zone', () => {
  const form = formFor(page.today, trip)
  assert.equal(form.end, '2026-03-08')
  assert.equal(draft(form)?.end, trip.end)
  const value = draft(formFor(page.today, timed))
  assert.equal(value?.start, '2026-03-08T01:30')
  assert.equal(value?.end, '2026-03-08T03:30')
  for (const [day, from] of [['2026-03-08', '02:15'], ['2026-11-01', '01:15'], ['2026-11-01', '12:99']]) {
    assert.equal(draft({ ...form, allDay: false, start: day, end: day, from, to: '18:00' }), undefined)
  }
  for (const title of ['  ', 'x'.repeat(121)]) assert.equal(draft({ ...form, title }), undefined)
  assert.equal(draft({ ...form, allDay: false, start: form.end, from: '10:00', to: '09:00' }), undefined)
})

test('only the exact selection builds a write, with a separate explicit delete confirmation', () => {
  const fields = draft(formFor(page.today, trip))
  const base = { start: page.start, end: page.end, source: 'one' }
  assert.deepEqual(writeBody(page, source, undefined, fields), { ...base, op: 'create', revision: 'month', event: fields })
  assert.deepEqual(writeBody(page, source, timed, fields), { ...base, op: 'edit', revision: 'second', event: fields })
  assert.equal(writeBody(page, source, timed, undefined), undefined)
  assert.equal(writeBody(page, source, timed, fields, true), undefined)
  assert.equal(writeBody(page, source, { ...timed }, undefined, true), undefined)
  assert.equal(writeBody(page, { ...source }, timed, fields), undefined)
  assert.deepEqual(writeBody(page, source, timed, undefined, true), { ...base, op: 'delete', revision: 'second', confirm: true })
  // One occurrence is the default. A wider deletion is always named.
  for (const scope of ['future', 'all']) {
    assert.deepEqual(writeBody(page, source, timed, undefined, true, scope), { ...base, op: 'delete', revision: 'second', confirm: true, scope })
  }
  assert.equal('scope' in writeBody(page, source, timed, fields, false, 'all')!, false)
  const other = { ...timed, revision: null }
  const readOnly = { ...source, create: false, events: [other] }
  const readPage = { ...page, calendars: [readOnly] }
  assert.equal(writeBody(readPage, readOnly, other, undefined, true), undefined)
  assert.equal(writeBody(readPage, readOnly, undefined, fields), undefined)
})

test('the delete question names the title, the date and what stays', () => {
  const lesson = { ...trip, title: 'Made-up lesson', recurring: true }
  assert.equal(deleteText(trip, 'one'), 'Deletes “Trip” on Sat, Mar 7, 2026.')
  assert.equal(deleteText(lesson, 'one'), 'Deletes “Made-up lesson” on Sat, Mar 7, 2026 only. The others stay.')
  assert.equal(deleteText(lesson, 'future'), 'Deletes “Made-up lesson” on Sat, Mar 7, 2026 and every later one. Earlier ones stay.')
  assert.equal(deleteText(lesson, 'all'), 'Deletes the whole “Made-up lesson” series, past and future.')
})

test('viewer, initial read failure, stale epoch and teardown all fail closed', async () => {
  let epoch: number | undefined
  let calls = 0
  const fail = () => { calls++; throw new Error('unavailable') }
  const viewer = calendarSession(() => epoch, fail)
  epoch = 5
  await assert.rejects(viewer.request({ op: 'read' }))
  const sheet = calendarSession(() => epoch, fail)
  await assert.rejects(sheet.request({ op: 'edit' }))
  await assert.rejects(sheet.request({ op: 'read' }))
  await assert.rejects(sheet.request({ op: 'read' }))
  assert.equal(calls, 1)
  const ready = calendarSession(() => epoch, async <T>() => { calls++; return page as T })
  await ready.request({ op: 'read' })
  epoch++
  await assert.rejects(ready.request({ op: 'edit' }))
  ready.close()
  assert.equal(ready.live(), false)
  assert.equal(calls, 2)
})

test('rapid taps have one dispatch and an old reply cannot enable a new epoch', async () => {
  let epoch = 8
  let calls = 0
  const sheet = calendarSession(() => epoch, async <T>(name: string, current: number) => {
    assert.equal(name, 'calendar')
    assert.equal(current, 8)
    calls++
    return page as T
  })
  await sheet.request({ op: 'read' })
  const first = sheet.request({ op: 'create' })
  const second = sheet.request({ op: 'create' })
  epoch++
  await Promise.all([assert.rejects(first, /unavailable/), assert.rejects(second, /busy/)])
  assert.equal(calls, 2)
})
