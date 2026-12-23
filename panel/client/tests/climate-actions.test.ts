import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import {
  BUTTONS, CLIMATE_VIEW_ID, MAX_TARGET, MIN_GAP, MIN_TARGET, STEP, ZONES, createClimateActions, formatDegrees, setpointOf, type Zone,
} from './climate-actions/climate-actions.ts'

// Offline thermostat actions (OP1221). Every model and ID here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const heat = (target: number, current = 68): Model => ({ mode: 'heat', current, target })
const cool = (target: number, current = 74): Model => ({ mode: 'cool', current, target })
const auto = (low: number, high: number, current = 71): Model => ({ mode: 'auto', current, low, high })
const off = (current = 66.4): Model => ({ mode: 'off', current })
const MODEL: Model = { zone1: heat(70), zone2: auto(68, 74) }
const GRANTS: readonly string[] = ['zone1.mode', 'zone1.set', 'zone2.mode', 'zone2.set']
const ids = (zone: Zone) => BUTTONS.filter((button) => button.zone === zone).map((button) => button.id)

/** A real session on the home view over a mock socket, with the controls bound to it. */
function rig(model: Model = MODEL, capabilities: readonly string[] = GRANTS, increment: 1 | 0.5 = 1) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, initialViewId: CLIMATE_VIEW_ID, newRequestId: () => `r${++next}`, random: () => 1 })
  /** Opens the newest socket and answers its view request with a snapshot. */
  const sync = (epoch: number, current: Model = model) => {
    if (net.last.sent.length === 0) net.last.open()
    const requestId = net.last.sent.at(-1)?.requestId
    net.last.push({ type: 'snapshot', requestId, viewId: CLIMATE_VIEW_ID, epoch, seq: 0, available: true, model: current, schemaVersion: 1 })
  }
  session.start()
  sync(1)
  const actions = createClimateActions(session, capabilities, increment)
  const commands = () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command')
  return {
    net,
    session,
    actions,
    sync,
    commands,
    press: (id: string) => actions.press(id),
    view: (zone: Zone) => read(actions.view)[zone],
    /** A zone's status, observed mode, note, and the buttons that take a press, without the zone prefix. */
    see: (zone: Zone) => {
      const { status, reading, note, enabled } = read(actions.view)[zone]
      return [status, reading?.mode ?? null, note, enabled.map((id) => id.slice(6)).join(' ')]
    },
    sent: () => commands().map((frame) => [frame.actionId, frame.args]),
    diff: (seq: number, changes: Model, removed: string[] = [], epoch = 1) => net.last.push({ type: 'diff', epoch, seq, changes, removed }),
    result: (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status }),
  }
}

