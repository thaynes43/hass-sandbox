import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import { ROOM_VIEW_IDS, actionIdOf, createPower, isGranted, readPower, type PowerRow } from './room-power/power.ts'

// Offline room power list (OP1299). Every reference, label and state here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const VIEW = 'rooms/kitchen-dining'
const OTHER = 'rooms/primary'

/** The key the binding compiler gives a reference in a view. The reference itself never reaches the client. */
const keyOf = (view: string, reference: string) =>
  `item_${createHash('sha256').update(`${view}/${reference}`).digest('hex').slice(0, 24)}`
const entry = (kind: string, group: string, label: string, state: unknown, attributes: Model = {}) =>
  ({ kind, group, label, state, attributes })

const K = {
  island: keyOf(VIEW, 'light.synthetic_island'),
  sink: keyOf(VIEW, 'light.synthetic_sink'),
  kettle: keyOf(VIEW, 'switch.synthetic_kettle'),
  ceiling: keyOf(VIEW, 'fan.synthetic_ceiling'),
  dark: keyOf(VIEW, 'light.synthetic_dark'),
  scene: keyOf(VIEW, 'scene.synthetic_dinner'),
  probe: keyOf(VIEW, 'sensor.synthetic_probe'),
  crossed: keyOf(VIEW, 'light.synthetic_crossed'),
}
const MODEL: Model = {
  [K.island]: entry('light', 'lights', 'Island', 'off', { brightness: null }),
  [K.scene]: entry('scene', 'scenes', 'Dinner', '2026-01-01T00:00:00+00:00'),
  [K.sink]: entry('light', 'lights', 'Sink', 'on', { brightness: 128 }),
  [K.kettle]: entry('switch', 'switches', 'Kettle', 'off'),
  [K.probe]: entry('sensor', 'sensors', 'Probe', '21.5', { unit_of_measurement: '°C' }),
  [K.ceiling]: entry('fan', 'fans', 'Ceiling fan', 'on', { percentage: 50 }),
  [K.dark]: entry('light', 'lights', 'Dark', null),
  // A light filed under another group, a key of another shape and a broken entry are not power readings.
  [K.crossed]: entry('light', 'switches', 'Crossed', 'on'),
  'light.synthetic_named': entry('light', 'lights', 'Named', 'on'),
  item_short: entry('light', 'lights', 'Short', 'on'),
  [keyOf(VIEW, 'light.synthetic_broken')]: 'on',
}
const POWER_KEYS = [K.island, K.sink, K.kettle, K.ceiling, K.dark]
/** Everything but the kettle is granted. */
const GRANT = [K.island, K.sink, K.ceiling, K.dark, K.scene, K.crossed].map(actionIdOf)

const snapshot = (requestId: string, epoch: number, model: Model = MODEL, viewId = VIEW, available = true) =>
  ({ type: 'snapshot', requestId, viewId, epoch, seq: 0, available, model, schemaVersion: 1 })
const diff = (seq: number, changes: Model, epoch = 1, removed: string[] = []) => ({ type: 'diff', epoch, seq, changes, removed })

/** A real session on a room view over a mock socket, with one power list. */
function room(capabilities: readonly string[] = GRANT, model: Model = MODEL, viewId = VIEW) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, initialViewId: viewId, newRequestId: () => `r${++next}`, random: () => 1 })
  session.start()
  net.last.open()
  net.last.push(snapshot(viewId === 'home' ? 'r1' : 'r2', 1, model, viewId))
  const power = createPower(session, capabilities, viewId)
  const commands = () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command')
  const rows = () => read(power.view).rows
  const see = (key: string): PowerRow => {
    const row = rows().find((candidate) => candidate.key === key)
    assert.ok(row, `row ${key}`)
    return row
  }
  const shown = (key: string) => [see(key).status, see(key).on, see(key).note, see(key).canPress]
  return { net, session, power, commands, rows, see, shown, state: () => read(session.state) }
}

