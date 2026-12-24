import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import type { Component } from 'svelte'
import { compile, parse } from 'svelte/compiler'
import { render } from 'svelte/server'
import ts from 'typescript'
import { LATE, NOTHING, type Asked } from '../src/core/thermostat-control.ts'
import { NOT_REPORTED, comfortView, groupReadings, sensorReading, sensorSections } from '../src/core/comfort-view.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { readView, type AttributeValue, type Entry } from '../src/core/view-model.ts'

// The climate detail's nested readings. The markup is rendered on the server with a reading already open, and the
// component's own handlers run against a stand-in document. Real touch, focus and scrolling need a browser.
// Every label and number is made up.
const VIEW = new URL('../src/views/ClimateDetail.svelte', import.meta.url)
const OPENED = 'let opened: { key: string; top: number } | null = $state.raw(null)'
const NOW = Date.parse('2031-01-06T12:00:00Z')

/** The keys as an open sheet has them: which thermostats may be set, and what was asked of each. */
interface Link { open: string[]; asked: Record<string, Partial<Asked>> }
let link: Link = { open: [], asked: {} }
/** What was chosen, and what the drawn rows of keys call for a press. */
const chosen: unknown[][] = []
;(globalThis as Record<string, unknown>).climateLink = () => ({
  open: { subscribe: (run: (value: unknown) => void) => { run(link.open); return () => {} } },
  choose: (...choice: unknown[]) => { chosen.push(choice) },
  asked: { subscribe: (run: (value: unknown) => void) => { run(Object.fromEntries(Object.entries(link.asked).map(([key, asked]) => [key, { ...NOTHING, ...asked }]))); return () => {} } },
})

