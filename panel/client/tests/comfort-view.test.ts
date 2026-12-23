import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import postcss from 'postcss'
import { parse } from 'svelte/compiler'
import { NOT_REPORTED, comfortView, type Zone } from '../src/core/comfort-view.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { describe, readView, type AttributeValue, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { assertFactCard, factCard, facts } from './fact-card-source.ts'
import { hasThemeRole } from './theme-source.ts'

// Every key, label, state and number below is made up for the test. Nothing here is household data.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
const client = join(import.meta.dirname, '..')
const VIEW = 'src/views/ClimateDetail.svelte'
const DETAIL = 'src/views/Detail.svelte'

function item(key: string, kind: string, state: string | null, attributes: Record<string, AttributeValue> = {}, label = `Sample ${key}`): Entry {
  return { key, label, group: 'climate', kind, state, attributes }
}

function zoneOf(state: string | null, attributes: Record<string, AttributeValue> = {}): Zone {
  const { zones, others } = comfortView([item('z01', 'climate', state, attributes)], NOW)
  assert.equal(others.length, 0)
  assert.equal(zones.length, 1)
  return zones[0]
}

/** Every word the detail shows for a zone, as one text. */
function shown(zone: Zone): string {
  return [zone.mode, ...zone.temps.flat(), ...zone.status.flat(), ...zone.rows.flat()].join(' | ')
}

test('two zones keep their order and show current and target apart from mode, activity and humidity', () => {
  const entries = [
    item('z01', 'climate', 'heat', { current_temperature: 68.44, temperature: 70, hvac_action: 'idle', current_humidity: 41.6 }),
    item('z02', 'climate', 'cool', { current_temperature: '74', temperature: '72.5', hvac_action: 'cooling', humidity: 50 }),
  ]
  const { zones, others } = comfortView(entries, NOW)
  assert.deepEqual(others, [])
  assert.deepEqual(zones.map((zone) => zone.entry), entries)
  assert.deepEqual(zones[0].temps, [['Current', '68.4°'], ['Target', '70°']])
  // The mode says heat while the equipment is idle. Both are shown, each under its own name.
  assert.deepEqual(zones[0].status, [['Mode', 'Heat'], ['Activity', 'Idle'], ['Current humidity', '42%']])
  assert.deepEqual(zones[1].temps, [['Current', '74°'], ['Target', '72.5°']])
  assert.deepEqual(zones[1].status, [['Mode', 'Cool'], ['Activity', 'Cooling'], ['Humidity', '50%']])
  for (const zone of zones) {
    assert.equal(zone.live, true)
    assert.equal(zone.tone, 'on')
    assert.deepEqual(zone.rows, [])
  }
})

test('the order in which attributes arrive never changes which one is current and which is the target', () => {
  // The gateway sends them by the alphabet, with the current temperature before the target.
  const sent = { current_temperature: 68.4, hvac_action: 'heating', temperature: 70 }
  const turned = Object.fromEntries(Object.entries(sent).reverse())
  for (const zone of [zoneOf('heat', sent), zoneOf('heat', turned)]) {
    assert.deepEqual(zone.temps, [['Current', '68.4°'], ['Target', '70°']])
    assert.equal(zone.gap, '1.6° below target')
    assert.deepEqual(zone.status, [['Mode', 'Heat'], ['Activity', 'Heating']])
  }
})

test('a value that was not sent is said to be not reported, never idle, off or a number', () => {
  const bare = zoneOf('heat')
  assert.deepEqual(bare.temps, [['Current', null], ['Target', null]])
  assert.deepEqual(bare.status, [['Mode', 'Heat'], ['Activity', NOT_REPORTED]])
  assert.doesNotMatch(shown(bare), /idle|off|\d/i)

  const noTarget = zoneOf('heat_cool', { current_temperature: 66 })
  assert.deepEqual(noTarget.temps, [['Current', '66°'], ['Target', null]])
  assert.equal(noTarget.mode, 'Heat cool')

  const noCurrent = zoneOf('heat', { temperature: 69, hvac_action: '' })
  assert.deepEqual(noCurrent.temps, [['Current', null], ['Target', '69°']])
  assert.deepEqual(noCurrent.status[1], ['Activity', NOT_REPORTED])

  // A text that is not a number is never set large and stays a row in its own words.
  const odd = zoneOf('heat', { current_temperature: 'n/a', temperature: '' })
  assert.deepEqual(odd.temps, [['Current', null], ['Target', null]])
  assert.deepEqual(odd.rows, [['Temperature', ''], ['Current temperature', 'n/a']])
})

