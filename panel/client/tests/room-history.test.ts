import assert from 'node:assert/strict'
import { test } from 'node:test'
import { amount, graphed, loadHistory, measured, readHistory, trace } from '../src/core/room-history.ts'
import type { Entry } from '../src/core/view-model.ts'

const entry = (unit?: string, kind = 'sensor') => ({ key: 'k', kind, state: '1', label: 'Fixture', attributes: { unit_of_measurement: unit } }) as unknown as Entry
const reply = (values: unknown[], step = 300) => ({ start: 1_900_000_000, step, values })
const flat = (value: number | null) => Array.from({ length: 36 }, () => value)

test('only a complete answer with at least one number is drawn', () => {
  assert.equal(readHistory(reply(flat(2)), 3)?.values.length, 36)
  for (const bad of [null, [], reply(flat(null)), reply(flat(2), 1200), reply(flat(2).slice(1)), reply([...flat(2).slice(1), '3']),
    reply([...flat(2).slice(1), NaN]), { ...reply(flat(2)), start: 'now' }]) assert.equal(readHistory(bad, 3), null)
  assert.equal(readHistory(reply(flat(2)), 24), null)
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