test('every light, switch and fan reading is listed in model order, granted or not, and nothing else is', () => {
  const { rows, shown, see, commands } = room()
  assert.deepEqual(rows().map((row) => [row.key, row.kind, row.label]), [
    [K.island, 'light', 'Island'],
    [K.sink, 'light', 'Sink'],
    [K.kettle, 'switch', 'Kettle'],
    [K.ceiling, 'fan', 'Ceiling fan'],
    [K.dark, 'light', 'Dark'],
  ])
  assert.deepEqual(shown(K.island), ['ready', false, '', true])
  assert.deepEqual(shown(K.sink), ['ready', true, '', true])
  assert.deepEqual(shown(K.ceiling), ['ready', true, '', true])
  // Not granted: listed with its true reading, and never pressable.
  assert.deepEqual(shown(K.kettle), ['disabled', false, 'Not enabled here', false])
  // Granted but with no known state: there is no opposite to ask for.
  assert.deepEqual(shown(K.dark), ['unavailable', null, 'Unavailable', false])
  assert.equal(see(K.dark).value, 'Unavailable')
  for (const key of POWER_KEYS) assert.match(key, /^item_[0-9a-f]{24}$/)
  assert.equal(commands().length, 0)
  // No reference and no attribute is carried into what is shown.
  assert.doesNotMatch(JSON.stringify(rows()), /synthetic|brightness|percentage|attributes|group/)
})

test('a press sends one exact command for the opposite state and only the model turns the row', () => {
  const { net, power, commands, shown, state } = room()
  assert.equal(power.press(K.island), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: `${K.island}.set`, args: { on: true } }])
  assert.deepEqual(shown(K.island), ['pending', false, 'Turning on', false])
  assert.deepEqual(state().display, state().model, 'no optimistic overlay')
  for (let i = 0; i < 3; i += 1) assert.equal(power.press(K.island), false)
  net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
  assert.deepEqual(shown(K.island), ['pending', false, 'Turning on', false])
  net.last.push(diff(1, { [K.island]: entry('light', 'lights', 'Island', 'on') }))
  assert.deepEqual(shown(K.island), ['pending', true, 'Turning on', false])
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.deepEqual(shown(K.island), ['confirmed', true, 'Confirmed', true])
  assert.equal(commands().length, 1)
  // The other rows were never touched, and a second light is its own row and action.
  assert.deepEqual(shown(K.sink), ['ready', true, '', true])
  assert.equal(power.press(K.sink), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: `${K.sink}.set`, args: { on: false } })
  assert.deepEqual(shown(K.sink), ['pending', true, 'Turning off', false])
  assert.deepEqual(shown(K.island), ['confirmed', true, 'Confirmed', true])
  // A confirmation ahead of its diff is not shown as on until the model says so.
  net.last.push({ type: 'result', requestId: 'r4', status: 'confirmed' })
  assert.deepEqual(shown(K.sink), ['ready', true, '', true])
  net.last.push(diff(2, { [K.sink]: entry('light', 'lights', 'Sink', 'off') }))
  assert.deepEqual(shown(K.sink), ['confirmed', false, 'Confirmed', true])
  // The model changing back elsewhere ends the confirmation.
  net.last.push(diff(3, { [K.sink]: entry('light', 'lights', 'Sink', 'on') }))
  assert.deepEqual(shown(K.sink), ['ready', true, '', true])
})

test('only an exact allowlist entry sends: a reading, a prefix or another action grants nothing', () => {
  assert.equal(isGranted(K.island, [`${K.island}.set`]), true)
  for (const list of [[], [K.island], ['*'], ['item_*.set'], [`${K.island}.toggle`], [`${K.sink}.set`], ['light.set'], [`${K.island}.set `]]) {
    assert.equal(isGranted(K.island, list), false, JSON.stringify(list))
    const { power, commands, shown } = room(list)
    assert.deepEqual(shown(K.island), ['disabled', false, 'Not enabled here', false])
    for (const source of [undefined, 'pointer', 'space'] as const) {
      if (source) power.hold(K.island, source)
      assert.equal(power.press(K.island, source), false)
    }
    assert.equal(commands().length, 0)
  }
  const { power, commands } = room()
  // Ungranted, unknown, ineligible and unlisted keys never send, even though some are in the allowlist.
  for (const key of [K.kettle, K.dark, K.scene, K.crossed, K.probe, 'item_short', 'light.synthetic_named', '__proto__']) {
    power.hold(key, 'pointer')
    assert.equal(power.press(key, 'pointer'), false, key)
    assert.equal(power.press(key), false, key)
  }
  assert.equal(commands().length, 0)
})