test('off and active zones differ by reported mode, and the activity is never inferred from it', () => {
  const off = zoneOf('off', { current_temperature: 68 })
  assert.equal(off.mode, 'Off')
  assert.equal(off.tone, 'idle')
  assert.equal(off.live, true)
  assert.deepEqual(off.temps, [['Current', '68°'], ['Target', null]])
  assert.deepEqual(off.status, [['Mode', 'Off'], ['Activity', NOT_REPORTED]])

  const active = zoneOf('heat', { current_temperature: 66, temperature: 70, hvac_action: 'heating' })
  assert.equal(active.tone, 'on')
  assert.deepEqual(active.status, [['Mode', 'Heat'], ['Activity', 'Heating']])

  // An off mode with a running action is shown as sent, not smoothed into one word.
  assert.deepEqual(zoneOf('off', { hvac_action: 'heating' }).status, [['Mode', 'Off'], ['Activity', 'Heating']])
})

test('a state that cannot be read sets no temperature large and keeps what was sent as rows', () => {
  const sent = { current_temperature: 68, temperature: 70, hvac_action: 'heating', current_humidity: 40 }
  for (const [state, word] of [[null, 'Unavailable'], ['unavailable', 'Unavailable'], ['unknown', 'Unknown'], ['', NOT_REPORTED], [' _ ', NOT_REPORTED]] as const) {
    const zone = zoneOf(state, sent)
    assert.equal(zone.live, false, String(state))
    assert.equal(zone.tone, 'na')
    assert.equal(zone.mode, word)
    assert.deepEqual(zone.temps, [['Current', null], ['Target', null]])
    assert.deepEqual(zone.status, [['Mode', word], ['Activity', 'Heating'], ['Current humidity', '40%']])
    assert.deepEqual(zone.rows, [['Temperature', '70°'], ['Current temperature', '68°']])
    assert.deepEqual(zoneOf(state).status, [['Mode', word], ['Activity', NOT_REPORTED]])
    assert.doesNotMatch(shown(zoneOf(state)), /\b(?:off|idle|ok|clear)\b/i)
  }
})

test('a fault or a mode this client has never seen is shown in its own words', () => {
  const fault = zoneOf('heat', { current_temperature: 61, temperature: 70, hvac_action: 'made_up_fault' })
  assert.deepEqual(fault.status, [['Mode', 'Heat'], ['Activity', 'Made up fault']])
  assert.equal(fault.tone, 'on')
  const strange = zoneOf('made_up_mode', { temperature: 70 })
  assert.equal(strange.mode, 'Made up mode')
  assert.equal(strange.tone, 'on')
  assert.equal(strange.live, true)
})

test('temperatures carry a degree sign and no scale, and a sent unit stays its own row', () => {
  for (const unit of ['°F', '°C', 'K', undefined]) {
    const zone = zoneOf('heat', { current_temperature: 20.55, temperature: -3, ...(unit ? { unit_of_measurement: unit } : {}) })
    assert.deepEqual(zone.temps, [['Current', '20.6°'], ['Target', '-3°']])
    assert.deepEqual(zone.rows, unit ? [['Unit', unit]] : [])
  }
})

