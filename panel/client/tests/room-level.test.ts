import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import {
  ROOM_VIEW_IDS, actionIdOf, brightnessOfPercent, createLevels, isGranted, isPercent, percentOfBrightness, readLevels,
  type LevelRow,
} from './room-level/levels.ts'

// Offline room level list (OP1317). Every reference, label and state here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const VIEW = 'rooms/kitchen-dining'
const OTHER = 'rooms/primary'

/** The key the binding compiler gives a reference in a view. The reference itself never reaches the client. */
const keyOf = (view: string, reference: string) =>
  `item_${createHash('sha256').update(`${view}/${reference}`).digest('hex').slice(0, 24)}`
const entry = (kind: string, group: string, label: string, state: unknown, attributes: Model = {}) =>
  ({ kind, group, label, state, attributes })
const light = (label: string, state: unknown, brightness?: unknown) => entry('light', 'lights', label, state, { brightness } as Model)
const fan = (label: string, state: unknown, percentage?: unknown) => entry('fan', 'fans', label, state, { percentage } as Model)

const K = {
  island: keyOf(VIEW, 'light.synthetic_island'),
  sink: keyOf(VIEW, 'light.synthetic_sink'),
  ceiling: keyOf(VIEW, 'fan.synthetic_ceiling'),
  vent: keyOf(VIEW, 'fan.synthetic_vent'),
  locked: keyOf(VIEW, 'light.synthetic_locked'),
  dark: keyOf(VIEW, 'light.synthetic_dark'),
  kettle: keyOf(VIEW, 'switch.synthetic_kettle'),
  crossed: keyOf(VIEW, 'light.synthetic_crossed'),
}
const MODEL: Model = {
  [K.island]: light('Island', 'off', 200),
  [K.kettle]: entry('switch', 'switches', 'Kettle', 'on'),
  [K.sink]: light('Sink', 'on', 128),
  [K.ceiling]: fan('Ceiling fan', 'on', 40),
  [K.vent]: fan('Vent', 'off', 75),
  [K.locked]: light('Locked', 'on', 255),
  [K.dark]: light('Dark', 'on', null),
  // A light filed under another group, a key of another shape and a broken entry are not level readings.
  [K.crossed]: entry('light', 'fans', 'Crossed', 'on', { brightness: 10, percentage: 10 }),
  'light.synthetic_named': light('Named', 'on', 10),
  item_short: light('Short', 'on', 10),
  [keyOf(VIEW, 'light.synthetic_broken')]: 'on',
}
const LEVEL_KEYS = [K.island, K.sink, K.ceiling, K.vent, K.locked, K.dark]
/** Everything but the locked light is granted. */
const GRANT = [K.island, K.sink, K.ceiling, K.vent, K.dark, K.kettle, K.crossed].map(actionIdOf)

const snapshot = (requestId: string, epoch: number, model: Model = MODEL, viewId = VIEW, available = true) =>
  ({ type: 'snapshot', requestId, viewId, epoch, seq: 0, available, model, schemaVersion: 1 })
const diff = (seq: number, changes: Model, epoch = 1, removed: string[] = []) => ({ type: 'diff', epoch, seq, changes, removed })

/** A real session on a room view over a mock socket, with one level list. */
function room(capabilities: readonly string[] = GRANT, model: Model = MODEL, viewId = VIEW) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, initialViewId: viewId, newRequestId: () => `r${++next}`, random: () => 1 })
  session.start()
  net.last.open()
  net.last.push(snapshot(viewId === 'home' ? 'r1' : 'r2', 1, model, viewId))
  const levels = createLevels(session, capabilities, viewId)
  const commands = () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command')
  const rows = () => read(levels.view).rows
  const see = (key: string): LevelRow => {
    const row = rows().find((candidate) => candidate.key === key)
    assert.ok(row, `row ${key}`)
    return row
  }
  const shown = (key: string) => [see(key).status, see(key).percent, see(key).note, see(key).canSet]
  /** One whole drag: down at `from`, across `via`, released at `to`. */
  const drag = (key: string, from: number, to: number, via: number[] = []) => {
    levels.begin(key, from)
    for (const percent of via) levels.move(key, percent)
    return levels.commit(key, to)
  }
  return { net, session, levels, commands, rows, see, shown, drag, state: () => read(session.state) }
}