test('the home view and unnamed views list nothing and send nothing', () => {
  assert.equal(ROOM_VIEW_IDS.length, 12)
  assert.ok(!ROOM_VIEW_IDS.includes('home'))
  for (const viewId of ['home', 'rooms/kitchen', 'rooms', 'rooms/attic']) {
    const { power, rows, commands, state } = room(POWER_KEYS.map(actionIdOf), MODEL, viewId)
    assert.equal(state().viewId, viewId)
    assert.deepEqual(rows(), [], viewId)
    assert.equal(power.press(K.island), false)
    assert.equal(commands().length, 0)
  }
  // A list for one room reads nothing from the model of another.
  const { session, state } = room()
  assert.deepEqual(readPower(state(), OTHER), [])
  const other = createPower(session, GRANT, OTHER)
  assert.deepEqual(read(other.view).rows, [])
  assert.equal(other.press(K.island), false)
})

test('a failed, unanswered or cut-off command is a fault, and a lost link or upstream is never shown as ready', () => {
  const first = room()
  first.power.press(K.island)
  first.net.last.push({ type: 'result', requestId: 'r3', status: 'rejected' })
  assert.deepEqual(first.shown(K.island), ['fault', false, 'Not accepted', true])
  assert.equal(first.see(K.island).reason, 'rejected')
  assert.equal(first.commands().length, 1, 'nothing is sent again without a press')
  first.power.press(K.island)
  mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
  assert.deepEqual(first.shown(K.island), ['fault', false, 'No confirmation', true])
  assert.equal(first.commands().length, 2)

  const cut = room()
  cut.power.press(K.island)
  cut.power.press(K.sink)
  cut.net.last.drop()
  // Offline: the last readings stay, marked stale, and nothing can be pressed.
  assert.deepEqual(cut.shown(K.island), ['stale', false, 'Last known', false])
  assert.deepEqual(cut.shown(K.sink), ['stale', true, 'Last known', false])
  assert.deepEqual(cut.shown(K.kettle), ['disabled', false, 'Not enabled here', false])
  assert.deepEqual(cut.shown(K.dark), ['unavailable', null, 'Unavailable', false])
  assert.equal(cut.power.press(K.island), false)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  cut.net.last.open()
  cut.net.last.push(snapshot('r6', 1))
  // Back on a fresh snapshot: both commands this list sent are reported lost, not replayed.
  assert.deepEqual(cut.shown(K.island), ['fault', false, 'Connection lost', true])
  assert.deepEqual(cut.shown(K.sink), ['fault', true, 'Connection lost', true])
  assert.equal(cut.commands().length, 2)

  const down = room()
  down.net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  for (const key of [K.island, K.sink, K.ceiling]) assert.deepEqual(down.shown(key), ['unavailable', null, 'Unavailable', false])
  assert.equal(down.power.press(K.island), false)
  down.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  assert.equal(down.see(K.island).status, 'stale', 'the old epoch is not usable')
  assert.equal(down.power.press(K.island), false)
  assert.equal(down.commands().length, 0)
})

test('readings follow updates: state, label, added and removed rows, with stable keys', () => {
  const { net, rows, shown, see } = room()
  net.last.push(diff(1, { [K.island]: entry('light', 'lights', 'Island lamps', 'on') }))
  assert.deepEqual([see(K.island).label, see(K.island).on, see(K.island).status], ['Island lamps', true, 'ready'])
  net.last.push(diff(2, { [K.dark]: entry('light', 'lights', 'Dark', 'off') }))
  assert.deepEqual(shown(K.dark), ['ready', false, '', true])
  net.last.push(diff(3, { [K.sink]: entry('light', 'lights', 'Sink', 'unavailable') }))
  assert.deepEqual(shown(K.sink), ['unavailable', null, 'Unavailable', false])
  const added = keyOf(VIEW, 'fan.synthetic_added')
  net.last.push(diff(4, { [added]: entry('fan', 'fans', 'Added fan', 'off') }, 1, [K.kettle]))
  assert.deepEqual(rows().map((row) => row.key), [K.island, K.sink, K.ceiling, K.dark, added])
  assert.deepEqual(shown(added), ['disabled', false, 'Not enabled here', false])
})

