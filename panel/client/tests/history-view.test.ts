import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import type { History } from '../src/core/room-history.ts'
import type { Entry } from '../src/core/view-model.ts'

// Every label and reading is made up. The answer is put in place of the one the component would read, so nothing is sent.
process.env.TZ = 'America/New_York'
const NOW = Date.parse('2031-01-06T12:00:00-05:00')
const START = NOW / 1000 - 86_400
const answer = globalThis as unknown as { answer: History | null | undefined }
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    const module = (source: string) => ({ format: 'module' as const, shortCircuit: true, source })
    if (pathname.endsWith('/shell/runtime.ts')) {
      return module(`import { writable } from 'svelte/store'; export const detail = writable(null); export const foreground = writable(true); export const now = writable(${NOW}); export const session = { state: writable({}) }`)
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    const source = readFileSync(fileURLToPath(url), 'utf8')
    const placed = source.replace('$state.raw<History | null>()', '$state.raw<History | null | undefined>(globalThis.answer)')
    if (pathname.endsWith('/History.svelte')) assert.notEqual(placed, source)
    return module(compile(placed, { filename: pathname, generate: 'server' }).js.code)
  },
})
const { default: View } = await import('../src/views/History.svelte')
const { default: GraphTile } = await import('../src/views/GraphTile.svelte')

const device = (kind: string, state: string | null, attributes = {}) => ({ key: 'k', group: kind, kind, state, label: 'Made-up device', attributes }) as unknown as Entry
const history = (more: Partial<History>): History => ({ start: START, changed: null, step: NaN, values: [], aims: [], runs: [], ...more })
function shown(entry: Entry, given: History | null | undefined) {
  answer.answer = given
  const { body } = render(View, { props: { entry, hours: 24 } })
  return { body, text: body.replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim() }
}

test('a number has its line, its extremes, the clock and the time of its last change', () => {
  const values = Array.from({ length: 72 }, (_, index) => index === 9 ? null : 60 + index / 10)
  const { body, text } = shown(device('sensor', '67', { unit_of_measurement: '°F' }), history({ step: 1200, values, changed: NOW / 1000 - 720 }))
  assert.equal(text, 'Last 24 hours Low 60°F · High 67.1°F Changed 12 minutes ago 6 PM 12 AM 6 AM')
  assert.match(body, /aria-label="Made-up device, last 24 hours: low 60°F, high 67\.1°F"/)
  assert.equal(body.match(/role="list"/), null)
})

test('a device has a bar with its words and a list of its changes, the newest first', () => {
  const door = device('binary_sensor', 'off', { device_class: 'door' })
  const { body, text } = shown(door, history({ changed: START + 82_800, runs: [[0, 'off'], [36_000, 'on'], [72_000, 'off'], [79_200, null], [82_800, 'off']] }))
  assert.match(text, /^Last 24 hours Open 1 time, 10 h in all Changed 1 hour ago Closed Open 6 PM 12 AM 6 AM/)
  assert.match(text, /Closed 11:00 AM now Unavailable 10:00 AM 1 h Closed 8:00 AM 2 h Open .*10:00 PM 10 h$/)
  assert.match(body, /class="s0/)
  // The rests are drawn first, also on a day that began open, so that a short opening stays visible on top.
  const began = shown(door, history({ runs: [[0, 'on'], [10, 'off'], [500, 'on'], [501, 'off']] })).body
  assert.ok(began.indexOf('class="idle') < began.indexOf('class="s0'))
})

test('a device that did not change says for how long, and one out of reach says so', () => {
  assert.equal(shown(device('lock', 'locked'), history({ changed: NOW / 1000 - 3 * 86_400, runs: [[0, 'locked']] })).text, 'Last 24 hours Changed 3 days ago Locked 6 PM 12 AM 6 AM')
  assert.match(shown(device('media_player', null), history({ changed: NOW / 1000 - 6 * 86_400, runs: [[0, null]] })).text, /^Last 24 hours Changed 6 days ago Unavailable/)
  assert.match(shown(device('sensor', null, { unit_of_measurement: 'W' }), history({ step: 1200, values: Array.from({ length: 72 }, () => null) })).text, /^Last 24 hours No readings/)
})

test('a long day shows the latest changes and offers the rest', () => {
  const runs = Array.from({ length: 60 }, (_, index) => [index * 1000, index % 2 ? 'on' : 'off'] as const)
  const { body, text } = shown(device('binary_sensor', 'on', { device_class: 'motion' }), history({ runs }))
  assert.equal(body.match(/role="listitem"/g)?.length, 12)
  assert.match(text, /Show all 59 changes$/)
})

test('a thermostat has its temperature, its target and what it did', () => {
  const values = Array.from({ length: 72 }, () => 70)
  const { body, text } = shown(device('climate', 'heat', { hvac_action: 'idle', current_temperature: 70 }),
    history({ step: 1200, values, aims: [values.map(value => value - 2)], runs: [[0, 'heating'], [43_200, 'idle']] }))
  assert.match(text, /^Last 24 hours Low 70° · High 70° Heating Idle/)
  assert.match(body, /class="line aim/)
  assert.match(body, /class="warm/)
})

test('a failed read says so and draws nothing', () => {
  const { body, text } = shown(device('light', 'on'), null)
  assert.equal(text, 'Last 24 hours The history did not load. The panel tries again in a minute.')
  assert.ok(!body.includes('<svg'))
  assert.match(shown(device('light', 'on'), undefined).body, /aria-busy="true"/)
})

test('a power tile draws the last hours, or says that it has none', () => {
  const tile = (given: History | null | undefined) => { answer.answer = given; return render(GraphTile, { props: { entry: device('sensor', '40', { unit_of_measurement: 'W' }) } }).body }
  const drawn = tile(history({ step: 300, values: Array.from({ length: 36 }, () => 40) }))
  assert.match(drawn, /40 W/)
  assert.match(drawn, /last 3 hours: low 40 W, high 40 W/)
  assert.ok(!drawn.includes('Last 24 hours'))
  assert.match(tile(history({ step: 300, values: Array.from({ length: 36 }, () => null) })), /No readings for the last 3 hours/)
})
