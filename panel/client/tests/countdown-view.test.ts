import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { Buffer } from 'node:buffer'
import { env } from 'node:process'
import test, { after, before } from 'node:test'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import {
  MAX_COUNTDOWNS, countdownFace, countdownGlance, countdownMark, countdownPin, countdownSheets, countdownStep, countdownTurn, countdownTurns,
  targetText, type Countdown, type CountdownEntry, type CountdownFace, type CountdownHold, type CountdownPin,
} from '../src/core/countdown-view.ts'
import { describe, parseEntry } from '../src/core/view-model.ts'
import { assertFactCard, factCard, facts } from './fact-card-source.ts'

// Every value below is made up for the test. Nothing here is household data.

const previousZone = env.TZ
before(() => {
  env.TZ = 'America/New_York'
})
after(() => {
  if (previousZone === undefined) delete env.TZ
  else env.TZ = previousZone
})

/** Noon on 14 December 2031 in New York. */
const NOW = Date.UTC(2031, 11, 14, 17, 0)

const utc = { timeZone: 'UTC' } as const
const dayWords = (y: number, m: number, d: number, year = false): string =>
  new Intl.DateTimeFormat(undefined, { ...utc, weekday: 'short', month: 'short', day: 'numeric', ...(year ? { year: 'numeric' } : {}) })
    .format(Date.UTC(y, m - 1, d))
const clockWords = (hour: number, minute: number): string =>
  new Intl.DateTimeFormat(undefined, { ...utc, hour: 'numeric', minute: '2-digit' }).format(Date.UTC(2031, 0, 1, hour, minute))

function countdown(title: string, text = '3D 4H 5M', target = '', active = false): Countdown {
  return { title, text, target, active }
}

function entry(countdowns?: unknown, state: string | null = 'Sample trip — 3D 4H 5M', key = 'sample_countdown'): CountdownEntry {
  return {
    key,
    label: 'Sample countdown',
    group: 'countdown',
    kind: 'sensor',
    state,
    attributes: {},
    ...(countdowns === undefined ? {} : { countdowns: countdowns as Countdown[] }),
  }
}

function sheet(countdowns?: unknown, state?: string | null) {
  const [only, ...rest] = countdownSheets([entry(countdowns, state)], NOW)
  assert.equal(rest.length, 0)
  return only
}

test('every reported countdown is kept in order and the active one is featured', () => {
  const reported = [
    countdown('Sample trip', '3D 4H 5M', '2031-12-17T16:05'),
    countdown('Sample party', '11D 0H 0M', '2031-12-25T00:00', true),
    countdown('Sample visit', '40D 2H 0M', '2032-01-23T14:00'),
    countdown('No date'),
  ]
  const result = sheet(reported)

  assert.deepEqual(result.rows.map(({ index, title, text, active }) => [index, title, text, active]), [
    [0, 'Sample trip', '3D 4H 5M', false],
    [1, 'Sample party', '11D 0H 0M', true],
    [2, 'Sample visit', '40D 2H 0M', false],
    [3, 'No date', '3D 4H 5M', false],
  ])
  assert.equal(result.active, result.rows[1])
  assert.deepEqual(result.rows.map(({ when }) => when), [
    `${dayWords(2031, 12, 17)} · ${clockWords(16, 5)}`,
    dayWords(2031, 12, 25),
    `${dayWords(2032, 1, 23, true)} · ${clockWords(14, 0)}`,
    '',
  ])
  assert.equal(result.count, '4 countdowns')
  assert.equal(result.missed, '')
  assert.ok(result.rows.every((row) => !row.now))
})

test('no active countdown features none, and a second active claim is not believed', () => {
  const none = sheet([countdown('One'), countdown('Two')])
  assert.equal(none.active, null)
  assert.equal(none.rows.length, 2)

  const two = sheet([countdown('One'), countdown('Two', 'NOW', '', true), countdown('Three', '1D 0H 0M', '', true)])
  assert.equal(two.active?.title, 'Two')
  assert.deepEqual(two.rows.map(({ active }) => active), [false, true, false])
  assert.equal(two.count, '3 countdowns')
  assert.equal(sheet([countdown('One', 'NOW', '', true)]).count, '1 countdown')
})

