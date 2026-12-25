import assert from 'node:assert/strict'
import test from 'node:test'
import { cellFit, cellRows, daysOf, formFor, frame, known, type CalendarEvent, type Page } from '../src/core/calendar-range.ts'
import { calendarSession } from '../src/core/calendar-session.ts'
import { calendarColor } from '../src/core/calendar-color.ts'

const trip: CalendarEvent = {
  title: 'Trip', start: '2026-03-07', end: '2026-03-09', location: 'Park', notes: '',
  day: '', when: 'All day · Sat, Mar 7, 2026 – Sun, Mar 8, 2026', rank: 0,
  recurring: false, revision: 'first', edit: true, remove: true,
}
const timed: CalendarEvent = {
  ...trip, title: 'Train', start: '2026-03-08T01:30:00-05:00', end: '2026-03-08T03:30:00-04:00', rank: 1, revision: 'second',
}
const midnight = { ...timed, title: 'Late', end: '2026-03-09T00:00:00-04:00' }
const source = { source: 'one', label: 'First', available: true, create: true, revision: 'month', events: [timed, trip, midnight] }
const page: Page = {
  ...frame('2026-03-31', '2026-03-31'), calendars: [source, { ...source, source: 'two', label: 'Second', events: [trip] }], days: [
    { date: '2026-03-07', name: 'Sat, Mar 7, 2026', head: ['Sat', '7'], rows: [[0, 1, ''], [1, 0, '']] },
    { date: '2026-03-08', name: 'Sun, Mar 8, 2026', head: ['Sun', '8'], rows: [[0, 1, ''], [0, 0, '1:30am', '5% 0% 85% 0%', 0.1]] },
  ],
}

test('month previews fit complete rows and keep household times and source colors', () => {
  assert.deepEqual(cellFit(350, 6), { compact: true, limit: 1 })
  assert.deepEqual(cellFit(380, 6), { compact: true, limit: 2 })
  assert.deepEqual(cellFit(380, 5), { compact: true, limit: 2 })
  assert.deepEqual(cellFit(656, 6), { compact: true, limit: 4 })
  assert.deepEqual(cellFit(680, 5), { compact: false, limit: 4 })
  assert.deepEqual(cellFit(541, 5), { compact: true, limit: 4 })
  assert.deepEqual(['Family', 'Holidays', 'Hot tub'].map(calendarColor), [2, 5, 6])
  assert.deepEqual(['Our FAMILY', '@account', 'Holiday dates', 'Hot Tub service'].map(calendarColor), [2, 2, 5, 6])
})

