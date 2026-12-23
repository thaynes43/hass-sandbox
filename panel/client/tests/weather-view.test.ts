import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { posix as path } from 'node:path'
import test from 'node:test'
import { iconBuild } from '../icon-sprite.ts'
import { keyStep } from '../src/core/notice-view.ts'
import { ReadOnlyPanelSession } from '../src/core/session.ts'
import { staleNotice } from '../src/core/status.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { forecastSections } from '../src/core/forecast-words.ts'
import { weatherMore } from '../src/core/weather-more.ts'
import { describe, readView, type Entry } from '../src/core/view-model.ts'
import {
  PLACE_ROWS,
  civilToday,
  conditionName,
  forecastDays,
  planGlance,
  weatherIcon,
  weatherReading,
  type ForecastDay,
} from '../src/core/weather-view.ts'
import { factCard, facts } from './fact-card-source.ts'
import { MockNet, read, snapshot } from './helpers.ts'

// Every value here is made up for the test: no real place, reading or forecast.
const NOON = Date.parse('2031-03-10T16:00:00Z') // Monday, noon in New York

function entry(key: string, extra: Partial<Omit<Entry, 'forecast'>> & { forecast?: unknown } = {}): Entry {
  return {
    key,
    label: 'Test outdoors',
    group: 'weather',
    kind: 'weather',
    state: 'partlycloudy',
    attributes: { temperature: 61.4, humidity: 48 },
    ...extra,
  } as Entry
}

function day(date: string, extra: Partial<ForecastDay> = {}): ForecastDay {
  return { date, condition: 'rainy', high: 64, low: 47, precipitation: 40, ...extra }
}

const WEEK = ['2031-03-10', '2031-03-11', '2031-03-12', '2031-03-13', '2031-03-14', '2031-03-15', '2031-03-16']

test('condition slugs read as names and nothing unknown becomes a sunny day', () => {
  assert.equal(conditionName('partlycloudy'), 'Partly cloudy')
  assert.equal(conditionName('lightning-rainy'), 'Lightning and rain')
  assert.equal(conditionName('clear-night'), 'Clear night')
  assert.equal(conditionName('windy-variant'), 'Windy and cloudy')
  assert.equal(conditionName('Sunny'), 'Sunny')
  assert.equal(conditionName('freezing_drizzle'), 'Freezing drizzle')
  // A slug that is also an object member name is still only a word.
  assert.equal(conditionName('constructor'), 'Constructor')
  for (const missing of ['', '  ', 'unknown', 'unavailable', 'none', '<b>', '9lives', null, undefined, 7]) {
    assert.equal(conditionName(missing), null)
  }
})

test('the civil day is read in New York, not in the device zone', () => {
  assert.equal(civilToday(Date.parse('2031-03-11T03:30:00Z')), '2031-03-10')
  assert.equal(civilToday(Date.parse('2031-03-11T04:30:00Z')), '2031-03-11')
  assert.equal(civilToday(Number.NaN), null)
  assert.equal(civilToday(Number.POSITIVE_INFINITY), null)
})

/** The days with the longer words only the sheets show. */
const sheetDays = (weather: Entry) => forecastSections([weather], NOON)[0].days