test('every light and fan reading is listed in model order, granted or not, and nothing else is', () => {
  const { rows, shown, commands } = room()
  assert.deepEqual(rows().map((row) => [row.key, row.kind, row.label, row.value]), [
    [K.island, 'light', 'Island', 'Off'],
    [K.sink, 'light', 'Sink', '50%'],
    [K.ceiling, 'fan', 'Ceiling fan', '40%'],
    [K.vent, 'fan', 'Vent', 'Off'],
    [K.locked, 'light', 'Locked', '100%'],
    [K.dark, 'light', 'Dark', 'Unavailable'],
  ])
  // Off reads 0 whatever brightness or speed is retained.
  assert.deepEqual(shown(K.island), ['ready', 0, '', true])
  assert.deepEqual(shown(K.vent), ['ready', 0, '', true])
  assert.deepEqual(shown(K.sink), ['ready', 50, '', true])
  assert.deepEqual(shown(K.ceiling), ['ready', 40, '', true])
  // Not granted: listed with its true reading, and never settable.
  assert.deepEqual(shown(K.locked), ['disabled', 100, 'Not enabled here', false])
  // Granted but on with no brightness: there is no level to show or to step from.
  assert.deepEqual(shown(K.dark), ['unavailable', null, 'Unavailable', false])
  for (const key of LEVEL_KEYS) assert.match(key, /^item_[0-9a-f]{24}$/)
  for (const row of rows()) assert.deepEqual([row.preview, row.target, row.reason], [null, null, null])
  assert.equal(commands().length, 0)
  // No reference and no attribute is carried into what is shown.
  assert.doesNotMatch(JSON.stringify(rows()), /synthetic|brightness|percentage|attributes|group/)
})

test('a level is read only from a valid reading of its own kind, and both conversions are exact', () => {
  const read1 = (item: unknown) => {
    const { rows } = room([], { [K.island]: item } as Model)
    return rows()[0]?.percent
  }
  assert.equal(read1(light('L', 'on', 255)), 100)
  assert.equal(read1(light('L', 'on', 128)), 50)
  assert.equal(read1(light('L', 'on', 1)), 1, 'a lit light never reads 0')
  assert.equal(read1(light('L', 'on', 2)), 1)
  assert.equal(read1(light('L', 'off', 255)), 0)
  assert.equal(read1(light('L', 'off', 'junk')), 0)
  for (const bad of [0, -1, 256, 12.5, '128', null, undefined, NaN, Infinity, 2 ** 53]) {
    assert.equal(read1(light('L', 'on', bad)), null, `brightness ${String(bad)}`)
  }
  assert.equal(read1(fan('F', 'on', 100)), 100)
  assert.equal(read1(fan('F', 'on', 1)), 1)
  assert.equal(read1(fan('F', 'off', 100)), 0)
  for (const bad of [0, -1, 101, 33.3, '50', null, undefined, NaN]) {
    assert.equal(read1(fan('F', 'on', bad)), null, `percentage ${String(bad)}`)
  }
  for (const state of ['unavailable', 'unknown', null, true, 1, 'ON']) {
    assert.equal(read1(light('L', state, 128)), null, `state ${String(state)}`)
    assert.equal(read1(fan('F', state, 50)), null, `state ${String(state)}`)
  }
  // A light is not read from a fan's attribute, nor a fan from a light's.
  assert.equal(read1(entry('light', 'lights', 'L', 'on', { percentage: 50 })), null)
  assert.equal(read1(entry('fan', 'fans', 'F', 'on', { brightness: 128 })), null)
  assert.equal(read1({ kind: 'light', group: 'lights', label: 'L', state: 'on' }), null)
  // Every level asked for comes back as itself once the light reports the brightness it stands for.
  for (let percent = 1; percent <= 100; percent += 1) {
    const raw = brightnessOfPercent(percent)
    assert.ok(Number.isSafeInteger(raw) && raw >= 1 && raw <= 255)
    assert.equal(raw, Math.round((percent * 255) / 100))
    assert.equal(percentOfBrightness(raw), percent)
  }
  for (let raw = 1; raw <= 255; raw += 1) assert.equal(percentOfBrightness(raw), Math.max(1, Math.round((raw * 100) / 255)))
  for (const bad of [-1, 101, 1.5, NaN, Infinity, '5', null, undefined]) assert.equal(isPercent(bad), false)
  assert.ok(isPercent(0) && isPercent(100))
})

