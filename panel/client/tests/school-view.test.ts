import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import postcss from 'postcss'
import {
  boardNotices,
  civilToday,
  dayOff,
  lunchDetail,
  lunchHeading,
  pickDay,
  schoolBoard,
  shiftDate,
  type SchoolDay,
  type SchoolEntry,
} from '../src/core/school-view.ts'
import { describe } from '../src/core/view-model.ts'

// Synthetic rows only. Monday 2031-12-15 12:00 in New York is 17:00 UTC.
const NOON = Date.UTC(2031, 11, 15, 17)

function row(date: string, title: string, text = 'Text', status: SchoolDay['status'] = 'normal'): SchoolDay {
  return { date, title, text, status }
}

test('today is the New York civil date on both sides of midnight and of a clock change', () => {
  assert.equal(civilToday(NOON), '2031-12-15')
  // 04:59 UTC is 23:59 the evening before in New York. 05:00 UTC is midnight.
  assert.equal(civilToday(Date.UTC(2031, 11, 15, 4, 59)), '2031-12-14')
  assert.equal(civilToday(Date.UTC(2031, 11, 15, 5, 0)), '2031-12-15')
  // Summer time: midnight is 04:00 UTC.
  assert.equal(civilToday(Date.UTC(2031, 5, 10, 3, 59)), '2031-06-09')
  assert.equal(civilToday(Date.UTC(2031, 5, 10, 4, 0)), '2031-06-10')
  assert.equal(civilToday(Number.NaN), null)
  assert.equal(civilToday(Number.POSITIVE_INFINITY), null)
})

test('a date moves by whole civil days and never through a local clock', () => {
  assert.equal(shiftDate('2031-12-29', 6), '2032-01-04')
  assert.equal(shiftDate('2032-02-28', 1), '2032-02-29')
  assert.equal(shiftDate('2031-03-09', 1), '2031-03-10')
  assert.equal(shiftDate('2031-11-02', 1), '2031-11-03')
  assert.equal(shiftDate('2031-02-30', 1), null)
  assert.equal(shiftDate('2031-2-3', 1), null)
  assert.equal(shiftDate('', 1), null)
})

