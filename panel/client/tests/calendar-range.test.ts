import assert from 'node:assert/strict'
import test from 'node:test'
import {
  cellFit, cellRows, cellTime, customRange, daysOf, formFor, monthOf, moveRange, newDate, rangeLabel,
  type CalendarEvent, type Page,
} from '../src/core/calendar-range.ts'
import { calendarSession } from '../src/core/calendar-session.ts'
import { calendarColor } from '../src/core/calendar-color.ts'

const trip: CalendarEvent = {
  title: 'Trip', start: '2026-03-07', end: '2026-03-09', location: 'Park', notes: '',
  day: '', when: 'All day · Sat, Mar 7, 2026 – Sun, Mar 8, 2026', times: ['', ''], rank: 0,
  recurring: false, revision: 'first', edit: true, remove: true,
}
const timed: CalendarEvent = {
  ...trip, title: 'Train', start: '2026-03-08T01:30:00-05:00', end: '2026-03-08T03:30:00-04:00', times: ['1:30am', 'until 3:30am'], rank: 1, revision: 'second',
}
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
  const camp = { ...timed, start: '2026-03-08T18:00:00-04:00', end: '2026-03-10T10:30:00-04:00', times: ['6pm', 'until 10:30am'] as const }
  assert.deepEqual(['2026-03-08', '2026-03-09', '2026-03-10'].map(day => cellTime(camp, day)), ['6pm', '', 'until 10:30am'])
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
  const chore = { ...long, event: { ...long.event, rank: 2 } }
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
  const chore = { ...trip, title: 'Made-up filters', start: '2026-03-07', end: '2026-03-08', rank: 2 }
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
})

test('a new event starts on the open day, else today, else the first day on view', () => {
  assert.equal(newDate(page, '2026-03-09', '2026-03-31', true), '2026-03-09')
  assert.equal(newDate(page, '', '2026-03-31', true), '2026-03-31')
  const may = { ...page, ...monthOf('2026-05-20') }
  assert.equal(newDate(may, '', '2026-03-31', true), '2026-05-01')
  assert.equal(newDate({ ...page, ...customRange('2026-06-09', '2026-06-12')! }, '', '2026-03-31', false), '2026-06-09')
})

test('the form starts with an inclusive last day, the wall times and the repeat rule of the event', () => {
  const blank = { location: '', notes: '', repeat: '', every: '1', days: [], ends: '', limit: '' }
  assert.deepEqual(formFor('2026-03-31'), { ...blank, title: '', allDay: true, start: '2026-03-31', end: '2026-03-31', from: '09:00', to: '10:00' })
  assert.equal(formFor(page.today, trip).end, '2026-03-08')
  assert.deepEqual(formFor(page.today, { ...timed, recurring: true, rule: 'WEEKLY 2 MO,WE until 2027-01-31' }), {
    ...blank, title: 'Train', location: 'Park', allDay: false, start: '2026-03-08', end: '2026-03-08', from: '01:30', to: '03:30',
    repeat: 'WEEKLY', every: '2', days: ['MO', 'WE'], ends: 'until', limit: '2027-01-31',
  })
  assert.deepEqual(formFor(page.today, { ...timed, rule: 'DAILY 1' }), { ...formFor(page.today, timed), repeat: 'DAILY' })
  assert.equal(formFor(page.today, { ...timed, rule: 'KEEP' }).repeat, 'KEEP')
})

test('a read that fails can be asked again, and each connection answers a read before it carries a change', async () => {
  let epoch: number | undefined
  let fails = true
  const sent: unknown[] = []
  const sheet = calendarSession(() => epoch, async <T>(_: string, at: number, body: Record<string, unknown>) => {
    sent.push([at, body.op])
    if (fails) throw new Error('unavailable')
    return page as T
  })
  const refused = async (op: string) => {
    const before = sent.length
    await assert.rejects(sheet.request({ op }), /unavailable/)
    assert.equal(sent.length, before, op)
  }
  // Opened while the link was down.
  assert.equal(sheet.live(), false)
  await refused('read')
  epoch = 5
  assert.equal(sheet.live(), true)
  await refused('edit')
  await assert.rejects(sheet.request({ op: 'read' }))
  await refused('edit')
  fails = false
  await sheet.request({ op: 'read' })
  await sheet.request({ op: 'edit' })
  // The next connection, also that of a restarted gateway, which can have the same number.
  for (const next of [6, 6]) {
    epoch = undefined
    assert.equal(sheet.live(), false)
    await refused('edit')
    sheet.lost()
    epoch = next
    await refused('edit')
    await sheet.request({ op: 'read' })
    await sheet.request({ op: 'edit' })
  }
  assert.deepEqual(sent, [[5, 'read'], ...[5, 6, 6].flatMap(at => [[at, 'read'], [at, 'edit']])])
  sheet.close()
  assert.equal(sheet.live(), false)
  await refused('read')
})

test('a read left over from before a break holds up nobody, and a change does until it has ended', async () => {
  let epoch: number | undefined = 5
  const answers: (() => void)[] = []
  const sheet = calendarSession(() => epoch, <T>() => new Promise<T>(resolve => answers.push(() => resolve(page as T))))
  const back = (at: number) => {
    epoch = undefined
    sheet.lost()
    epoch = at
  }
  const old = assert.rejects(sheet.request({ op: 'read' }), /unavailable/)
  // A restarted gateway counts from the same number again. The late answer still opens nothing.
  back(5)
  await sheet.settled()
  const read = sheet.request({ op: 'read' })
  answers[0]()
  await old
  await assert.rejects(sheet.request({ op: 'edit' }), /unavailable/)
  await assert.rejects(sheet.request({ op: 'read' }), /busy/, 'its end must not let a second one in')
  answers[1]()
  await read

  const change = assert.rejects(sheet.request({ op: 'edit' }), /unavailable/)
  back(6)
  await assert.rejects(sheet.request({ op: 'read' }), /busy/)
  let settled = false
  const wait = sheet.settled().then(() => { settled = true })
  await new Promise(resolve => setTimeout(resolve))
  assert.equal(settled, false)
  answers[2]()
  await Promise.all([change, wait])
  const next = sheet.request({ op: 'read' })
  answers[3]()
  await next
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
  await assert.rejects(sheet.request({ op: 'create' }), /unavailable/)
  assert.equal(calls, 2, 'an answer from before the break opens nothing')
})