registerHooks({
  load(url, context, next) {
    const { pathname, searchParams } = new URL(url)
    if (pathname.endsWith('/shell/controls.ts')) {
      return { format: 'module', shortCircuit: true, source: "import { writable } from 'svelte/store'; export const controls = writable()" }
    }
    if (pathname.endsWith('/core/thermostat-connection.ts')) {
      return { format: 'module', shortCircuit: true, source: 'export const connectThermostats = () => globalThis.climateLink()' }
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    // A stand-in shows where the past is mounted. It has tests of its own.
    let source = pathname.endsWith('/History.svelte') ? '<script>let { entry } = $props()</script><i data-testid="history-{entry.key}"></i>'
      : readFileSync(fileURLToPath(url.replace(/\?.*$/, '')), 'utf8')
        .replaceAll('import.meta.env.VITE_PANEL_CONTROLS', searchParams.has('viewer') ? "'0'" : "'1'")
    // SSR never runs onMount, which connects the sheet.
    if (pathname.endsWith('/ClimateDetail.svelte')) {
      assert.ok(source.includes('$state.raw<Thermostats>()'))
      source = source.replace('$state.raw<Thermostats>()', '$state.raw(globalThis.climateLink())')
    }
    if (pathname.endsWith('/KeyRows.svelte')) {
      assert.ok(source.includes('const { press, move,'))
      source = source.replace('const { press, move,', 'globalThis.pressRow = send\n  const { press, move,')
    }
    const key = searchParams.get('opened')
    if (key !== null) {
      assert.ok(source.includes(OPENED))
      source = source.replace(OPENED, OPENED.replace('(null)', `(${JSON.stringify({ key, top: 0 })})`))
    }
    return { format: 'module', shortCircuit: true, source: compile(source, { filename: pathname, generate: 'server' }).js.code }
  },
})

const raw = (kind: string, label: string, state: string | null, attributes: Record<string, AttributeValue> = {}) =>
  ({ label, group: 'climate', kind, state, attributes })
const DETAILS = {
  keys: [
    { op: 'mode', name: 'Mode', now: null, all: [['off', 'Off'], ['heat', 'Heat'], ['cool', 'Cool'], ['heat_cool', 'Heat/Cool']] },
    { op: 'preset', name: 'Preset', now: 'home', all: [['home', 'Home'], ['away', 'Away'], ['sleep', 'Sleep'], ['away_indefinitely', 'Away indefinitely']] },
    { op: 'fan', name: 'Fan', now: 'auto', all: [['auto', 'Auto'], ['on', 'On']] },
  ],
  target: { min: 45, max: 95, step: 0.5, one: true, two: true },
  rows: [['Preset', 'Home'], ['Program', 'Home'], ['Running now', 'Heat, Fan'], ['Sensors in use', 'Den'], ['Can be set to', '45° to 95°']],
}
const read = (model: Record<string, unknown>): readonly Entry[] => readView('home', model).byGroup.climate ?? []

const MODEL = {
  a1: { ...raw('climate', 'Made-up lower', 'heat', { current_temperature: 67.5, temperature: 70, hvac_action: 'heating', current_humidity: 41 }), details: DETAILS },
  a2: raw('climate', 'Made-up upper', 'unavailable'),
  b1: raw('binary_sensor', 'Den motion', 'on', { device_class: 'occupancy' }),
  b2: raw('binary_sensor', 'Loft motion', null, { device_class: 'motion' }),
  c1: raw('sensor', 'Lower humidity', '41', { unit_of_measurement: '%', device_class: 'humidity' }),
  c2: raw('sensor', 'Lower temperature', '67.5', { unit_of_measurement: '°F', device_class: 'temperature' }),
  d1: raw('sensor', 'Remote battery', '80', { unit_of_measurement: '%', device_class: 'battery' }),
}

async function draw(entries: readonly Entry[], opened?: string, stale?: boolean, viewer = false): Promise<string> {
  const query = '?' + new URLSearchParams({ ...(opened ? { opened } : {}), ...(viewer ? { viewer: '1' } : {}) })
  const module = await import(`${VIEW.href}${query}`) as { default: Component<{ entries: readonly Entry[]; now: number; stale?: boolean }> }
  return render(module.default, { props: { entries, now: NOW, stale } }).body.replace(/<!--.*?-->/g, '')
}
/** The same, on a display that may set `open`, after `asked`. */
async function drawKeys(entries: readonly Entry[], next: Partial<Link>, opened?: string, stale?: boolean): Promise<string> {
  link = { open: [], asked: {}, ...next }
  try { return await draw(entries, opened, stale) } finally { link = { open: [], asked: {} } }
}
const ids = (html: string, prefix: string) => [...html.matchAll(new RegExp(`data-testid="${prefix}-([^"]+)"`, 'g'))].map(([, id]) => id)

test('sensors are grouped by reported type, each once and in order, and never by name', () => {
  const { others } = comfortView(read(MODEL), NOW)
  assert.deepEqual(sensorSections(others).map(({ title, entries }) => [title, entries.map(({ key }) => key)]), [
    ['Temperature', ['c2']], ['Humidity', ['c1']], ['Occupancy and motion', ['b1', 'b2']], ['Other readings', ['d1']],
  ])
  // A unit of degrees is enough. A percentage, a name or a wrong kind is not.
  const loose = read({
    e1: raw('sensor', 'Made-up', '20', { unit_of_measurement: '°C' }),
    e2: raw('sensor', 'Humidity', '40', { unit_of_measurement: '%' }),
    e3: raw('binary_sensor', 'Temperature', 'on', { device_class: 'temperature' }),
    e4: raw('sensor', 'Motion', 'on', { device_class: 'motion' }),
    e5: raw('sensor', 'Bare', '3'),
  })
  assert.deepEqual(sensorSections(loose).map(({ title, entries }) => [title, entries.length]), [['Temperature', 1], ['Other readings', 4]])
  assert.deepEqual(sensorSections([]), [])
})

test('the comparison with the target uses the numbers shown and is left out when any is missing', () => {
  const gap = (state: string | null, attributes: Record<string, AttributeValue>) =>
    comfortView(read({ z: raw('climate', 'Zone', state, attributes) }), NOW).zones[0].gap
  assert.equal(gap('heat', { current_temperature: 67.5, temperature: 70 }), '2.5° below target')
  assert.equal(gap('cool', { current_temperature: '70.3', temperature: '70.1' }), '0.2° above target')
  assert.equal(gap('heat', { current_temperature: 70.04, temperature: 70 }), 'At target')
  const pair = { target_temp_low: 66, target_temp_high: 72 }
  assert.equal(gap('heat_cool', { ...pair, current_temperature: 66 }), 'Within target range')
  assert.equal(gap('auto', { ...pair, current_temperature: 65 }), '1° below heat target')
  assert.equal(gap('auto', { ...pair, current_temperature: 73.5 }), '1.5° above cool target')
  for (const [state, attributes] of [
    ['heat', {}], ['heat', { temperature: 70 }], ['heat', { current_temperature: 70 }], ['heat', { current_temperature: 'error', temperature: 70 }],
    ['off', { current_temperature: 60, temperature: 70 }], [null, { current_temperature: 60, temperature: 70 }],
    ['unavailable', { current_temperature: 60, temperature: 70 }], ['auto', { current_temperature: 70, target_temp_low: 66 }],
    ['auto', { current_temperature: 70, target_temp_low: 72, target_temp_high: 66 }],
  ] as const) assert.equal(gap(state, attributes), null, `${state} ${JSON.stringify(attributes)}`)
})

test('a malformed or missing sensor state is said in words and never gains a unit or a number', () => {
  const say = (state: string | null, kind = 'sensor') => {
    const { value, tone } = sensorReading(read({ s: raw(kind, 'S', state, { unit_of_measurement: '°F', device_class: 'temperature' }) })[0], NOW)
    return [value, tone]
  }
  assert.deepEqual(say('67.46'), ['67.5°F', 'idle'])
  assert.deepEqual(say(null), ['Unavailable', 'na'])
  assert.deepEqual(say('unavailable'), ['Unavailable', 'na'])
  assert.deepEqual(say('unknown'), ['Unknown', 'na'])
  for (const blank of ['', '  ', '_', '--']) assert.deepEqual(say(blank), [NOT_REPORTED, 'na'], JSON.stringify(blank))
  assert.equal(say('error')[0], 'Error')
  assert.equal(say('made_up', 'binary_sensor')[0], 'Made up')
})

test('the list opens every reading from a named button and the generic attributes wait for the detail', async () => {
  const html = await draw(read(MODEL))
  assert.deepEqual(ids(html, 'open').sort(), Object.keys(MODEL))
  assert.equal(html.match(/<button type="button"/g)?.length, 7)
  assert.match(html, /aria-label="Details for Made-up lower"/)
  assert.deepEqual([...html.matchAll(/<h2[^>]*>([^<]*)<\/h2>/g)].map(([, title]) => title),
    ['Made-up lower', 'Made-up upper', 'Temperature', 'Humidity', 'Occupancy and motion', 'Other readings'])
  for (const text of ['67.5°', '70°', 'Heating', '41%', '67.5°F', 'Occupied', '80%']) assert.ok(html.includes(text), text)
  assert.doesNotMatch(html, /Compared with target|Battery|climate-back/)
  assert.match(await draw([]), /This is no longer reported\./)
})

const KEYS = /data-testid="(?:thermostat|mode|preset|fan|temperature|low|high)-/
test('a viewer, a thermostat that may not be set and a stale sheet keep the readings and have no keys', async () => {
  const entries = read({ ...MODEL, a2: { ...raw('climate', 'Made-up upper', 'heat_cool', { target_temp_low: 66, target_temp_high: 74 }), details: DETAILS } })
  for (const html of [await draw(entries, undefined, false, true), await drawKeys(entries, {}), await drawKeys(entries, { open: ['a1', 'a2'] }, undefined, true)]) {
    assert.doesNotMatch(html, KEYS)
    assert.deepEqual(ids(html, 'open').sort(), Object.keys(MODEL))
    for (const text of ['67.5°', '70°', '66° – 74°']) assert.ok(html.includes(text), text)
  }
  // By thermostat: the other one keeps its target as a reading.
  const html = await drawKeys(entries, { open: ['a1'] })
  assert.deepEqual([ids(html, 'thermostat'), html.includes('66° – 74°')], [['a1'], true])
  // Off or without a reading there is no target to set, and one that is not reported has no keys at all.
  assert.doesNotMatch(await drawKeys(read({ a1: { ...MODEL.a1, state: 'off' } }), { open: ['a1'] }), /data-testid="temperature-|class="wanted/)
  assert.doesNotMatch(await drawKeys(read({ a1: raw('climate', 'Lost', 'unavailable') }), { open: ['a1'] }), KEYS)
})

const pressed = (html: string) => [...html.matchAll(/data-testid="([\w-]+)"[^>]*aria-pressed="true"/g)].map(([, id]) => id)
const attribute = (html: string, id: string, name: string) => new RegExp(`${name}="([^"]*)"`).exec(new RegExp(`<[^>]*data-testid="${id}"[^>]*>`).exec(html)![0])?.[1]

test('the target, every mode, preset and fan mode are keys, and only what is reported is pressed', async () => {
  const html = await drawKeys(read(MODEL), { open: ['a1'] })
  assert.deepEqual([ids(html, 'mode'), ids(html, 'preset'), ids(html, 'fan')],
    [['off', 'heat', 'cool', 'heat_cool'], ['home', 'away', 'sleep', 'away_indefinitely'], ['auto', 'on']])
  assert.deepEqual(pressed(html), ['mode-heat', 'preset-home', 'fan-auto'])
  assert.match(html, /role="group" aria-label="Preset of Made-up lower"/)
  assert.match(html, /<span class="wanted[^"]*" data-testid="target-temperature"[^>]*>70°</)
  assert.equal(attribute(html, 'temperature-up', 'aria-label'), 'Raise Target for Made-up lower')
  // Half degrees, from one end of the scale to the other.
  assert.deepEqual(['min', 'max', 'value', 'aria-valuetext'].map(name => attribute(html, 'temperature-slide', name)), ['90', '190', '140', '70°'])
  assert.doesNotMatch(html, / disabled/)

  const pair = await drawKeys(read({ a1: { ...MODEL.a1, state: 'heat_cool', attributes: { target_temp_low: 70, target_temp_high: 72 } } }), { open: ['a1'] })
  assert.deepEqual(ids(pair, 'target'), ['low', 'high'])
  // As close as they may come: neither can go nearer.
  assert.deepEqual([...pair.matchAll(/data-testid="([\w-]+)"[^>]*disabled/g)].map(([, id]) => id), ['low-up', 'high-down'])
})

test('a pressed key chooses for its own thermostat and row', async () => {
  const entries = read(MODEL)
  await drawKeys(entries, { open: ['a1'] })
  ;(globalThis as unknown as { pressRow(row: { op: string }, value: string): void }).pressRow({ op: 'preset' }, 'away')
  assert.deepEqual(chosen, [[entries.find(({ key }) => key === 'a1'), 'preset', 'away']])
})

test('what was asked stands on its keys at once, and one line says how it goes', async () => {
  const entries = read(MODEL)
  const said = async (asked: Partial<Asked>) => {
    const html = await drawKeys(entries, { open: ['a1'], asked: { a1: asked } })
    return { html, line: /<p class="told[^"]*" role="status"[^>]*>([^<]*)/.exec(html)![1] }
  }
  assert.equal((await said({})).line, '')
  const target = await said({ target: { temperature: 73.5 } })
  assert.match(target.html, /<span class="wanted[^"]*" data-testid="target-temperature"[^>]*>73.5°</)
  assert.deepEqual([attribute(target.html, 'temperature-slide', 'value'), target.line], ['147', 'Waiting for the thermostat…'])
  const choice = await said({ choice: { mode: 'cool', fan: 'on' } })
  assert.deepEqual(pressed(choice.html), ['mode-cool', 'preset-home', 'fan-on'])
  assert.deepEqual([...choice.html.matchAll(/data-testid="([\w-]+)"[^>]*aria-busy="true"/g)].map(([, id]) => id), ['mode-cool', 'fan-on'])
  assert.equal((await said({ target: { temperature: 73.5 }, late: true, note: LATE })).line, LATE)
  assert.equal((await said({ note: 'Not sent. Try again.' })).line, 'Not sent. Try again.')
})

test('each floor has its own sensors below it, as the gateway names them, and every other reading stands once', async () => {
  const entries = read({ ...MODEL, a1: { ...MODEL.a1, members: ['c2', 'b1', 'nobody', 'a2'] }, a2: { ...MODEL.a2, members: ['b2'] } })
  const { grouped, sections } = groupReadings(comfortView(entries, NOW))
  assert.deepEqual([...grouped].map(([key, tiles]) => [key, tiles.map(tile => tile.key)]), [['a1', ['c2', 'b1']], ['a2', ['b2']]], 'an unavailable floor too')
  assert.deepEqual(sections.flatMap(section => section.entries.map(({ key }) => key)).sort(), ['c1', 'd1'])
  for (const members of [undefined, null, 'c2', 7]) {
    const plain = groupReadings(comfortView(read({ ...MODEL, a1: { ...MODEL.a1, members } }), NOW))
    assert.deepEqual([plain.grouped.size, plain.sections.flatMap(section => section.entries).length], [0, 5])
  }
  const html = await draw(entries)
  assert.deepEqual(ids(html, 'open').sort(), Object.keys(MODEL))
})

test('an open thermostat or sensor shows its own live values, every attribute and a way back', async () => {
  const entries = read(MODEL)
  const zone = await draw(entries, 'a1')
  assert.deepEqual(ids(zone, 'detail'), ['a1'])
  // What the original's page of a thermostat says beside its state (B-06).
  for (const [name, value] of DETAILS.rows) assert.ok(zone.includes(`>${name}</dt>`) && zone.includes(`>${value}</dd>`), name)
  assert.deepEqual(ids(await drawKeys(entries, { open: ['a1'] }, 'a1'), 'thermostat'), ['a1'], 'and the same keys')
  for (const text of ['Back to climate', 'Heating', '41%', 'Compared with target', '2.5° below target']) assert.ok(zone.includes(text), text)
  assert.deepEqual(ids(zone, 'history'), ['a1'])
  assert.doesNotMatch(zone, /Last known|Den motion|Made-up upper/)

  for (const key of ['c1', 'c2', 'b1', 'd1']) {
    const html = await draw(entries, key)
    const entry = entries.find((each) => each.key === key)!
    assert.deepEqual(ids(html, 'detail'), [key])
    assert.deepEqual(ids(html, 'history'), [key])
    assert.ok(html.includes(sensorReading(entry, NOW).value))
    for (const [name, value] of attributeRows(entry, NOW)) assert.ok(html.includes(`>${name}</dt>`) && html.includes(`>${value}</dd>`), name)
  }
  // The next update shows in place, without reopening.
  const moved = await draw(read({ ...MODEL, c2: raw('sensor', 'Lower temperature', '69', { unit_of_measurement: '°F' }) }), 'c2')
  assert.ok(moved.includes('69°F') && !moved.includes('67.5°F'))
})

test('stale, unavailable and removed readings say so and keep the way back', async () => {
  const entries = read(MODEL)
  const stale = await draw(entries, 'c2', true)
  assert.match(stale, /role="status"[^>]*>Last known reading\. It may be out of date\./)
  assert.ok(stale.includes('67.5°F'))

  const lost = await draw(entries, 'a2')
  assert.ok(lost.includes('Unavailable') && lost.includes(NOT_REPORTED))
  assert.doesNotMatch(lost, /\d°|Compared with target/)
  assert.ok((await draw(entries, 'b2')).includes('Unavailable'))

  const gone = await draw(read({ a1: MODEL.a1 }), 'c2')
  assert.match(gone, /This reading is no longer reported\./)
  assert.doesNotMatch(gone, /67\.5|history-/)
  for (const html of [stale, lost, gone]) assert.match(html, /data-testid="climate-back"/)
})

// The component's script as shipped, with runes and the document replaced.
type Escape = { key: string; repeat?: boolean; defaultPrevented?: boolean; target: unknown }

function rig() {
  const script = parse(readFileSync(VIEW, 'utf8'), { filename: 'ClimateDetail.svelte', modern: true }).instance!.content as unknown as { start: number; end: number }
  const text = readFileSync(VIEW, 'utf8').slice(script.start, script.end).replace(/^\s*import .*$/gm, '')
    .replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'0'")
  const code = ts.transpileModule(text, { compilerOptions: { target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext } }).outputText
  const focused: string[] = []
  const inside = {}
  const body = {}
  const nodes: Record<string, { scrollTop: number; focus(): void; contains(node: unknown): boolean }> = {}
  const show = (...names: string[]) => {
    for (const name of Object.keys(nodes)) delete nodes[name]
    for (const name of names) nodes[name] = { scrollTop: 0, focus: () => focused.push(name), contains: (node) => node === inside }
  }
  const document = {
    body,
    querySelector: (selector: string) => nodes[/"(.*)"/.exec(selector)![1]] ?? null,
    getElementById: (id: string) => nodes[id] ?? null,
  }
  const state = Object.assign(() => null, { raw: (value: unknown) => value })
  const view = new Function('$props', '$derived', '$state', 'tick', 'document', 'comfortView', 'groupReadings', 'onMount',
    `${code}\nreturn { open, back, onkeydown, at: () => opened }`)(
    () => ({ entries: [], now: NOW }), (value: unknown) => value, state, () => Promise.resolve(), document, comfortView, groupReadings, () => {},
  ) as { open(key: string): void; back(): void; onkeydown(event: unknown): void; at(): { key: string; top: number } | null }
  const press = (event: Escape) => {
    let taken = false
    view.onkeydown({ repeat: false, defaultPrevented: false, ...event, preventDefault: () => { taken = true } })
    return taken
  }
  return { ...view, press, show, nodes, focused, inside, body, settle: () => new Promise((resolve) => setImmediate(resolve)) }
}

test('a tap opens with focus on Back, and Back returns to the same place and button', async () => {
  const { open, back, at, show, nodes, focused, settle } = rig()
  show('climate-detail', 'open-c2')
  nodes['climate-detail'].scrollTop = 340
  open('c2')
  assert.deepEqual(at(), { key: 'c2', top: 340 })
  show('climate-reading', 'climate-back')
  await settle()
  assert.deepEqual(focused, ['climate-back'])

  back()
  assert.equal(at(), null)
  show('climate-detail', 'open-c2')
  await settle()
  assert.equal(nodes['climate-detail'].scrollTop, 340)
  assert.deepEqual(focused, ['climate-back', 'open-c2'])

  // The reading went away while it was open: focus falls to the sheet's own Back.
  open('c2')
  show('climate-back')
  await settle()
  back()
  show('climate-detail', 'detail-back')
  await settle()
  assert.equal(focused.at(-1), 'detail-back')
  // A second Back does nothing.
  back()
  await settle()
  assert.equal(focused.length, 4)
})

test('Escape steps back once and is left to the shell in the list, in another layer or when held', () => {
  const { open, at, press, show, inside, body } = rig()
  show('climate-detail', 'climate-reading')
  assert.equal(press({ key: 'Escape', target: body }), false, 'nothing open')
  open('a1')
  for (const [name, event] of Object.entries({
    'another key': { key: 'Enter', target: inside },
    held: { key: 'Escape', repeat: true, target: inside },
    taken: { key: 'Escape', defaultPrevented: true, target: inside },
    'another layer': { key: 'Escape', target: {} },
  })) {
    assert.equal(press(event), false, name)
    assert.equal(at()?.key, 'a1', name)
  }
  assert.equal(press({ key: 'Escape', target: inside }), true)
  assert.equal(at(), null)
  assert.equal(press({ key: 'Escape', target: inside }), false, 'the next one closes the sheet')
  open('a1')
  assert.equal(press({ key: 'Escape', target: body }), true)
})