test('NOW is the publisher’s word: it is flagged and shown as sent', () => {
  const result = sheet([countdown('Arrived', 'NOW'), countdown('Padded', ' now '), countdown('Not yet', 'NOW 1H'), countdown('Snow', 'SNOW')])
  assert.deepEqual(result.rows.map(({ text, now }) => [text, now]), [['NOW', true], ['now', true], ['NOW 1H', false], ['SNOW', false]])
})

test('without rows the page keeps the entry’s current summary', () => {
  for (const reported of [undefined, [], 'Sample trip', { 0: countdown('One') }, null, 3]) {
    const source = entry(reported)
    const [result] = countdownSheets([source], NOW)
    assert.deepEqual(result.rows, [])
    assert.equal(result.active, null)
    assert.equal(result.missed, '')
    assert.equal(result.entry, source)
    assert.deepEqual(result.reading, describe(source, NOW))
    assert.equal(result.reading.value, 'Sample trip — 3D 4H 5M')
    assert.equal(result.reading.note, true)
  }
})

test('an unavailable, unknown or missing entry shows no countdowns, whatever it carries', () => {
  const reported = [countdown('Sample trip', '3D 4H 5M', '2031-12-17T16:05', true)]
  for (const [state, value] of [['unavailable', 'Unavailable'], ['unknown', 'Unknown'], [null, 'Unavailable']] as const) {
    const result = sheet(reported, state)
    assert.deepEqual(result.rows, [])
    assert.equal(result.active, null)
    assert.equal(result.missed, '')
    assert.equal(result.reading.value, value)
    assert.equal(result.reading.tone, 'na')
  }
})

test('a countdown outside the contract is left out and counted', () => {
  const good = countdown('T'.repeat(80), 'X'.repeat(40), '2031-12-31T23:59')
  const bad: unknown[] = [
    countdown('T'.repeat(81)),
    countdown(''),
    countdown('   '),
    countdown('Long text', 'X'.repeat(41)),
    countdown('Blank text', ' '),
    countdown('Impossible day', '1D', '2031-02-30T08:00'),
    countdown('Hour 24', '1D', '2031-03-01T24:00'),
    countdown('Minute 60', '1D', '2031-03-01T08:60'),
    countdown('Seconds', '1D', '2031-03-01T08:00:00'),
    countdown('Offset', '1D', '2031-03-01T08:00Z'),
    countdown('Date only', '1D', '2031-03-01'),
    countdown('Spaced', '1D', '2031-03-01 08:00'),
    countdown('Year zero', '1D', '0000-01-01T00:00'),
    { ...countdown('Active as text'), active: 'true' },
    { ...countdown('Numeric text'), text: 5 },
    { ...countdown('Numeric target'), target: 20311225 },
    { title: 'No fields' },
    'Sample trip',
    null,
    7,
    [countdown('Nested')],
  ]
  const result = sheet([...bad.slice(0, 10), good, ...bad.slice(10)])

  assert.deepEqual(result.rows.map(({ index, title, text }) => [index, title, text]), [[10, 'T'.repeat(80), 'X'.repeat(40)]])
  assert.equal(result.rows[0].when, `${dayWords(2031, 12, 31)} · ${clockWords(23, 59)}`)
  assert.equal(result.count, '1 countdown')
  assert.equal(result.missed, `${bad.length} more could not be read`)

  const sparse = new Array<Countdown>(3)
  sparse[1] = countdown('Middle')
  assert.deepEqual(sheet(sparse).rows.map(({ index }) => index), [1])
  assert.equal(sheet(sparse).missed, '2 more could not be read')
})

