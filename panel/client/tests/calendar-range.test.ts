import assert from 'node:assert/strict'
import test from 'node:test'
import {
  cellFit, cellTime, customRange, daysOf, draft, formFor, monthOf, moveRange, rangeLabel, when, writeBody,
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
  assert.deepEqual(cellFit(656, 6), { compact: false, limit: 3 })
  assert.deepEqual(cellFit(680, 5), { compact: false, limit: 4 })
  assert.equal(cellTime(trip, '2026-03-07'), '')
  assert.equal(cellTime(timed, '2026-03-08'), '1:30am')
  assert.equal(cellTime(timed, '2026-03-09'), 'Cont.')
  assert.equal(cellTime({ ...timed, start: '2026-03-08T12:00:00-04:00' }, '2026-03-08'), '12pm')
  assert.deepEqual(['Family', 'Holidays', 'Hot tub'].map(calendarColor), [2, 5, 6])
  assert.deepEqual(['Our FAMILY', '@account', 'Holiday dates', 'Hot Tub service'].map(calendarColor), [2, 2, 5, 6])
})

test('month and arbitrary windows cross year, leap and DST boundaries by local date', () => {
  assert.deepEqual(monthOf('2026-12-31', 1), { start: '2027-01-01', end: '2027-02-01' })
  assert.equal(rangeLabel(monthOf('2026-01-01', -1), true), 'December 2025')
  assert.deepEqual(moveRange(monthOf('2028-03-31'), -1, true), { start: '2028-02-01', end: '2028-03-01' })
  assert.deepEqual(customRange('2028-02-29', '2028-02-29'), { start: '2028-02-29', end: '2028-03-01' })
  assert.deepEqual(moveRange(customRange('2026-10-29', '2026-11-04')!, 1, false), { start: '2026-11-05', end: '2026-11-12' })
  assert.ok(customRange('2026-03-01', '2026-04-11'))
  assert.equal(customRange('2026-03-01', '2026-04-12'), undefined)
  assert.equal(customRange('2026-02-29', '2026-03-01'), undefined)
  assert.equal(customRange('2026-03-02', '2026-03-01'), undefined)
})

test('day membership includes earlier events, omits the exclusive end, and preserves separate rows', () => {
  const days = daysOf(page, [])
  assert.equal(days.length, 31)
  assert.deepEqual(days[6].events.map(row => row.event.title), ['Trip'])
  assert.deepEqual(days[7].events.map(row => row.event.title), ['Trip', 'Train', 'Late'])
  assert.deepEqual(days[8].events, [])
  assert.equal(daysOf(page, ['one'])[7].events.length, 0)
  assert.match(when(trip), /Mar 7, 2026 – Sun, Mar 8, 2026 · All day/)
  assert.match(when(timed), /1:30 AM EST – 3:30 AM EDT/)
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
  const other = { ...timed, revision: null }
  const readOnly = { ...source, create: false, events: [other] }
  const readPage = { ...page, calendars: [readOnly] }
  assert.equal(writeBody(readPage, readOnly, other, undefined, true), undefined)
  assert.equal(writeBody(readPage, readOnly, undefined, fields), undefined)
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