test('a week of days keeps its dates, names, values and order', () => {
  const days = sheetDays(entry('w', { forecast: WEEK.map((date) => day(date)) }))
  assert.deepEqual(days.map(({ date }) => date), WEEK)
  assert.deepEqual(days.map(({ short }) => short), ['Today', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
  assert.deepEqual(days.slice(0, 3).map(({ name }) => name), ['Today', 'Tomorrow', 'Wednesday'])
  assert.equal(days[2].monthDay, 'Mar 12')
  assert.deepEqual(
    { condition: days[0].condition, high: days[0].high, low: days[0].low, precipitation: days[0].precipitation },
    { condition: 'Rainy', high: '64°', low: '47°', precipitation: '40%' },
  )
  assert.equal(days[0].said, 'Rainy, high 64°, low 47°, 40% chance of precipitation')
})

test('missing values stay missing and are never filled in', () => {
  const [bare, dry, odd] = sheetDays(
    entry('w', {
      forecast: [
        day('2031-03-10', { condition: '', high: null, low: null, precipitation: null }),
        day('2031-03-11', { condition: 'sunny', high: -0.4, low: -12.6, precipitation: 0 }),
        { date: '2031-03-12', condition: 5, high: '70', low: Number.NaN, precipitation: 140 },
      ],
    }),
  )
  assert.deepEqual(
    [bare.condition, bare.high, bare.low, bare.precipitation, bare.range],
    [null, null, null, null, undefined],
  )
  assert.equal(bare.said, 'no forecast values reported')
  assert.deepEqual([dry.high, dry.low, dry.precipitation], ['0°', '-13°', null])
  assert.equal(dry.said, 'Sunny, high 0°, low -13°, 0% chance of precipitation')
  assert.deepEqual([odd.condition, odd.high, odd.low, odd.precipitation], [null, null, null, null])
})

test('temperatures carry a degree sign and never a guessed scale', () => {
  const days = sheetDays(entry('w', { forecast: [day('2031-03-10')] }))
  assert.doesNotMatch(`${days[0].high}${days[0].low}${days[0].said}`, /[CF]\b|Fahrenheit|Celsius/)
  const [none] = forecastSections([entry('w', { forecast: [day('2031-03-10')] })], NOON)
  assert.equal(none.days[0].high, '64°')
  const [named] = forecastSections(
    [entry('w', { attributes: { temperature: 16, temperature_unit: '°C' }, forecast: [day('2031-03-10')] })],
    NOON,
  )
  assert.equal(named.days[0].high, '64°C')
  const [strange] = forecastSections(
    [entry('w', { attributes: { temperature: 16, temperature_unit: 'warm' }, forecast: [day('2031-03-10')] })],
    NOON,
  )
  assert.equal(strange.days[0].high, '64°')
})

test('the Home weather projection keeps only its own reported scale, including without a forecast', () => {
  for (const [units, expected] of [
    [{ temperature_unit: ' °F ', unit_of_measurement: '°C' }, '16°F'],
    [{ temperature_unit: '°C' }, '16°C'],
    [{ unit_of_measurement: '°C' }, '16°C'],
    [{ temperature_unit: 'K' }, '16 K'],
    [{ temperature_unit: false, unit_of_measurement: 'mph' }, '16°'],
    [{ temperature_unit: 'C' }, '16°'],
    [{ temperature_unit: ['°F'] }, '16°'],
    [{}, '16°'],
  ] as const) {
    const raw = { ...entry('w'), attributes: { temperature: '16', ...units } }
    const [weather] = readView('home', { w: raw }).entries
    assert.equal(describe(weather, NOON).value, expected)
    assert.equal(weatherReading(weather, NOON).value, expected)
    assert.deepEqual(attributeRows(weather, NOON), [['Temperature', expected]])
  }
  const sensor = entry('s', { kind: 'sensor', attributes: { temperature_unit: '°F', unit_of_measurement: 'mph' } })
  assert.deepEqual(readView('home', { s: sensor }).entries[0].attributes, { unit_of_measurement: 'mph' })
})

test('the daily rows use each source scale while calendar summaries stay unchanged', () => {
  for (const [attributes, suffix] of [
    [{ temperature_unit: '°F' }, '°F'],
    [{ unit_of_measurement: '°C' }, '°C'],
    [{ temperature_unit: 'K' }, ' K'],
    [{ unit_of_measurement: 'm/s' }, '°'],
    [{}, '°'],
  ] as const) {
    const entries = readView('home', { w: entry('w', { attributes, forecast: [day(WEEK[0])] }) }).entries
    const [section] = forecastSections(entries, NOON)
    const [{ name, monthDay, said, ...today }] = section.days
    assert.deepEqual([name, monthDay], ['Today', 'Mar 10'])
    assert.deepEqual([today.high, today.low], [`64${suffix}`, `47${suffix}`])
    assert.equal(said, 'Rainy, high 64°, low 47°, 40% chance of precipitation')
    assert.deepEqual(planGlance(entries, 0, NOON).cells[0].day, today)
  }
})

test('bad rows, repeats, past days and extra days are left out without inventing any', () => {
  const forecast = [
    day('2031-03-12'),
    day('2031-03-09', { condition: 'sunny' }),
    day('2031-03-10'),
    day('2031-03-10', { condition: 'snowy' }),
    day('2031-02-30'),
    day('03/11/2031'),
    null,
    'sunny',
    { condition: 'sunny' },
    ...WEEK.slice(3).map((date) => day(date)),
    day('2031-03-17'),
    day('2031-03-18'),
    day('2031-03-19'),
  ]
  const days = forecastDays(entry('w', { forecast }), NOON)
  assert.deepEqual(days.map(({ date }) => date), [
    '2031-03-10', '2031-03-12', '2031-03-13', '2031-03-14', '2031-03-15', '2031-03-16', '2031-03-17',
  ])
  assert.equal(days[0].condition, 'Rainy')
  assert.deepEqual(forecastDays(entry('w'), NOON), [])
  assert.deepEqual(forecastDays(entry('w', { forecast: 'sunny' }), NOON), [])
  assert.deepEqual(forecastDays(entry('w', { forecast: [day('2031-03-01')] }), NOON), [])
  // With no usable clock no day is called today and none is dropped as past.
  const unclocked = forecastDays(entry('w', { forecast: [day('2031-03-09'), day('2031-03-10')] }), Number.NaN)
  assert.deepEqual(unclocked.map(({ short }) => short), ['Sun', 'Mon'])
})

test('the forecast list handed in is not changed', () => {
  const forecast = Object.freeze([Object.freeze(day('2031-03-11')), Object.freeze(day('2031-03-10'))])
  const source = Object.freeze(entry('w', { forecast }))
  assert.deepEqual(forecastDays(source, NOON).map(({ date }) => date), ['2031-03-10', '2031-03-11'])
  assert.deepEqual(forecast.map(({ date }) => date), ['2031-03-11', '2031-03-10'])
})

test('current conditions read the temperature first and name the condition', () => {
  assert.deepEqual(weatherReading(entry('w'), NOON), {
    key: 'w', label: 'Test outdoors', value: '61.4°', condition: 'Partly cloudy', detail: '48% humidity', tone: 'idle', note: false,
  })
  const unit = weatherReading(entry('w', { attributes: { temperature: '16', unit_of_measurement: '°C' } }), NOON)
  assert.deepEqual([unit.value, unit.condition, unit.detail], ['16°C', 'Partly cloudy', ''])
  const noTemperature = weatherReading(entry('w', { attributes: {} }), NOON)
  assert.deepEqual([noTemperature.value, noTemperature.condition], ['Partly cloudy', null])
  for (const state of [null, 'unavailable', 'unknown']) {
    const reading = weatherReading(entry('w', { state }), NOON)
    assert.deepEqual([reading.tone, reading.condition, reading.detail], ['na', null, ''])
    assert.match(reading.value, /^(Unavailable|Unknown)$/)
  }
  const sensor = weatherReading(
    entry('s', { kind: 'sensor', label: 'Test gauge', state: '12', attributes: { unit_of_measurement: 'mph' } }),
    NOON,
  )
  assert.deepEqual([sensor.value, sensor.condition, sensor.tone], ['12 mph', null, 'idle'])
})

test('the smallest Home place fits current conditions and one day', () => {
  const entries = [entry('w', { forecast: WEEK.map((date) => day(date)) })]
  for (const place of [3, 4, 5, 6]) {
    const plan = planGlance(entries, place, NOON)
    assert.equal(plan.primary?.key, 'w')
    assert.equal(plan.hero, false)
    assert.deepEqual(plan.cells.map(({ id }) => id), ['day:2031-03-10'])
  }
})

test('roomier places list more days, and a large place shows the conditions large', () => {
  const sensor = entry('s', { kind: 'sensor', state: '12', attributes: {} })
  const entries = [sensor, entry('w', { forecast: WEEK.map((date) => day(date)) })]
  const four = planGlance(entries, 1, NOON)
  assert.equal(four.primary?.key, 'w')
  assert.deepEqual(four.cells.map(({ id }) => id), ['day:2031-03-10', 'day:2031-03-11', 'day:2031-03-12'])
  assert.equal(four.hidden, 1)

  const hero = planGlance(entries, 0, NOON)
  assert.equal(hero.hero, true)
  assert.deepEqual(hero.cells.map(({ id }) => id), ['day:2031-03-10', 'day:2031-03-11', 'day:2031-03-12', 'day:2031-03-13', 'day:2031-03-14'])

  // Arranged into another large place, the card keeps its large layout and adds a day.
  for (const place of [8, 10]) {
    const large = planGlance(entries, place, NOON)
    assert.equal(large.hero, true, `place ${place}`)
    assert.deepEqual(large.cells.map(({ id }) => id), WEEK.slice(0, 6).map((date) => `day:${date}`))
  }

  // A short forecast leaves its spare rows to the group's other readings.
  const short = planGlance([sensor, entry('w', { forecast: [day('2031-03-10')] })], 1, NOON)
  assert.deepEqual(short.cells.map(({ id }) => id), ['day:2031-03-10', 'entry:s'])
  assert.equal(short.hidden, 0)
  for (let place = -1; place < 15; place += 1) {
    const plan = planGlance(entries, place, NOON)
    const room = PLACE_ROWS[place] ?? 3
    assert.ok(plan.cells.length <= room, `place ${place}`)
    if (!plan.hero) assert.ok(plan.cells.length <= room - 1, `place ${place}`)
  }
})

test('the bars compare only complete, increasing ranges on visible days', () => {
  const entries = [entry('w', { forecast: [
    day(WEEK[0], { low: -5, high: 10 }),
    day(WEEK[1], { low: 0, high: 15 }),
    day(WEEK[2], { low: null, high: 100 }),
    day(WEEK[3], { low: -25, high: -25 }),
    day(WEEK[4], { low: 35, high: 30 }),
    day(WEEK[5], { low: -40, high: 60 }),
  ] })]
  const plan = planGlance(entries, 0, NOON)
  // The bar keeps its degrees, so one colour always means one temperature. A single degree is still a range.
  assert.deepEqual(plan.cells.map((cell) => cell.day?.range), [[-5, 10], [0, 15], undefined, [-25, -25], undefined])
  assert.deepEqual([plan.min, plan.max], [-25, 15])
  const small = planGlance(entries, 4, NOON)
  assert.deepEqual([small.cells[0].day?.range, small.min, small.max], [[-5, 10], -5, 10])
})

test('only today carries the reading now, for the ring on its bar', () => {
  const days = forecastDays(entry('w', { attributes: { temperature: 58 }, forecast: WEEK.map((date) => day(date)) }), NOON)
  assert.deepEqual(days.map(({ at }) => at ?? null), [58, null, null, null, null, null, null])
  const [unread] = forecastDays(entry('w', { attributes: {}, forecast: [day(WEEK[0])] }), NOON)
  assert.equal(unread.at ?? null, null)
})

test('old weather keeps the time the gateway gave it and has no reading now on its bar', () => {
  const raw = { label: 'Weather', group: 'weather', kind: 'weather', state: 'sunny', attributes: { temperature: 40 } }
  const read = (old?: unknown) => readView('home', { w: { ...raw, old, forecast: [{ date: WEEK[0], condition: 'sunny', high: 50, low: 30, precipitation: null }] } }).entries[0]
  assert.equal(forecastDays(read(), NOON)[0].at, 40)
  assert.equal(read('Updated 6 AM').old, 'Updated 6 AM')
  assert.deepEqual(forecastDays(read('Updated 6 AM'), NOON).map((day) => [day.at, day.range]), [[null, [30, 50]]])
  for (const bad of [6, null, 'x'.repeat(25)]) assert.equal(read(bad).old, undefined)
})

test('after dark a clear or partly cloudy sky has the moon, now and in today, and no other day', () => {
  const at = (state: string, night: boolean, condition = state) => {
    const [w] = readView('home', { w: { ...entry('w', { state, forecast: WEEK.map((date) => day(date, { condition })) }), night } }).entries
    const days = forecastDays(w, NOON)
    return [weatherIcon(w.state, w.night), weatherReading(w, NOON).condition, days[0].icon, days[0].condition, days[1].icon]
  }
  assert.deepEqual(at('partlycloudy', true), ['weather-partlycloudy-night', 'Partly cloudy', 'weather-partlycloudy-night', 'Partly cloudy', 'weather-partlycloudy'])
  assert.deepEqual(at('clear-night', true, 'sunny'), ['moon', 'Clear night', 'moon', 'Clear night', 'weather'])
  assert.deepEqual(at('rainy', true), ['weather-rainy', 'Rainy', 'weather-rainy', 'Rainy', 'weather-rainy'])
  assert.deepEqual(at('partlycloudy', false)[0], 'weather-partlycloudy')
  const { sprite } = iconBuild(source('src/shell/Icon.svelte'))
  assert.match(sprite, /id="icon-weather-partlycloudy-night"/)
})

test('an amount in words stands in for a chance the source never sends', () => {
  const rows = [day(WEEK[0], { precipitation: null, amount: '0.6 in' }), day(WEEK[1], { precipitation: 30, amount: '0.6 in' }),
    day(WEEK[2], { precipitation: null, amount: 0.6 as unknown as string }), day(WEEK[3], { precipitation: null, amount: 'x'.repeat(13) })]
  const [w] = readView('home', { w: entry('w', { forecast: rows }) }).entries
  const days = sheetDays(w)
  assert.deepEqual(days.map(({ precipitation }) => precipitation), ['0.6 in', '30%', null, null])
  assert.match(days[0].said, /, 0\.6 in precipitation$/)
  assert.match(days[1].said, /, 30% chance of precipitation$/)
})

test('the sheet adds only well-formed hours that are not over', () => {
  const hour = (n: number, more: object = {}) => ({ at: NOON + n * 3_600_000, hour: '1 PM', condition: 'rainy', temperature: 40.4, ...more })
  const read = (more: unknown) => weatherMore(readView('home', { w: { ...entry('w'), more } }).entries[0], NOON)
  const { hours, air, source: credit } = read({
    air: 'Wind 8 mph NW · Pressure 30.43 inHg', source: 'Forecast: MET Norway',
    hours: [hour(-1), hour(-0.5, { hour: 'Thu 12 AM' }), hour(0.5, { precipitation: '0.05 in' }), hour(2, { temperature: '40' }), hour(3, { hour: 7 }), null, 'x', hour(4, { precipitation: 5 }), hour(5, { at: 'soon' })],
  })
  assert.deepEqual([air, credit], ['Wind 8 mph NW · Pressure 30.43 inHg', 'Forecast: MET Norway'])
  assert.deepEqual(hours.map((row) => [(row.at - NOON) / 3_600_000, row.precipitation]), [[-0.5, undefined], [0.5, '0.05 in']])
  assert.equal(read({ hours: Array.from({ length: 40 }, (_, n) => hour(n)) }).hours.length, 24)
  for (const more of [undefined, null, 5, 'text', [], { hours: {}, air: 5, source: 'x'.repeat(41) }]) {
    assert.deepEqual(read(more), { hours: [], air: '', source: '' })
  }
})

test('a group with no forecast still lists what it has', () => {
  const plain = planGlance([entry('w'), entry('s', { kind: 'sensor', state: '12', attributes: {} })], 4, NOON)
  assert.equal(plain.primary?.key, 'w')
  assert.deepEqual(plain.cells.map(({ id }) => id), ['entry:s'])
  const none = planGlance([], 1, NOON)
  assert.deepEqual([none.primary, none.cells, none.hidden], [null, [], 0])
  assert.deepEqual(forecastSections([entry('w'), entry('s', { kind: 'sensor' })], NOON), [])
  const sections = forecastSections(
    [entry('a', { forecast: [day('2031-03-10')] }), entry('b', { label: 'Test second', forecast: [day('2031-03-11')] })],
    NOON,
  )
  assert.deepEqual(sections.map(({ key, label, days }) => [key, label, days.length]), [
    ['a', 'Test outdoors', 1], ['b', 'Test second', 1],
  ])
})

test('missing or malformed weather cannot supply a day, a scale or an invented current number', () => {
  const attributes = { temperature: '0x10', temperature_unit: 'unknown', humidity: 'NaN' }
  for (const condition of ['weather', 'partlycloudy ', 'rainy-alert', 'constructor', false, 5]) {
    const raw = entry('w', { attributes, forecast: [{ ...day(WEEK[0]), condition }] })
    const [w] = readView('home', { w: raw }).entries
    assert.equal(w.forecast, undefined)
    assert.deepEqual(attributeRows(w, NOON), [])
    assert.deepEqual(planGlance([w], 0, NOON).cells, [])
    assert.deepEqual(forecastSections([w], NOON), [])
    const reading = weatherReading(w, NOON)
    assert.deepEqual([reading.value, reading.condition, reading.detail], ['Partly cloudy', null, ''])
  }
  for (const humidity of [-1, 101, '0x10', false, '']) {
    const [w] = readView('home', { w: entry('w', { attributes: { temperature: 0, humidity } }) }).entries
    assert.deepEqual(attributeRows(w, NOON), [['Temperature', '0°']])
    assert.equal(weatherReading(w, NOON).detail, '')
  }
  const absent = entry('w', { state: null, attributes: {}, forecast: [day(WEEK[0])] })
  const [missing] = readView('home', { w: absent }).entries
  assert.equal(weatherReading(missing, NOON).tone, 'na')
  assert.equal(weatherIcon(missing.state), undefined)
  assert.deepEqual(forecastSections([missing], NOON), [])
})

test('a held weather snapshot retains its units and outage notice until the replacement arrives', (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: NOON })
  const net = new MockNet()
  let next = 0
  const session = new ReadOnlyPanelSession({ connect: net.connect, newRequestId: () => `r${++next}` })
  t.after(() => session.stop())
  const state = () => read(session.state)
  const entries = () => readView('home', state().model).entries
  session.start()
  net.last.open()
  const w = entry('w', { attributes: { temperature: 60, temperature_unit: '°F' }, forecast: [day(WEEK[0])] })
  net.last.push({ ...snapshot('r1', 'home', 1), model: { w } })
  assert.equal(staleNotice(state(), 'home'), null)
  net.last.push({ type: 'heartbeat', id: 'h', available: false })
  assert.match(staleNotice(state(), 'home') ?? '', /not answering/)
  assert.equal(weatherReading(entries()[0], NOON).value, '60°F')
  net.last.drop()
  assert.match(staleNotice(state(), 'home') ?? '', /Reconnecting/)
  assert.equal(planGlance(entries(), 0, NOON).cells[0].day?.icon, 'weather-rainy')
  assert.equal(forecastSections(entries(), NOON)[0].days[0].high, '64°F')
  assert.deepEqual(forecastSections(entries(), NOON + 86_400_000), [])
  t.mock.timers.tick(2000)
  net.last.open()
  net.last.push({ ...snapshot('r2', 'home', 2), model: { w: entry('w', { state: 'fog' }) } })
  assert.equal(staleNotice(state(), 'home'), null)
  assert.equal(weatherReading(entries()[0], NOON).value, '61.4°')
  assert.deepEqual(forecastSections(entries(), NOON), [])
  assert.deepEqual(net.sockets.flatMap((socket) => socket.sent.map((message) => message.type)), ['hello', 'heartbeat', 'hello'])
})