for (const source of ['pointer', 'space'] as const) {
  test(`a ${source} gesture is refused when the row changed, left, went offline or was regranted before release`, () => {
    const lamp = (state: string, label = 'Island') => ({ [K.island]: entry('light', 'lights', label, state) })

    // Unrelated updates do not cancel: another row, this row's label and its attributes.
    const calm = room()
    calm.power.hold(K.island, source)
    calm.net.last.push(diff(1, { [K.sink]: entry('light', 'lights', 'Sink', 'off') }))
    calm.net.last.push(diff(2, { ...lamp('off', 'Island lamps'), [K.ceiling]: entry('fan', 'fans', 'Ceiling fan', 'off') }))
    calm.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
    assert.equal(calm.power.press(K.island, source), true)
    assert.deepEqual(calm.commands().map((frame) => [frame.actionId, frame.args]), [[`${K.island}.set`, { on: true }]])
    // The gesture is spent: a second release sends nothing.
    assert.equal(calm.power.press(K.island, source), false)

    // The state changed, and changed and came back.
    for (const states of [['on'], ['on', 'off'], ['unavailable', 'off']]) {
      const { net, power, commands, shown } = room()
      power.hold(K.island, source)
      states.forEach((state, index) => net.last.push(diff(index + 1, lamp(state))))
      assert.equal(power.press(K.island, source), false, states.join())
      assert.equal(commands().length, 0)
      // The row itself is fine: the next whole gesture works.
      if (states.at(-1) === 'off') {
        assert.deepEqual(shown(K.island), ['ready', false, '', true])
        power.hold(K.island, source)
        assert.equal(power.press(K.island, source), true)
        assert.deepEqual(commands()[0].args, { on: true })
      }
    }

    // Navigation away and back.
    const away = room()
    away.power.hold(K.island, source)
    away.session.setView(OTHER)
    assert.deepEqual(away.rows(), [])
    assert.equal(away.power.press(K.island, source), false)
    away.power.hold(K.island, source)
    away.session.setView(VIEW)
    away.net.last.push(snapshot('r4', 2))
    assert.deepEqual(away.shown(K.island), ['ready', false, '', true])
    assert.equal(away.power.press(K.island, source), false, 'held across a navigation')
    assert.equal(away.commands().length, 0)

    // Offline and back, on the same readings.
    const cut = room()
    cut.power.hold(K.island, source)
    cut.net.last.drop()
    mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
    cut.net.last.open()
    cut.net.last.push(snapshot('r4', 1))
    assert.deepEqual(cut.shown(K.island), ['ready', false, '', true])
    assert.equal(cut.power.press(K.island, source), false)
    assert.equal(cut.commands().length, 0)

    // Upstream lost and recovered under a newer epoch.
    const down = room()
    down.power.hold(K.island, source)
    down.net.last.push({ type: 'heartbeat', id: 'h1', available: false })
    down.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
    down.net.last.push(snapshot('r2', 2))
    assert.deepEqual(down.shown(K.island), ['ready', false, '', true])
    assert.equal(down.power.press(K.island, source), false)

    // Another consumer's command on the same action came and went.
    const busy = room()
    busy.power.hold(K.island, source)
    busy.session.command(`${K.island}.set`, { on: true })
    busy.net.last.push({ type: 'result', requestId: 'r3', status: 'rejected' })
    assert.equal(busy.see(K.island).status, 'ready')
    assert.equal(busy.power.press(K.island, source), false)
    assert.equal(busy.commands().length, 1)

    // A regrant replaces the list: the release lands on one that saw no gesture start, and the old one is inert.
    const grant = room()
    grant.power.hold(K.island, source)
    grant.power.destroy()
    const regranted = createPower(grant.session, [...GRANT], VIEW)
    assert.equal(regranted.press(K.island, source), false)
    assert.equal(grant.power.press(K.island, source), false)
    assert.equal(grant.power.press(K.island), false)
    // A gesture that started while ungranted or cancelled sends nothing either.
    regranted.hold(K.kettle, source)
    assert.equal(regranted.press(K.kettle, source), false)
    regranted.hold(K.island, source)
    regranted.cancel(K.island, source)
    assert.equal(regranted.press(K.island, source), false)
    assert.equal(grant.commands().length, 0)
    // A gesture of one kind does not stand in for the other, and Enter or assistive activation stands alone.
    regranted.hold(K.island, source)
    assert.equal(regranted.press(K.island, source === 'pointer' ? 'space' : 'pointer'), false)
    assert.equal(regranted.press(K.island), true)
    assert.equal(grant.commands().length, 1)
  })
}

