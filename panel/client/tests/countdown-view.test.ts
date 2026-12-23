import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { Buffer } from 'node:buffer'
import { env } from 'node:process'
import test, { after, before } from 'node:test'
import postcss from 'postcss'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import {
  MAX_COUNTDOWNS, countdownFace, countdownPin, countdownSheets, countdownStep, countdownTurns, sceneOf,
  targetText, type Countdown, type CountdownEntry, type CountdownFace, type CountdownPin,
} from '../src/core/countdown-sheet.ts'
import { countdownScenes, listedCountdowns, sceneAt } from '../src/core/countdown-view.ts'
import { describe, parseEntry } from '../src/core/view-model.ts'
import { assertFactCard, factCard, facts } from './fact-card-source.ts'
import { stylesheet } from './theme-source.ts'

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
const STYLE = { size: 64, titleSize: 22, position: 80, titlePosition: 0, color: '#4dd0e1', shadow: false }
/** As the card gets them: from an entry the view has checked. */
const scenes = (reported: unknown, state: string | null = 'ok') => {
  const checked = parseEntry('sample', { group: 'countdown', kind: 'sensor', label: 'Sample', state, attributes: {}, countdowns: reported }, new Set(['countdown']))
  return countdownScenes(listedCountdowns(checked ? [checked] : [], NOW))
}

test('Home turns through every countdown in the reported order, each with its own picture', () => {
  assert.deepEqual(scenes(LIST).map(({ row, src }) => [row.title.trim(), row.subtitle?.trim(), src]), [
    ['Trip', undefined, undefined], ['Party', 'Bring cake', `./assets/art/${ART}`], ['Visit', undefined, undefined],
  ])
  const both = countdownScenes(listedCountdowns([entry([LIST[0]]), entry(LIST.slice(1), undefined, 'other')], NOW))
  assert.deepEqual([both.length, new Set(both.map(({ key }) => key)).size], [3, 3])
  // The carousel takes each key once.
  assert.equal(scenes([LIST[0], { ...LIST[0], text: '2D', active: false }]).length, 1)
  for (const state of ['unavailable', 'unknown', null]) assert.deepEqual(scenes(LIST, state), [])
  for (const none of [[], undefined, 'x', [null, 3, { title: 'x' }]]) assert.deepEqual(scenes(none), [])
})

test('a new reading or order keeps the scene on screen, and a new picture replaces it', () => {
  const [trip, party, visit] = scenes(LIST).map(({ key }) => key)
  const later = LIST.map((row, index) => ({ ...row, text: '1D', active: index === 1 }))
  assert.deepEqual(scenes(later).map(({ key }) => key), [trip, party, visit])
  assert.deepEqual(scenes([...later].reverse()).map(({ key }) => key), [visit, party, trip])
  assert.notEqual(scenes([{ ...LIST[1], art: 'b'.repeat(24) }])[0].key, party)
  assert.notEqual(scenes([{ ...LIST[1], target: '2032-12-25T00:00' }])[0].key, party)
})

test('Home shows the chosen countdown while it is listed, then the active one, then the first', () => {
  const list = scenes(LIST)
  const chosen = list[2].key
  assert.deepEqual([sceneAt(list), sceneAt(list, chosen), sceneAt(list.slice(0, 2), chosen)], [0, 2, 0])
  const moved = scenes(LIST.map((row, index) => ({ ...row, active: index === 1 })))
  assert.deepEqual([sceneAt(moved), sceneAt(moved, chosen)], [1, 2])
  assert.equal(sceneAt(scenes(LIST.map((row) => ({ ...row, active: false })))), 0)
})

