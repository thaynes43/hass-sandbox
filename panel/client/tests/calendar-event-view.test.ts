import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { frame, type CalendarEvent, type CalendarSource, type Page } from '../src/core/calendar-range.ts'
import { calendarSession, type CalendarSession } from '../src/core/calendar-session.ts'
import { readView, type Entry } from '../src/core/view-model.ts'

// The agenda as rendered markup, with the day chosen or the event opened set in advance. Taps, focus and
// scrolling need a browser and are not covered here. Every event is made up.
const PICKED = 'let picked: string | null = $state.raw(null)'
const OPENED = 'let opened: { key: string; row: string; top: number } | null = $state.raw(null)'

registerHooks({
  load(url, context, next) {
    const { pathname, searchParams } = new URL(url)
    // Month demand starts only on mount. Server rendering never touches the network.
    if (pathname.endsWith('/core/card-actions.ts')) {
      return { format: 'module', shortCircuit: true, source:
        "export function calendarEpoch() {} export function calendarRequest() { throw new Error('No browser') } export const link = { subscribe(run) { run({}); return () => {} } }" }
    }
    // What was tapped on Home, and what this display remembers.
    if (pathname.endsWith('/shell/runtime.ts')) {
      return { format: 'module', shortCircuit: true, source:
        'export const detail = { get: () => globalThis.target }; export const storage = () => globalThis.kept ?? null' }
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    let source = readFileSync(fileURLToPath(url.replace(/\?.*$/, '')), 'utf8')
    source = source.replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'0'")
    // The month as its first answer fills it, and the form for one of its events.
    for (const [line, filled] of pathname.endsWith('/CalendarBrowser.svelte') ? [
      ['return frame(start || today, today)', 'return { ...frame(start || today, today), ...globalThis.answer }'],
      ['hour?: readonly string[] }>()', 'hour?: readonly string[] } | undefined>(globalThis.chosen)'],
    ] : []) {
      assert.ok(source.includes(line), line)
      source = source.replace(line, filled)
    }
    if (searchParams.has('week')) source = source.replace('let week = $state(false)', 'let week = $state(true)')
    for (const [name, line] of [['picked', PICKED], ['opened', OPENED]]) {
      const seed = searchParams.get(name)
      if (seed === null) continue
      assert.ok(source.includes(line), name)
      source = source.replace(line, line.replace('(null)', `(${seed})`))
    }
    return { format: 'module', shortCircuit: true, source: compile(source, { filename: pathname, generate: 'server' }).js.code }
  },
})

const NOW = Date.parse('2026-12-14T15:00:00Z')
const event = (message: string, start_time: string, end_time: string, extra: object = {}, state = 'off') =>
  ({ label: 'Test calendar', group: 'calendar', kind: 'calendar', state, attributes: { message, start_time, end_time, ...extra } })

function entries(model: Record<string, ReturnType<typeof event>>): readonly Entry[] {
  return readView('home', model).byGroup.calendar ?? []
}

const WEEK = entries({
  one: event('Practice', '2026-12-15T17:30:00-05:00', '2026-12-15T19:00:00-05:00', { recurring: true }),
  two: event('Trip', '2026-12-16', '2026-12-18'),
  gone: { ...event('Hidden', '', ''), state: 'unavailable' },
  more: event('4 more this week', '', ''),
})

async function draw(list: readonly Entry[], seed: { picked?: string; opened?: string; initial?: boolean } = {}, now = NOW): Promise<string> {
  const query = new URLSearchParams()
  if (!seed.initial) query.set('week', '1')
  if (seed.picked) query.set('picked', JSON.stringify(seed.picked))
  if (seed.opened) query.set('opened', JSON.stringify({ key: seed.opened, row: `detail-${seed.opened}`, top: 0 }))
  const module = await import(`../src/views/CalendarAgenda.svelte?${query}`) as { default: Component<{ entries: readonly Entry[]; now: number }> }
  return render(module.default, { props: { entries: list, now } }).body
}

const days = (html: string) => [...html.matchAll(/data-testid="agenda-day-([^"]+)"/g)].map(([, day]) => day)
const tag = (html: string, id: string) => new RegExp(`<(?:button|div)[^>]*data-testid="${id}"[^>]*>`).exec(html)?.[0] ?? ''
const off = (html: string, id: string) => /\sdisabled(?:=|\s|>)/.test(tag(html, id))

const answers = globalThis as {
  answer?: Partial<Page>; chosen?: { calendar?: CalendarSource; event?: CalendarEvent }
  target?: { from: unknown }; kept?: { getItem: (key: string) => string | null }
}
const first: CalendarEvent = {
  title: '<Practice>', start: '2026-12-14T17:30:00-05:00', end: '2026-12-14T18:00:00-05:00',
  day: 'Mon, Dec 14, 2026', when: '5:30 PM – 6:00 PM', rank: 1,
  location: '', notes: '', recurring: true, repeat: 'Every week', revision: null, edit: true, remove: true,
}
const family: CalendarSource = {
  source: 'one', label: 'Family', available: true, create: true, revision: null, events: [first, { ...first, title: 'Also listed' }],
}

/** What the gateway sends for these calendars. Each event is on December 14, and in a week it has its place there. */
function filled(calendars: CalendarSource[], view: Page['view'] = 'month'): Partial<Page> {
  const rows = calendars.flatMap(({ events }, from) => events.map((_, index) =>
    view === 'week' ? [from, index, '5:30pm', '73% 0% 23% 0%', 0.04] as const : [from, index, '5:30pm'] as const))
  return {
    view, calendars, days: frame('2026-12-14', '2026-12-14').days.map(day => day.date === '2026-12-14' ? { ...day, rows } : day),
    ...(view === 'week' && { label: 'Dec 13 – 19, 2026', now: '15%', hours: [['08:00', '09:00', '8 AM'], ['09:00', '10:00', '9 AM']] }),
  }
}

/** The month, or a day of it. A display with controls also gets the choices. */
async function browse(query: string, answer?: Partial<Page>, chosen?: typeof answers.chosen, start = ''): Promise<string> {
  const session = calendarSession(() => 1, () => { throw new Error('unexpected request') })
  const module = await import(`../src/views/CalendarBrowser.svelte?${query}`) as {
    default: Component<{ session: CalendarSession; now: number; start: string; forecast: ReadonlyMap<string, readonly string[]>; exit: () => void }>
  }
  Object.assign(answers, { answer, chosen })
  return render(module.default, { props: { session, now: NOW, start, forecast: new Map([['2026-12-14', ['Fog']]]), exit: () => {} } }).body
}

test('the viewer opens into the frame of this month, with only Week to tap while the first read is pending', async () => {
  const html = await draw(WEEK, { initial: true })
  assert.match(html, /<span[^>]*role="status"[^>]*>Loading calendar…/)
  assert.equal(html.match(/data-testid="calendar-day-/g)?.length, 35, 'the days stand in their places')
  assert.match(html, /aria-label="Days" inert/)
  assert.doesNotMatch(tag(html, 'calendar-browser'), / inert/)
  const open = [...html.matchAll(/<button([^>]*)>(?:<!--[^>]*-->)*([^<]*)/g)]
    .filter(([, given]) => !/ disabled/.test(given) && !given.includes('calendar-day-')).map(([, , name]) => name.trim())
  assert.deepEqual(open, ['Week'])
  assert.deepEqual(days(html), [])
})

test('a row tapped on Home opens its day, also in another month, and never says that a day still loading is empty', async () => {
  for (const day of ['2026-12-16', '2027-01-04']) {
    answers.target = { from: { closest: (found: string) => found === '[data-day]' && { dataset: { day } } } }
    const html = await draw(WEEK, { initial: true })
    assert.match(html, new RegExp(`Back to month[^]*>${day === '2026-12-16' ? 'Wed, Dec 16, 2026' : 'Mon, Jan 4, 2027'}<`))
    assert.match(html, /data-testid="calendar-list"[^]*Loading calendar…/)
    assert.doesNotMatch(html, /Nothing listed/)
  }
  for (const from of [null, undefined, { closest: () => null }]) {
    answers.target = { from }
    assert.match(await draw(WEEK, { initial: true }), /December 2026/)
  }
  delete answers.target
})

test('a display remembers which calendars it hides', async () => {
  const holidays = { ...family, source: 'two', label: 'Holidays', events: [{ ...first, title: 'Made-up day' }] }
  answers.kept = { getItem: key => key === 'panel.calendar-hidden.v1' ? 'gone,two' : null }
  const html = await browse('month', filled([family, holidays]))
  delete answers.kept
  assert.ok(html.includes('&lt;Practice') && !html.includes('Made-up day'))
  assert.deepEqual([...html.matchAll(/<button[^>]* source[^>]*aria-pressed="(\w+)"/g)].map(([, on]) => on), ['true', 'false'])
  assert.ok((await browse('month', filled([holidays]))).includes('Made-up day'))
})

test('viewer month shows the event, its time and overflow, with the full day available but no editor', async () => {
  const month = await browse('month', filled([family]))
  assert.equal(month.match(/data-testid="calendar-day-/g)?.length, 35)
  assert.match(tag(month, 'calendar-day-2026-12-14'), /aria-current="date"/)
  for (const text of ['December 2026', '5:30pm', '&lt;Practice', '+1 more', 'data-calendar-color="2"']) {
    assert.ok(month.includes(text), text)
  }
  assert.doesNotMatch(month, /Loading| inert/)
  const day = await browse('month', filled([family]), undefined, '2026-12-14')
  assert.match(day, /Also listed/)
  assert.ok(day.includes('5:30 PM – 6:00 PM') && day.includes('Family · Every week'))
  assert.doesNotMatch(day, /Add event|calendar-editor|calendar-submit|<Practice>/)
  assert.doesNotMatch(month, /Add event/)
})

test('the week places each event over the hours as the gateway says, with a line for now on today alone', async () => {
  const html = await browse('month', filled([family], 'week'))
  assert.match(html, /<h2[^>]*>Dec 13 – 19, 2026</)
  assert.match(tag(html, 'calendar-week'), /aria-pressed="true"/)
  assert.equal(html.match(/class="entry[^>]*inset: 73% 0% 23% 0%/g)?.length, 2)
  assert.equal(html.match(/class="now[^>]*top: 15%/g)?.length, 1)
  assert.match(html, /8 AM<[^]*9 AM</)
  assert.equal(html.match(/<div[^>]*aria-current="date"/g)?.length, 1)
  assert.ok(html.includes('5:30pm') && html.includes('&lt;Practice'))
  assert.doesNotMatch(html, /add an event|Add event/, 'a viewer has nothing to add')
  assert.doesNotMatch(await browse('month', { ...filled([family], 'week'), now: undefined }), /class="now/)
})

test('the list has a card for each event, today, and the forecast, but no empty days', async () => {
  const html = await browse('month', filled([family], 'list'))
  assert.match(html, /data-testid="calendar-agenda"/)
  assert.deepEqual([...html.matchAll(/id="date-([^"]+)"/g)].map(([, day]) => day), ['2026-12-14'])
  assert.equal(html.match(/<article/g)?.length, 2)
  assert.ok(html.includes('Fog') && html.includes('5:30 PM – 6:00 PM'))
  assert.match(await browse('month', filled([{ ...family, events: [] }], 'list')), /id="date-2026-12-14"[^]*Nothing listed/)
})

test('a week row is as tall as its longest day, so days never cover each other', () => {
  const view = readFileSync(new URL('../src/views/CalendarAgenda.svelte', import.meta.url), 'utf8')
  assert.match(view, /\n {2}\.agenda-days \{[^}]*grid-auto-rows: max-content/)
})

test('Close lies above the month row it shares, so a tap reaches it', () => {
  const view = readFileSync(new URL('../src/views/CalendarBrowser.svelte', import.meta.url), 'utf8')
  const rule = /> \.tools\) > \.line\) \{([^}]*)\}/.exec(view)?.[1] ?? ''
  assert.match(rule, /margin-bottom: calc\(-/)
  assert.match(rule, /position: relative; z-index: 1/)
})

test('the week lists seven days, and each event is a button while other readings are not', async () => {
  const html = await draw(WEEK)
  assert.equal(days(html).length, 7)
  assert.equal(off(html, 'agenda-month'), true, 'without a link Month is off and keeps its place')
  assert.equal([...html.matchAll(/data-testid="agenda-pick-/g)].length, 7)
  for (const id of ['detail-one', 'detail-two', 'agenda-repeat-two']) assert.match(tag(html, id), /^<button/, id)
  for (const id of ['detail-gone', 'detail-more']) assert.match(tag(html, id), /^<div/, id)
  assert.equal(html.match(/Repeats/g)?.length, 1)
  assert.deepEqual([off(html, 'agenda-prev'), off(html, 'agenda-next')], [true, false])
})

test('one chosen day shows alone, stops at both edges and keeps the unavailable notice', async () => {
  for (const [picked, edges] of [['2026-12-14', [true, false]], ['2026-12-17', [false, false]], ['2026-12-20', [false, true]]] as const) {
    const html = await draw(WEEK, { picked })
    assert.deepEqual(days(html), [picked])
    assert.deepEqual([off(html, 'agenda-prev'), off(html, 'agenda-next')], edges, picked)
    assert.match(tag(html, `agenda-pick-${picked}`), /aria-pressed="true"/)
    assert.match(tag(html, 'agenda-week'), /aria-pressed="false"/)
    assert.ok(html.includes('1 calendar is unavailable') && html.includes('4 more this week'), picked)
  }
})

test('a chosen day that has passed returns to the week', async () => {
  const html = await draw(WEEK, { picked: '2026-12-14' }, NOW + 86_400_000)
  assert.equal(days(html).length, 7)
  assert.match(tag(html, 'agenda-week'), /aria-pressed="true"/)
})

test('an open event replaces the agenda and offers Back', async () => {
  const html = await draw(WEEK, { opened: 'one' })
  assert.equal(days(html).length, 0)
  assert.match(tag(html, 'event-back'), /^<button/)
  for (const text of ['Practice', 'Upcoming', '5:30 PM', '7:00 PM', '1 h 30 min', 'Repeating event']) assert.ok(html.includes(text), text)
})

test('an open event that is removed or loses its calendar says so and shows nothing old', async () => {
  const lost = entries({ one: { ...event('Practice', '2026-12-15', '2026-12-16'), state: 'unavailable' } })
  for (const list of [[], lost]) {
    const html = await draw(list, { opened: 'one' })
    assert.ok(html.includes('This event is no longer reported.') && tag(html, 'event-back'))
    assert.ok(!html.includes('Practice'))
  }
})

test('event text is escaped', async () => {
  const html = await draw(entries({ one: event('<img src=x onerror=alert(1)>', '2026-12-15', '2026-12-16') }), { opened: 'one' })
  assert.ok(html.includes('&lt;img') && !html.includes('<img'))
})
