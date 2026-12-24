import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { lunchHeading } from '../src/core/school-view.ts'
import type { Entry, SchoolDay } from '../src/core/view-model.ts'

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
const page = (entry: Entry, now = NOON) => render(View, { props: { entries: [entry], now } }).body.replaceAll(/<!--[\s\S]*?-->/g, '')
const drawn = (entry: Entry, now = NOON) => page(entry, now).replaceAll(/<[^>]+>/g, ' ').replaceAll(/\s+/g, ' ')

// Synthetic rows only. Monday 2031-12-15 12:00 in New York is 17:00 UTC.
const NOON = Date.UTC(2031, 11, 15, 17)

function row(date: string, title: string, text = 'Text', status: SchoolDay['status'] = 'normal'): SchoolDay {
  return { date, title, text, status }
}

// The gateway names the days and marks the rotation. gateway/tests/test_schedule_sheet.py covers which and how.
const DAYS = [
  { date: '2031-12-14', when: 'earlier', name: 'Earlier · Dec 14', heading: 'Earlier · Sunday, December 14' },
  { date: '2031-12-15', when: 'today', name: 'Today · Dec 15', heading: 'Today · Monday, December 15' },
  { date: '2031-12-16', when: 'tomorrow', name: 'Tomorrow · Dec 16', heading: 'Tomorrow · Tuesday, December 16' },
  { date: '2031-12-17', when: 'later', name: 'Wed · Dec 17', heading: 'Wednesday, December 17' },
]
const SCIENCE = { period: '1', name: 'Science', icon: 'flask', who: 'Mx. Alder', course: 'Science of made-up things' }
const LUNCH = { period: '2', name: 'Lunch', icon: 'food', quiet: true }
const PLAIN = [['Sun', 'Sunday'], ['Mon', 'Monday'], ['Tue', 'Tuesday'], ['Wed', 'Wednesday']].map(([short, long], index) =>
  ({ date: DAYS[index].date, name: `${short} · Dec ${14 + index}`, heading: `${long}, December ${14 + index}` }))
const SHEET = {
  today: '2031-12-15', days: DAYS, shown: '2031-12-16', tags: ['Today', 'Wednesday', '', '', '', ''],
  legend: [{ icon: 'flask', name: 'Science', course: SCIENCE.course }], after: { days: PLAIN, shown: '2031-12-16', tags: [] },
}
const CYCLE = { status: 'normal', periods: 2, days: [[SCIENCE], [LUNCH, LUNCH], [], [], [], []] }
const ROWS = [row('2031-12-14', 'Day 5'), row('2031-12-16', 'Day 1', 'Science, Art'), row('2031-12-16', 'Club', 'Chess')]
const schedule = (changes: object) => ({ key: 'plan', label: 'Schedule', group: 'schedule', kind: 'sensor', state: 'Summary', attributes: {}, ...changes }) as Entry

test('the week has a key for every day, and shows every row of the chosen one', () => {
  const html = page(schedule({ schoolDays: ROWS, scheduleSheet: SHEET }))
  assert.deepEqual([...html.matchAll(/data-testid="school-day-plan-([\d-]+)" data-when="(\w+)" aria-pressed="(\w+)" aria-label="([^"]+)"/g)].map(([, ...each]) => each), [
    ['2031-12-14', 'earlier', 'false', 'Earlier · Sunday, December 14 · Day 5'], ['2031-12-15', 'today', 'false', 'Today · Monday, December 15 · Nothing listed'],
    ['2031-12-16', 'tomorrow', 'true', 'Tomorrow · Tuesday, December 16 · Day 1'], ['2031-12-17', 'later', 'false', 'Wednesday, December 17 · Nothing listed'],
  ])
  assert.match(drawn(schedule({ schoolDays: ROWS, scheduleSheet: SHEET })), /Wed · Dec 17 Nothing listed Tomorrow · Tuesday, December 16 Day 1 Science, Art Club Chess/)
  // Only an earlier day has rows: today is shown, with nothing listed, not yesterday as if current.
  assert.match(drawn(schedule({ schoolDays: ROWS.slice(0, 1), scheduleSheet: { ...SHEET, shown: '2031-12-15' } })), /Today · Monday, December 15 Nothing is listed for this day\./)
  assert.doesNotMatch(html, /Partial/)
  assert.match(drawn(schedule({ schoolDays: [...ROWS, row('2031-12-17', 'Day 2', '', 'partial')], scheduleSheet: SHEET })), /Schedule Partial · Some classes may be missing/)
})