test('at most thirty-two countdowns are read and the rest are counted', () => {
  assert.equal(MAX_COUNTDOWNS, 32)
  const exact = sheet(Array.from({ length: 32 }, (_, index) => countdown(`Countdown ${index}`)))
  assert.equal(exact.rows.length, 32)
  assert.equal(exact.missed, '')

  const many = Array.from({ length: 40 }, (_, index) => countdown(`Countdown ${index}`, '1D', '', index === 35))
  const over = sheet(many)
  assert.equal(over.rows.length, 32)
  assert.equal(over.rows.at(-1)?.title, 'Countdown 31')
  // The active claim past the limit is not read, so nothing is featured.
  assert.equal(over.active, null)
  assert.equal(over.missed, '8 more could not be read')
  assert.equal(sheet(new Array(100_000).fill(null)).missed, '100000 more could not be read')
})

test('the target reads as written: today, tomorrow, the date, and the year when it differs', () => {
  assert.equal(targetText('', NOW), '')
  assert.equal(targetText('2031-12-14T00:00', NOW), 'Today')
  assert.equal(targetText('2031-12-14T18:30', NOW), `Today · ${clockWords(18, 30)}`)
  assert.equal(targetText('2031-12-15T07:05', NOW), `Tomorrow · ${clockWords(7, 5)}`)
  assert.equal(targetText('2031-12-13T09:00', NOW), `${dayWords(2031, 12, 13)} · ${clockWords(9, 0)}`)
  assert.equal(targetText('2031-12-16T00:00', NOW), dayWords(2031, 12, 16))
  assert.equal(targetText('2032-02-29T00:00', NOW), dayWords(2032, 2, 29, true))
  assert.equal(targetText('2030-12-14T12:00', NOW), `${dayWords(2030, 12, 14, true)} · ${clockWords(12, 0)}`)
  assert.match(dayWords(2032, 2, 29, true), /2032/)
  assert.doesNotMatch(dayWords(2031, 12, 16), /2031/)
  // New Year's Eve: tomorrow is next year and still reads Tomorrow.
  assert.equal(targetText('2032-01-01T00:00', Date.UTC(2031, 11, 31, 17, 0)), 'Tomorrow')
  for (const target of ['2031-02-29T00:00', '2031-13-01T00:00', '2031-00-10T00:00', '2031-12-14', 'tomorrow', '2031-12-14T7:00']) {
    assert.equal(targetText(target, NOW), null)
  }
})

test('the display’s zone never moves a target, and spring-forward times stay as written', () => {
  const targets = ['2031-12-25T00:00', '2031-12-25T23:59', '2031-03-09T02:30', '2032-07-04T21:15']
  const inNewYork = targets.map((target) => targetText(target, NOW))
  assert.equal(inNewYork[2], `${dayWords(2031, 3, 9)} · ${clockWords(2, 30)}`)
  for (const zone of ['UTC', 'Asia/Tokyo', 'America/Los_Angeles']) {
    env.TZ = zone
    try {
      assert.deepEqual(targets.map((target) => targetText(target, NOW)), inNewYork)
    } finally {
      env.TZ = 'America/New_York'
    }
  }
  // Just before and after local midnight the same target moves from Tomorrow to Today.
  assert.equal(targetText('2031-12-15T08:00', Date.UTC(2031, 11, 15, 4, 59)), `Tomorrow · ${clockWords(8, 0)}`)
  assert.equal(targetText('2031-12-15T08:00', Date.UTC(2031, 11, 15, 5, 0)), `Today · ${clockWords(8, 0)}`)
})