const root = new URL('../', import.meta.url)
const source = (file: string): string => readFileSync(new URL(file, root), 'utf8')

test('the long words load with the sheets, never with Home', () => {
  const read = (file: string) => readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8')
  for (const file of ['core/weather-view.ts', 'views/WeatherGlance.svelte', 'views/GroupCard.svelte']) {
    assert.doesNotMatch(read(file), /forecast-words|weather-more/, file)
  }
})

test('the approved conditions have distinct local outlines in current and daily weather', () => {
  const { sprite } = iconBuild(source('src/shell/Icon.svelte'))
  const paths = new Map([...sprite.matchAll(/<path id="icon-([a-z-]+)" d="([^"]+)"\/>/g)].map((m) => [m[1], m[2]]))
  const shapes = new Set<string>()
  for (const code of [
    'clear-night', 'cloudy', 'exceptional', 'fog', 'hail', 'lightning', 'lightning-rainy',
    'partlycloudy', 'pouring', 'rainy', 'snowy', 'snowy-rainy', 'sunny', 'windy', 'windy-variant',
  ]) {
    const raw = entry('w', { state: code, forecast: [day(WEEK[0], { condition: code })] })
    const entries = readView('home', { w: raw }).entries
    const plan = planGlance(entries, 4, NOON)
    const icon = weatherIcon(plan.primary?.state)
    assert.ok(icon)
    assert.equal(plan.cells[0].day?.icon, icon)
    assert.equal(forecastSections(entries, NOON)[0].days[0].icon, icon)
    const path = paths.get(icon)
    assert.ok(path, code)
    shapes.add(path)
  }
  assert.equal(shapes.size, 15)
  for (const code of [null, 1, '', 'unknown', 'unavailable', 'notcloudy', 'home', 'constructor', 'Sunny', '<svg>']) {
    assert.equal(weatherIcon(code), undefined)
    const [today] = forecastDays(entry('w', { forecast: [{ ...day(WEEK[0]), condition: code }] }), NOON)
    assert.equal(today.icon, undefined)
  }
})

test('the row table matches the Home card it is planned for', () => {
  assert.match(source('src/views/GroupCard.svelte'), /PLACE_ROWS\[place\]/)
  assert.equal(PLACE_ROWS.length, 12)
})

test('weather keeps one native tap and keyboard target, with Back and Close in detail', () => {
  const card = source('src/views/GroupCard.svelte')
  assert.equal(card.match(/<button\b/g)?.length, 1)
  assert.match(card, /<button\s+type="button"[^>]*onclick=\{tap\}/)
  assert.match(card, /if \(\$arrange.on\) pickGroup\(group\)\s+else open\(event.target, face\)/)
  assert.match(card, /if \(entries.length > 0\) detail.set\(\{ title: label, group \}\)/)
  assert.match(card, /onkeydown=\{\(event\) => turn\(keyStep\(event\), event\)\}/)
  assert.match(card, /if \(!step \|\| mark === undefined \|\| \$arrange.on\) return/)
  for (const key of ['Enter', ' ']) assert.equal(keyStep({ key }), 0)
  const sheet = source('src/views/Detail.svelte')
  assert.match(sheet, /homeGroup === 'weather' && WeatherDetail && entries\.length\}\s*<WeatherDetail \{entries\} now=\{\$now\}/)
  assert.match(sheet, /data-testid="back" data-sheet-close/)
  assert.match(sheet, /<Icon name="close" \/>Close/)
  assert.doesNotMatch(sheet, /class="chip icon close"|Back to room/)
  assert.match(sheet, /sheet\(sheetNode, \{ close: \(\) => detail\.set\(null\)/)
})

test('the glance keeps icons and words inside the card button and the detail keeps its hooks', () => {
  const glance = source('src/views/WeatherGlance.svelte')
  const tags = [...glance.replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>/g, '').matchAll(/<([a-zA-Z][\w-]*)/g)]
  assert.ok(tags.length > 0)
  assert.deepEqual([...new Set(tags.map((tag) => tag[1]))], ['span', 'Icon'])
  assert.match(glance, /\{#if cell.day.icon\}<Icon name=\{cell.day.icon\} \/>\{\/if\}/)
  assert.match(glance, /\{cell.day.condition \?\? ''\}/)
  assert.match(source('src/shell/Icon.svelte'), /<svg [^>]*aria-hidden="true"/)
  assert.match(glance, /data-testid="entry-\{reading\.key\}"/)
  assert.match(glance, /data-testid="entry-\{cell\.entry\.key\}"/)
  assert.doesNotMatch(glance, /onclick|href|tabindex|role=/)
  assert.match(glance, /now, plan/)
  const card = source('src/views/GroupCard.svelte')
  assert.ok(card.includes('planGlance(entries, place, $now)'))
  // The large style and the large layout never disagree about a place.
  assert.ok(card.includes('class:hero={weather?.hero}'))

  const detail = source('src/views/WeatherDetail.svelte')
  assert.match(detail, /data-testid="weather-detail"/)
  assert.match(detail, /\{#each entries as entry \(entry\.key\)\}\s*\{@const reading = weatherReading\(entry, now\)\}/)
  assert.match(detail, /\{#if day.icon\}<Icon name=\{day.icon\} \/>\{\/if\}\{day.condition\}/)
  // A missing value is a dash or nothing. The sheet never fills a column with an apology.
  assert.doesNotMatch(detail, /Not reported|FactCard/)
  // The entity's own name is never the heading of the weather, only of another reading in the group.
  assert.match(detail, /entry\.kind === 'weather' \? '' : entry\.label/)
  assert.match(factCard, /<Facts rows=\{attributeRows\(entry, now\)\} \/>/)
  for (const text of [glance, detail, factCard, facts]) {
    assert.doesNotMatch(text, /Date\.now|setTimeout|setInterval|fetch\(|import\(|<svg|<img|url\(|animation|transition|filter|\bstyle=/)
  }
})

test('both views pass the panel guardrails once a card and the detail sheet use them', async () => {
  const guardrails = (await import(new URL('./panel-guardrails.mjs', import.meta.url).href)) as {
    inspectPanel: (files: Map<string, string>) => { violations: string[]; coverage: { homeTemplatesInspected: number } }
  }
  const under = (directory: string): string[] =>
    readdirSync(new URL(directory + '/', root), { withFileTypes: true }).flatMap((found) => {
      const file = path.join(directory, found.name)
      if (found.isDirectory()) return under(file)
      return /\.(svelte|[cm]?[jt]sx?|css)$/.test(file) ? [file] : []
    })
  const files = new Map(['index.html', ...under('src')].map((file) => [file, source(file)]))
  const wired = guardrails.inspectPanel(files)
  assert.deepEqual(wired.violations, [])
  for (const [view, component] of [['GroupCard', 'WeatherGlance'], ['Detail', 'WeatherDetail']]) {
    const file = `src/views/${view}.svelte`
    const text = files.get(file) ?? ''
    assert.ok(text.includes(`<${component} `))
    files.set(file, text.replace(view === 'Detail' ? `void import('./${component}.svelte')` : `import ${component} from './${component}.svelte'`, view === 'Detail' ? 'void Promise.resolve()' : ''))
  }
  const unwired = guardrails.inspectPanel(files)
  assert.equal(wired.coverage.homeTemplatesInspected, unwired.coverage.homeTemplatesInspected + 2)
})
