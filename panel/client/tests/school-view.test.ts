import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import {
  civilToday,
  lunchHeading,
  pickDay,
  schoolBoard,
  shiftDate,
  type SchoolDay,
  type SchoolEntry,
} from '../src/core/school-view.ts'

// The sheet's own server render, on a display that may only look.
registerHooks({
  load(url, context, next) {
    const module = (source: string) => ({ format: 'module' as const, shortCircuit: true, source })
    if (url.endsWith('/shell/runtime.ts')) {
      return module(`import { writable } from 'svelte/store'
        export const session = { state: writable({}) }, [arrange, detail, route, themeOpen] = [{}, null, {}, false].map((value) => writable(value))`)
    }
    if (!url.endsWith('.svelte')) return next(url, context)
    const source = readFileSync(fileURLToPath(url), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'0'")
    return module(compile(source, { filename: fileURLToPath(url), generate: 'server' }).js.code)
  },
})
const { default: View } = await import('../src/views/SchoolDetail.svelte')
const drawn = (entry: SchoolEntry) => render(View, { props: { entries: [entry], now: NOON } }).body
  .replaceAll(/<!--[\s\S]*?-->/g, '').replaceAll(/<[^>]+>/g, ' ').replaceAll(/\s+/g, ' ')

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
  assert.deepEqual(board.days.map(({ rows }) => rows.length), [2, 0, 1, 0, 0, 0, 1])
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

test('no row is cut: text stays whole and rows outside the week still show', () => {
  const long = 'Entree '.repeat(200).trim() + '\nSides: fruit'
  const board = schoolBoard([
    row('2031-12-15', 'North School', long),
    row('2031-12-14', 'North School', 'Yesterday'),
    row('2031-12-25', 'North School', 'Far'),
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
  ])
  assert.equal(board.days[1].rows[0].text, long)
  assert.equal(board.days[0].heading, 'Earlier · Sunday, December 14')
  assert.equal(board.days.reduce((count, day) => count + day.rows.length, 0), 3)
})

test('one partial row marks the whole week', () => {
  const rows = [row('2031-12-15', 'Day 1'), row('2031-12-16', 'Day 2', 'Text', 'partial')]
  assert.equal(schoolBoard(rows, NOON)?.partial, true)
  assert.equal(schoolBoard(rows.slice(0, 1), NOON)?.partial, false)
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

test('a lunch entry without menus still says what it knows, and never leaves the sheet empty', () => {
  const sheet = (changes: object) => drawn({
    key: 'menu', label: 'Lunch', group: 'lunch', kind: 'sensor', state: '2031-12-16 · North School — Soup', attributes: {}, ...changes,
  } as SchoolEntry)
  assert.match(sheet({}), /Lunch .*North School — Soup .*No dated menus reported\./)
  // The rows alone, which the gateway never sends without the menus, change nothing.
  assert.equal(sheet({ schoolDays: [row('2031-12-16', 'North School', 'Soup')] }), sheet({}))
  for (const state of [null, 'unavailable']) assert.match(sheet({ state }), /Lunch .*Unavailable/)
})

test('the lunch sheet has the heading of Home for as long as its day is today', () => {
  const card = { today: '2031-12-24', when: 'No school today · ', title: 'Next Mon, Jan 5', flag: '', note: '', rows: [] }
  const entry = { schoolCard: card } as unknown as SchoolEntry
  const at = Date.parse('2031-12-24T08:00:00-05:00')
  assert.equal(lunchHeading(entry, at), 'No school today · Next Mon, Jan 5')
  // A display that slept over midnight does not call another day today.
  assert.equal(lunchHeading(entry, at + 86_400_000), 'Next Mon, Jan 5')
  assert.equal(lunchHeading({ ...entry, schoolCard: undefined }, at), '')
})