test('a drag previews locally, sends one exact absolute level at release and only the model moves the reading', () => {
  const { net, levels, commands, shown, see, state } = room()
  assert.equal(levels.begin(K.sink, 52), true)
  assert.deepEqual([see(K.sink).preview, see(K.sink).percent, see(K.sink).note], [52, 50, 'Release to set 52%'])
  for (const percent of [60, 71, 0, 100, 73]) levels.move(K.sink, percent)
  assert.deepEqual([see(K.sink).preview, see(K.sink).percent, see(K.sink).status], [73, 50, 'ready'])
  levels.move(K.sink, 0)
  assert.equal(see(K.sink).note, 'Release to turn off')
  // Junk positions never move the preview.
  for (const junk of [NaN, -1, 101, 12.5]) levels.move(K.sink, junk)
  assert.equal(see(K.sink).preview, 0)
  assert.equal(commands().length, 0, 'nothing is sent while dragging')
  assert.equal(levels.commit(K.sink, 80), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: `${K.sink}.level`, args: { percent: 80 } }])
  assert.deepEqual(shown(K.sink), ['pending', 50, 'Setting 80%', false])
  assert.deepEqual([see(K.sink).preview, see(K.sink).target], [null, 80])
  assert.deepEqual(state().display, state().model, 'no optimistic overlay')
  // Pending: no drag starts, no key steps, nothing more is sent.
  assert.equal(levels.begin(K.sink, 10), false)
  assert.equal(levels.commit(K.sink, 10), false)
  for (const step of ['increase', 'decrease', 'min', 'max'] as const) assert.equal(levels.step(K.sink, step), false)
  // An acknowledgement is not success.
  net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
  assert.deepEqual(shown(K.sink), ['pending', 50, 'Setting 80%', false])
  net.last.push(diff(1, { [K.sink]: light('Sink', 'on', brightnessOfPercent(80)) }))
  assert.deepEqual(shown(K.sink), ['pending', 80, 'Setting 80%', false])
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.deepEqual(shown(K.sink), ['confirmed', 80, 'Confirmed', true])
  assert.equal(see(K.sink).target, null)
  assert.equal(commands().length, 1)

  // A fan takes any whole level, and its own action. A confirmation ahead of its diff shows nothing early.
  assert.equal(levels.begin(K.ceiling, 40), true)
  assert.equal(levels.commit(K.ceiling, 67), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: `${K.ceiling}.level`, args: { percent: 67 } })
  net.last.push({ type: 'result', requestId: 'r4', status: 'confirmed' })
  assert.deepEqual(shown(K.ceiling), ['ready', 40, '', true])
  net.last.push(diff(2, { [K.ceiling]: fan('Ceiling fan', 'on', 67) }))
  assert.deepEqual(shown(K.ceiling), ['confirmed', 67, 'Confirmed', true])
  // The model moving elsewhere ends the confirmation.
  net.last.push(diff(3, { [K.ceiling]: fan('Ceiling fan', 'on', 66) }))
  assert.deepEqual(shown(K.ceiling), ['ready', 66, '', true])
  // A confirmation with a reading other than the one asked for is never shown as confirmed.
  assert.equal(levels.begin(K.vent, 0), true)
  assert.equal(levels.commit(K.vent, 34), true)
  net.last.push(diff(4, { [K.vent]: fan('Vent', 'on', 33) }))
  net.last.push({ type: 'result', requestId: 'r5', status: 'confirmed' })
  assert.deepEqual(shown(K.vent), ['ready', 33, '', true])
})

