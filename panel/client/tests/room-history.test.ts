import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ago, amount, drawable, followed, graphed, hourMarks, lasted, loadHistory, looks, measured, readHistory, said, stretches, summary, trace, type Run } from '../src/core/room-history.ts'
import type { Entry } from '../src/core/view-model.ts'

const entry = (unit?: string, kind = 'sensor') => ({ key: 'k', kind, state: '1', label: 'Fixture', attributes: { unit_of_measurement: unit } }) as unknown as Entry
const reply = (values: unknown[], step = 300) => ({ start: 1_900_000_000, step, values })
const flat = (value: number | null) => Array.from({ length: 36 }, () => value)
const device = (kind: string, state: string | null, attributes = {}, group = kind) => ({ key: 'k', group, kind, state, label: 'Fixture', attributes }) as unknown as Entry
const DAY = 86_400

test('only a complete answer counts, and a day without a reading is a true one', () => {
  assert.equal(readHistory(reply(flat(2)), 3)?.values.length, 36)
  for (const bad of [null, [], { start: 1_900_000_000 }, reply([]), reply(flat(2), 1200), reply(flat(2).slice(1)), reply([...flat(2).slice(1), '3']),
    reply([...flat(2).slice(1), NaN]), { ...reply(flat(2)), start: 'now' }]) assert.equal(readHistory(bad, 3), null)
  assert.equal(readHistory(reply(flat(2)), 24), null)
  assert.deepEqual([flat(null), [...flat(null).slice(1), 3]].map(values => drawable(readHistory(reply(values), 3)!)), [false, true])
})

test('a gap breaks the line, a lone reading is a dot, and extremes stay real', () => {
  const values = flat(null)
  values.splice(0, 4, 0, 40, 10, null)
  values[10] = 20
  const { line, area, low, high } = trace(readHistory(reply(values), 3)!, true)
  assert.deepEqual([low, high], [0, 40])
  assert.equal(line.match(/M/g)?.length, 2)
  assert.match(line, /M85\.7,51L85\.7,51$/)
  assert.equal(area.match(/Z/g)?.length, 1)
  assert.ok(line.startsWith('M0,96Q8.6,6 '))
})

test('steady readings draw a level line: power at zero on the floor, a temperature in the middle', () => {
  assert.match(trace(readHistory(reply(flat(0)), 3)!, true).line, /^M0,96/)
  assert.match(trace(readHistory(reply(flat(71)), 3)!, false).line, /^M0,51/)
  const nearly = flat(71)
  nearly[4] = 71.1
  const heights = [...trace(readHistory(reply(nearly), 3)!, false).line.matchAll(/,([\d.]+)/g)].map(match => Number(match[1]))
  assert.ok(Math.max(...heights) - Math.min(...heights) < 8)
})

test('numbers carry the unit, and only a measured sensor has a graph', () => {
  assert.deepEqual([amount(71.26, entry('°F')), amount(1234.5, entry('W')), amount(48, entry('%'))], ['71.3°F', '1,235 W', '48%'])
  assert.deepEqual([entry('W'), entry('kW'), entry('kWh'), entry('°F')].map(graphed), [true, true, false, false])
  assert.deepEqual([measured(entry('°F')), measured(entry()), measured(entry('W', 'light'))], [true, false, false])
})

test('the read names only the key, the range and the epoch, and any failure is no history', async t => {
  const calls: unknown[][] = []
  let answer: () => Promise<Response> = async () => new Response(JSON.stringify(reply(flat(5))))
  t.mock.method(globalThis, 'fetch', (...args: unknown[]) => { calls.push(args); return answer() })
  const { signal } = new AbortController()
  assert.equal((await loadHistory('ha-1', 3, 7, signal))?.values[0], 5)
  assert.equal(calls[0][0], './assets/room-history/ha-1/3')
  assert.deepEqual((calls[0][1] as RequestInit).headers, { 'X-Panel-Epoch': '7' })
  for (const bad of [async () => new Response('', { status: 503 }), async () => new Response('{'), () => Promise.reject(new Error('gone'))]) {
    answer = bad
    assert.equal(await loadHistory('ha-1', 3, 7, signal), null)
  }
})

test('a device answers with runs, a thermostat also with its line and its targets', () => {
  const day = (more: object) => readHistory({ start: 1_900_000_000, changed: 1_900_000_900, ...more }, 24)
  assert.deepEqual(day({ runs: [[0, 'off'], [60.5, null], [90, 'on']] }), {
    start: 1_900_000_000, changed: 1_900_000_900, step: NaN, values: [], aims: [], runs: [[0, 'off'], [60.5, null], [90, 'on']],
  })
  const line = Array.from({ length: 72 }, () => 70)
  assert.equal(day({ runs: [[0, 'idle']], step: 1200, values: line, aims: [line] })?.aims.length, 1)
  assert.equal(day({ changed: 'now', runs: [[0, 'on']] })?.changed, null)
  assert.deepEqual(day({ runs: [[0, null]] })?.runs, [[0, null]], 'out of reach all day is worth saying')
  for (const bad of [{}, { runs: [] }, { runs: [[5, 'on'], [5, 'off']] }, { runs: [[0, 3]] }, { runs: [['0', 'on']] }, { runs: 'on' }, { runs: [[0, 'on']], values: [70] },
    { runs: [[0, 'on']], step: 1200, values: line, aims: [[70]] }]) assert.equal(day(bad), null, JSON.stringify(bad))
})

