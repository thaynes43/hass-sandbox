import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { env } from 'node:process'
import test, { after, before } from 'node:test'
import { MAX_COUNTDOWNS, countdownSheets, targetText, type Countdown, type CountdownEntry } from '../src/core/countdown-view.ts'
import { describe } from '../src/core/view-model.ts'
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
  for (const text of [source, factCard, facts]) {
    assert.doesNotMatch(text, /setTimeout|setInterval|requestAnimationFrame|Date\.now|\$effect|fetch\(|<img|<button|onclick|url\(/)
  }
})