test('the page follows changes while it is open', () => {
  const trip = countdown('Sample trip', '0D 0H 2M', '2031-12-14T12:02', true)
  const party = countdown('Sample party', '11D 0H 0M', '2031-12-25T00:00')
  const steps: [string | null, unknown][] = [
    ['Sample trip — 0D 0H 2M', [trip, party]],
    // The rotation moves on.
    ['Sample party — 11D 0H 0M', [{ ...trip, active: false }, { ...party, active: true }]],
    // The publisher reaches the target.
    ['Sample trip — NOW', [{ ...trip, text: 'NOW' }, party]],
    // One is added in front, one is removed.
    ['Sample visit — 40D 2H 0M', [countdown('Sample visit', '40D 2H 0M', '', true), party]],
    ['idle', []],
    ['unavailable', [trip, party]],
    ['Sample trip — 0D 0H 2M', [trip, party]],
  ]
  const seen = steps.map(([state, reported]) => {
    const source = Object.freeze(entry(Object.freeze(reported), state))
    const [result] = countdownSheets(Object.freeze([source]), NOW)
    return [result.active?.title ?? null, result.rows.map(({ title, text, now }) => `${title}=${text}${now ? '!' : ''}`), result.reading.value]
  })

  assert.deepEqual(seen, [
    ['Sample trip', ['Sample trip=0D 0H 2M', 'Sample party=11D 0H 0M'], 'Sample trip — 0D 0H 2M'],
    ['Sample party', ['Sample trip=0D 0H 2M', 'Sample party=11D 0H 0M'], 'Sample party — 11D 0H 0M'],
    ['Sample trip', ['Sample trip=NOW!', 'Sample party=11D 0H 0M'], 'Sample trip — NOW'],
    ['Sample visit', ['Sample visit=40D 2H 0M', 'Sample party=11D 0H 0M'], 'Sample visit — 40D 2H 0M'],
    [null, [], 'idle'],
    [null, [], 'Unavailable'],
    ['Sample trip', ['Sample trip=0D 0H 2M', 'Sample party=11D 0H 0M'], 'Sample trip — 0D 0H 2M'],
  ])
  assert.equal(trip.active, true)
  // The clock alone moves a date to Today: nothing is counted down locally.
  const later = countdownSheets([entry([party])], Date.UTC(2031, 11, 25, 17, 0))[0].rows[0]
  assert.deepEqual([later.when, later.text], ['Today', '11D 0H 0M'])
  assert.deepEqual(countdownSheets([], NOW), [])
})

test('several entries each keep their own sheet in the order given', () => {
  const sheets = countdownSheets([
    entry([countdown('One', '1D', '', true)], 'One — 1D', 'b_countdown'),
    entry(undefined, 'Second summary', 'a_countdown'),
    entry([countdown('Three', 'NOW', '', true)], null, 'c_countdown'),
  ], NOW)
  assert.deepEqual(sheets.map(({ entry: { key }, rows, active, reading }) => [key, rows.length, active?.title ?? null, reading.value]), [
    ['b_countdown', 1, 'One', 'One — 1D'],
    ['a_countdown', 0, null, 'Second summary'],
    ['c_countdown', 0, null, 'Unavailable'],
  ])
})

const ART = 'a'.repeat(24)
const LIST = [
  countdown('Trip', '3D', '2031-12-17T16:05', true),
  { ...countdown('Party', '11D', '2031-12-25T00:00'), subtitle: ' Bring cake ', art: ART },
  countdown('Visit', '40D', '2032-01-23T14:00'),
]
/** What the Home card shows after steps taken one after another at one time. */
function turned(steps: readonly number[], reported: unknown = LIST, hold: CountdownHold | null = null) {
  for (const step of steps) hold = countdownTurn(countdownGlance([entry(reported)], NOW, hold)[0], step, NOW + 30_000)
  return { hold, face: countdownGlance([entry(reported)], NOW, hold)[0] }
}

test('a step turns to the next or previous countdown, wraps, and follows the publisher again on the active one', () => {
  assert.deepEqual([[], [1], [1, 1], [1, 1, 1], [-1], [-1, 1]].map((steps) => {
    const { face, hold } = turned(steps)
    return [face.shown?.title, face.at, face.live, hold === null]
  }), [
    ['Trip', 0, true, true], ['Party', 1, false, false], ['Visit', 2, false, false],
    ['Trip', 0, true, true], ['Visit', 2, false, false], ['Trip', 0, true, true],
  ])
  // Its own subtitle and art come with it, and nothing is borrowed for one that has none.
  assert.deepEqual([turned([1]).face.shown?.subtitle, turned([1]).face.shown?.art], ['Bring cake', ART])
  assert.deepEqual([turned([-1]).face.shown?.subtitle, turned([-1]).face.shown?.art], [undefined, undefined])
})