test('more than two zones, long labels and every attribute sent are all kept', () => {
  const long = 'Made-up zone with a very long name '.repeat(3).trim()
  const all = {
    unit_of_measurement: '°', temperature: 70, current_temperature: 68, current_humidity: 40, humidity: 45, brightness: 128,
    percentage: 30, current_position: 10, media_title: 'Made-up title', media_artist: 'Made-up artist', volume_level: 0.5,
    message: 'Made-up message', start_time: 'soon', end_time: 'later', remaining: '0:05:00', finishes_at: 'later',
    duration: '0:10:00', device_class: 'made_up', hvac_action: 'fan',
  }
  const entries = Array.from({ length: 5 }, (_, index) => item(`z0${index + 1}`, 'climate', index % 2 ? 'cool' : 'heat', all, `${long} ${index + 1}`))
  const { zones } = comfortView(entries, NOW)
  assert.equal(zones.length, 5)
  zones.forEach((zone, index) => {
    assert.equal(zone.entry.label, `${long} ${index + 1}`)
    const generic = attributeRows(zone.entry, NOW)
    assert.equal(generic.length, Object.keys(all).length)
    // Two attributes are set large and one is the Activity row. Every other generic row is there word for word.
    assert.equal(zone.status.length + zone.rows.length, generic.length - 2 + 1)
    assert.deepEqual(zone.status.slice(1), [['Activity', 'Fan'], ['Current humidity', '40%'], ['Humidity', '45%']])
    for (const row of zone.rows) assert.ok(generic.some(([name, value]) => name === row[0] && value === row[1]), row[0])
    const names = [...zone.status, ...zone.rows].map(([name]) => name)
    assert.equal(new Set(names).size, names.length)
  })
})

test('sensors and other kinds beside the thermostats are kept once each, in order, with their generic reading', () => {
  const entries = [
    item('a01', 'sensor', '41', { unit_of_measurement: '%', device_class: 'humidity' }),
    item('a02', 'climate', 'heat', { current_temperature: 67, temperature: 69 }),
    item('a03', 'binary_sensor', null),
    item('a04', 'made_up_kind', 'made_up'),
    item('a05', 'climate', 'unknown'),
    item('a06', 'sensor', 'unavailable'),
  ]
  const frozen = structuredClone(entries)
  const { zones, others } = comfortView(entries, NOW)
  assert.deepEqual(zones.map((zone) => zone.entry.key), ['a02', 'a05'])
  assert.deepEqual(others, [entries[0], entries[2], entries[3], entries[5]])
  assert.deepEqual([...zones.map((zone) => zone.entry.key), ...others.map((entry) => entry.key)].sort(), entries.map((entry) => entry.key))
  assert.deepEqual(entries, frozen)
  assert.equal(describe(others[0], NOW).value, '41%')
  assert.equal(describe(others[1], NOW).value, 'Unavailable')
})

test('a thermostat is picked by its kind alone, never by key, label, group or position', () => {
  const decoys = [
    { ...item('thermostat_01', 'sensor', '70', {}, 'Thermostat climate zone'), group: 'climate' },
    { ...item('q01', 'climate', 'heat', { temperature: 70 }, 'Made-up sensor'), group: 'sensors' },
  ]
  const { zones, others } = comfortView(decoys, NOW)
  assert.deepEqual(zones.map((zone) => zone.entry.key), ['q01'])
  assert.deepEqual(others.map((entry) => entry.key), ['thermostat_01'])
})

test('a group of sensors alone, or of nothing, has no zones and loses nothing', () => {
  const sensors = [item('s01', 'sensor', '40', { unit_of_measurement: '%' }), item('s02', 'sensor', 'unknown'), item('s03', 'input_text', '')]
  assert.deepEqual(comfortView(sensors, NOW), { zones: [], others: sensors })
  assert.deepEqual(comfortView([], NOW), { zones: [], others: [] })
})