test('a long title takes only a line that its day leaves empty', () => {
  const choice = (title: string) => ({ calendar: source, event: { ...trip, title }, time: '' })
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

test('the frame before the first answer is that month in whole weeks, or has the tapped day', () => {
  for (const [date, start, end, label] of [
    ['2026-12-31', '2026-11-29', '2027-01-03', 'December 2026'], ['2026-02-10', '2026-02-01', '2026-03-01', 'February 2026'],
    ['2026-08-01', '2026-07-26', '2026-09-06', 'August 2026'], ['2028-02-29', '2028-01-30', '2028-03-05', 'February 2028'],
  ]) {
    const month = frame(date, '2026-03-31')
    assert.deepEqual([month.start, month.end, month.label, month.view, month.at], [start, end, label, 'month', date])
    assert.ok(month.days.length % 7 === 0 && month.days.length <= 42)
    assert.equal(new Date(month.days[0].date).getUTCDay(), 0)
    assert.ok(month.days.every(day => day.out === (day.date.slice(0, 7) !== date.slice(0, 7)) && !day.rows.length))
    const day = month.days.find(item => item.date === date)
    assert.deepEqual(day?.head, ['', String(Number(date.slice(8)))])
  }
  assert.equal(frame('2026-03-08', '2026-03-31').days[7].name, 'Sun, Mar 8, 2026')
})

test('a day has the rows of the gateway in their order, without those of a hidden calendar', () => {
  const named = (hidden: string[]) => daysOf(page, hidden).map(day => day.events.map(row => [row.calendar.label, row.event.title, row.time, row.inset]))
  assert.deepEqual(named([]), [
    [['First', 'Trip', '', undefined], ['Second', 'Trip', '', undefined]], [['First', 'Trip', '', undefined], ['First', 'Train', '1:30am', '5% 0% 85% 0%']],
  ])
  assert.deepEqual(named(['one']).map(rows => rows.map(([label]) => label)), [['Second'], []])
  assert.equal(daysOf(page, [])[1].events[1].share, 0.1)
})

test('once the calendar has answered, the events from Home have their place, notes and keys, each at its own', () => {
  const plain = (event: CalendarEvent) => ({ ...event, location: '', revision: null, edit: false, remove: false })
  const home: Page = { ...page, calendars: [
    { ...source, create: false, revision: null, events: [trip, timed, timed, midnight].map(plain) },
    { ...source, source: 'three', label: 'Third', events: [plain(trip)] }, { ...source, source: 'two', label: 'Second', available: false, events: [] },
  ] }
  // Two with one name and time are two events. One that has moved meanwhile is not the same any more.
  const twin = { ...timed, revision: 'third' }
  const own: Page = { ...page, calendars: [{ ...source, events: [twin, { ...midnight, end: '2026-03-09T01:00:00-04:00' }, timed, trip] }, page.calendars[1]] }
  const [first, third, second] = known(home, own).calendars
  assert.deepEqual([first.events[0], first.events[1], first.events[2]], [trip, twin, timed])
  assert.deepEqual(first.events[3], plain(midnight))
  assert.deepEqual([first.create, first.revision], [true, 'month'])
  assert.deepEqual([third.events, second.available, second.events], [[plain(trip)], false, []], 'and nothing that Home does not show')
  const long = { ...timed, title: 'A name that goes on '.repeat(9) }
  const cut = { ...home, calendars: [{ ...source, events: [plain({ ...long, title: long.title.slice(0, 119) + '…' })] }] }
  assert.deepEqual(known(cut, { ...page, calendars: [{ ...source, events: [long] }] }).calendars[0].events, [long])
  assert.deepEqual(known(home, { ...own, calendars: [] }), home, 'before the answer it is as Home sent it')
  assert.deepEqual(known(home, own).days, home.days)
})

test('the form starts with an inclusive last day, the wall times and the repeat rule of the event', () => {
  const blank = { location: '', notes: '', repeat: '', every: '1', days: [], ends: '', limit: '' }
  assert.deepEqual(formFor('2026-03-31'), { ...blank, title: '', allDay: true, start: '2026-03-31', end: '2026-03-31', from: '09:00', to: '10:00' })
  // An hour of the week that was tapped, and nothing of it once an event is given.
  assert.deepEqual(formFor('2026-03-31', undefined, ['23:00', '23:59', '11 PM']), { ...formFor('2026-03-31'), allDay: false, from: '23:00', to: '23:59' })
  assert.deepEqual(formFor('2026-03-31', timed, ['23:00', '23:59']), formFor('2026-03-31', timed))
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
  await sheet.idle()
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
  const wait = sheet.idle().then(() => { settled = true })
  await new Promise(resolve => setTimeout(resolve))
  assert.equal(settled, false)
  answers[2]()
  await Promise.all([change, wait])
  const next = sheet.request({ op: 'read' })
  answers[3]()
  await next
})

test('a change goes out beside a reading that is slow, once, and waits only for another change', async () => {
  let epoch: number | undefined = 5
  const sent: unknown[] = []
  const answers: (() => void)[] = []
  const sheet = calendarSession(() => epoch, <T>(_: string, __: number, body: Record<string, unknown>) => new Promise<T>(resolve => {
    answers.push(() => resolve(page as T))
    // One too many would wait for ever.
    if (sent.push(body.op) > 3) resolve(page as T)
  }))
  const first = sheet.request({ op: 'read' })
  answers[0]()
  await first
  const slow = sheet.request({ op: 'read' })
  // The sheet closes as soon as the answer to the question is given, so the change has to be on its way by then.
  await sheet.idle(true)
  const change = assert.rejects(sheet.request({ op: 'delete' }), /unavailable/)
  assert.deepEqual(sent, ['read', 'read', 'delete'])
  for (const op of ['delete', 'read']) await assert.rejects(sheet.request({ op }), /busy/)
  // The reading ends first. The change is still the one that the next has to wait for.
  answers[1]()
  await slow
  for (const op of ['delete', 'read']) await assert.rejects(sheet.request({ op }), /busy/)
  epoch = undefined
  sheet.lost()
  epoch = 6
  let settled = false
  const wait = sheet.idle(true).then(() => { settled = true })
  await new Promise(resolve => setTimeout(resolve))
  assert.equal(settled, false, 'a change from before a break holds up the next one')
  answers[2]()
  await Promise.all([change, wait])
  assert.deepEqual(sent, ['read', 'read', 'delete'])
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
