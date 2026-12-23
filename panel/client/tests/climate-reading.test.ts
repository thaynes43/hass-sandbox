import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import type { Component } from 'svelte'
import { compile, parse } from 'svelte/compiler'
import { render } from 'svelte/server'
import ts from 'typescript'
import { NOT_REPORTED, comfortView, groupReadings, sensorReading, sensorSections } from '../src/core/comfort-view.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { readView, type AttributeValue, type Entry } from '../src/core/view-model.ts'

// The climate detail's nested readings. The markup is rendered on the server with a reading already open, and the
// component's own handlers run against a stand-in document. Real touch, focus and scrolling need a browser.
// Every label and number is made up.
const VIEW = new URL('../src/views/ClimateDetail.svelte', import.meta.url)
const OPENED = 'let opened: { key: string; top: number } | null = $state.raw(null)'
const NOW = Date.parse('2031-01-06T12:00:00Z')

registerHooks({
  load(url, context, next) {
    const { pathname, searchParams } = new URL(url)
    if (pathname.endsWith('/shell/controls.ts')) {
      return { format: 'module', shortCircuit: true, source: "import { writable } from 'svelte/store'; export const controls = writable()" }
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    // The existing controls need the browser runtime. A stand-in shows where they are mounted, as in a controls build.
    let source = pathname.endsWith('/History.svelte') ? '<script>let { entry } = $props()</script><i data-testid="history-{entry.key}"></i>'
      : pathname.endsWith('/DeviceActions.svelte') && !searchParams.has('real')
      ? '<script>let { entry, held } = $props()</script><i data-testid="controls-{entry.key}" data-held={!!held}></i>'
      : readFileSync(fileURLToPath(url.replace(/\?.*$/, '')), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
    // SSR never runs onMount. Omit its browser-only import and choose the initial read state.
    if (pathname.endsWith('/ClimateDetail.svelte')) {
      source = source.replace("import { connectClimate } from '../core/climate-connection.ts'", '')
      if (searchParams.has('modes')) {
        const zones = [
          { key: 'a1', members: [], range: null, modes: { mode: 'heat', choices: ['off', 'heat', 'auto'], targets: [70, null, null] } },
          { key: 'a2', members: [], range: null, modes: { mode: 'off', choices: ['off', 'heat_cool'], targets: [null, null, null] } },
        ]
        source = source.replace('zones: [], ready: false', `zones: ${JSON.stringify(zones)}, ready: true`)
          .replace('$state.raw<ReturnType<typeof connectClimate>>()', '$state.raw({ allowed: () => true, press() {} })')
      } else if (searchParams.has('opening')) {
        source = source.replace('zones: [], ready: false', `zones: ${searchParams.get('opening')}, ready: false, placing: ${searchParams.get('opening') === '[]'}`)
          .replace('$state.raw<ReturnType<typeof connectClimate>>()', '$state.raw({ allowed: entry => entry.key === "a1", press() {} })')
      } else if (!searchParams.has('readonly')) {
        source = source.replace('zones: [], ready: false', `zones: [], ready: true, ${searchParams.get('waiting') ?? ''}`)
          .replace('$state.raw<ReturnType<typeof connectClimate>>()', '$state.raw({ allowed: () => true })')
      }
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
const read = (model: Record<string, unknown>): readonly Entry[] => readView('home', model).byGroup.climate ?? []

const MODEL = {
  a1: raw('climate', 'Made-up lower', 'heat', { current_temperature: 67.5, temperature: 70, hvac_action: 'heating', current_humidity: 41 }),
  a2: raw('climate', 'Made-up upper', 'unavailable'),
  b1: raw('binary_sensor', 'Den motion', 'on', { device_class: 'occupancy' }),
  b2: raw('binary_sensor', 'Loft motion', null, { device_class: 'motion' }),
  c1: raw('sensor', 'Lower humidity', '41', { unit_of_measurement: '%', device_class: 'humidity' }),
  c2: raw('sensor', 'Lower temperature', '67.5', { unit_of_measurement: '°F', device_class: 'temperature' }),
  d1: raw('sensor', 'Remote battery', '80', { unit_of_measurement: '%', device_class: 'battery' }),
}

async function draw(entries: readonly Entry[], opened?: string, stale?: boolean, readonly = false): Promise<string> {
  const query = '?' + new URLSearchParams({ ...(opened ? { opened } : {}), ...(readonly ? { readonly: '1' } : {}) })
  const module = await import(`${VIEW.href}${query}`) as { default: Component<{ entries: readonly Entry[]; now: number; stale?: boolean }> }
  return render(module.default, { props: { entries, now: NOW, stale } }).body.replace(/<!--.*?-->/g, '')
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
  assert.deepEqual(ids(html, 'controls'), ['a1'], 'only a thermostat that can be read keeps its controls')
  assert.match(html, /aria-label="Details for Made-up lower"/)
  assert.deepEqual([...html.matchAll(/<h2[^>]*>([^<]*)<\/h2>/g)].map(([, title]) => title),
    ['Made-up lower', 'Made-up upper', 'Temperature', 'Humidity', 'Occupancy and motion', 'Other readings'])
  for (const text of ['67.5°', '70°', 'Heating', '41%', '67.5°F', 'Occupied', '80%']) assert.ok(html.includes(text), text)
  assert.doesNotMatch(html, /Compared with target|Battery|climate-back/)
  assert.match(await draw([]), /This is no longer reported\./)
})

test('before a successful read or while stale the climate list keeps readings without buttons to change them', async () => {
  for (const html of [await draw(read(MODEL), undefined, false, true), await draw(read(MODEL), undefined, true)]) {
    assert.deepEqual(ids(html, 'controls'), [])
    assert.deepEqual(ids(html, 'open').sort(), Object.keys(MODEL))
    assert.ok(html.includes('67.5°'))
  }
})

test('the controls build shows each floor’s own choices, with only the reported mode selected', async () => {
  const module = await import(`${VIEW.href}?modes=1`) as { default: Component<{ entries: readonly Entry[]; now: number; stale?: boolean }> }
  const drawModes = (entries: readonly Entry[], stale = false) => render(module.default, { props: { entries, now: NOW, stale } }).body
  const both = read({ a1: MODEL.a1, a2: raw('climate', 'Made-up upper', 'off') })
  const html = drawModes(both)
  assert.deepEqual(ids(html, 'climate-mode'), ['off', 'heat', 'auto', 'off', 'heat_cool'])
  assert.match(html, /aria-label="Made-up lower mode"/)
  assert.match(html, /aria-label="Made-up upper mode"/)
  assert.equal(html.match(/aria-pressed="true"/g)?.length, 2)
  assert.match(html, /data-testid="climate-mode-heat"[^>]*aria-pressed="true"[^>]*disabled/)
  assert.match(html, /data-testid="climate-mode-heat_cool"[^>]*aria-pressed="false"[^>]*>Heat\/Cool/)
  const changed = read({ a1: raw('climate', 'Made-up lower', 'heat', { temperature: 69 }), a2: MODEL.a2 })
  assert.deepEqual(ids(drawModes(changed), 'climate-mode'), [])
  assert.deepEqual(ids(drawModes(both, true), 'climate-mode'), [])
})

test('a display with grants opens on its keys, grey, and nothing is drawn that will move', async () => {
  const open = async (zones: string) => {
    const module = await import(`${VIEW.href}?opening=${encodeURIComponent(zones)}`) as { default: Component<{ entries: readonly Entry[]; now: number }> }
    return render(module.default, { props: { entries: read({ ...MODEL, a2: raw('climate', 'Made-up upper', 'cool', { temperature: 72 }) }), now: NOW } }).body
  }
  for (const [zones, choices] of [
    ['[]', ['off', 'heat', 'cool', 'heat_cool']],
    [JSON.stringify([{ key: 'a1', members: ['b1', 'c2'], range: null, modes: { mode: 'heat', choices: ['off', 'heat'], targets: [70, null, null] } }]), ['off', 'heat']],
  ] as const) {
    const html = await open(zones)
    assert.deepEqual(ids(html, 'climate-mode'), choices, 'and only for the thermostat with a grant')
    assert.equal(html.match(/data-testid="climate-mode-[^>]* disabled/g)?.length, choices.length)
    assert.deepEqual([...html.matchAll(/data-testid="controls-([^"]+)" data-held="?(\w+)/g)].map(([, ...seen]) => seen), [['a1', 'true']])
    // Its mode is on the pressed key, not in the line of readings as well.
    assert.equal(html.match(/>Mode</g)?.length, 1)
    // The first time nobody knows yet where a sensor belongs.
    assert.equal(ids(html, 'open').length, zones === '[]' ? 2 : Object.keys(MODEL).length)
    assert.equal(html.includes('climate-section'), zones !== '[]')
  }
})

test('a thermostat that has not reported its change yet says so in one place', async () => {
  const lines = async (state: string) => {
    const module = await import(`${VIEW.href}?waiting=${encodeURIComponent(state)}`) as { default: Component<{ entries: readonly Entry[]; now: number; stale?: boolean }> }
    const entries = read({ ...MODEL, a2: raw('climate', 'Made-up upper', 'cool', { temperature: 72 }) })
    const draw = (stale: boolean) => render(module.default, { props: { entries, now: NOW, stale } }).body
    assert.doesNotMatch(draw(true), /Waiting for thermostat|confirmed yet/, 'held readings of a lost link say only that')
    return [...draw(false).matchAll(/<p[^>]*role="status"[^>]*>([^<]*)/g)].map(([, line]) => line)
  }
  // The same words for an answer that never came and for a change that Home Assistant would not take.
  const LATE = 'Not confirmed yet. That can take a few minutes.'
  assert.deepEqual(await lines('pending: "a1"'), ['Waiting for thermostat…'])
  assert.deepEqual(await lines('adjusting: { a1: "asked" }'), ['Waiting for thermostat…'])
  assert.deepEqual(await lines('late: { a1: "asked" }'), [LATE])
  assert.deepEqual(await lines('late: { a1: "asked", a2: "asked" }'), [LATE, LATE])
  // A new press says that it waits. What the last one did not bring is then old news.
  assert.deepEqual(await lines('adjusting: { a1: "again" }, late: { a1: "asked" }'), ['Waiting for thermostat…'])
  assert.deepEqual(await lines('adjusting: {}, late: {}'), [])
})

test('the half-degree keys leave a missing answer to the line of the sheet, and always show a refusal', async () => {
  const { controls } = await import('../src/shell/controls.ts')
  const { default: DeviceActions } = await import(`${new URL('DeviceActions.svelte', VIEW).href}?real`) as { default: Component<{ entry: Entry; held?: boolean }> }
  const [thermostat] = read(MODEL)
  const speaker: Entry = { ...thermostat, key: 'm1', kind: 'media_player', group: 'music', state: 'playing' }
  const said = (entry: Entry, note: string, pending = false) => {
    const buttons = ['Lower', 'Raise'].map((label, i) => ({ id: `key-${i}`, label, enabled: !pending, pending: pending && i === 1, note: i ? note : '', invoke() {} }))
    ;(controls as unknown as { set(value: unknown): void }).set({ adjustments: () => buttons })
    const html = render(DeviceActions, { props: { entry, held: false } }).body
    assert.equal(html.match(/<button/g)?.length, 2)
    return /role="status"[^>]*>([^<]*)/.exec(html)?.[1]
  }
  // The desk keeps its note for five seconds. The value may have come by then, and the line of the sheet has gone.
  for (const note of ['Not confirmed', 'No confirmation']) {
    assert.equal(said(thermostat, note), undefined)
    assert.equal(said(speaker, note), note)
  }
  for (const note of ['Change refused', 'Connection lost']) for (const entry of [thermostat, speaker]) assert.equal(said(entry, note), note)
  assert.equal(said(thermostat, '', true), undefined, 'the sheet says that it waits')
  assert.equal(said(speaker, '', true), 'Updating…')
})

test('an open thermostat or sensor shows its own live values, every attribute and a way back', async () => {
  const entries = read(MODEL)
  const zone = await draw(entries, 'a1')
  assert.deepEqual(ids(zone, 'detail'), ['a1'])
  assert.deepEqual(ids(zone, 'controls'), ['a1'])
  for (const text of ['Back to climate', 'Heating', '41%', 'Compared with target', '2.5° below target']) assert.ok(zone.includes(text), text)
  assert.deepEqual(ids(zone, 'history'), ['a1'])
  assert.doesNotMatch(zone, /Last known|Den motion|Made-up upper/)

  for (const key of ['c1', 'c2', 'b1', 'd1']) {
    const html = await draw(entries, key)
    const entry = entries.find((each) => each.key === key)!
    assert.deepEqual(ids(html, 'detail'), [key])
    assert.deepEqual(ids(html, 'controls'), [])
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