test('a choice outlasts rotation, new readings and a new order, and ends on time or on removal', () => {
  const { hold } = turned([1])
  const at = (reported: unknown, now = NOW, state?: string | null) => countdownGlance([entry(reported, state)], now, hold)[0]
  const [trip, party, visit] = LIST
  assert.equal(at([visit, { ...trip, active: false }, { ...party, text: '10D', active: true }]).shown?.text, '10D')
  assert.deepEqual([at(LIST, NOW + 29_999).shown?.title, at(LIST, NOW + 30_000).shown?.title], ['Party', 'Trip'])
  assert.deepEqual([at([trip, visit]).shown?.title, at([trip, visit]).live], ['Trip', true])
  // The same title on another date is another countdown.
  assert.equal(at([trip, { ...party, target: '2032-12-25T00:00' }]).live, true)
  // Lost readings show no countdown, chosen or not. Another entry never takes the choice.
  for (const state of ['unavailable', 'unknown', null]) {
    const face = at(LIST, NOW, state)
    assert.deepEqual([face.shown, face.at, countdownTurns(face)], [null, -1, false])
  }
  assert.equal(countdownGlance([entry(LIST, undefined, 'other')], NOW, hold)[0].live, true)
})

test('twins stay apart by place, and a list without an active countdown starts at either end', () => {
  const twins = sheet([countdown('Same', '1D'), countdown('Same', '2D'), countdown('Same', '3D')])
  assert.deepEqual(twins.rows.map((row) => countdownFace(twins, countdownPin(row)).at), [0, 1, 2])
  const none = countdownFace(twins)
  assert.deepEqual([none.shown, countdownTurns(none), countdownStep(none, 1)?.index, countdownStep(none, -1)?.index], [null, true, 0, 2])
})

test('one countdown, no countdowns or malformed ones leave nothing to turn', () => {
  for (const reported of [[LIST[0]], [], undefined, 'x', [null, 3, { title: 'x' }], [LIST[0], { ...LIST[1], text: '' }]]) {
    const face = countdownFace(sheet(reported))
    assert.equal(countdownTurns(face), false)
    assert.equal(countdownTurn(face, 1, NOW), null)
  }
})

test('a gesture is named by the countdown on show, not by its changing reading', () => {
  const mark = (reported: unknown) => countdownMark(countdownFace(sheet(reported)))
  assert.equal(mark(LIST), mark([{ ...LIST[0], text: '2D' }, ...LIST.slice(1)]))
  assert.notEqual(mark(LIST), mark(LIST.map((row, index) => ({ ...row, active: index === 1 }))))
  assert.equal(countdownMark(undefined), undefined)
})

test('a subtitle is optional: a bad one is left out and the countdown stays', () => {
  const parse = (subtitle: unknown) => parseEntry('sample', {
    group: 'countdown', kind: 'sensor', label: 'Sample', state: 'ok', attributes: {}, countdowns: [{ ...LIST[0], subtitle }],
  }, new Set(['countdown']))?.countdowns
  assert.deepEqual(parse('At noon'), [{ ...LIST[0], subtitle: 'At noon' }])
  for (const bad of [undefined, null, '', '  ', 7, ['x'], 'x'.repeat(121)]) {
    assert.deepEqual(parse(bad), [LIST[0]])
    assert.deepEqual(sheet([{ ...LIST[0], subtitle: bad }]).rows.map((row) => 'subtitle' in row), [false])
  }
})