test('relative steps wait for the reading after an early confirmation, including across unrelated changes', () => {
  const { net, levels, commands, drag } = room()
  assert.equal(drag(K.ceiling, 40, 67), true)
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.equal(levels.step(K.ceiling, 'increase'), false)
  net.last.push(diff(1, { [K.sink]: light('Sink', 'on', 130) }))
  assert.equal(levels.step(K.ceiling, 'decrease'), false)
  assert.equal(commands().length, 1)
  net.last.push(diff(2, { [K.ceiling]: fan('Ceiling fan', 'on', 67) }))
  assert.equal(levels.step(K.ceiling, 'increase'), true)
  assert.deepEqual(commands()[1].args, { percent: 68 })
})

test('zero turns off, no change sends nothing, and keys step by one or go to either end', () => {
  const { net, levels, commands, shown, drag } = room()
  // Released where it reads: no action, for a tap or after a round trip.
  assert.equal(drag(K.sink, 50, 50), false)
  assert.equal(drag(K.sink, 50, 50, [90, 10]), false)
  assert.equal(drag(K.island, 0, 0), false)
  assert.equal(levels.step(K.island, 'decrease'), false, 'already off')
  assert.equal(levels.step(K.island, 'min'), false)
  assert.equal(commands().length, 0)
  for (const row of [K.sink, K.island]) assert.equal(shown(row)[0], 'ready')
  // A release with no position uses the last preview.
  levels.begin(K.sink, 50)
  levels.move(K.sink, 0)
  assert.equal(levels.commit(K.sink), true)
  assert.deepEqual(commands()[0].args, { percent: 0 })
  assert.deepEqual(shown(K.sink), ['pending', 50, 'Turning off', false])
  net.last.push(diff(1, { [K.sink]: light('Sink', 'off', 128) }))
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.deepEqual(shown(K.sink), ['confirmed', 0, 'Confirmed', true])

  const steps: [string, 'increase' | 'decrease' | 'min' | 'max', number][] = [
    [K.ceiling, 'increase', 41], [K.island, 'increase', 1], [K.vent, 'max', 100],
  ]
  for (const [key, step, percent] of steps) {
    assert.equal(levels.step(key, step), true)
    assert.deepEqual([commands().at(-1)?.actionId, commands().at(-1)?.args], [`${key}.level`, { percent }])
    assert.equal(levels.step(key, step), false, 'one at a time')
  }
  assert.equal(commands().length, 4)
  const other = room()
  assert.equal(other.levels.step(K.ceiling, 'decrease'), true)
  assert.equal(other.levels.step(K.sink, 'min'), true)
  assert.deepEqual(other.commands().map((frame) => frame.args), [{ percent: 39 }, { percent: 0 }])
  // At the top: nothing above 100 is ever asked for.
  const top = room(GRANT, { [K.sink]: light('Sink', 'on', 255) })
  assert.equal(top.levels.step(K.sink, 'increase'), false)
  assert.equal(top.levels.step(K.sink, 'max'), false)
  assert.equal(top.drag(K.sink, 100, 100), false)
  // A release at a position that is not a whole level from 0 to 100 sends nothing.
  for (const junk of [NaN, -1, 101, 49.5, Infinity]) assert.equal(top.drag(K.sink, 100, junk), false, String(junk))
  assert.equal(top.levels.begin(K.sink, NaN), false)
  assert.equal(top.commands().length, 0)
  // A key never competes with a finger on the same row.
  top.levels.begin(K.sink, 60)
  assert.equal(top.levels.step(K.sink, 'decrease'), false)
  assert.equal(top.levels.commit(K.sink, 60), true)
  assert.deepEqual(top.commands().map((frame) => frame.args), [{ percent: 60 }])
})

