import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { posix as path } from 'node:path'
import test from 'node:test'
import { iconBuild } from '../icon-sprite.ts'
import { ReadOnlyPanelSession } from '../src/core/session.ts'
import { staleNotice } from '../src/core/status.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { weatherMore } from '../src/core/weather-more.ts'
import { describe, readView, type Entry, type ForecastDay, type Sky } from '../src/core/view-model.ts'
import { civilToday } from '../src/core/civil.ts'
import { PLACE_ROWS, forecastDays, planGlance, weatherReading } from '../src/core/weather-view.ts'
import { factCard, facts } from './fact-card-source.ts'
import { MockNet, read, snapshot } from './helpers.ts'
import { said } from './said.ts'
import { GATEWAY, day, weather as entry } from './weather-row.ts'

// Every value here is made up for the test: no real place, reading or forecast.
const NOON = Date.parse('2031-03-10T16:00:00Z') // Monday, noon in New York

const WEEK = ['2031-03-10', '2031-03-11', '2031-03-12', '2031-03-13', '2031-03-14', '2031-03-15', '2031-03-16']

test('the civil day is read in New York, not in the device zone', () => {
  assert.equal(civilToday(Date.parse('2031-03-11T03:30:00Z')), '2031-03-10')
  assert.equal(civilToday(Date.parse('2031-03-11T04:30:00Z')), '2031-03-11')
  assert.equal(civilToday(Number.NaN), null)
  assert.equal(civilToday(Number.POSITIVE_INFINITY), null)
})