test('the Home card turns countdowns only while they stand in for quiet timers, and sends nothing', () => {
  const read = (name: string) => readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')
  const card = read('GroupCard')
  assert.match(card, /timers\?\.stand \? countdownGlance\(timers\.stand\.rows\.map\(\(row\) => row\.entry\), \$now, chosen\) : null/)
  assert.ok(card.includes('if (reel) chosen = countdownTurn(reel, step, movieDeadline())'))
  assert.ok(card.includes('if (chosen && !countdowns?.some((face) => !face.live)) chosen = null'))
  for (const name of ['GroupCard', 'TimerGlance', 'CountdownDetail']) {
    assert.deepEqual(compile(read(name), { filename: `${name}.svelte`, generate: 'client' }).warnings.map(({ code }) => code), [], name)
    assert.doesNotMatch(read(name), /callService|countdown_relay|\bsend\(|localStorage|sessionStorage/, name)
  }
  // The card is one button, so the dots mark a place and take no tap of their own.
  assert.doesNotMatch(read('TimerGlance'), /<button|\bon[a-z]+=/)
})

/** Compile the view with stubs for child components that need a browser. */
async function compiledView(name: string): Promise<unknown> {
  const file = new URL(`../src/views/${name}.svelte`, import.meta.url)
  const inline = (code: string) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
  const stub = (child: string) => inline(
    `export default (out, props) => out.push('<i data-child="${child}">' + (props.revision ?? props.reading?.value ?? '') + '</i>')`)
  const source = readFileSync(file, 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'0'")
  const code = compile(source, { filename: `${name}.svelte`, generate: 'server' }).js.code
    .replace(/from (['"])([^'"]+)\1/g, (_, quote: string, path: string) => {
      if (path === '../shell/runtime.ts') return `from ${quote}${inline('export const session = null, storage = null, view = null')}${quote}`
      const child = /(\w+)\.svelte$/.exec(path)?.[1]
      return `from ${quote}${child ? stub(child) : path.startsWith('.') ? new URL(path, file).href : import.meta.resolve(path)}${quote}`
    })
  return import(inline(code))
}

async function drawn(name: string, props: Record<string, unknown>): Promise<string> {
  const view = await compiledView(name) as { default: Component<Record<string, unknown>> }
  return render(view.default, { props }).body.replace(/<!--.*?-->/g, '')
}

test('detail forgets a removed choice even when it returns with the same title and date', async () => {
  type Pins = Readonly<Record<string, CountdownPin | null>>
  const { reconcilePins } = await compiledView('CountdownDetail') as {
    reconcilePins(pins: Pins, faces: readonly CountdownFace[]): Pins
  }
  const initial = sheet(LIST)
  const key = initial.entry.key
  const pin = countdownPin(initial.rows[1])
  const pins = { [key]: pin }
  const chosen = countdownFace(initial, pin)
  assert.equal(chosen.shown?.title, 'Party')
  assert.equal(reconcilePins(pins, [chosen]), pins)
  for (const missing of [sheet([LIST[0], LIST[2]]), sheet([]), sheet(LIST, 'unavailable'), null]) {
    const next = reconcilePins(pins, missing ? [countdownFace(missing, pin)] : [])
    assert.deepEqual(next, { [key]: null })
    const restored = countdownFace(initial, next[key])
    assert.deepEqual([restored.live, restored.shown?.title], [true, 'Trip'])
    assert.equal(reconcilePins(next, [restored]), next)
  }
})

const pips = (html: string) => [...html.matchAll(/class="pip( [^"]*)?"/g)].map((match) => match[1]?.includes('here') === true)

test('the card draws the choice with its own subtitle, art and dot', async () => {
  const card = (steps: readonly number[], reported: unknown = LIST) => drawn('TimerGlance', {
    card: { board: { rows: [], slots: [], quiet: true }, stand: { rows: [], hidden: 0 } },
    countdowns: [turned(steps, reported).face],
  })
  const live = await card([])
  assert.match(live, /data-view="live"/)
  assert.match(live, />Trip</)
  assert.doesNotMatch(live, /countdown-subtitle|data-child="Photo"/)
  assert.deepEqual(pips(live), [true, false, false])
  const next = await card([1])
  assert.match(next, /data-view="browse"/)
  assert.match(next, new RegExp(`data-child="Photo">${ART}<`))
  assert.match(next, /data-testid="countdown-subtitle">Bring cake</)
  assert.match(next, /aria-label="2 of 3"/)
  assert.deepEqual(pips(next), [false, true, false])
  assert.doesNotMatch(await card([], [LIST[0]]), /countdown-dots/)
  // Too many for dots: the place is written out.
  const many = await card([1], Array.from({ length: 13 }, (_, index) => countdown(`Event ${index}`, '1D', '', index === 0)))
  assert.deepEqual(pips(many), [])
  assert.match(many, />\s*2\/13\s*</)
})

test('the detail draws the active countdown, a button for each row, and no controls when readings are lost', async () => {
  const detail = (reported: unknown, state?: string | null) => drawn('CountdownDetail', { entries: [entry(reported, state)], now: NOW })
  const page = await detail(LIST)
  assert.match(page, /Active countdown/)
  assert.doesNotMatch(page, /CountdownSettings|countdown-manage/)
  assert.match(page, /data-testid="countdown-position">1 of 3</)
  assert.equal(page.match(/<button[^>]*data-testid="countdown-row"/g)?.length, 3)
  assert.deepEqual([...page.matchAll(/aria-pressed="(\w+)"/g)].map((match) => match[1]), ['true', 'false', 'false'])
  assert.doesNotMatch(page, /countdown-live|countdown-lost/)
  assert.doesNotMatch(await detail([LIST[0]]), /countdown-next/)
  // None is active: the rows can still be chosen.
  const none = await detail([countdown('One'), countdown('Two')])
  assert.doesNotMatch(none, /countdown-active/)
  assert.equal(none.match(/data-testid="countdown-row"/g)?.length, 2)
  for (const state of ['unavailable', 'unknown', null]) {
    const lost = await detail(LIST, state)
    assert.match(lost, /data-child="FactCard">Un(available|known)</)
    assert.doesNotMatch(lost, /<button|Trip/)
  }
})

test('the view keeps its hooks, its fallback and no clock of its own', () => {
  const source = readFileSync(new URL('../src/views/CountdownDetail.svelte', import.meta.url), 'utf8')
  assert.match(source, /data-testid="countdown-detail"/)
  assertFactCard(source, /\{#if rows\.length === 0\}\s*<FactCard \{entry\} \{now\} \{reading\} \/>\s*\{:else\}/)
  assert.equal(source.match(/<article class="sheet"[^>]*data-testid="detail-\{entry\.key\}"/g)?.length, 1)
  assert.equal(source.match(/<h2[^>]*>\{entry\.label\}<\/h2>/g)?.length, 1)
  assert.match(source, /\{:else\}\s*<p class="card muted">This is no longer reported\.<\/p>/)
  assert.match(factCard, /const shown = \$derived\(reading \?\? describe\(entry, now\)\)/)
  assert.match(factCard, /\{shown\.value\}<\/p>/)
  assert.match(source, /entries: readonly Entry\[\]\s+now: number/)
  // The sole effect forgets missing selections without scheduling a clock.
  const reconcile = /\$effect\(\(\) => \{\s*const next = reconcilePins\(pins, faces\)\s*if \(next !== pins\) pins = next\s*\}\)/
  assert.match(source, reconcile)
  for (const text of [source.replace(reconcile, ''), factCard, facts]) {
    assert.doesNotMatch(text, /setTimeout|setInterval|requestAnimationFrame|Date\.now|\$effect|fetch\(|<img|url\(/)
  }
  // Choosing a countdown is the view's only action. The shared cards have none.
  for (const text of [factCard, facts]) assert.doesNotMatch(text, /<button|onclick/)
})