test('only an exact allowlist entry sends: a reading, a prefix, the power action or another action grants nothing', () => {
  assert.equal(isGranted(K.island, [`${K.island}.level`]), true)
  const lists = [[], [K.island], ['*'], ['item_*.level'], [`${K.island}.set`], [`${K.island}.toggle`], [`${K.sink}.level`], ['light.level'], [`${K.island}.level `]]
  for (const list of lists) {
    assert.equal(isGranted(K.island, list), false, JSON.stringify(list))
    const { levels, commands, shown, drag } = room(list)
    assert.deepEqual(shown(K.island), ['disabled', 0, 'Not enabled here', false])
    assert.equal(levels.begin(K.island, 40), false)
    assert.equal(drag(K.island, 0, 40), false)
    for (const step of ['increase', 'max'] as const) assert.equal(levels.step(K.island, step), false)
    assert.equal(commands().length, 0)
  }
  const { levels, commands, drag } = room()
  // Ungranted, unknown, ineligible and unlisted keys never send, even though some are in the allowlist.
  for (const key of [K.locked, K.dark, K.kettle, K.crossed, 'item_short', 'light.synthetic_named', '__proto__']) {
    assert.equal(drag(key, 10, 40), false, key)
    assert.equal(levels.step(key, 'increase'), false, key)
    assert.equal(levels.step(key, 'min'), false, key)
  }
  assert.equal(commands().length, 0)
})

test('the home view and unnamed views list nothing and send nothing', () => {
  assert.equal(ROOM_VIEW_IDS.length, 12)
  assert.ok(!ROOM_VIEW_IDS.includes('home'))
  for (const viewId of ['home', 'rooms/kitchen', 'rooms', 'rooms/attic']) {
    const { levels, rows, commands, state, drag } = room(LEVEL_KEYS.map(actionIdOf), MODEL, viewId)
    assert.equal(state().viewId, viewId)
    assert.deepEqual(rows(), [], viewId)
    assert.equal(drag(K.island, 0, 50), false)
    assert.equal(levels.step(K.island, 'max'), false)
    assert.equal(commands().length, 0)
  }
  // A list for one room reads nothing from the model of another.
  const { session, state } = room()
  assert.deepEqual(readLevels(state(), OTHER), [])
  const other = createLevels(session, GRANT, OTHER)
  assert.deepEqual(read(other.view).rows, [])
  assert.equal(other.begin(K.island, 50), false)
  assert.equal(other.step(K.island, 'max'), false)
})