test('mixed updates through the view model change only the zones and sensors they name', () => {
  const raw = (kind: string, state: string | null, attributes: Record<string, AttributeValue> = {}) =>
    ({ label: `Sample ${kind}`, group: 'climate', kind, state, attributes })
  const cache: EntryCache = new WeakMap()
  const model: Record<string, unknown> = {
    m01: raw('climate', 'heat', { current_temperature: 66, temperature: 70, hvac_action: 'heating', future_field: 1 }),
    m02: raw('climate', 'cool', { current_temperature: 75, temperature: 73, hvac_action: 'cooling' }),
    m03: raw('climate', 'off', { current_temperature: 68 }),
    m04: raw('sensor', '40', { unit_of_measurement: '%' }),
  }
  const read = (next: Record<string, unknown>) => comfortView(readView('home', next, cache).byGroup.climate ?? [], NOW)
  const before = read(model)
  assert.deepEqual(before.zones.map((zone) => zone.temps[1][1]), ['70°', '73°', null])
  // A field outside the contract is not read, shown or relied on.
  assert.doesNotMatch(shown(before.zones[0]), /future/i)

  // One diff: the first zone reaches its target, the second drops out, the third turns on, a sensor moves and one is added.
  const after = read({
    ...model,
    m01: raw('climate', 'heat', { current_temperature: 70, temperature: 70, hvac_action: 'idle' }),
    m02: raw('climate', 'unavailable'),
    m03: raw('climate', 'heat', { current_temperature: 68, temperature: 71 }),
    m04: raw('sensor', '43', { unit_of_measurement: '%' }),
    m05: raw('sensor', '12'),
  })
  assert.deepEqual(after.zones.map((zone) => zone.entry.key), ['m01', 'm02', 'm03'])
  assert.deepEqual(after.zones[0].status, [['Mode', 'Heat'], ['Activity', 'Idle']])
  assert.deepEqual(after.zones[0].temps, [['Current', '70°'], ['Target', '70°']])
  assert.equal(after.zones[1].live, false)
  assert.deepEqual(after.zones[1].temps, [['Current', null], ['Target', null]])
  assert.deepEqual(after.zones[1].status, [['Mode', 'Unavailable'], ['Activity', NOT_REPORTED]])
  assert.deepEqual(after.zones[2].temps, [['Current', '68°'], ['Target', '71°']])
  assert.deepEqual(after.zones[2].status, [['Mode', 'Heat'], ['Activity', NOT_REPORTED]])
  assert.deepEqual(after.others.map((entry) => describe(entry, NOW).value), ['43%', '12'])

  // A later diff that names one key leaves the other zones reading what they did.
  const later = read({ ...model, m03: raw('climate', 'off', {}) })
  assert.deepEqual(later.zones.slice(0, 2), before.zones.slice(0, 2))
  assert.strictEqual(later.zones[0].entry, before.zones[0].entry)
  assert.deepEqual(later.zones[2].temps, [['Current', null], ['Target', null]])
  // The group emptied: nothing is left to show and nothing is made up.
  assert.deepEqual(read({}), { zones: [], others: [] })
})

test('a heat and cool pair with no single target is one Target range, in any order and any mode', () => {
  const pair = zoneOf('heat_cool', { target_temp_high: '72.5', hvac_action: 'idle', current_temperature: 68, target_temp_low: 66.04 })
  assert.deepEqual(pair.temps, [['Current', '68°'], ['Target', '66° – 72.5°']])
  assert.deepEqual(pair.status, [['Mode', 'Heat cool'], ['Activity', 'Idle']])
  assert.deepEqual(pair.rows, [])
  assert.equal(pair.tone, 'on')
  // The pair is read from what was sent, never from the mode's name. Nothing is put in order or corrected.
  for (const mode of ['heat', 'cool', 'off', 'auto', 'made_up_mode']) {
    assert.deepEqual(zoneOf(mode, { target_temp_low: -3, target_temp_high: -5 }).temps, [['Current', null], ['Target', '-3° – -5°']], mode)
  }
})

test('a single target is shown as before, and a pair sent beside it stays as rows', () => {
  for (const mode of ['heat', 'cool', 'heat_cool']) {
    const zone = zoneOf(mode, { temperature: 70, target_temp_low: 66, target_temp_high: 'made_up', current_temperature: 69 })
    assert.deepEqual(zone.temps, [['Current', '69°'], ['Target', '70°']], mode)
    assert.deepEqual(zone.rows, [['Heat target', '66°'], ['Cool target', 'made_up']])
  }
  // A single target that is not a number gives way to the pair and stays a row.
  const odd = zoneOf('heat_cool', { temperature: 'n/a', target_temp_low: 66, target_temp_high: 72 })
  assert.deepEqual(odd.temps, [['Current', null], ['Target', '66° – 72°']])
  assert.deepEqual(odd.rows, [['Temperature', 'n/a']])
})

