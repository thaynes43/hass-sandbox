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

// The calendar as rendered markup, with the day chosen or the event opened set in advance. Taps, focus and
// scrolling need a browser and are not covered here. Every event is made up.

registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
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
      ["let standing = $state.raw<'' | 'week' | 'list'>('')", "let standing = $state.raw<'' | 'week' | 'list'>(globalThis.standing ?? '')"],
      ["let lost = $state.raw<Waiting>('')", "let lost = $state.raw<Waiting>(globalThis.lost ?? '')"],
    ] : []) {
      assert.ok(source.includes(line), line)
      source = source.replace(line, filled)
    }
    return { format: 'module', shortCircuit: true, source: compile(source, { filename: pathname, generate: 'server' }).js.code }
  },
})

const NOW = Date.parse('2026-12-14T15:00:00Z')

/** Home's entries of the calendar. The gateway puts the laid out days beside the first one. */
function entries(week?: Page): readonly Entry[] {
  const entry = (label: string) => ({ label, group: 'calendar', kind: 'calendar', state: 'off', attributes: {} })
  return readView('home', { one: { ...entry('Family'), ...(week && { week }) }, two: entry('Holidays') }).byGroup.calendar ?? []
}

async function draw(list: readonly Entry[], standing: '' | 'week' | 'list' = '', now = NOW): Promise<string> {
  Object.assign(answers, { answer: undefined, chosen: undefined, standing })
  const module = await import('../src/views/CalendarAgenda.svelte') as { default: Component<{ entries: readonly Entry[]; now: number }> }
  return render(module.default, { props: { entries: list, now } }).body
}

const tag = (html: string, id: string) => new RegExp(`<(?:button|div)[^>]*data-testid="${id}"[^>]*>`).exec(html)?.[0] ?? ''