test('a failed, unanswered or cut-off command is a fault, and a lost link or upstream is never shown as ready', () => {
  const first = room()
  first.drag(K.island, 0, 30)
  first.net.last.push({ type: 'result', requestId: 'r3', status: 'rejected' })
  assert.deepEqual(first.shown(K.island), ['fault', 0, 'Not accepted', true])
  assert.equal(first.see(K.island).reason, 'rejected')
  assert.equal(first.commands().length, 1, 'nothing is sent again without a release')
  first.drag(K.island, 0, 30)
  mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
  assert.deepEqual(first.shown(K.island), ['fault', 0, 'No confirmation', true])
  assert.equal(first.commands().length, 2)

  const cut = room()
  cut.drag(K.island, 0, 30)
  cut.drag(K.ceiling, 40, 0)
  cut.net.last.drop()
  // Offline: the last readings stay, marked stale, and nothing can be set.
  assert.deepEqual(cut.shown(K.island), ['stale', 0, 'Last known', false])
  assert.deepEqual(cut.shown(K.ceiling), ['stale', 40, 'Last known', false])
  assert.deepEqual(cut.shown(K.locked), ['disabled', 100, 'Not enabled here', false])
  assert.deepEqual(cut.shown(K.dark), ['unavailable', null, 'Unavailable', false])
  assert.equal(cut.drag(K.island, 0, 30), false)
  assert.equal(cut.levels.step(K.island, 'max'), false)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  cut.net.last.open()
  cut.net.last.push(snapshot('r6', 1))
  // Back on a fresh snapshot: both commands this list sent are reported lost, not replayed.
  assert.deepEqual(cut.shown(K.island), ['fault', 0, 'Connection lost', true])
  assert.deepEqual(cut.shown(K.ceiling), ['fault', 40, 'Connection lost', true])
  assert.equal(cut.commands().length, 2)

  const down = room()
  down.net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  for (const key of [K.island, K.sink, K.ceiling]) assert.deepEqual(down.shown(key), ['unavailable', null, 'Unavailable', false])
  assert.equal(down.drag(K.island, 0, 30), false)
  down.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  assert.equal(down.see(K.island).status, 'stale', 'the old epoch is not usable')
  assert.equal(down.drag(K.island, 0, 30), false)
  assert.equal(down.commands().length, 0)
})

test('a drag is refused when the level changed, the row left, the link dropped or the grant was replaced before release', () => {
  const lamp = (state: string, brightness = 128, label = 'Sink') => ({ [K.sink]: light(label, state, brightness) })

  // Unrelated updates do not cancel: another row, this row's label and a retained attribute that reads the same.
  const calm = room()
  calm.levels.begin(K.sink, 50)
  calm.levels.move(K.sink, 20)
  calm.net.last.push(diff(1, { [K.ceiling]: fan('Ceiling fan', 'off', 40) }))
  calm.net.last.push(diff(2, lamp('on', 127, 'Sink lamps')))
  calm.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  assert.equal(calm.see(K.sink).preview, 20)
  assert.equal(calm.levels.commit(K.sink, 25), true)
  assert.deepEqual(calm.commands().map((frame) => [frame.actionId, frame.args]), [[`${K.sink}.level`, { percent: 25 }]])
  // The drag is spent: a second release sends nothing.
  assert.equal(calm.levels.commit(K.sink, 90), false)

  // The level changed, and changed and came back.
  for (const changes of [[lamp('on', 200)], [lamp('on', 200), lamp('on', 128)], [lamp('off'), lamp('on')], [lamp('unavailable'), lamp('on')]]) {
    const { net, levels, commands, see, drag } = room()
    levels.begin(K.sink, 50)
    levels.move(K.sink, 90)
    changes.forEach((change, index) => net.last.push(diff(index + 1, change)))
    assert.deepEqual([see(K.sink).preview, see(K.sink).note], [null, ''], 'the preview is gone at once')
    levels.move(K.sink, 95)
    assert.equal(see(K.sink).preview, null)
    assert.equal(levels.commit(K.sink, 95), false)
    assert.equal(commands().length, 0)
    // The row itself is fine: the next whole drag works.
    assert.equal(drag(K.sink, 10, 95), true)
    assert.deepEqual(commands()[0].args, { percent: 95 })
  }

  // The finger was taken away: a vertical scroll, or the pointer was lost.
  const lost = room()
  lost.levels.begin(K.sink, 70)
  assert.equal(lost.see(K.sink).preview, 70)
  lost.levels.cancel(K.sink)
  assert.deepEqual(lost.shown(K.sink), ['ready', 50, '', true])
  assert.equal(lost.see(K.sink).preview, null)
  assert.equal(lost.levels.commit(K.sink, 70), false)

  // The row left and came back.
  const gone = room()
  gone.levels.begin(K.sink, 70)
  gone.net.last.push(diff(1, {}, 1, [K.sink]))
  gone.net.last.push(diff(2, lamp('on')))
  assert.equal(gone.levels.commit(K.sink, 70), false)

  // Navigation away and back.
  const away = room()
  away.levels.begin(K.sink, 70)
  away.session.setView(OTHER)
  assert.deepEqual(away.rows(), [])
  assert.equal(away.levels.commit(K.sink, 70), false)
  assert.equal(away.levels.begin(K.sink, 70), false)
  away.session.setView(VIEW)
  away.net.last.push(snapshot('r4', 2))
  assert.deepEqual(away.shown(K.sink), ['ready', 50, '', true])
  assert.equal(away.levels.commit(K.sink, 70), false)
  assert.equal(away.commands().length, 0)

  // Offline and back, on the same readings.
  const cut = room()
  cut.levels.begin(K.sink, 70)
  cut.net.last.drop()
  assert.equal(cut.see(K.sink).preview, null)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  cut.net.last.open()
  cut.net.last.push(snapshot('r4', 1))
  assert.deepEqual(cut.shown(K.sink), ['ready', 50, '', true])
  assert.equal(cut.levels.commit(K.sink, 70), false)

  // Upstream lost and recovered under a newer epoch.
  const down = room()
  down.levels.begin(K.sink, 70)
  down.net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  down.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  down.net.last.push(snapshot('r2', 2))
  assert.deepEqual(down.shown(K.sink), ['ready', 50, '', true])
  assert.equal(down.levels.commit(K.sink, 70), false)

  // Another consumer's command on the same action came and went.
  const busy = room()
  busy.levels.begin(K.sink, 70)
  busy.session.command(`${K.sink}.level`, { percent: 5 })
  assert.deepEqual(busy.shown(K.sink), ['pending', 50, 'Working', false])
  busy.net.last.push({ type: 'result', requestId: 'r3', status: 'rejected' })
  assert.equal(busy.see(K.sink).status, 'ready')
  assert.equal(busy.levels.commit(K.sink, 70), false)
  assert.equal(busy.commands().length, 1)

  // A regrant replaces the list: the release lands on one that saw no drag start, and the old one is inert.
  const grant = room()
  grant.levels.begin(K.sink, 70)
  grant.levels.destroy()
  const regranted = createLevels(grant.session, [...GRANT], VIEW)
  assert.equal(regranted.commit(K.sink, 70), false)
  assert.equal(grant.levels.commit(K.sink, 70), false)
  assert.equal(grant.levels.begin(K.sink, 70), false)
  assert.equal(grant.levels.step(K.sink, 'max'), false)
  assert.equal(grant.commands().length, 0)
  assert.equal(regranted.begin(K.sink, 70) && regranted.commit(K.sink, 70), true)
  assert.equal(grant.commands().length, 1)
})