test('a target is drawn in steps on the scale of the line, and the extremes stay those of the line', () => {
  const { target, low, high } = trace({ values: [70, 70, 70, 70], aims: [[66, 66, null, 72]] }, false)
  assert.equal(target, 'M0,96H100V96H200M300,6H300')
  assert.deepEqual([low, high], [70, 70])
})

test('the words and tones are those of the tile, and a machine at rest looks like it', () => {
  const words = (entry: Entry, ...states: (string | null)[]) => states.map(state => { const { value, tone } = said(entry, state, 0); return value + ' ' + tone })
  assert.deepEqual(words(device('binary_sensor', 'on', { device_class: 'motion' }), 'on', 'off'), ['Motion on', 'Clear idle'])
  assert.deepEqual(words(device('lock', 'locked', { message: 'x' }, 'locks'), 'unlocked', 'locked'), ['Unlocked on', 'Locked idle'])
  assert.deepEqual(words({ ...device('lock', 'locked', {}, 'locks'), pending: 'unlocking' }, 'locked'), ['Locked idle'])
  assert.deepEqual(words(device('sensor', 'running'), 'running', 'power_off', 'end', 'Ready'), ['Running on', 'Power off idle', 'End idle', 'Ready idle'])
  assert.deepEqual(words(device('climate', 'heat', { current_temperature: 70 }), 'heating', 'idle', 'heat'), ['Heating on', 'Idle idle', 'Heat on'])
  assert.deepEqual(words(device('weather', 'fog', { temperature: 40 }), 'partlycloudy', 'fog'), ['Partly cloudy on', 'Fog on'])
  for (const kind of ['light', 'climate', 'weather', 'sensor']) assert.equal(said(device(kind, 'on'), null, 0).tone, 'na', kind)
})

test('each word has a look of its own, and one that says it all is summed up', () => {
  const runs: Run[] = [[0, 'off'], [100, 'on'], [400, 'off'], [500, null], [700, 'on']]
  const parts = stretches(runs, DAY)
  assert.deepEqual(parts.at(-1), { from: 700, until: DAY, word: 'on' })
  const motion = device('binary_sensor', 'on', { device_class: 'motion' })
  const of = looks(motion, parts, 0)
  assert.deepEqual([...of.values()].map(({ look }) => look), ['idle', 's0', 'na'])
  assert.equal(summary(parts, of), 'Motion 2 times, 23 h 53 min in all')
  const all = stretches([[0, 'on']], DAY)
  assert.equal(summary(all, looks(motion, all, 0)), '', 'one state all day says nothing about times')
  const washer = stretches([[0, 'end'], [10, 'running'], [20, 'rinsing'], [30, 'running']], DAY)
  const wash = looks(device('sensor', 'running'), washer, 0)
  assert.deepEqual([...wash.values()].map(({ look }) => look), ['idle', 's0', 's1'])
  assert.equal(summary(washer, wash), '')
  const heat = stretches([[0, 'heating'], [10, 'cooling'], [20, 'fan']], DAY)
  assert.deepEqual([...looks(device('climate', 'heat'), heat, 0).values()].map(({ look }) => look), ['warm', 'cool', 's0'])
})

test('ages and lengths read as words', () => {
  const now = Date.parse('2031-01-06T12:00:00Z')
  assert.deepEqual([-5, 59, 60, 3540, 3600, 7300, DAY, 3 * DAY].map(seconds => ago(now - seconds * 1000, now)),
    ['just now', 'just now', '1 minute ago', '59 minutes ago', '1 hour ago', '2 hours ago', '1 day ago', '3 days ago'])
  assert.deepEqual([.2, 59.4, 60, 3599, 3600, 11_100].map(lasted), ['1 s', '59 s', '1 min', '59 min', '1 h', '3 h 5 min'])
})

test('the scale names 12 and 6 on the wall clock, also on the days the clock changes', () => {
  const zone = process.env.TZ
  process.env.TZ = 'America/New_York'
  try {
    const marks = (from: string, hours = 24) => hourMarks(Date.parse(from), Date.parse(from) + hours * 3_600_000).map(({ place, text }) => `${text} ${place.toFixed(1)}`)
    assert.deepEqual(marks('2031-01-06T12:20:00-05:00'), ['6 PM 23.6', '12 AM 48.6', '6 AM 73.6'])
    assert.deepEqual(marks('2031-03-08T12:00:00-05:00'), ['6 PM 25.0', '12 AM 50.0', '6 AM 70.8', '12 PM 95.8'])
    assert.deepEqual(marks('2031-11-01T12:00:00-04:00'), ['6 PM 25.0', '12 AM 50.0', '6 AM 79.2'])
  } finally {
    if (zone === undefined) delete process.env.TZ
    else process.env.TZ = zone
  }
})

test('what keeps no history asks for none', () => {
  assert.deepEqual(['scene', 'camera', 'light', 'binary_sensor', 'lock'].map(kind => followed(device(kind, 'on'))), [false, false, true, true, true])
})