test('a week of days keeps its dates, words and order, and names today and tomorrow', () => {
  const days = forecastDays(entry('w', { days: GATEWAY.row.sky.days }), NOON)
  assert.deepEqual(days.map(({ date }) => date), WEEK)
  assert.deepEqual(days.map(({ short }) => short), ['Today', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
  assert.deepEqual(days.slice(0, 3).map(({ name }) => name), ['Today', 'Tomorrow', 'Wednesday'])
  // Everything else is as the gateway worded it.
  for (const [i, { short, name, at, ...rest }] of days.entries()) {
    const { short: weekday, name: long, dark, ...sent } = GATEWAY.row.sky.days[i]
    assert.ok(weekday && long && (i ? [short, at].join() === weekday + ',' : at === 61.4) && name)
    assert.deepEqual({ ...rest, dark: undefined }, { ...sent, ...(i ? {} : dark), dark: undefined })
  }
})

test('a day that begins without a new model is today, and the one after it tomorrow', () => {
  const w = entry('w', { days: GATEWAY.row.sky.days })
  // One minute before and one after midnight in New York.
  const names = (now: string) => forecastDays(w, Date.parse(now)).slice(0, 3).map(({ date, short, name }) => [date, short, name])
  assert.deepEqual(names('2031-03-11T03:59:00Z'), [['2031-03-10', 'Today', 'Today'], ['2031-03-11', 'Tue', 'Tomorrow'], ['2031-03-12', 'Wed', 'Wednesday']])
  assert.deepEqual(names('2031-03-11T04:01:00Z'), [['2031-03-11', 'Today', 'Today'], ['2031-03-12', 'Wed', 'Tomorrow'], ['2031-03-13', 'Thu', 'Thursday']])
})

test('a sensor beside the weather keeps the unit of its own measurement', () => {
  const [wind] = readView('home', { s: said(entry('s', { kind: 'sensor', state: '8', attributes: { unit_of_measurement: 'mph' } })) }).entries
  assert.equal(describe(wind, NOON).value, '8 mph')
  assert.deepEqual(attributeRows(wind, NOON), [['Unit', 'mph']])
  const [weather] = readView('home', { w: entry('w', { attributes: { temperature: '16', unit_of_measurement: '°C' } }) }).entries
  assert.deepEqual(attributeRows(weather, NOON), [['Temperature', '16°C']])
})

// A list with a bad row, a repeat or an eighth day, a humidity that is no share of 100 and a forecast beside a
// missing reading never leave the gateway: its test_home_wire.py holds that contract.
test('past days are left out, and none is when no clock can be read', () => {
  const read = (days: ForecastDay[]) => readView('home', { w: entry('w', { days }) }).entries[0]
  const dates = (days: ForecastDay[], now = NOON) => forecastDays(read(days), now).map(({ date }) => date)
  assert.deepEqual(dates([day('2031-03-08'), day('2031-03-09'), ...WEEK.slice(0, 5).map((date) => day(date))]), WEEK.slice(0, 5))
  assert.deepEqual(dates([day('2031-03-01')]), [])
  assert.deepEqual(forecastDays(entry('w'), NOON), [])
  // With no usable clock no day is called today and none is dropped as past.
  const unclocked = forecastDays(read([day('2031-03-09', { short: 'Sun' }), day('2031-03-10')]), Number.NaN)
  assert.deepEqual(unclocked.map(({ short }) => short), ['Sun', 'Mon'])
})

test('the forecast list handed in is not changed', () => {
  const days = Object.freeze([Object.freeze(day('2031-03-09')), Object.freeze(day('2031-03-10')), Object.freeze(day('2031-03-11'))])
  const source = Object.freeze(entry('w', { days }))
  assert.deepEqual(forecastDays(source, NOON).map(({ date }) => date), ['2031-03-10', '2031-03-11'])
  assert.deepEqual(days.map(({ date }) => date), ['2031-03-09', '2031-03-10', '2031-03-11'])
})

test('the reading is the one the gateway sends, and a missing one says so', () => {
  const { value, condition, detail, tone } = weatherReading(entry('w'), NOON)
  assert.deepEqual([value, condition, detail, tone], ['61.4°', 'Partly cloudy', '48% humidity', 'idle'])
  // Without a temperature the condition is the reading itself, and is said once.
  const cold = weatherReading(entry('w', { sky: { value: 'Partly cloudy', detail: '', days: [] } }), NOON)
  assert.deepEqual([cold.value, cold.condition], ['Partly cloudy', undefined])
  for (const state of [null, 'unavailable', 'unknown']) {
    const reading = weatherReading(entry('w', { state, said: undefined, sky: undefined }), NOON)
    assert.deepEqual([reading.tone, reading.condition, reading.detail], ['na', undefined, ''])
    assert.match(reading.value, /^(Unavailable|Unknown)$/)
  }
  const sensor = weatherReading(
    said(entry('s', { kind: 'sensor', label: 'Test gauge', state: '12', attributes: { unit_of_measurement: 'mph' } })),
    NOON,
  )
  assert.deepEqual([sensor.value, sensor.condition, sensor.tone], ['12 mph', undefined, 'idle'])
})

test('the smallest Home place fits current conditions and one day', () => {
  const entries = [entry('w', { days: WEEK.map((date) => day(date)) })]
  for (const place of [3, 4, 5, 6]) {
    const plan = planGlance(entries, place, NOON)
    assert.equal(plan.primary?.key, 'w')
    assert.equal(plan.hero, false)
    assert.deepEqual(plan.cells.map(({ id }) => id), ['day:2031-03-10'])
  }
})

test('roomier places list more days, and a large place shows the conditions large', () => {
  const sensor = entry('s', { kind: 'sensor', state: '12', attributes: {} })
  const entries = [sensor, entry('w', { days: WEEK.map((date) => day(date)) })]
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
  const short = planGlance([sensor, entry('w', { days: [day('2031-03-10')] })], 1, NOON)
  assert.deepEqual(short.cells.map(({ id }) => id), ['day:2031-03-10', 'entry:s'])
  assert.equal(short.hidden, 0)
  for (let place = -1; place < 15; place += 1) {
    const plan = planGlance(entries, place, NOON)
    const room = PLACE_ROWS[place] ?? 3
    assert.ok(plan.cells.length <= room, `place ${place}`)
    if (!plan.hero) assert.ok(plan.cells.length <= room - 1, `place ${place}`)
  }
})

test('the bars share one scale, of the ranges on visible days', () => {
  const ranges = [[-5, 10], [0, 15], undefined, [-25, -25], undefined, [-40, 60]] as const
  const entries = [entry('w', { days: ranges.map((range, i) => day(WEEK[i], { range })) })]
  const plan = planGlance(entries, 0, NOON)
  // The bar keeps its degrees, so one colour always means one temperature. A single degree is still a range.
  assert.deepEqual(plan.cells.map((cell) => cell.day?.range), ranges.slice(0, 5))
  assert.deepEqual([plan.min, plan.max], [-25, 15])
  const small = planGlance(entries, 4, NOON)
  assert.deepEqual([small.cells[0].day?.range, small.min, small.max], [[-5, 10], -5, 10])
})

test('only today carries the reading now, for the ring on its bar', () => {
  const at = (sky: Partial<Sky>) => forecastDays(entry('w', { sky: { ...GATEWAY.row.sky, ...sky } }), NOON).map((one) => one.at ?? null)
  assert.deepEqual(at({ at: 58 }), [58, null, null, null, null, null, null])
  // The gateway sends none beside an old reading.
  assert.deepEqual(at({ at: undefined }), [null, null, null, null, null, null, null])
  assert.equal(readView('home', { w: entry('w', { old: 'Updated 6 AM' }) }).entries[0].old, 'Updated 6 AM')
})

test('after dark today has the moon and no other day, also once tomorrow has begun', () => {
  const dark = { condition: 'Clear night', icon: 'moon', said: 'Clear night, high 64°' }
  const w = entry('w', { days: WEEK.map((date, i) => day(date, { condition: 'Sunny', icon: 'weather', ...(i < 2 && { dark }) })) })
  for (const [now, first] of [[NOON, 0], [NOON + 86_400_000, 1]]) {
    const days = forecastDays(w, now)
    assert.deepEqual([days[0].date, days[0].icon, days[0].condition, days[0].said], [WEEK[first], 'moon', 'Clear night', 'Clear night, high 64°'])
    assert.deepEqual([...new Set(days.slice(1).map(({ icon, condition }) => icon! + condition))], ['weatherSunny'])
  }
})

test('the sheet adds only hours that are not over', () => {
  const hour = (n: number, more: object = {}) => ({ at: NOON + n * 3_600_000, hour: '1 PM', icon: 'weather-rainy', temperature: 40.4, ...more })
  const read = (more: unknown) => weatherMore(readView('home', { w: { ...entry('w'), more } }).entries[0], NOON)
  const { hours, air, source: credit } = read({
    air: 'Wind 8 mph NW · Pressure 30.43 inHg', source: 'Forecast: MET Norway',
    hours: [hour(-1), hour(-0.5, { hour: 'Thu 12 AM' }), hour(0.5, { precipitation: '0.05 in' })],
  })
  assert.deepEqual([air, credit], ['Wind 8 mph NW · Pressure 30.43 inHg', 'Forecast: MET Norway'])
  assert.deepEqual(hours.map((row) => [(row.at - NOON) / 3_600_000, row.precipitation]), [[-0.5, undefined], [0.5, '0.05 in']])
  for (const more of [undefined, {}]) {
    assert.deepEqual(read(more), { hours: [], air: '', source: '' })
  }
})

test('a group with no forecast still lists what it has', () => {
  const plain = planGlance([entry('w'), entry('s', { kind: 'sensor', state: '12', attributes: {} })], 4, NOON)
  assert.equal(plain.primary?.key, 'w')
  assert.deepEqual(plain.cells.map(({ id }) => id), ['entry:s'])
  const none = planGlance([], 1, NOON)
  assert.deepEqual([none.primary, none.cells, none.hidden], [null, [], 0])
})

test('missing or malformed weather cannot supply a day, a scale or an invented current number', () => {
  const attributes = { temperature: '0x10', unit_of_measurement: 'unknown' }
  const [w] = readView('home', { w: entry('w', { attributes }) }).entries
  assert.deepEqual(attributeRows(w, NOON), [])
  assert.deepEqual(planGlance([w], 0, NOON).cells, [])
  assert.deepEqual(forecastDays(w, NOON), [])
  // Words of another shape are left out as a whole. The row then says its plain state and shows no day.
  for (const sky of [5, [], { days: [] }, { value: '61°' }, { value: '61°', days: [{ date: WEEK[0] }] }, { value: 61, days: [] }]) {
    const [bad] = readView('home', { w: { ...entry('w'), said: undefined, sky } }).entries
    assert.deepEqual([bad.sky, weatherReading(bad, NOON).value, planGlance([bad], 0, NOON).cells], [undefined, 'Partlycloudy', []])
  }
  const [missing] = readView('home', { w: { ...entry('w'), state: null, attributes: {}, said: undefined, sky: undefined } }).entries
  assert.equal(weatherReading(missing, NOON).tone, 'na')
  assert.deepEqual(forecastDays(missing, NOON), [])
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
  const w = entry('w', { sky: { value: '60°F', detail: '', days: [day(WEEK[0], { high: '64°F' })] } })
  net.last.push({ ...snapshot('r1', 'home', 1), model: { w } })
  assert.equal(staleNotice(state(), 'home'), null)
  net.last.push({ type: 'heartbeat', id: 'h', available: false })
  assert.match(staleNotice(state(), 'home') ?? '', /not answering/)
  assert.equal(weatherReading(entries()[0], NOON).value, '60°F')
  net.last.drop()
  assert.match(staleNotice(state(), 'home') ?? '', /Reconnecting/)
  assert.equal(planGlance(entries(), 0, NOON).cells[0].day?.icon, 'weather-rainy')
  assert.equal(forecastDays(entries()[0], NOON)[0].high, '64°F')
  assert.deepEqual(forecastDays(entries()[0], NOON + 86_400_000), [])
  t.mock.timers.tick(2000)
  net.last.open()
  net.last.push({ ...snapshot('r2', 'home', 2), model: { w: entry('w', { state: 'fog' }) } })
  assert.equal(staleNotice(state(), 'home'), null)
  assert.equal(weatherReading(entries()[0], NOON).value, '61.4°')
  assert.deepEqual(forecastDays(entries()[0], NOON), [])
  assert.deepEqual(net.sockets.flatMap((socket) => socket.sent.map((message) => message.type)), ['hello', 'heartbeat', 'hello'])
})

const root = new URL('../', import.meta.url)
const source = (file: string): string => readFileSync(new URL(file, root), 'utf8')

test('what only the sheet shows loads with it, never with Home', () => {
  const read = (file: string) => readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8')
  for (const file of ['core/weather-view.ts', 'views/WeatherGlance.svelte', 'views/GroupCard.svelte']) {
    assert.doesNotMatch(read(file), /weather-more/, file)
  }
})

test('every drawing the gateway can name is in the sprite, and no two conditions share one', () => {
  const { sprite } = iconBuild(source('src/shell/Icon.svelte'))
  const paths = new Map([...sprite.matchAll(/<path id="icon-([a-z-]+)" d="([^"]+)"\/>/g)].map((m) => [m[1], m[2]]))
  assert.equal(Object.keys(GATEWAY.icons).length, 16)
  const shapes = new Set(Object.entries(GATEWAY.icons).map(([code, icon]) => paths.get(icon) ?? assert.fail(code)))
  assert.equal(shapes.size, 16)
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
  assert.match(card, /if \(entries.length > 0\) detail.set\(\{ title: label, group, from: target \}\)/)
  // The card itself turns nothing. Swipes and arrow keys belong to the picture cards.
  assert.doesNotMatch(card, /onkeydown|swipeStep|keyStep/)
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
  assert.match(glance, /\{cell\.day\.condition\}/)
  assert.match(source('src/shell/Icon.svelte'), /<svg [^>]*aria-hidden="true"/)
  assert.match(glance, /data-testid="entry-\{key\}"/)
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