test('the rotation opens first, marks its days and keeps every class in its period', () => {
  const html = page(schedule({ schoolDays: ROWS, scheduleSheet: SHEET, scheduleCycle: CYCLE }))
  assert.match(html, /aria-pressed="true" data-testid="school-rotation-plan"/)
  assert.doesNotMatch(html, /school-rows-plan/)
  assert.deepEqual([...html.matchAll(/role="(columnheader|cell)" data-tag="([^"]*)"/g)].map(([, , tag]) => tag), [...SHEET.tags, ...SHEET.tags, ...SHEET.tags])
  assert.match(drawn(schedule({ schoolDays: ROWS, scheduleSheet: SHEET, scheduleCycle: CYCLE })),
    /Period Day 1 Today Day 2 Wednesday Day 3 Day 4 Day 5 Day 6 1 Science Mx\. Alder – – – – – 2 – Lunch Lunch – – – – Icons Science Science of made-up things/)
  // Without dated rows the rotation has no keys for days.
  assert.doesNotMatch(page(schedule({ scheduleSheet: { ...SHEET, days: [] }, scheduleCycle: { ...CYCLE, status: 'partial' } })), /schedule-dates/)
  assert.match(drawn(schedule({ scheduleSheet: { ...SHEET, days: [] }, scheduleCycle: { ...CYCLE, status: 'partial' } })), /Partial · Some/)
})

test('without a link over midnight no date is called today any more, and every class stays', () => {
  const plan = schedule({ schoolDays: ROWS, scheduleSheet: SHEET })
  const midnight = Date.UTC(2031, 11, 16, 5)
  assert.equal(page(plan, midnight - 1), page(plan))
  assert.equal(drawn(plan, midnight), ' Schedule Sun · Dec 14 Day 5 Mon · Dec 15 Nothing listed Tue · Dec 16 Day 1 Wed · Dec 17 Nothing listed Tuesday, December 16 Day 1 Science, Art Club Chess ')
  // The day that was shown is over, so the next one with rows is.
  const first = schedule({ schoolDays: ROWS, scheduleSheet: { ...SHEET, shown: '2031-12-15' } })
  assert.match(page(first), /data-date="2031-12-15"/)
  assert.match(page(first, midnight), /data-date="2031-12-16"/)
  assert.doesNotMatch(page(plan, midnight), /today|tomorrow|earlier/i)
  // The marks over the rotation go with them, also without a dated row.
  const cycle = schedule({ scheduleSheet: { ...SHEET, days: [], after: { days: [], shown: '2031-12-16', tags: [] } }, scheduleCycle: CYCLE })
  assert.match(drawn(cycle), /Day 1 Today Day 2 Wednesday Day 3/)
  assert.match(drawn(cycle, midnight), /Period Day 1 Day 2 Day 3 Day 4 Day 5 Day 6 1 Science/)
})

test('a gateway from before these words still gives the rotation, or else what it says of the schedule', () => {
  assert.match(drawn(schedule({ schoolDays: ROWS, scheduleCycle: CYCLE })), /Period Day 1 Day 2 Day 3 Day 4 Day 5 Day 6 1 Science Mx\. Alder – – – – – 2 – Lunch Lunch – – – – $/)
  assert.match(drawn(schedule({ schoolDays: ROWS })), /Schedule Summary/)
})

test('a lunch entry without menus still says what it knows, and never leaves the sheet empty', () => {
  const sheet = (changes: object) => drawn({
    key: 'menu', label: 'Lunch', group: 'lunch', kind: 'sensor', state: '2031-12-16 · North School — Soup', attributes: {}, ...changes,
  } as Entry)
  assert.match(sheet({}), /Lunch .*North School — Soup .*No dated menus reported\./)
  // The rows alone, which the gateway never sends without the menus, change nothing.
  assert.equal(sheet({ schoolDays: [row('2031-12-16', 'North School', 'Soup')] }), sheet({}))
  for (const state of [null, 'unavailable']) assert.match(sheet({ state }), /Lunch .*Unavailable/)
})

test('the lunch sheet has the heading of Home for as long as its day is today', () => {
  const card = { today: '2031-12-24', when: 'No school today · ', title: 'Next Mon, Jan 5', flag: '', note: '', rows: [] }
  const entry = { schoolCard: card } as unknown as Entry
  const at = Date.parse('2031-12-24T08:00:00-05:00')
  assert.equal(lunchHeading(entry, at), 'No school today · Next Mon, Jan 5')
  // A display that slept over midnight does not call another day today.
  assert.equal(lunchHeading(entry, at + 86_400_000), 'Next Mon, Jan 5')
  assert.equal(lunchHeading({ ...entry, schoolCard: undefined }, at), '')
})