test('the saved text style is taken whole or left out, and never costs the countdown', () => {
  const parse = (style: unknown) => parseEntry('sample', {
    group: 'countdown', kind: 'sensor', label: 'Sample', state: 'ok', attributes: {}, countdowns: [{ ...LIST[0], style }],
  }, new Set(['countdown']))?.countdowns
  const { titlePosition, ...pinned } = STYLE
  assert.equal(titlePosition, 0)
  for (const good of [STYLE, pinned]) {
    assert.deepEqual(parse(good), [{ ...LIST[0], style: good }])
    assert.deepEqual(scenes([{ ...LIST[0], style: good }])[0].row.style, good)
  }
  assert.deepEqual(parse({ ...STYLE, extra: 1 }), [{ ...LIST[0], style: STYLE }])
  for (const bad of [
    undefined, null, 'x', [], {}, { ...STYLE, size: 900 }, { ...STYLE, size: '64' }, { ...STYLE, titleSize: 9 }, { ...STYLE, position: 101 },
    { ...STYLE, titlePosition: null }, { ...STYLE, color: 'red' }, { ...STYLE, color: '#fff;top:0' }, { ...STYLE, shadow: 'false' },
  ]) assert.deepEqual(parse(bad), [LIST[0]], JSON.stringify(bad))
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
    assert.equal(countdownStep(face, 1)?.index ?? 0, 0)
  }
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

test('the sheet features the chosen countdown, and twins share one picture', () => {
  const twin = countdown('Twin')
  const { rows } = sheet([LIST[0], twin, LIST[1], twin])
  const slides = scenes([LIST[0], twin, LIST[1], twin])
  assert.deepEqual([slides.length, ...rows.map((row) => sceneOf(slides, row))], [3, 0, 1, 2, 1])
})

test('the countdowns take the card only while no timer runs, and send nothing', () => {
  const read = (name: string) => readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')
  const card = read('GroupCard')
  assert.ok(card.includes('timers?.stand && !$arrange.on ? countdownScenes(listedCountdowns(timers.stand, $now))'))
  // A timer that rings or runs comes first.
  assert.ok(card.indexOf('<CountdownGlance') > card.indexOf('<TimerAlarm'))
  for (const name of ['GroupCard', 'TimerGlance', 'CountdownGlance', 'CountdownDetail']) {
    assert.deepEqual(compile(read(name), { filename: `${name}.svelte`, generate: 'client' }).warnings.map(({ code }) => code), [], name)
    assert.doesNotMatch(read(name), /callService|countdown_relay|\bsend\(|localStorage|sessionStorage/, name)
  }
})

/** Compile the view with stubs for child components that need a browser. The words of a picture are the real ones. */
function compiledSource(name: string): string {
  const file = new URL(`../src/views/${name}.svelte`, import.meta.url)
  const inline = (code: string) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
  const stub = (child: string) => child === 'CountdownWords' ? compiledSource(child) : inline(child === 'Carousel'
    ? `export default (out, { slides, at, label, icon, children, foot }) => {
        out.push('<b data-at="' + at + '" data-label="' + label + '" data-icon="' + icon + '"></b>')
        for (const slide of slides) { out.push('<i data-src="' + (slide.src ?? '') + '">'); children(out, slide); out.push('</i>') }
        foot?.(out)
      }`
    : `export default (out, props) => out.push('<i data-child="${child}">' + (props.revision ?? props.reading?.value ?? '') + '</i>')`)
  const source = readFileSync(file, 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'0'")
  const code = compile(source, { filename: `${name}.svelte`, generate: 'server' }).js.code
    .replace(/from (['"])([^'"]+)\1/g, (_, quote: string, path: string) => {
      if (path === '../shell/runtime.ts') return `from ${quote}${inline('const still = value => ({ subscribe: run => (run(value), () => {}) }); export const session = null, storage = null, view = null, movieDeadline = null, detail = still(null), now = still(0)')}${quote}`
      const child = /(\w+)\.svelte$/.exec(path)?.[1]
      return `from ${quote}${child ? stub(child) : path.startsWith('.') ? new URL(path, file).href : import.meta.resolve(path)}${quote}`
    })
  return inline(code)
}

const compiledView = (name: string): Promise<unknown> => import(compiledSource(name))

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

test('without a saved style the card keeps its own sizes and colour, whatever the theme is called', () => {
  const styles = new URL('../src/styles/', import.meta.url)
  const themes = new Set<string>()
  for (const file of readdirSync(styles).filter(name => name.endsWith('.css'))) {
    postcss.parse(readFileSync(new URL(file, styles), 'utf8')).walkDecls(/^--/, ({ prop, parent }) => {
      if (parent?.type === 'rule' && /:root|\[data-(?:palette|mode)/.test((parent as postcss.Rule).selector)) themes.add(prop)
    })
  }
  assert.ok(themes.has('--ink') && themes.has('--title'))
  const own = [...readFileSync(new URL('../src/views/CountdownWords.svelte', import.meta.url), 'utf8').matchAll(/style:(--[\w-]+)=/g)].map(([, name]) => name)
  assert.equal(own.length, 5)
  assert.deepEqual(own.filter(name => themes.has(name)), [])
})

test('the card sets each title and time where the household put them, at their sizes', async () => {
  const card = (reported: unknown) => drawn('CountdownGlance', { scenes: scenes(reported), count: 1 })
  const html = await card([LIST[0], { ...LIST[1], active: false, style: STYLE }])
  assert.match(html, /data-testid="group-timers"/)
  assert.match(html, /data-at="0" data-label="Countdown" data-icon="countdown"/)
  const [plain, styled] = html.split('<i ').slice(1)
  assert.match(plain, /data-src=""/)
  assert.doesNotMatch(plain, /scene-more|--size|--title-y/)
  assert.match(plain, />Trip</)
  assert.match(plain, /class="scene-left[^"]*glow[^"]*">3D</)
  assert.match(styled, new RegExp(`data-src="./assets/art/${ART}"`))
  assert.match(styled, /style="--size: 64; --title-size: 22; --y: 80; --title-y: 0; --time: #4dd0e1;"/)
  assert.match(styled, /class="scene-more[^"]*">\s*Bring cake\s*</)
  assert.doesNotMatch(styled, /glow/)
  assert.match(await card([{ ...LIST[0], text: 'NOW' }]), /class="scene-left[^"]*due[^"]*">NOW</)
})

test('neither card names an element as a shared stylesheet does, so no shared rule restyles it', () => {
  // `.title` and `.bar` did: the countdown's title lost its size, and a ringing timer's heading was squashed to a line.
  const read = (file: string) => readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8')
  // The timers' rules load with the shared ones. Each starts with their card, so none reaches another.
  const timers = read('styles/timers.css')
  postcss.parse(timers).walkRules(({ parent, selectors }) => {
    if (parent?.type !== 'atrule' || !(parent as postcss.AtRule).name.includes('keyframes')) {
      for (const selector of selectors) assert.match(selector, /^\.kt(?: |$)/)
    }
  })
  assert.ok(stylesheet.toString().includes(timers), 'main.ts loads them')
  const shared = new Set([...stylesheet.toString().replace(timers, '').matchAll(/\.([a-z][\w-]*)/g)].map((match) => match[1]))
  for (const name of ['CountdownGlance', 'CountdownWords', 'TimerAlarm']) {
    const [markup, style = timers] = read(`views/${name}.svelte`).split('<style>')
    const own = new Set([...style.replace(/:global\([^)]*\)/g, '').matchAll(/\.([a-z][\w-]*)/g)].map((match) => match[1]))
    assert.deepEqual([...own].filter((word) => shared.has(word)), [], name)
    const used = [...markup.matchAll(/class="([^"{]+)"/g)].flatMap((match) => match[1].split(' '))
    const meant = ['card', 'group', 'badge', 'tint', 'ell']
    assert.deepEqual(used.filter((word) => shared.has(word) && !meant.includes(word)), [], name)
  }
})

test('the detail draws the active countdown, a button for each row, and no controls when readings are lost', async () => {
  const detail = (reported: unknown, state?: string | null) => drawn('CountdownDetail', { entries: [entry(reported, state)], now: NOW })
  const page = await detail(LIST)
  assert.match(page, /data-testid="countdown-position">On Home now · 1 of 3</)
  // The feature is the Home card's own picture and words.
  assert.match(page, /data-label="Sample countdown selection"/)
  assert.match(page, new RegExp(`data-src="./assets/art/${ART}"><span class="words`))
  assert.doesNotMatch(page, /CountdownSettings|countdown-manage/)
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