const answers = globalThis as {
  answer?: Partial<Page>; chosen?: { calendar?: CalendarSource; event?: CalendarEvent }
  target?: { from: unknown }; standing?: string; lost?: string; kept?: { getItem: (key: string) => string | null }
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

/** The next seven days as the gateway lays them out for Home, with a calendar that has no reading. */
const WEEK: Page = {
  view: 'week', label: 'Dec 14 – 20, 2026', start: '2026-12-14', end: '2026-12-21', today: '2026-12-14', at: '2026-12-14', fresh: '2026-12-14', near: '2026-12-14',
  now: '15%', hours: [['08:00', '09:00', '8 AM'], ['09:00', '10:00', '9 AM']],
  days: [14, 15, 16, 17, 18, 19, 20].map(day => ({
    date: `2026-12-${day}`, name: `${['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][day - 14]}, Dec ${day}, 2026`, head: ['Mon', String(day)],
    rows: day === 15 ? [[0, 0, '5:30pm', '73% 0% 23% 0%', 0.04]] : day === 16 || day === 17 ? [[0, 1, '']] : [],
  })),
  calendars: [
    { source: 'one', label: 'Family', available: true, create: false, revision: null, events: [
      { ...first, start: '2026-12-15T17:30:00-05:00', end: '2026-12-15T19:00:00-05:00', when: '5:30 PM – 7:00 PM', repeat: '', edit: false, remove: false },
      { ...first, title: 'Trip', start: '2026-12-16', end: '2026-12-18', when: 'All day · Wed, Dec 16, 2026 – Thu, Dec 17, 2026', recurring: false, repeat: '', edit: false, remove: false },
    ] },
    { source: 'two', label: 'Holidays', available: false, create: false, revision: null, events: [] },
  ],
}

/** The month, or a day of it. A display with controls also gets the choices. */
async function browse(query: string, answer?: Partial<Page>, chosen?: typeof answers.chosen, start = ''): Promise<string> {
  const session = calendarSession(() => 1, () => { throw new Error('unexpected request') })
  const module = await import(`../src/views/CalendarBrowser.svelte?${query}`) as {
    default: Component<{ session: CalendarSession; now: number; start: string; forecast: ReadonlyMap<string, readonly string[]> }>
  }
  Object.assign(answers, { answer, chosen, standing: '' })
  return render(module.default, { props: { session, now: NOW, start, forecast: new Map([['2026-12-14', ['Fog']]]) } }).body
}

/** The buttons that can be tapped, without those of the days and their hours. */
const keys = (html: string) => [...html.matchAll(/<button([^>]*)>(?:<!--[^>]*-->)*([^<]*)/g)]
  .filter(([, given]) => !/ disabled/.test(given) && !/ class="(entry|day)|calendar-day-| id="date-|, open"/.test(given)).map(([, , name]) => name.trim())

test('the viewer opens into the frame of this month, with only the days from Home to tap while the first read is pending', async () => {
  const html = await draw(entries(WEEK))
  assert.match(html, /<span[^>]*role="status"[^>]*>Loading calendar…/)
  assert.equal(html.match(/data-testid="calendar-day-/g)?.length, 35, 'the days stand in their places')
  assert.match(html, /aria-label="Days" inert/)
  assert.doesNotMatch(tag(html, 'calendar-browser'), / inert/)
  assert.deepEqual(keys(html), ['Week', 'List'])
  // An older gateway sends no such days. Then nothing pretends that there are any.
  assert.deepEqual(keys(await draw(entries())), [])
})

test('a row tapped on Home opens its day, also in another month, and never says that a day still loading is empty', async () => {
  for (const day of ['2026-12-16', '2027-01-04']) {
    answers.target = { from: { closest: (found: string) => found === '[data-day]' && { dataset: { day } } } }
    const html = await draw(entries(WEEK))
    assert.match(html, new RegExp(`Back to month[^]*>${day === '2026-12-16' ? 'Wed, Dec 16, 2026' : 'Mon, Jan 4, 2027'}<`))
    assert.match(html, /data-testid="calendar-list"[^]*Loading calendar…/)
    assert.doesNotMatch(html, /Nothing listed/)
  }
  for (const from of [null, undefined, { closest: () => null }]) {
    answers.target = { from }
    assert.match(await draw(entries(WEEK)), /December 2026/)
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

test('an empty day does not look free while a calendar cannot be read', async () => {
  const says = async (...down: string[]) => {
    const html = await browse('month', filled(['Family', 'Holidays', 'School']
      .map(label => ({ ...family, source: label.toLowerCase(), label, events: [], available: !down.includes(label) })), 'list'))
    return /id="date-2026-12-14"[^]*?<p class="muted[^>]*>(?!Fog)([^<]*)/.exec(html.replaceAll(/<!--[^>]*-->/g, ''))?.[1]
  }
  assert.equal(await says(), 'Nothing listed on the visible calendars.')
  assert.equal(await says('Holidays'), 'Nothing listed on the visible calendars. Holidays unavailable.')
  assert.equal(await says('Holidays', 'School'), 'Nothing listed on the visible calendars. Holidays, School unavailable.')
  assert.equal(await says('Family', 'Holidays', 'School'), 'Calendar unavailable. The panel tries again by itself.')
  // The same in the days from Home. Today has no event there.
  assert.match(await draw(entries(WEEK), 'list'), /id="date-2026-12-14"[^]*?Nothing listed on the visible calendars\. Holidays unavailable\./)
})

test('Close lies above the month row it shares, so a tap reaches it', () => {
  const view = readFileSync(new URL('../src/views/CalendarBrowser.svelte', import.meta.url), 'utf8')
  const rule = /> \.tools\) > \.line\) \{([^}]*)\}/.exec(view)?.[1] ?? ''
  assert.match(rule, /margin-bottom: calc\(-/)
  assert.match(rule, /position: relative; z-index: 1/)
})

test('the days from Home stand in by the hour, with every key in its place and off where the calendar is needed', async () => {
  const html = await draw(entries(WEEK), 'week')
  assert.match(html, /<h2[^>]*>Dec 14 – 20, 2026</)
  assert.deepEqual([...html.matchAll(/data-testid="calendar-day-([^"]+)"/g)].map(([, day]) => day), WEEK.days.map(({ date }) => date))
  assert.equal(html.match(/class="entry[^>]*inset: 73% 0% 23% 0%/g)?.length, 1)
  assert.equal(html.match(/class="entry[^>]*data-calendar-color="2"/g)?.length, 3, 'the trip on both of its days')
  assert.match(tag(html, 'calendar-week'), /aria-pressed="true"/)
  assert.match(tag(html, 'calendar-month'), / disabled/)
  for (const name of ['Previous', 'Next', 'Date range']) assert.match(html, new RegExp(`aria-label="${name}"[^>]* disabled`), name)
  assert.deepEqual(keys(html), ['Family', 'Week', 'List'])
  assert.match(html, /<button[^>]* source[^>]* disabled[^>]*>(?:<!--[^>]*-->|\s)*Holidays/, 'a calendar without a reading')
  assert.doesNotMatch(html, /Loading|<Practice>/)
})

test('the same days as a list have the weather, the full times and the repeat mark', async () => {
  const html = await draw(entries(WEEK), 'list')
  assert.match(html, /<h2[^>]*>Dec 14 – 20, 2026</)
  assert.deepEqual([...html.matchAll(/id="date-([^"]+)"/g)].map(([, day]) => day), ['2026-12-14', '2026-12-15', '2026-12-16', '2026-12-17'])
  for (const text of ['Nothing listed', '5:30 PM – 7:00 PM', 'Family · Repeats', 'All day · Wed, Dec 16, 2026 – Thu, Dec 17, 2026']) assert.ok(html.includes(text), text)
  assert.doesNotMatch(html, /class="hours|Loading/)
})

test('without the days from Home the month stays in its place', async () => {
  const html = await draw(entries(), 'week')
  assert.match(html, /December 2026[^]*Loading calendar…/)
  assert.equal(html.match(/data-testid="calendar-day-/g)?.length, 35)
})

test('the sentence follows what is there: the days from Home may go and come while the calendar cannot be read', async () => {
  const says = async (lost: string, week?: Page, standing: '' | 'week' | 'list' = 'week') => {
    answers.lost = lost
    const html = await draw(entries(week), standing)
    delete answers.lost
    return [...html.replaceAll(/<!--[^>]*-->/g, '').matchAll(/role="status"[^>]*>([^<]*)/g)].map(([, text]) => text).filter(Boolean)
  }
  // The test page has no link, which the first line says in place of the reason.
  const away = 'Calendar disconnected. It comes back by itself.'
  assert.deepEqual(await says('', undefined), [away, 'Loading calendar…'])
  for (const lost of ['lost', 'no']) for (const week of [WEEK, undefined]) assert.deepEqual(await says(lost, week), [away], 'nothing loads any more')
  const view = readFileSync(new URL('../src/views/CalendarBrowser.svelte', import.meta.url), 'utf8')
  assert.match(view, /const said = \$derived\(notice \|\| \(!lost \|\| !empty \? '' : week \? 'Month unavailable\. Showing this week\.' : 'Could not load these dates\.' \+ again\)\)/)
  assert.doesNotMatch(view, /notice = [^\n]*(Month unavailable|week \?)/)
})

test('a day tapped on Home stands in alone, and one that has passed returns to the week', async () => {
  answers.target = { from: { closest: () => ({ dataset: { day: '2026-12-16' } }) } }
  const day = await draw(entries(WEEK), 'week')
  assert.match(day, /Back to week[^]*>Wed, Dec 16, 2026</)
  assert.ok(day.includes('Trip') && !day.includes('Practice'))
  answers.target = { from: { closest: () => ({ dataset: { day: '2026-12-13' } }) } }
  assert.match(await draw(entries(WEEK), 'week'), /Dec 14 – 20, 2026/)
  delete answers.target
})

test('the calendar holds no markup from outside, no link and no command of its own', () => {
  for (const name of ['CalendarAgenda', 'CalendarBrowser']) {
    const source = readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')
    assert.deepEqual(compile(source, { filename: `${name}.svelte`, generate: 'client' }).warnings, [])
    assert.doesNotMatch(source, /@html|<a\b|fetch\(|sendGranted|callService/)
  }
})