test('half a pair names the target it has and says the other is not reported', () => {
  assert.deepEqual(zoneOf('heat_cool', { target_temp_low: 66 }).temps, [['Current', null], ['Heat target', '66°'], ['Cool target', null]])
  const high = zoneOf('heat_cool', { current_temperature: 70, target_temp_low: 'error', target_temp_high: 72 })
  assert.deepEqual(high.temps, [['Current', '70°'], ['Heat target', null], ['Cool target', '72°']])
  assert.deepEqual(high.rows, [['Heat target', 'error']])
  // Neither is a number: the target is not reported and each stays a row in its own words.
  const none = zoneOf('heat_cool', { target_temp_low: '', target_temp_high: 'error°' })
  assert.deepEqual(none.temps, [['Current', null], ['Target', null]])
  assert.deepEqual(none.rows, [['Heat target', ''], ['Cool target', 'error°']])
})

test('nothing but a number is ever set large, and every attribute sent is still shown once', () => {
  const names = ['current_temperature', 'temperature', 'target_temp_low', 'target_temp_high']
  for (const value of ['error°', 'error', '°', ' ', 'NaN', 'Infinity', '1e999', Infinity, NaN, 1e21, true]) {
    const sent = Object.fromEntries(names.map((name) => [name, value]))
    const zone = zoneOf('heat_cool', sent)
    assert.deepEqual(zone.temps, [['Current', null], ['Target', null]], String(value))
    assert.deepEqual(zone.rows, attributeRows(zone.entry, NOW))
    // One good number among them is the only thing set large.
    for (const name of names) {
      const mixed = zoneOf('heat_cool', { ...sent, [name]: 71 })
      const large = mixed.temps.flatMap(([, text]) => text ?? [])
      assert.deepEqual(large, ['71°'], `${name} ${String(value)}`)
      assert.equal(mixed.rows.length, names.length - 1)
    }
  }
  for (const state of [null, 'unavailable', 'unknown', '']) {
    const zone = zoneOf(state, { target_temp_low: 66, target_temp_high: 72 })
    assert.deepEqual(zone.temps, [['Current', null], ['Target', null]])
    assert.deepEqual(zone.rows, [['Heat target', '66°'], ['Cool target', '72°']])
  }
})

// The component itself, read as source. Nothing is rendered and no browser runs.

type Node = { type?: string; name?: string; [key: string]: unknown }

function walk(node: unknown, visit: (node: Node) => void): void {
  if (!node || typeof node !== 'object') return
  if (Array.isArray(node)) return node.forEach((each) => walk(each, visit))
  const item = node as Node
  if (typeof item.type === 'string') visit(item)
  for (const [key, value] of Object.entries(item)) if (key !== 'loc' && key !== 'metadata') walk(value, visit)
}

const source = readFileSync(join(client, VIEW), 'utf8')
const ast = parse(source, { filename: VIEW, modern: true })

