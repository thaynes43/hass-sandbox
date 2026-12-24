import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { climateGlance } from '../src/core/climate-glance.ts'
import { planCard } from '../src/core/card.ts'
import { readView, type AttributeValue, type Entry } from '../src/core/view-model.ts'

// Entirely synthetic thermostats. These tests never connect to a device or request a grant.
const raw = (state: string | null, attributes: Record<string, AttributeValue> = {}, label = 'Sample lower') =>
  ({ label, group: 'climate', kind: 'climate', state, attributes })
const entry = (state: string | null, attributes: Record<string, AttributeValue> = {}) =>
  readView('home', { z01: raw(state, attributes) }).entries[0]

test('current, single target and mode stay distinct, with shared precision and the reported scale', () => {
  assert.deepEqual(climateGlance(entry('heat', {
    current_temperature: 68.44, temperature: 70.5, hvac_action: 'idle', unit_of_measurement: '°F',
  })), { label: 'Sample lower', current: '68.4', target: '70.5°F', mode: 'Heat', tone: 'on', unit: '°F', active: '', doing: 'Heat' })
  assert.deepEqual(climateGlance(entry('cool', {
    current_temperature: '21.04', temperature: '20.5', hvac_action: 'heating', unit_of_measurement: '°C',
  })), { label: 'Sample lower', current: '21', target: '20.5°C', mode: 'Cool', tone: 'on', unit: '°C', active: '', doing: 'Cool' })
  assert.deepEqual(climateGlance(entry('off', { current_temperature: 0, temperature: 0 })),
    { label: 'Sample lower', current: '0', target: '0°', mode: 'Off', tone: 'idle', unit: '°', active: '', doing: 'Off' })
  const kelvin = climateGlance(entry('heat', { current_temperature: 289.5, temperature: 290, unit_of_measurement: 'K' }))
  assert.equal(kelvin.current, '289.5')
  assert.equal(kelvin.target, '290K')
  assert.equal(kelvin.unit, 'K')
})

test('automatic targets retain both endpoints and never guess a missing or unsupported pair', () => {
  const pair = { target_temp_low: 66.5, target_temp_high: 72, unit_of_measurement: '°F' }
  for (const mode of ['auto', 'heat_cool']) {
    const glance = climateGlance(entry(mode, pair))
    assert.equal(glance.current, null)
    assert.equal(glance.target, '66.5–72°F')
    assert.equal(climateGlance(entry(mode, { ...pair, temperature: 70 })).target, '70°F')
  }
  for (const [mode, attributes] of [
    ['heat', pair], ['off', pair], ['auto', { ...pair, target_temp_high: 65 }],
    ['auto', { target_temp_low: 66 }], ['auto', { target_temp_high: 72 }],
  ] as const) assert.equal(climateGlance(entry(mode, attributes)).target, null)
})

test('heating or cooling is named only while the thermostat reports it and its mode allows it', () => {
  const pair = { target_temp_low: 66, target_temp_high: 72 }
  for (const [state, action, attributes, doing] of [
    ['heat', 'heating', { temperature: 70 }, 'Heating'],
    ['cool', 'cooling', { temperature: 70 }, 'Cooling'],
    ['heat_cool', 'cooling', pair, 'Cooling'],
    ['auto', 'heating', pair, 'Heating'],
    ['heat', 'cooling', { temperature: 70 }, 'Heat'],
    ['heat', 'idle', { temperature: 70 }, 'Heat'],
    ['off', 'heating', { temperature: 70 }, 'Off'],
    ['unavailable', 'heating', { temperature: 70 }, 'Unavailable'],
  ] as const) assert.equal(climateGlance(entry(state, { ...attributes, hvac_action: action })).doing, doing, `${state} ${action}`)
})

test('unavailable and unknown states conceal retained measurements while missing values stay missing', () => {
  const attributes = { current_temperature: 68, temperature: 70, unit_of_measurement: '°F' }
  for (const state of [null, 'unknown', 'unavailable', '', '  ', '_']) {
    const glance = climateGlance(entry(state, attributes))
    assert.equal(glance.current, null, String(state))
    assert.equal(glance.target, null, String(state))
    assert.equal(glance.tone, 'na', String(state))
  }
  const bare = climateGlance(entry('heat'))
  assert.equal(bare.current, null)
  assert.equal(bare.target, null)
  const targetOnly = climateGlance(entry('heat', { temperature: 70, unit_of_measurement: 'invalid' }))
  assert.equal(targetOnly.current, null)
  assert.equal(targetOnly.target, '70°')
  for (const value of ['n/a', '', '0x40', true]) {
    const glance = climateGlance(entry('heat', { current_temperature: value, temperature: value }))
    assert.equal(glance.current, null)
    assert.equal(glance.target, null)
  }
})