test('twenty buttons on two zones, each sending one exact action with the agreed args only', () => {
  assert.deepEqual([MIN_TARGET, MAX_TARGET, MIN_GAP, STEP], [55, 85, 2, 1])
  assert.deepEqual(ZONES.map(ids), [
    ['zone1-off', 'zone1-heat', 'zone1-cool', 'zone1-auto', 'zone1-down', 'zone1-up', 'zone1-low-down', 'zone1-low-up', 'zone1-high-down', 'zone1-high-up'],
    ['zone2-off', 'zone2-heat', 'zone2-cool', 'zone2-auto', 'zone2-down', 'zone2-up', 'zone2-low-down', 'zone2-low-up', 'zone2-high-down', 'zone2-high-up'],
  ])
  assert.deepEqual([...new Set(BUTTONS.map((button) => button.actionId))], ['zone1.mode', 'zone1.set', 'zone2.mode', 'zone2.set'])
  assert.deepEqual([70, 66.4, 66.449, -3].map(formatDegrees), ['70°', '66.4°', '66.4°', '-3°'])

  const { session, press, view, see, commands, sent, diff, result } = rig()
  // The reported mode takes no press. Heat and cool step one target, auto steps its two ends.
  assert.deepEqual(see(1), ['ready', 'heat', '', 'off cool auto down up'])
  assert.deepEqual(see(2), ['ready', 'auto', '', 'off heat cool low-down low-up high-down high-up'])
  assert.deepEqual([view(1).label, view(2).label], ['Heat', 'Auto'])
  assert.deepEqual([setpointOf(view(1).reading, 'target'), setpointOf(view(1).reading, 'low'), setpointOf(view(2).reading, 'target')], [70, null, null])
  assert.deepEqual([setpointOf(view(2).reading, 'low'), setpointOf(view(2).reading, 'high'), setpointOf(null, 'target')], [68, 74, null])
  for (const id of ['zone1-heat', 'zone1-low-up', 'zone1-high-down', 'zone2-auto', 'zone2-up', 'zone2-down', 'zone3-up', 'up', '']) assert.equal(press(id), false, id)
  assert.deepEqual(commands(), [])

  assert.equal(press('zone1-up'), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r2', epoch: 1, actionId: 'zone1.set', args: { target: 71 } }])
  // Pending at once, nothing shown has changed, and no optimistic overlay is laid.
  assert.deepEqual(see(1), ['pending', 'heat', 'Target up sent', ''])
  assert.deepEqual([view(1).action, setpointOf(view(1).reading, 'target')], ['zone1-up', 70])
  assert.deepEqual(read(session.state).display, read(session.state).model)
  // The whole zone is held while one of its commands is pending: no second step and no mode change over it.
  for (const id of ids(1)) assert.equal(press(id), false, id)
  // The other zone is its own.
  assert.equal(press('zone2-high-down'), true)
  assert.deepEqual(sent()[1], ['zone2.set', { low: 68, high: 73 }])

  // Only the source moves what is shown: the acknowledgement does not.
  result('r2', 'accepted')
  assert.deepEqual([see(1)[0], setpointOf(view(1).reading, 'target')], ['pending', 70])
  diff(1, { zone1: heat(71) })
  result('r2', 'confirmed')
  assert.deepEqual(see(1), ['ready', 'heat', '', 'off cool auto down up'])
  assert.equal(setpointOf(view(1).reading, 'target'), 71)
  assert.deepEqual(see(2), ['pending', 'auto', 'High down sent', ''])
  assert.equal(commands().length, 2)
})

test('each mode is asked for with the mode only, and never the one already reported', () => {
  const { press, see, sent, diff, result } = rig({ zone1: off(), zone2: cool(76) })
  // An off zone has no setpoint to step.
  assert.deepEqual(see(1), ['ready', 'off', '', 'heat cool auto'])
  assert.deepEqual(see(2), ['ready', 'cool', '', 'off heat auto down up'])
  const readings: Record<string, Model> = { heat: heat(70), cool: cool(76), auto: auto(68, 74), off: off() }
  let request = 1
  let seq = 0
  for (const mode of ['heat', 'cool', 'auto', 'off']) {
    assert.equal(press(`zone1-${mode}`), true, mode)
    assert.equal(press(`zone1-${mode}`), false, 'not twice')
    assert.deepEqual(sent().at(-1), ['zone1.mode', { mode }])
    assert.deepEqual(see(1), ['pending', mode === 'heat' ? 'off' : Object.keys(readings)[seq - 1], `${mode[0].toUpperCase()}${mode.slice(1)} sent`, ''])
    diff(++seq, { zone1: readings[mode] })
    result(`r${++request}`, 'confirmed')
    assert.deepEqual(see(1).slice(0, 2), ['ready', mode])
    // Once reported, the mode is no longer offered.
    assert.equal(press(`zone1-${mode}`), false, mode)
  }
  assert.equal(sent().length, 4)
  assert.deepEqual(see(2), ['ready', 'cool', '', 'off heat auto down up'])
})

test('steps stop at 55 and 85 and never close the auto gap below two degrees', () => {
  const low = rig({ zone1: heat(55), zone2: cool(85) })
  assert.deepEqual(low.see(1), ['ready', 'heat', '', 'off cool auto up'])
  assert.deepEqual(low.see(2), ['ready', 'cool', '', 'off heat auto down'])
  assert.equal(low.press('zone1-down'), false)
  assert.equal(low.press('zone2-up'), false)
  assert.equal(low.press('zone1-up'), true)
  assert.equal(low.press('zone2-down'), true)
  assert.deepEqual(low.sent(), [['zone1.set', { target: 56 }], ['zone2.set', { target: 84 }]])

  const edge = rig({ zone1: auto(55, 57), zone2: auto(83, 85) })
  // At the gap, the ends cannot move toward each other. At a limit, an end cannot move past it.
  assert.deepEqual(edge.see(1), ['ready', 'auto', '', 'off heat cool high-up'])
  assert.deepEqual(edge.see(2), ['ready', 'auto', '', 'off heat cool low-down'])
  for (const id of ['zone1-low-down', 'zone1-low-up', 'zone1-high-down', 'zone2-low-up', 'zone2-high-down', 'zone2-high-up']) assert.equal(edge.press(id), false, id)
  assert.equal(edge.press('zone1-high-up'), true)
  assert.equal(edge.press('zone2-low-down'), true)
  assert.deepEqual(edge.sent(), [['zone1.set', { low: 55, high: 58 }], ['zone2.set', { low: 82, high: 85 }]])

  // Each end steps on its own and both are always sent.
  const wide = rig({ zone1: auto(60, 63), zone2: off() })
  assert.deepEqual(wide.see(1), ['ready', 'auto', '', 'off heat cool low-down low-up high-down high-up'])
  assert.equal(wide.press('zone1-low-up'), true)
  wide.diff(1, { zone1: auto(61, 63) })
  wide.result('r2', 'confirmed')
  assert.deepEqual(wide.see(1), ['ready', 'auto', '', 'off heat cool low-down high-up'])
  assert.equal(wide.press('zone1-low-down'), true)
  assert.deepEqual(wide.sent(), [['zone1.set', { low: 61, high: 63 }], ['zone1.set', { low: 60, high: 63 }]])
})

test('a request is worked out from the reading at the press, never from an earlier one', () => {
  const { press, see, sent, diff } = rig()
  diff(1, { zone1: heat(84) })
  assert.equal(press('zone1-up'), true)
  assert.deepEqual(sent(), [['zone1.set', { target: 85 }]])
  // The mode changed elsewhere: the step that fitted the old mode is gone, and the new one's are there.
  diff(2, { zone2: cool(76) })
  assert.deepEqual(see(2), ['ready', 'cool', '', 'off heat auto down up'])
  assert.equal(press('zone2-low-up'), false)
  assert.equal(press('zone2-cool'), false)
  assert.equal(press('zone2-down'), true)
  assert.deepEqual(sent()[1], ['zone2.set', { target: 75 }])
})

test('a command that fails is shown as a fault on its zone and is never sent again', () => {
  for (const ending of ['rejected', 'error', 'timeout'] as const) {
    const { net, press, view, see, commands, sent, diff, result } = rig()
    assert.equal(press('zone1-cool'), true)
    assert.equal(press('zone2-low-up'), true)
    if (ending === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs - 1)
    else result('r2', ending)
    if (ending === 'timeout') {
      result('r3', 'confirmed')
      mock.timers.tick(1)
    }
    assert.deepEqual([view(1).status, view(1).reason, view(1).action], ['fault', ending, 'zone1-cool'], ending)
    // What is reported is unchanged, and the buttons take a press again.
    assert.deepEqual(see(1), ['fault', 'heat', { rejected: 'Not accepted', error: 'Failed', timeout: 'No confirmation' }[ending], 'off cool auto down up'])
    if (ending !== 'timeout') {
      assert.equal(see(2)[0], 'pending', 'the fault is on one zone')
      result('r3', 'confirmed')
    }
    assert.deepEqual([see(2)[0], view(2).reason], ['ready', null])
    // The fault outlives the session's own feedback, and time alone sends nothing.
    net.last.push({ type: 'heartbeat', id: 'h1', available: true })
    mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
    net.last.push({ type: 'heartbeat', id: 'h2', available: true })
    assert.equal(view(1).status, 'fault')
    assert.equal(commands().length, 2, 'no retry')
    // A new measured temperature is the same mode and setpoint. A new setpoint or mode ends the fault.
    diff(1, { zone1: heat(70, 69) })
    assert.equal(view(1).status, 'fault')
    diff(2, { zone1: heat(72, 69) })
    assert.deepEqual([view(1).status, view(1).reason, view(1).action], ['ready', null, null])
    assert.equal(commands().length, 2)
    // A fault also ends when the next press is taken.
    assert.equal(press('zone1-down'), true)
    result('r4', 'rejected')
    assert.equal(view(1).status, 'fault')
    assert.equal(press('zone1-down'), true)
    assert.deepEqual([view(1).status, view(1).action], ['pending', 'zone1-down'])
    assert.deepEqual(sent().slice(2), [['zone1.set', { target: 71 }], ['zone1.set', { target: 71 }]])
  }
})

test('nothing is sent while stale, offline, out of view or denied, and a lost command is a fault', () => {
  const { net, session, sync, press, view, see, commands } = rig()
  assert.equal(press('zone2-heat'), true)
  net.last.drop()
  // The last readings stay up as stale. Nothing takes a press.
  assert.deepEqual(see(1), ['stale', 'heat', 'Last known', ''])
  assert.deepEqual(see(2), ['stale', 'auto', 'Last known', ''])
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  // Connecting again, before the snapshot: still nothing.
  net.last.open()
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  sync(2)
  // Back on a new epoch: the command lost with the link is a fault, and it was not replayed.
  assert.deepEqual([view(2).status, view(2).reason, view(2).action], ['fault', 'disconnected', 'zone2-heat'])
  assert.deepEqual(see(1), ['ready', 'heat', '', 'off cool auto down up'])
  assert.deepEqual(commands().map((frame) => [frame.epoch, frame.actionId]), [[1, 'zone2.mode']])
  // The next press goes out on the new epoch.
  assert.equal(press('zone2-heat'), true)
  assert.deepEqual(commands().map((frame) => [frame.epoch, frame.actionId]), [[1, 'zone2.mode'], [2, 'zone2.mode']])

  // Upstream down: the reading is the last known, the command in flight is a fault, and nothing is taken.
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.deepEqual(see(1), ['stale', 'heat', 'Last known', ''])
  assert.equal(view(2).status, 'stale')
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  // Upstream back is not enough: only a newer snapshot takes a press again.
  net.last.push({ type: 'heartbeat', id: 'h2', available: true })
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  session.setView(CLIMATE_VIEW_ID)
  mock.timers.tick(DEFAULT_TIMINGS.attemptTimeoutMs)
  sync(3)
  assert.deepEqual([view(2).status, view(2).reason], ['fault', 'unavailable'])
  assert.equal(see(1)[0], 'ready')

  // Another view: nothing is shown and nothing is taken, before and after its snapshot.
  const away = rig()
  away.session.setView('rooms')
  for (const zone of ZONES) assert.deepEqual(away.see(zone), ['unavailable', null, '', ''], `zone ${zone}`)
  away.net.last.push({ type: 'snapshot', requestId: away.net.last.sent.at(-1)?.requestId, viewId: 'rooms', epoch: 2, seq: 0, available: true, model: MODEL, schemaVersion: 1 })
  for (const zone of ZONES) assert.equal(away.view(zone).status, 'unavailable')
  for (const button of BUTTONS) assert.equal(away.press(button.id), false, button.id)
  assert.deepEqual(away.commands(), [])

  // A display the gateway refuses is denied whatever it was granted.
  net.last.handlers.onClose(4403)
  for (const zone of ZONES) assert.deepEqual(see(zone), ['denied', null, 'Not enabled here', ''], `zone ${zone}`)
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  assert.equal(commands().length, 2)
  assert.equal(read(session.state).denied, true)

  // Removed controls take no press.
  const gone = rig()
  gone.actions.destroy()
  for (const button of BUTTONS) assert.equal(gone.press(button.id), false, button.id)
  assert.deepEqual(gone.commands(), [])
})

test('a button without an exact grant is never enabled, and each grant covers one kind on one zone', () => {
  const some = rig(MODEL, ['zone1.set', 'zone1.*', 'zone2', 'zone2.mode ', 'zone.mode', 'zone1.Mode', '*'])
  assert.deepEqual(some.see(1), ['ready', 'heat', '', 'down up'])
  assert.deepEqual(some.see(2), ['denied', 'auto', 'Not enabled here', ''])
  for (const id of ['zone1-cool', 'zone1-off', 'zone2-heat', 'zone2-low-up']) assert.equal(some.press(id), false, id)
  assert.equal(some.press('zone1-down'), true)
  assert.deepEqual(some.sent(), [['zone1.set', { target: 69 }]])

  const modes = rig(MODEL, ['zone2.mode'])
  assert.deepEqual(modes.see(1), ['denied', 'heat', 'Not enabled here', ''])
  assert.deepEqual(modes.see(2), ['ready', 'auto', '', 'off heat cool'])
  assert.equal(modes.press('zone2-high-up'), false)
  assert.equal(modes.press('zone2-off'), true)
  assert.deepEqual(modes.sent(), [['zone2.mode', { mode: 'off' }]])

  const none = rig(MODEL, [])
  for (const button of BUTTONS) assert.equal(none.press(button.id), false, button.id)
  assert.deepEqual(none.commands(), [])
})

test('an absent zone is unavailable beside a working one, and an entry out of shape is absent', () => {
  const one = rig({ zone2: cool(76) })
  assert.deepEqual(one.see(1), ['unavailable', null, '', ''])
  assert.equal(one.view(1).label, 'Unavailable')
  assert.deepEqual(one.see(2), ['ready', 'cool', '', 'off heat auto down up'])
  for (const id of ids(1)) assert.equal(one.press(id), false, id)
  assert.equal(one.press('zone2-up'), true)
  // It arrives, and later goes: the controls follow the model both ways.
  one.diff(1, { zone1: off() })
  assert.deepEqual(one.see(1), ['ready', 'off', '', 'heat cool auto'])
  one.diff(2, {}, ['zone1'])
  assert.deepEqual(one.see(1), ['unavailable', null, '', ''])
  assert.deepEqual(one.sent(), [['zone2.set', { target: 77 }]])

  const bad: Model[] = [
    { mode: 'heat', current: 68 },
    { mode: 'heat', target: 70 },
    { mode: 'heat', current: '68', target: 70 },
    { mode: 'heat', current: null, target: 70 },
    heat(54), heat(86), heat(70.5), heat(70, -41), heat(70, 141),
    { ...heat(70), extra: 0 }, { ...off(), extra: 0 }, { ...auto(65, 75), extra: 0 },
    { mode: 'cool', current: 74, target: '76' },
    { mode: 'heat', current: 68, target: 70, low: 68, high: 74 },
    { mode: 'heat', current: 68, target: 70, high: null },
    { mode: 'auto', current: 71, low: 68 },
    { mode: 'auto', current: 71, high: 74 },
    { mode: 'auto', current: 71, low: 68, high: 74, target: 70 },
    auto(70, 71), auto(72, 72), auto(74, 68), auto(54, 60), auto(80, 86), auto(68.5, 74),
    { mode: 'off', current: 66, target: 70 },
    { mode: 'off' },
    { mode: 'dry', current: 68, target: 70 },
    { mode: 'heat_cool', current: 71, low: 68, high: 74 },
    { mode: 'toString', current: 68 },
    { mode: 'Heat', current: 68, target: 70 },
    { current: 68, target: 70 },
  ]
  for (const entry of bad) {
    const { see, press, commands } = rig({ zone1: entry, zone2: 'heat' })
    for (const zone of ZONES) assert.deepEqual(see(zone), ['unavailable', null, '', ''], JSON.stringify(entry))
    for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
    assert.deepEqual(commands(), [])
  }
  // A list is not a zone either.
  assert.equal(rig({ zone1: [heat(70)], zone2: null }).see(1)[0], 'unavailable')

  // A zone that goes out of shape while its command is in flight stays held, then is unavailable.
  const { press, see, diff, result, commands } = rig()
  assert.equal(press('zone1-up'), true)
  diff(1, { zone1: heat(90) })
  assert.deepEqual(see(1), ['pending', null, 'Target up sent', ''])
  result('r2', 'confirmed')
  assert.deepEqual(see(1), ['unavailable', null, '', ''])
  assert.equal(press('zone1-up'), false)
  assert.equal(commands().length, 1)
})

test('a different pending command cannot consume the failure of a local press', () => {
  const { session, press, view, result } = rig()
  assert.equal(press('zone1-up'), true)
  assert.equal(session.command('zone1.mode', { mode: 'off' }), 'r3')
  result('r2', 'rejected')
  assert.equal(view(1).status, 'pending')
  result('r3', 'confirmed')
  assert.equal(view(1).status, 'fault')
  assert.equal(view(1).reason, 'rejected')
  assert.equal(view(1).action, 'zone1-up')
  assert.equal(view(2).status, 'ready')
})

test('a command for the zone that these controls did not send still holds it', () => {
  const { session, press, see, result, sent } = rig()
  assert.equal(session.command('zone1.mode', { mode: 'off' }), 'r2')
  assert.deepEqual(see(1), ['pending', 'heat', 'Working', ''])
  for (const id of ids(1)) assert.equal(press(id), false, id)
  assert.equal(see(2)[0], 'ready')
  // It was not sent here, so its failure is not a fault of these controls.
  result('r2', 'rejected')
  assert.deepEqual(see(1), ['ready', 'heat', '', 'off cool auto down up'])
  assert.equal(sent().length, 1)
})

test('a held button is cancelled when its zone changes under it, even when the change is undone', () => {
  const { net, session, actions, sync, see, sent, diff, result } = rig()
  let seq = 0
  /** A gesture: the button goes down, things happen, and the release presses it. */
  const held = (id: string, during: () => void) => {
    actions.hold(id, 'pointer')
    during()
    return actions.press(id, 'pointer')
  }
  const back = { zone1: heat(70), zone2: auto(68, 74) }
  const cases: Record<string, [string, () => void]> = {
    'target': ['zone1-up', () => diff(++seq, { zone1: heat(71) })],
    'mode': ['zone1-up', () => diff(++seq, { zone1: cool(70) })],
    'target under a mode button': ['zone1-off', () => diff(++seq, { zone1: heat(69) })],
    'one end of the range': ['zone2-low-up', () => diff(++seq, { zone2: auto(68, 75) })],
    'no setpoints': ['zone2-high-down', () => diff(++seq, { zone2: off() })],
    'entry out of shape': ['zone1-up', () => diff(++seq, { zone1: { mode: 'heat', current: 68 } })],
    'entry gone': ['zone1-cool', () => diff(++seq, {}, ['zone1'])],
  }
  for (const [name, [id, change]] of Object.entries(cases)) {
    assert.equal(held(id, () => (change(), diff(++seq, back))), false, name)
    assert.deepEqual([see(1), see(2)], [['ready', 'heat', '', 'off cool auto down up'], ['ready', 'auto', '', 'off heat cool low-down low-up high-down high-up']], name)
  }
  // A command another consumer sent holds the zone and lets it go again.
  assert.equal(held('zone1-up', () => result(session.command('zone1.mode', { mode: 'off' }) ?? '', 'rejected')), false)
  // A second button pressed in the zone while the first is still down.
  actions.hold('zone2-off', 'pointer')
  assert.equal(held('zone2-low-up', () => {}), true)
  result('r3', 'confirmed')
  assert.equal(actions.press('zone2-off', 'pointer'), false)
  // The link lost and found again, with the same readings on the new epoch.
  assert.equal(held('zone1-up', () => {
    net.last.drop()
    mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
    sync(2)
  }), false)
  assert.deepEqual(see(1), ['ready', 'heat', '', 'off cool auto down up'])
  // A button that took no press when it went down stays dead for that gesture.
  const other = session.command('zone1.mode', { mode: 'off' }) ?? ''
  assert.equal(held('zone1-up', () => result(other, 'rejected')), false)
  assert.equal(held('zone1-heat', () => diff(1, { zone1: cool(70) }, [], 2)), false)
  assert.deepEqual(sent(), [['zone1.mode', { mode: 'off' }], ['zone2.set', { low: 69, high: 74 }], ['zone1.mode', { mode: 'off' }]])
})

test('a held button still presses after the measured temperature or the other zone changes', () => {
  const { actions, press, sent, diff, result } = rig()
  actions.hold('zone1-up', 'pointer')
  diff(1, { zone1: heat(70, 69.5) })
  diff(2, { zone2: cool(76) })
  diff(3, { zone2: off() })
  // The other zone is pressed and settles while this one is still down.
  assert.equal(press('zone2-heat'), true)
  result('r2', 'rejected')
  diff(4, { zone1: heat(70, 71) })
  assert.equal(actions.press('zone1-up', 'pointer'), true)
  // The same on a range, where the reading moves and both ends stay.
  result('r3', 'confirmed')
  diff(5, { zone1: auto(66, 72), zone2: auto(68, 74) })
  actions.hold('zone1-high-up', 'pointer')
  actions.hold('zone2-heat', 'pointer')
  diff(6, { zone1: auto(66, 72, 70.2) })
  assert.equal(actions.press('zone1-high-up', 'pointer'), true)
  // Zone 1 going pending is not a change of zone 2.
  assert.equal(actions.press('zone2-heat', 'pointer'), true)
  assert.deepEqual(sent(), [
    ['zone2.mode', { mode: 'heat' }], ['zone1.set', { target: 71 }], ['zone1.set', { low: 66, high: 73 }], ['zone2.mode', { mode: 'heat' }],
  ])
})

test('a cancelled press costs one release: the next press of any kind goes out', () => {
  const { actions, press, see, sent, diff, result } = rig()
  const cancel = (id: string, seq: number) => {
    actions.hold(id, 'pointer')
    diff(seq, { zone1: heat(71) })
    diff(seq + 1, { zone1: heat(70) })
    assert.equal(actions.press(id, 'pointer'), false)
  }
  // A new gesture on the same button: a pointer or a key going down again.
  cancel('zone1-up', 1)
  actions.hold('zone1-up', 'pointer')
  assert.equal(actions.press('zone1-up', 'pointer'), true)
  result('r2', 'confirmed')
  diff(3, { zone1: heat(71) })
  // A press with no gesture before it, as a scripted click is.
  cancel('zone1-down', 4)
  assert.equal(press('zone1-down'), true)
  result('r3', 'confirmed')
  // A gesture that never ended in a press, cancelled or not, is replaced by the next one on that button.
  actions.hold('zone1-cool', 'pointer')
  diff(6, { zone1: heat(72) })
  actions.hold('zone1-cool', 'pointer')
  assert.equal(actions.press('zone1-cool', 'pointer'), true)
  result('r4', 'rejected')
  // A fault is not a reason to refuse, and a button held through nothing presses as before.
  assert.equal(see(1)[0], 'fault')
  actions.hold('zone1-up', 'pointer')
  assert.equal(actions.press('zone1-up', 'pointer'), true)
  assert.deepEqual(sent(), [['zone1.set', { target: 71 }], ['zone1.set', { target: 69 }], ['zone1.mode', { mode: 'cool' }], ['zone1.set', { target: 73 }]])
  // Unknown buttons and controls that were let go hold nothing.
  actions.hold('zone3-up', 'pointer')
  actions.destroy()
  actions.hold('zone2-off', 'pointer')
  assert.equal(actions.press('zone2-off', 'pointer'), false)
})

test('an abandoned pointer cannot consume Space or standalone activation, or survive a new epoch', () => {
  const { actions, diff, sync, sent } = rig()
  const id = 'zone1-up'
  actions.hold(id, 'pointer')
  sync(2)
  assert.equal(actions.press(id, 'pointer'), false)
  actions.hold(id, 'space')
  diff(1, { zone1: heat(71) }, [], 2)
  actions.hold(id, 'pointer')
  assert.equal(actions.press(id, 'space'), false)
  actions.cancel(id, 'pointer')
  assert.equal(actions.press(id, 'pointer'), false)
  actions.hold(id, 'pointer')
  diff(2, { zone1: heat(72) }, [], 2)
  assert.equal(actions.press(id), true)
  assert.equal(actions.press(id, 'pointer'), false)
  assert.deepEqual(sent(), [['zone1.set', { target: 73 }]])
})

test('the component compiles clean on theme roles, keeps the agreed hooks and stays test code', () => {
  const dir = new URL('./climate-actions/', import.meta.url)
  const sources = Object.fromEntries(readdirSync(dir).map((name) => [name, readFileSync(new URL(name, dir), 'utf8')]))
  assert.deepEqual(Object.keys(sources).sort(), ['ClimateActions.svelte', 'climate-actions.ts', 'mount.ts'])
  for (const [name, source] of Object.entries(sources)) {
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setInterval|setTimeout|Date\b|Audio|Storage\b|callService|console\.|https?:\/\/|\{@html|runtime/, name)
  }
  assert.match(sources['mount.ts'], /export function mountClimateActions\(target: Element, props: ClimateActionsProps\): \(\) => Promise<void>/)
  assert.match(sources['climate-actions.ts'], /^import type \{[^}]+\} from '..\/..\/src\/core\/session.ts'$/m)
  assert.match(sources['climate-actions.ts'], /session\.command\(button\.actionId, args\)/)
  assert.equal(sources['climate-actions.ts'].match(/\.command\(/g)?.length, 1, 'one place sends, and it passes no overlay')

  const component = sources['ClimateActions.svelte']
  for (const hook of [
    'data-testid="climate-actions"', 'data-testid="zone{number}-status"', 'data-status={zone.status}', 'data-mode={reading?.mode}',
    'data-testid="zone{number}-current"', 'data-testid="zone{number}-{setpoint.side}"', 'data-testid={id}', 'disabled={!zone.enabled.includes(id)}',
    'hidden={degrees === null}', 'onpointerdown=', 'if (!event.repeat) actions?.hold(id,',
  ]) {
    assert.ok(component.includes(hook), hook)
  }
  assert.equal(component.match(/onclick=/g)?.length, 1, 'one handler, and it only presses the button it is on')
  assert.doesNotMatch(component, /\{#key|\.focus\(/, 'a cancelled gesture replaces no button, so focus stays where it is')
  const { warnings, css } = compile(component, { filename: 'ClimateActions.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  const app = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const roles = [...(css?.code ?? '').matchAll(/var\((--[a-z-]+)\)/g)].map((match) => match[1])
  assert.ok(roles.length > 10)
  for (const role of roles) assert.ok(app.includes(`${role}:`), `${role} is a theme role`)
  assert.doesNotMatch(css?.code ?? '', /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|color-mix|var\([^)]*,|transition|animation/i)

  const src = new URL('../src/', import.meta.url)
  for (const entry of readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|mountClimateActions|createClimateActions/, `${entry.name} does not reach into the tests`)
  }
})

test('a half-degree adapter preserves reported targets and the two-degree auto gap', () => {
  const model = { zone1: heat(67.5, 68.2), zone2: auto(65.5, 67.5) }
  const { press, sent, view, diff } = rig(model, GRANTS, 0.5)
  assert.deepEqual(view(1).reading, model.zone1)
  assert.equal(press('zone1-up'), true)
  assert.equal(press('zone2-low-up'), false)
  assert.equal(press('zone2-high-down'), false)
  assert.equal(press('zone2-low-down'), true)
  assert.deepEqual(sent(), [['zone1.set', { target: 68 }], ['zone2.set', { low: 65, high: 67.5 }]])
  diff(1, { zone1: heat(67.25), zone2: auto(60, 79.25) })
  assert.equal(view(1).reading, null)
  assert.equal(view(2).reading, null)
  const legacy = rig(model)
  assert.equal(legacy.press('zone1-up'), false)
  assert.deepEqual(legacy.sent(), [])
})