const dir = new URL('./room-power/', import.meta.url)
const sourceOf = (name: string) => readFileSync(new URL(name, dir), 'utf8')
const importsOf = (source: string) => [...source.matchAll(/from '([^']+)'/g)].map((match) => match[1])

test('the component compiles clean, keeps the agreed hooks and props and uses theme roles only', () => {
  const source = sourceOf('Power.svelte')
  const { warnings, css, js } = compile(source, { filename: 'Power.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  assert.ok(js.code.length > 0)
  assert.ok(css?.code)
  const app = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const themeRoles = new Set([...app.matchAll(/^\s*(--[a-z-]+):/gm)].map((match) => match[1]))
  for (const rule of css.code.split('}').filter((part) => part.includes('{'))) {
    assert.match(rule.split('{')[0], /\.svelte-[a-z0-9]+/, `scoped selector: ${rule.split('{')[0].trim()}`)
  }
  const roles = [...css.code.matchAll(/var\((--[a-z-]+)/g)].map((match) => match[1])
  assert.ok(roles.length > 0)
  for (const role of roles) assert.ok(themeRoles.has(role), `${role} is defined by app.css`)
  assert.doesNotMatch(css.code, /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|light-dark|color-mix|url\(|@import|@font-face/i)
  assert.doesNotMatch(css.code, /var\([^)]*,|blur|backdrop-filter|transition|animation|@keyframes/)
  assert.match(css.code, /min-height:\s*var\(--tap\)/)

  for (const hook of [
    'let { session, capabilities, viewId }: { session: PanelSession; capabilities: readonly string[]; viewId: string } = $props()',
    '{#each rows as row (row.key)}',
    'use:heldPress',
    'type="button"',
    'data-testid="power-{row.key}"',
    'data-status={row.status}',
    "data-on={row.on === null ? undefined : row.on ? 'true' : 'false'}",
    'disabled={!row.canPress}',
    "power?.hold(row.key, 'pointer')",
    "power?.hold(row.key, 'space')",
    "power?.press(row.key, 'space')",
    "onclick={(event) => power?.press(row.key, event.detail ? 'pointer' : undefined)}",
    'createPower(session, capabilities, viewId)',
  ]) {
    assert.ok(source.includes(hook), `the component keeps ${hook}`)
  }
  assert.equal(source.match(/\$props\(\)/g)?.length, 1)
  const markup = source.slice(source.indexOf('</script>'), source.indexOf('<style>'))
  assert.doesNotMatch(markup, /actionId|capabilit|entity|service|\.set\b|requestId|epoch|attributes/)
  assert.doesNotMatch(source, /<(?:img|picture|video|canvas|iframe|a|input|select|form|dialog)\b|\{@html|style=|bind:/)
})

test('the list stays test code with no I/O of its own, and nothing in src imports it', () => {
  const allowed: Record<string, string[]> = {
    'Power.svelte': ['../../src/core/commands.ts', '../held-press.ts', './power.ts'],
    'power.ts': ['../../src/core/commands.ts', '../../src/core/session.ts', '../../src/core/store.ts'],
    'mount.ts': ['svelte', '../../src/core/commands.ts', './Power.svelte'],
  }
  assert.deepEqual(readdirSync(dir).sort(), Object.keys(allowed).sort())
  for (const [name, imports] of Object.entries(allowed)) {
    const source = sourceOf(name)
    assert.deepEqual(importsOf(source), imports, name)
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|requestAnimationFrame|localStorage|sessionStorage|callService|\blocation\b|import\(|console\.|process\.env|https?:\/\//, name)
  }
  // The session is only ever a type here: the list runs no session code of its own.
  assert.match(sourceOf('power.ts'), /^import type \{ PanelSession \} from '..\/..\/src\/core\/commands.ts'$/m)
  assert.match(sourceOf('power.ts'), /^import type \{ FeedbackReason, SessionState \} from '..\/..\/src\/core\/session.ts'$/m)
  assert.match(sourceOf('Power.svelte'), /^ {2}import type \{ PanelSession \} from '..\/..\/src\/core\/commands.ts'$/m)
  const src = new URL('../src/', import.meta.url)
  const files = readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())
  assert.ok(files.length > 20)
  for (const item of files) {
    const text = readFileSync(new URL(`${item.parentPath}/${item.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|room-power|createPower/, `${item.name} does not reach into the tests`)
  }
})