test('the smallest Home plan still keeps both thermostats and counts every hidden sensor', () => {
  const entries = readView('home', {
    s01: { label: 'Sample sensor', group: 'climate', kind: 'sensor', state: '22', attributes: {} },
    z01: raw('heat', { current_temperature: 68, temperature: 70 }),
    z02: raw('unavailable', {}, 'Sample upper'),
  }).entries
  const original = structuredClone(entries)
  const plan = planCard(entries, 2, 32)
  assert.deepEqual(plan.rows.map(row => row.entry.key), ['z01', 'z02'])
  assert.equal(plan.hidden, 1)
  for (const row of plan.rows) climateGlance(row.entry)
  assert.deepEqual(entries, original)
})

registerHooks({
  load(url, context, next) {
    if (!new URL(url).pathname.endsWith('.svelte')) return next(url, context)
    const source = readFileSync(fileURLToPath(url), 'utf8')
    return { format: 'module', shortCircuit: true, source: compile(source, { filename: fileURLToPath(url), generate: 'server' }).js.code }
  },
})

test('the Home floor is read-only, named, and keeps current, target and mode accessible', async () => {
  const module = await import(new URL('../src/views/ClimateGlance.svelte', import.meta.url).href) as
    { default: Component<{ entry: Entry }> }
  const draw = (item: Entry) => render(module.default, { props: { entry: item } }).body
  const words = (item: Entry) => draw(item).replace(/<[^>]*>/g, '')
  const html = draw(entry('heat', { current_temperature: 68.5, temperature: 70, hvac_action: 'idle', unit_of_measurement: '°F' }))
  for (const text of ['Sample lower', 'Mode:', 'Current:', 'Target:', '68.5', 'data-testid="entry-z01"', 'data-testid="climate-current-z01"', 'data-testid="climate-mode-z01"', 'data-testid="climate-target-z01"']) {
    assert.ok(html.includes(text), text)
  }
  assert.match(words(entry('heat', { current_temperature: 68.5, temperature: 70, unit_of_measurement: '°F' })), /Current: 68\.5°F Target: set70°F/)
  assert.match(html, /<span class="word[^>]*>set<\/span>/, 'a target reads as a setting, never as a second temperature')
  // A range keeps its half degrees. The line is marked as long, so that it takes all the width there is.
  const range = draw(entry('heat_cool', { current_temperature: 69.3, target_temp_low: 62.5, target_temp_high: 78.5 }))
  const long = (item: Entry) => /class="now[^"]*\blong\b/.test(draw(item))
  assert.deepEqual([[69.3, 62.5, 78.5], [69.3, 66.5, 68], [69.3, 66, 68], [100.5, 66, 68]].map(([current_temperature, target_temp_low, target_temp_high]) =>
    long(entry('heat_cool', { current_temperature, target_temp_low, target_temp_high }))), [true, true, false, true])
  assert.deepEqual([68.5, 100.5].map(current_temperature => long(entry('heat', { current_temperature, temperature: 72.5 }))), [false, true])
  assert.equal(long(entry('off', {})), false)
  assert.match(range.replace(/<[^>]*>/g, ''), /Current: 69\.3° Target: 62\.5–78\.5°/)
  // It stays so in the narrowest cell, where only a degree sign may go.
  assert.doesNotMatch(readFileSync(new URL('../src/views/ClimateGlance.svelte', import.meta.url), 'utf8'), /\.word \{ display: none/)
  assert.doesNotMatch(html, /<button|<input|<select|Heating|Idle/)
  assert.equal(climateGlance({ ...entry('heat'), label: 'Sample lower Ecobee' }).label, 'Sample lower')
  assert.equal(climateGlance({ ...entry('heat'), label: 'Ecobee' }).label, 'Ecobee')
  const absent = draw(entry('unavailable', { current_temperature: 68.5, temperature: 70 }))
  assert.ok(absent.includes('Offline'))
  assert.ok(absent.includes('Current: Not reported') && absent.includes('Target: Not reported'))
  assert.doesNotMatch(absent, /68\.5|70°/)
})