const dir = new URL('./room-level/', import.meta.url)
const sourceOf = (name: string) => readFileSync(new URL(name, dir), 'utf8')
const importsOf = (source: string) => [...source.matchAll(/from '([^']+)'/g)].map((match) => match[1])

test('the component compiles clean, keeps the agreed hooks and props and uses theme roles only', () => {
  const source = sourceOf('Levels.svelte')
  const { warnings, css, js } = compile(source, { filename: 'Levels.svelte', generate: 'client' })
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
  // The two positions the component sets on each slider are the only roles that are its own.
  for (const role of roles) assert.ok(themeRoles.has(role) || role === '--level' || role === '--mark', `${role} is defined`)
  assert.doesNotMatch(css.code, /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|light-dark|color-mix|url\(|@import|@font-face/i)
  assert.doesNotMatch(css.code, /var\([^)]*,|blur|backdrop-filter|transition|animation|@keyframes/)
  assert.match(css.code, /min-height:\s*var\(--tap\)/)
  assert.match(app, /--tap: 64px;/)
  // Sideways is the slider's, up and down stays the page's scroll, and long labels wrap instead of being cut.
  assert.match(css.code, /touch-action:\s*pan-y/)
  assert.match(css.code, /overflow-wrap:\s*anywhere/)
  assert.doesNotMatch(css.code, /text-overflow|touch-action:\s*none/)

  for (const hook of [
    'let { session, capabilities, viewId }: { session: PanelSession; capabilities: readonly string[]; viewId: string } = $props()',
    '{#each rows as row (row.key)}',
    'role="slider"',
    'tabindex="0"',
    'data-testid="level-{row.key}"',
    'data-status={row.status}',
    'aria-valuemin="0"',
    'aria-valuemax="100"',
    'aria-valuenow={row.percent ?? undefined}',
    'aria-disabled={row.canSet ? undefined : true}',
    'event.currentTarget.getBoundingClientRect()',
    'Math.round(((event.clientX - rect.left) * 100) / rect.width)',
    'levels?.begin(row.key, at(event))',
    'levels?.move(row.key, at(event))',
    'levels?.commit(row.key, at(event))',
    'onpointercancel={(event) => drop(row, event)}',
    'onlostpointercapture={(event) => drop(row, event)}',
    "{ ArrowLeft: 'decrease', ArrowRight: 'increase', Home: 'min', End: 'max' }",
    'if (!event.repeat) levels?.step(row.key, step)',
    'createLevels(session, capabilities, viewId)',
  ]) {
    assert.ok(source.includes(hook), `the component keeps ${hook}`)
  }
  assert.equal(source.match(/\$props\(\)/g)?.length, 1)
  // The slider is the one element carrying the locator, and a write happens only at release or on a key.
  assert.equal(source.match(/data-testid="level-\{row\.key\}"/g)?.length, 1)
  assert.equal(source.match(/\.commit\(/g)?.length, 1)
  assert.equal(source.match(/\.step\(/g)?.length, 1)
  assert.match(source, /function up\([^)]*\) \{\n {4}if \(!mine\(row, event\)\) return\n {4}active = null\n {4}levels\?\.commit/)
  const markup = source.slice(source.indexOf('</script>'), source.indexOf('<style>'))
  assert.doesNotMatch(markup, /actionId|capabilit|entity|service|\.level\b|requestId|epoch|attributes|brightness/)
  assert.doesNotMatch(source, /<(?:img|picture|video|canvas|iframe|a|input|select|form|dialog|button)\b|\{@html|style=|bind:|onclick|ontouch|onmouse/)
})

test('the list stays test code with no I/O and no timer of its own, and nothing in src imports it', () => {
  const allowed: Record<string, string[]> = {
    'Levels.svelte': ['../../src/core/commands.ts', './levels.ts'],
    'levels.ts': ['../../src/core/commands.ts', '../../src/core/session.ts', '../../src/core/store.ts'],
    'mount.ts': ['svelte', '../../src/core/commands.ts', './Levels.svelte'],
  }
  assert.deepEqual(readdirSync(dir).sort(), Object.keys(allowed).sort())
  for (const [name, imports] of Object.entries(allowed)) {
    const source = sourceOf(name)
    assert.deepEqual(importsOf(source), imports, name)
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|requestAnimationFrame|queueMicrotask|localStorage|sessionStorage|callService|\blocation\b|import\(|console\.|process\.env|https?:\/\//, name)
  }
  // The session is only ever a type here: the list runs no session code of its own.
  assert.match(sourceOf('levels.ts'), /^import type \{ PanelSession \} from '..\/..\/src\/core\/commands.ts'$/m)
  assert.match(sourceOf('levels.ts'), /^import type \{ FeedbackReason, SessionState \} from '..\/..\/src\/core\/session.ts'$/m)
  assert.match(sourceOf('Levels.svelte'), /^ {2}import type \{ PanelSession \} from '..\/..\/src\/core\/commands.ts'$/m)
  const src = new URL('../src/', import.meta.url)
  const files = readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())
  assert.ok(files.length > 20)
  for (const item of files) {
    const text = readFileSync(new URL(`${item.parentPath}/${item.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|room-level|createLevels/, `${item.name} does not reach into the tests`)
  }
})