test('comfort readings stay independent of optional device controls, timers and network', () => {
  const elements = new Set<string>()
  const attributes = new Set<string>()
  const forbidden = new Set([
    'OnDirective', 'BindDirective', 'UseDirective', 'HtmlTag', 'SvelteElement', 'SvelteComponent',
    'StyleDirective', 'SpreadAttribute',
  ])
  for (const [file, text, fragment, expectedComponents] of [
    [VIEW, source, ast.fragment, ['ClimateModes', 'ClimateRange', 'DeviceActions', 'FactCard', 'Facts', 'History', 'Icon']],
    ['FactCard.svelte', factCard, parse(factCard, { filename: 'FactCard.svelte', modern: true }).fragment, ['Facts']],
    ['Facts.svelte', facts, parse(facts, { filename: 'Facts.svelte', modern: true }).fragment, []],
  ] as const) {
    const components: string[] = []
    walk(fragment, (node) => {
      if (node.type === 'RegularElement') {
        elements.add(String(node.name))
        for (const attribute of node.attributes as Node[]) {
          if (attribute.type === 'Attribute') attributes.add(String(attribute.name))
        }
      }
      if (node.type === 'Component') components.push(String(node.name))
      assert.ok(!forbidden.has(node.type ?? ''), `${file}: ${node.type}`)
    })
    assert.deepEqual(components.sort(), expectedComponents, file)
    // The arrow on the Back button is drawn by the shell's icon component. Nothing else of the shell is used.
    const script = text.slice(0, text.indexOf('</script>')).replace("import Icon from '../shell/Icon.svelte'", '')
    assert.doesNotMatch(script, /shell\/|runtime|fetch|WebSocket|setTimeout|setInterval|Date\.now|callService|\$effect/, file)
    assert.equal(script.match(/\$state/g)?.length ?? 0, file === VIEW ? 3 : 0, file)
    assert.doesNotMatch(text, /°[FC]|fahrenheit|celsius/i, file)
  }
  assert.deepEqual([...elements].sort(), ['article', 'button', 'dd', 'div', 'dl', 'dt', 'h2', 'p', 'section', 'span'])
  assert.deepEqual([...attributes].sort(), ['aria-label', 'class', 'data-testid', 'data-tone', 'onclick', 'role', 'type'])
  assert.match(source, /<div class="comfort" data-testid="climate-detail">/)
  assert.ok(source.includes("{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !stale}"))
  // Every key needs the grant: the range and the modes come from `thermostatKeys`, and the half degrees ask for it here.
  assert.ok(source.includes('{@const allowed = climate && link?.allowed(entry)}'))
  assert.ok(source.includes('thermostatKeys(entry, climate, allowed)'))
  assert.ok(source.includes('{:else if allowed}'))
  assert.ok(source.includes('<DeviceActions {entry} held={!climate.ready} />'))
  assert.equal(source.match(/\{enabled\}/g)?.length, 2)
  assert.ok(source.includes('{@const enabled = climate.ready && '))
  // Once in the list and once on its own. The two are never mounted together.
  assert.equal(source.match(/<article class="card fact" data-testid="detail-\{zone\.entry\.key\}"[^>]*>\s*(?:<div class="climate-head">\s*)?<h2>\{zone\.entry\.label\}<\/h2>/g)?.length, 2)
  assertFactCard(source, /<FactCard entry=\{sensor\} \{now\} reading=\{sensorReading\(sensor, now\)\} \/>/)
  assert.match(source, /import Facts from '\.\/Facts\.svelte'/)
  assert.ok(source.includes("<Facts rows={zone.gap ? [['Compared with target', zone.gap], ...zone.rows] : zone.rows} />"))
  assert.match(source, /let \{ entries, now, stale \}: \{ entries: readonly Entry\[\]; now: number; stale\?: boolean \} = \$props\(\)/)
})

test('the scoped style uses only role tokens every palette defines', () => {
  const style = postcss.parse(ast.css?.content.styles ?? '')
  let declarations = 0
  style.walkDecls((declaration) => {
    declarations += 1
    assert.doesNotMatch(declaration.value, /#|rgb|hsl|light-dark|\b(?:white|black|red|green|blue|gray|grey)\b/i, declaration.prop)
    for (const [, token] of declaration.value.matchAll(/var\((--[\w-]+)\)/g)) {
      assert.ok(hasThemeRole(token), token)
    }
  })
  assert.ok(declarations > 0)
  assert.ok([...style.toString().matchAll(/color:\s*([^;]+)/g)].every(([, value]) => value.trim().startsWith('var(--')))
})

test('mounted from the production detail, the view holds the Home and idle guardrails', async () => {
  const { inspectPanel } = await import(new URL('./panel-guardrails.mjs', import.meta.url).href)
  const files = new Map<string, string>([['index.html', readFileSync(join(client, 'index.html'), 'utf8')]])
  for (const entry of readdirSync(join(client, 'src'), { recursive: true, withFileTypes: true })) {
    if (!entry.isFile() || !/\.(svelte|[cm]?[jt]sx?|css)$/.test(entry.name)) continue
    const file = join(entry.parentPath, entry.name).slice(client.length + 1).replaceAll('\\', '/')
    files.set(file, readFileSync(join(client, file), 'utf8'))
  }
  const { violations, coverage } = inspectPanel(files)
  assert.deepEqual(violations, [])
  const detail = files.get(DETAIL) ?? ''
  assert.ok(detail.includes('<ClimateDetail {entries} now={$now} stale={!!bannerText($live)} />'))
  const without = detail.replace("void import('./ClimateDetail.svelte')", 'void Promise.resolve()')
  assert.equal(coverage.homeTemplatesInspected, inspectPanel(new Map(files).set(DETAIL, without)).coverage.homeTemplatesInspected + 3)
})