test('the board lists seven dates from today, keeps sparse days and every school of a day', () => {
  const board = schoolBoard([
    row('2031-12-17', 'North School', 'Pasta'),
    row('2031-12-15', 'North School', 'Pizza'),
    row('2031-12-15', 'South School', 'Soup'),
    row('2031-12-21', 'North School', 'Tacos'),
  ], NOON)
  assert.ok(board)
  assert.equal(board.today, '2031-12-15')
  assert.deepEqual(board.days.map(({ date }) => date), [
    '2031-12-15', '2031-12-16', '2031-12-17', '2031-12-18', '2031-12-19', '2031-12-20', '2031-12-21',
  ])
  assert.deepEqual(board.days.map(({ relation }) => relation), [
    'today', 'tomorrow', 'later', 'later', 'later', 'later', 'later',
  ])
  assert.deepEqual(board.days.map(({ weekday }) => weekday), ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
  assert.deepEqual(board.days.map(({ monthDay }) => monthDay), [
    'Dec 15', 'Dec 16', 'Dec 17', 'Dec 18', 'Dec 19', 'Dec 20', 'Dec 21',
  ])
  assert.deepEqual(board.days[0].rows.map(({ title }) => title), ['North School', 'South School'])
  assert.deepEqual(board.days.map(({ status }) => status), [
    'normal', 'empty', 'normal', 'empty', 'empty', 'empty', 'normal',
  ])
  assert.equal(board.days[0].heading, 'Today · Monday, December 15')
  assert.equal(board.days[1].heading, 'Tomorrow · Tuesday, December 16')
  assert.equal(board.days[2].heading, 'Wednesday, December 17')
})

test('date labels do not shift with the clock, the zone of the host or a year end', () => {
  // 23:30 on New Year's Eve in New York. The UTC date is already January 1.
  const late = Date.UTC(2032, 0, 1, 4, 30)
  const board = schoolBoard([row('2031-12-31', 'Day 3'), row('2032-01-02', 'Day 4')], late)
  assert.ok(board)
  assert.equal(board.today, '2031-12-31')
  assert.equal(board.days[0].heading, 'Today · Wednesday, December 31')
  assert.equal(board.days[1].heading, 'Tomorrow · Thursday, January 1')
  assert.deepEqual(board.days.map(({ date }) => date).slice(-2), ['2032-01-05', '2032-01-06'])
  assert.equal(board.days[2].rows[0].title, 'Day 4')
  // The spring clock change does not drop or repeat a date.
  const spring = schoolBoard([row('2031-03-09', 'Day 1')], Date.UTC(2031, 2, 8, 17))
  assert.deepEqual(spring?.days.map(({ monthDay }) => monthDay), [
    'Mar 8', 'Mar 9', 'Mar 10', 'Mar 11', 'Mar 12', 'Mar 13', 'Mar 14',
  ])
})

test('no row is cut: text stays whole and rows outside the week or without a date still show', () => {
  const long = 'Entree '.repeat(200).trim() + '\nSides: fruit'
  const board = schoolBoard([
    row('2031-12-15', 'North School', long),
    row('2031-12-14', 'North School', 'Yesterday'),
    row('2031-12-25', 'North School', 'Far'),
    row('2031-02-30', 'North School', 'Impossible'),
    row('soon', 'South School', 'Undated'),
  ], NOON)
  assert.ok(board)
  assert.deepEqual(board.days.map(({ date, relation }) => [date, relation]), [
    ['2031-12-14', 'earlier'],
    ['2031-12-15', 'today'],
    ['2031-12-16', 'tomorrow'],
    ['2031-12-17', 'later'],
    ['2031-12-18', 'later'],
    ['2031-12-19', 'later'],
    ['2031-12-20', 'later'],
    ['2031-12-21', 'later'],
    ['2031-12-25', 'later'],
    ['', 'undated'],
  ])
  assert.equal(board.days[1].rows[0].text, long)
  assert.equal(board.days[0].heading, 'Earlier · Sunday, December 14')
  assert.equal(board.days.at(-1)?.heading, 'No date')
  assert.deepEqual(board.days.at(-1)?.rows.map(({ text }) => text), ['Impossible', 'Undated'])
  assert.equal(board.days.reduce((count, day) => count + day.rows.length, 0), 5)
})

test('stale and partial rows mark their day and are counted for the notice', () => {
  const board = schoolBoard([
    row('2031-12-15', 'North School', 'Pizza', 'partial'),
    row('2031-12-15', 'South School', 'Soup', 'stale'),
    row('2031-12-16', 'North School', 'Pasta', 'partial'),
    row('2031-12-17', 'North School', 'Tacos'),
  ], NOON)
  assert.ok(board)
  assert.deepEqual(board.days.slice(0, 3).map(({ status }) => status), ['stale', 'partial', 'normal'])
  assert.deepEqual(boardNotices(board), [
    { status: 'stale', text: 'Stale: 1 listing may be out of date.' },
    { status: 'partial', text: 'Partial: 2 listings may be incomplete.' },
  ])
  const clean = schoolBoard([row('2031-12-17', 'Day 3')], NOON)
  assert.ok(clean)
  assert.deepEqual(boardNotices(clean), [])
})

test('the first day shown is the next one with rows, and a tapped day wins while it exists', () => {
  const board = schoolBoard([row('2031-12-17', 'Day 3'), row('2031-12-18', 'Day 4')], NOON)
  assert.ok(board)
  assert.equal(pickDay(board, undefined).date, '2031-12-17')
  assert.equal(pickDay(board, '2031-12-15').date, '2031-12-15')
  assert.equal(pickDay(board, '2031-12-18').date, '2031-12-18')
  // The picked day rolled off the week: fall back instead of showing nothing.
  assert.equal(pickDay(board, '2031-12-01').date, '2031-12-17')

  const today = schoolBoard([row('2031-12-15', 'Day 1'), row('2031-12-14', 'Day 5')], NOON)
  assert.ok(today)
  assert.equal(pickDay(today, undefined).date, '2031-12-15')

  // Only an earlier day has rows: today is shown, with nothing listed, not yesterday as if current.
  const past = schoolBoard([row('2031-12-14', 'Day 5')], NOON)
  assert.ok(past)
  assert.equal(pickDay(past, undefined).date, '2031-12-15')
  assert.equal(pickDay(past, undefined).rows.length, 0)
})

test('without rows or a usable clock nothing is invented', () => {
  assert.equal(schoolBoard(undefined, NOON), null)
  assert.equal(schoolBoard([], NOON), null)
  const board = schoolBoard([row('2031-12-17', 'Day 3'), row('2031-12-15', 'Day 1')], Number.NaN)
  assert.ok(board)
  assert.equal(board.today, null)
  assert.deepEqual(board.days.map(({ date, relation }) => [date, relation]), [
    ['2031-12-15', 'later'],
    ['2031-12-17', 'later'],
  ])
  assert.equal(board.days[0].heading, 'Monday, December 15')
  assert.equal(pickDay(board, undefined).date, '2031-12-15')
})

test('an entry keeps its summary with or without a week', () => {
  const base = { key: 'school_lunch', label: 'School lunch', group: 'lunch', kind: 'sensor', attributes: {} }
  const live: SchoolEntry = { ...base, state: 'Pizza', schoolDays: [row('2031-12-15', 'North School', 'Pizza')] }
  const down: SchoolEntry = { ...base, state: 'unavailable' }
  assert.equal(describe(live, NOON).value, 'Pizza')
  assert.equal(describe(down, NOON).value, 'Unavailable')
  assert.equal(schoolBoard(down.schoolDays, NOON), null)
  assert.equal(schoolBoard(live.schoolDays, NOON)?.days.length, 7)
})

const LUNCH: SchoolEntry = {
  key: 'school_lunch', label: 'School lunch', group: 'lunch', kind: 'sensor', attributes: {},
  state: '2031-12-16 · North School — Soup',
  schoolDays: [
    row('2031-12-15', 'North School', 'Pizza'),
    row('2031-12-16', 'North School', 'Soup'),
    row('2031-12-16', 'South School', 'No school'),
    row('2031-12-18', 'South School', 'Pasta with vegetables'),
  ],
}

test('lunch opens on the publisher date and browses only dates reported for the chosen school', () => {
  const all = lunchDetail(LUNCH, NOON)
  assert.ok(all)
  assert.deepEqual(all.schools, ['North School', 'South School'])
  assert.equal(all.school, undefined)
  assert.deepEqual(all.board.days.map((day) => day.date), ['2031-12-15', '2031-12-16', '2031-12-18'])
  assert.equal(all.shown.date, '2031-12-16')
  assert.deepEqual(all.shown.rows.map((day) => day.text), ['Soup', 'No school'])

  const south = lunchDetail(LUNCH, NOON, 'South School', '2031-12-15')
  assert.ok(south)
  assert.deepEqual(south.board.days.map((day) => day.date), ['2031-12-16', '2031-12-18'])
  assert.deepEqual(south.shown.rows.map((day) => day.text), ['No school'])
  assert.equal(lunchDetail(LUNCH, NOON, 'South School', '2031-12-18')?.shown.rows[0].text, 'Pasta with vegetables')
})

test('lunch retains valid school and date choices through reordered and changed readings', () => {
  const long = 'A'.repeat(512)
  const refreshed: SchoolEntry = {
    ...LUNCH,
    state: '2031-12-18 · South School — Pasta',
    schoolDays: [row('2031-12-18', 'South School', 'Pasta'), row('2031-12-16', 'South School', long, 'stale')],
  }
  const held = lunchDetail(refreshed, NOON, 'South School', '2031-12-16')
  assert.ok(held)
  assert.equal(held.school, 'South School')
  assert.equal(held.shown.date, '2031-12-16')
  assert.equal(held.shown.rows[0].text, long)
  assert.equal(held.shown.status, 'stale')
  assert.deepEqual(boardNotices(held.board), [{ status: 'stale', text: 'Stale: 1 listing may be out of date.' }])

  const removed = lunchDetail(refreshed, NOON, 'North School', '2031-12-15')
  assert.ok(removed)
  assert.equal(removed.school, undefined)
  assert.equal(removed.shown.date, '2031-12-18')
  assert.equal(lunchDetail(refreshed, NOON, 'South School', '2031-12-15')?.shown.date, '2031-12-18')
})

test('missing lunch menus provide no browsing controls and a missing summary can retain later dates', () => {
  for (const schoolDays of [undefined, []]) {
    assert.equal(lunchDetail({ ...LUNCH, schoolDays }, NOON), null)
  }
  for (const state of ['unknown', 'unavailable']) {
    assert.equal(lunchDetail({ ...LUNCH, state }, NOON), null)
  }
  const future = { ...LUNCH, state: null, schoolDays: [row('2031-12-18', 'South School')] }
  assert.equal(lunchDetail(future, NOON)?.shown.date, '2031-12-18')
  const empty = { ...LUNCH, state: null, schoolDays: [row('2031-12-18', 'South School', '')] }
  assert.equal(lunchDetail(empty, NOON)?.shown.rows[0].text, '')
})

test('lunch school choices and dates wrap on narrow displays and long menus retain their text', () => {
  const detail = readFileSync(new URL('../src/views/SchoolDetail.svelte', import.meta.url), 'utf8')
  const styles = detail.match(/<style>([\s\S]+)<\/style>/)?.[1]
  assert.ok(styles)
  assert.match(detail, /\{#if lunch && lunch\.schools\.length > 1\}/)
  assert.match(detail, /class:lunch-dates=\{lunch !== null\}/)
  const rules = new Map<string, Record<string, string>>()
  postcss.parse(styles).walkRules((rule) => {
    const declarations: Record<string, string> = {}
    rule.walkDecls((declaration) => { declarations[declaration.prop] = declaration.value })
    rules.set(rule.selector, declarations)
  })
  assert.equal(rules.get('.school-choices')?.['flex-wrap'], 'wrap')
  assert.equal(rules.get('.school-choices .chip')?.['white-space'], 'normal')
  assert.equal(rules.get('.school-choices .chip')?.['overflow-wrap'], 'anywhere')
  assert.equal(rules.get('.lunch-dates')?.['grid-auto-flow'], 'row')
  assert.equal(rules.get('.lunch-dates')?.['grid-template-columns'], 'repeat(auto-fit, minmax(min(100%, 9rem), 1fr))')
  assert.equal(rules.get('.lunch-dates + .school-day .school-row')?.['grid-template-columns'], 'minmax(0, 1fr)')
  assert.match(detail, /<p class="school-text">\{lunch && !row\.text\.trim\(\) \? 'No menu reported\.' : row\.text\}<\/p>/)
})

test('the sheets give a day off the words of Home', () => {
  const row = { when: 'Today', title: 'Dec 24', text: 'Made-up Day · No school', day: null, icons: [] }
  const card = { today: '2031-12-24', when: 'No school today · ', title: 'Next Mon, Jan 5', flag: '', note: '', rows: [row] }
  const scheduleGlance = [{ date: '2031-12-24', day: null, note: 'Made-up Day - No School', icons: [] }, { date: '2032-01-05', day: 3, note: '', icons: ['flask'] }]
  const entry = { schoolCard: card, scheduleGlance } as unknown as SchoolEntry
  assert.equal(dayOff(entry, '2031-12-24'), 'Made-up Day · No school')
  for (const date of ['2031-12-25', '2031-12-27', '2032-01-04']) assert.equal(dayOff(entry, date), 'No school', date)
  // Back at school, before today, and where the publisher says nothing.
  for (const date of ['2032-01-05', '2032-01-06', '2031-12-23']) assert.equal(dayOff(entry, date), '', date)
  assert.equal(dayOff({ ...entry, scheduleGlance: scheduleGlance.slice(0, 1) }, '2031-12-25'), '')
  assert.equal(dayOff({ ...entry, scheduleGlance: undefined }, '2031-12-24'), '')
  assert.equal(dayOff({ ...entry, schoolCard: { ...card, rows: [{ ...row, text: 'No classes listed' }] } }, '2031-12-24'), '')
  assert.equal(dayOff({ ...entry, schoolCard: { ...card, rows: [{ ...row, day: 2, icons: ['flask'], text: 'No school after noon' }] } }, '2031-12-24'), '')
  const at = Date.parse('2031-12-24T08:00:00-05:00')
  assert.equal(lunchHeading(entry, at), 'No school today · Next Mon, Jan 5')
  // A display that slept over midnight does not call another day today.
  assert.equal(lunchHeading(entry, at + 86_400_000), 'Next Mon, Jan 5')
  assert.equal(lunchHeading({ ...entry, schoolCard: undefined }, at), '')
})
