import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS, type SessionState } from '../src/core/session.ts'
import { writable } from '../src/core/store.ts'
import {
  ACTION_IDS,
  CONTROL_KINDS,
  INITIAL_MEMORY,
  ROOM_VIEW_ID,
  controlView,
  createRoomControl,
  isEnabled,
  observe,
  readControl,
  type ControlKind,
  type ControlSession,
  type ControlView,
  type RoomControl,
} from './controls/room-control.ts'
import { ALL_CAPABILITIES, SYNTHETIC_MODEL, SyntheticGateway } from './controls/synthetic.ts'
import { MockNet, flush, read } from './helpers.ts'

// Offline room controls (OP1178). Every model, ID and label here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const TOGGLES: readonly ControlKind[] = ['lamp', 'switch', 'fan']

function roomSnapshot(requestId: string, epoch: number, model: Model = SYNTHETIC_MODEL, available = true) {
  return { type: 'snapshot', requestId, viewId: ROOM_VIEW_ID, epoch, seq: 0, available, model, schemaVersion: 1 }
}

/** A real session on the room view over a mock socket, with one control of each kind. */
function room(model: Model = SYNTHETIC_MODEL, capabilities: readonly string[] = ALL_CAPABILITIES) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({
    connect: net.connect,
    initialViewId: ROOM_VIEW_ID,
    newRequestId: () => `r${++next}`,
    random: () => 1,
  })
  session.start()
  net.last.open()
  net.last.push(roomSnapshot('r2', 1, model))
  const controls = Object.fromEntries(
    CONTROL_KINDS.map((kind) => [kind, createRoomControl(session, kind, { capabilities })]),
  ) as Record<ControlKind, RoomControl>
  const commands = () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command')
  const see = (kind: ControlKind): ControlView => read(controls[kind].view)
  return { net, session, controls, commands, see, state: () => read(session.state) }
}

function shown(view: ControlView): [string, string, string, boolean] {
  return [view.status, view.value, view.note, view.canPress]
}

test('a light, switch and fan each send one typed command and wait for the model before reading on', () => {
  for (const kind of TOGGLES) {
    const { net, controls, commands, see, state } = room()
    assert.deepEqual(shown(see(kind)), ['ready', 'Off', '', true], kind)

    assert.equal(controls[kind].press(), true, kind)
    // Pending at once, and the reading is still the authoritative one.
    assert.deepEqual(shown(see(kind)), ['pending', 'Off', 'Turning on', false], kind)
    assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: ACTION_IDS[kind], args: { on: true } }])
    // No optimistic overlay is laid over the model.
    assert.deepEqual(state().display, state().model)

    // An acknowledgement changes nothing: still pending, still off.
    net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
    assert.deepEqual(shown(see(kind)), ['pending', 'Off', 'Turning on', false], kind)
    assert.equal(see(kind).on, false)

    // The device reports the change, then the gateway confirms the command.
    net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: { [kind]: { on: true } }, removed: [] })
    assert.deepEqual(shown(see(kind)), ['pending', 'On', 'Turning on', false], kind)
    net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
    assert.deepEqual(shown(see(kind)), ['confirmed', 'On', 'Confirmed', true], kind)
    assert.equal(see(kind).on, true)
    assert.equal(commands().length, 1)

    // The next press asks for the opposite of what the model says.
    assert.equal(controls[kind].press(), true)
    assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: ACTION_IDS[kind], args: { on: false } })
    assert.deepEqual(shown(see(kind)), ['pending', 'On', 'Turning off', false], kind)
    // The other controls were never touched.
    for (const other of CONTROL_KINDS) if (other !== kind) assert.equal(see(other).status, 'ready', `${kind} ${other}`)
  }
})

test('a scene is activated with empty arguments and is never shown activated on an acknowledgement', () => {
  const { net, controls, commands, see } = room()
  assert.deepEqual(shown(see('scene')), ['ready', 'Ready', '', true])
  assert.equal(see('scene').on, null)

  assert.equal(controls.scene.press(), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'scene.activate', args: {} }])
  assert.deepEqual(shown(see('scene')), ['pending', 'Ready', 'Activating', false])

  net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
  assert.deepEqual(shown(see('scene')), ['pending', 'Ready', 'Activating', false])

  // Acknowledged and then silent: it ends as a fault, never as activated.
  mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
  assert.deepEqual(shown(see('scene')), ['fault', 'Ready', 'No confirmation', true])
  assert.equal(see('scene').reason, 'timeout')
  assert.equal(commands().length, 1, 'nothing is sent again without a press')

  // Only a confirmed result reads as activated.
  assert.equal(controls.scene.press(), true)
  net.last.push({ type: 'result', requestId: 'r4', status: 'accepted' })
  assert.equal(see('scene').status, 'pending')
  net.last.push({ type: 'result', requestId: 'r4', status: 'confirmed' })
  assert.deepEqual(shown(see('scene')), ['confirmed', 'Ready', 'Activated', true])
  assert.equal(commands().length, 2)
})

test('a pending control takes no second press and the session is not asked twice', () => {
  for (const kind of CONTROL_KINDS) {
    const { net, session, controls, commands, see } = room()
    assert.equal(controls[kind].press(), true)
    for (let i = 0; i < 5; i += 1) assert.equal(controls[kind].press(), false, kind)
    net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
    for (let i = 0; i < 5; i += 1) assert.equal(controls[kind].press(), false, kind)
    assert.equal(see(kind).status, 'pending')
    assert.equal(commands().length, 1, kind)
    // A second control for the same action is busy with it too, and says it did not send it.
    const twin = createRoomControl(session, kind, { capabilities: ALL_CAPABILITIES })
    assert.equal(read(twin.view).status, 'pending')
    assert.equal(read(twin.view).note, 'Working')
    assert.equal(twin.press(), false)
    assert.equal(commands().length, 1)
    twin.destroy()
  }
})

test('a rejection, an error and a timeout each end as their own fault and nothing is retried', () => {
  const cases: [end: 'rejected' | 'error' | 'timeout', note: string][] = [
    ['rejected', 'Not accepted'],
    ['error', 'Failed'],
    ['timeout', 'No confirmation'],
  ]
  for (const kind of CONTROL_KINDS) {
    for (const [end, note] of cases) {
      const { net, controls, commands, see, state } = room()
      const before = see(kind).value
      controls[kind].press()
      if (end === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
      else net.last.push({ type: 'result', requestId: 'r3', status: end })
      assert.deepEqual(shown(see(kind)), ['fault', before, note, true], `${kind} ${end}`)
      assert.equal(see(kind).reason, end)
      // The fault stays after the session's own feedback clears, and no time passing sends anything.
      net.last.push({ type: 'heartbeat', id: 'h1', available: true })
      mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
      assert.equal(state().feedback, null)
      assert.equal(see(kind).status, 'fault', `${kind} ${end}`)
      assert.equal(commands().length, 1, `${kind} ${end}`)
      // A late confirmation of the failed command is dropped by the session and changes nothing.
      net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
      assert.equal(see(kind).status, 'fault')
      // A new press is a new command and clears the fault.
      assert.equal(controls[kind].press(), true)
      assert.equal(see(kind).status, 'pending')
      assert.equal(commands().length, 2)
      assert.equal(commands()[1].requestId, 'r4')
    }
  }
})

test('a confirmation the model does not bear out is not shown as confirmed', () => {
  for (const kind of TOGGLES) {
    const { net, controls, see } = room()
    controls[kind].press()
    net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
    // The gateway confirmed, but the model still reads off: only the model is shown.
    assert.deepEqual(shown(see(kind)), ['ready', 'Off', '', true], kind)
    // The result and its matching diff can arrive in either order.
    net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: { [kind]: { on: true } }, removed: [] })
    assert.deepEqual(shown(see(kind)), ['confirmed', 'On', 'Confirmed', true], kind)
  }
  // An unrelated later diff cannot resurrect confirmation.
  {
    const { net, controls, see } = room()
    controls.lamp.press()
    net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
    net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: { fan: { on: true } }, removed: [] })
    net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: { lamp: { on: true } }, removed: [] })
    assert.equal(see('lamp').status, 'ready')
  }
  // A confirmed reading that is then changed elsewhere stops reading confirmed.
  const { net, controls, see } = room()
  controls.fan.press()
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: { fan: { on: true } }, removed: [] })
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.equal(see('fan').status, 'confirmed')
  net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: { fan: { on: false } }, removed: [] })
  assert.deepEqual(shown(see('fan')), ['ready', 'Off', '', true])
})

test('a lost link ends every command in flight as a fault, shows stale and replays nothing', () => {
  const { net, controls, commands, see, state } = room()
  for (const kind of CONTROL_KINDS) assert.equal(controls[kind].press(), true)
  assert.equal(commands().length, 4)
  net.last.push({ type: 'result', requestId: 'r6', status: 'accepted' })

  net.last.drop()
  assert.equal(state().stale, true)
  // The session reports only the first command; every control still knows its own ended.
  assert.equal(state().feedback?.actionId, 'lamp.set')
  for (const kind of CONTROL_KINDS) {
    assert.deepEqual(shown(see(kind)).slice(0, 1).concat(see(kind).note), ['stale', 'Last known'], kind)
    assert.equal(see(kind).canPress, false)
    assert.equal(controls[kind].press(), false, kind)
  }
  assert.deepEqual(see('lamp').value, 'Off')

  // Reconnected: still not usable until the room's snapshot lands.
  mock.timers.tick(DEFAULT_TIMINGS.backoffCapMs)
  net.last.open()
  for (const kind of CONTROL_KINDS) assert.equal(controls[kind].press(), false, kind)
  const viewRequest = net.last.sent.at(-1) as { requestId: string }
  net.last.push(roomSnapshot(viewRequest.requestId, 2))
  for (const kind of CONTROL_KINDS) {
    assert.equal(see(kind).status, 'fault', kind)
    assert.equal(see(kind).reason, 'disconnected', kind)
    assert.equal(see(kind).note, 'Connection lost')
    assert.equal(see(kind).canPress, true)
  }
  // The new connection carried a hello and a view request and no command.
  assert.deepEqual(net.last.sent.map((frame) => frame.type), ['hello', 'view'])
  assert.equal(commands().length, 4)
})

test('liveness loss and a resync disable the controls without a command in flight', () => {
  const { net, controls, commands, see } = room()
  // A sequence gap makes the session ask for the view again: stale until that snapshot.
  net.last.push({ type: 'diff', epoch: 1, seq: 5, changes: { lamp: { on: true } }, removed: [] })
  for (const kind of CONTROL_KINDS) {
    assert.deepEqual(shown(see(kind)), ['stale', kind === 'scene' ? 'Ready' : 'Off', 'Last known', false], kind)
    assert.equal(controls[kind].press(), false)
  }
  net.last.push(roomSnapshot('r3', 2, { ...SYNTHETIC_MODEL, lamp: { on: true } }))
  assert.deepEqual(shown(see('lamp')), ['ready', 'On', '', true])

  // No frame for the liveness window: the link is treated as lost.
  mock.timers.tick(DEFAULT_TIMINGS.livenessTimeoutMs)
  for (const kind of CONTROL_KINDS) {
    assert.equal(see(kind).status, 'stale', kind)
    assert.equal(controls[kind].press(), false)
  }
  assert.equal(commands().length, 0)
})

test('upstream going down ends commands as faults and keeps the controls unavailable until a new snapshot', () => {
  const { net, controls, commands, see } = room()
  controls.switch.press()
  controls.scene.press()
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  for (const kind of CONTROL_KINDS) {
    assert.deepEqual(shown(see(kind)), ['unavailable', 'Unavailable', 'Unavailable', false], kind)
    assert.equal(see(kind).on, null)
    assert.equal(controls[kind].press(), false)
  }
  // Upstream is back, but the old epoch is not one to send on.
  net.last.push({ type: 'heartbeat', id: 'h2', available: true })
  for (const kind of CONTROL_KINDS) {
    assert.equal(see(kind).status, 'stale', kind)
    assert.equal(controls[kind].press(), false)
  }
  net.last.push(roomSnapshot('r2', 2))
  assert.equal(see('switch').status, 'fault')
  assert.equal(see('switch').reason, 'unavailable')
  assert.equal(see('scene').status, 'fault')
  assert.equal(see('scene').note, 'Not confirmed')
  assert.equal(see('lamp').status, 'ready')
  assert.equal(see('fan').status, 'ready')
  assert.equal(commands().length, 2)

  // A snapshot taken while upstream is down is unavailable from the start.
  const down = room()
  down.net.last.push({ type: 'view', viewId: 'x' })
  const cold = new MockNet()
  const session = new PanelSession({ connect: cold.connect, initialViewId: ROOM_VIEW_ID, newRequestId: () => 'q' })
  session.start()
  cold.last.open()
  cold.last.push(roomSnapshot('q', 1, SYNTHETIC_MODEL, false))
  const lamp = createRoomControl(session, 'lamp', { capabilities: ALL_CAPABILITIES })
  assert.deepEqual(shown(read(lamp.view)), ['unavailable', 'Unavailable', 'Unavailable', false])
  assert.equal(lamp.press(), false)
  assert.equal(cold.last.sent.filter((frame) => frame.type === 'command').length, 0)
  session.stop()
})

test('a control with no valid entry in the model is unavailable and sends nothing', () => {
  const broken: [name: string, model: Model][] = [
    ['absent', {}],
    ['null', { lamp: null, switch: null, fan: null, scene: null }],
    ['bare values', { lamp: true, switch: 'on', fan: 1, scene: true }],
    ['arrays', { lamp: [{ on: true }], switch: [], fan: [true], scene: [{ available: true }] }],
    ['wrong types', { lamp: { on: 'on' }, switch: { on: 1 }, fan: { on: null }, scene: { available: 'true' } }],
    ['wrong fields', { lamp: { state: true }, switch: {}, fan: { On: true }, scene: { available: false } }],
    ['other shapes', { lamp: { available: true }, switch: { available: true }, fan: { available: true }, scene: { on: true } }],
  ]
  for (const [name, model] of broken) {
    const { controls, commands, see } = room(model)
    for (const kind of CONTROL_KINDS) {
      assert.deepEqual(shown(see(kind)), ['unavailable', 'Unavailable', 'Unavailable', false], `${name} ${kind}`)
      assert.equal(controls[kind].press(), false, `${name} ${kind}`)
    }
    assert.equal(commands().length, 0, name)
  }
  // An inherited key is not an entry.
  const inherited = Object.create({ lamp: { on: true } }) as Model
  assert.equal(readControl({ ...read(room().session.state), model: inherited }, 'lamp'), null)

  // Each control stands alone: one present entry does not vouch for the others.
  const { controls, commands, see, net } = room({ fan: { on: true } })
  assert.deepEqual(CONTROL_KINDS.map((kind) => see(kind).status), ['unavailable', 'unavailable', 'ready', 'unavailable'])
  assert.equal(controls.fan.press(), true)
  assert.deepEqual(commands().map((frame) => [frame.actionId, frame.args]), [['fan.set', { on: false }]])
  // An entry removed while its command is in flight stays pending, then reads unavailable.
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: {}, removed: ['fan'] })
  assert.equal(see('fan').status, 'pending')
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.deepEqual(shown(see('fan')), ['unavailable', 'Unavailable', 'Unavailable', false])
})

test('the controls belong to the kitchen view only', () => {
  const { net, session, controls, commands, see } = room()
  // Another view is asked for: the kitchen model is still held, but it is not the view wanted.
  session.setView('rooms/other')
  for (const kind of CONTROL_KINDS) {
    assert.equal(see(kind).status, 'unavailable', kind)
    assert.equal(controls[kind].press(), false)
  }
  // The same model under another view ID enables nothing.
  net.last.push({ type: 'snapshot', requestId: 'r3', viewId: 'rooms/other', epoch: 2, seq: 0, available: true, model: SYNTHETIC_MODEL, schemaVersion: 1 })
  assert.equal(read(session.state).controlsEnabled, true)
  for (const kind of CONTROL_KINDS) {
    assert.equal(see(kind).status, 'unavailable', kind)
    assert.equal(controls[kind].press(), false)
  }
  assert.equal(commands().length, 0)

  // A refused display keeps nothing to show or press.
  const refused = room()
  refused.controls.lamp.press()
  refused.net.last.handlers.onClose(4403)
  for (const kind of CONTROL_KINDS) {
    assert.deepEqual(shown(refused.see(kind)), ['unavailable', 'Unavailable', 'Unavailable', false], kind)
  }
})

test('only an explicitly listed action enables its control', () => {
  // No list, no control: holding the room view grants nothing.
  const none = room(SYNTHETIC_MODEL, [])
  for (const kind of CONTROL_KINDS) {
    assert.deepEqual(shown(none.see(kind)), ['disabled', kind === 'scene' ? 'Ready' : 'Off', 'Not enabled here', false], kind)
    assert.equal(none.controls[kind].press(), false)
  }
  assert.equal(none.commands().length, 0)

  // Each action enables exactly its own control.
  for (const kind of CONTROL_KINDS) {
    const one = room(SYNTHETIC_MODEL, [ACTION_IDS[kind]])
    for (const other of CONTROL_KINDS) {
      assert.equal(one.see(other).status, other === kind ? 'ready' : 'disabled', `${kind} ${other}`)
      assert.equal(one.controls[other].press(), other === kind, `${kind} ${other}`)
    }
    assert.deepEqual(one.commands().map((frame) => frame.actionId), [ACTION_IDS[kind]])
  }

  // Nothing that merely resembles a grant is one.
  const lookalikes = ['*', 'lamp', 'lamp.*', 'lamp.set ', ' lamp.set', 'LAMP.SET', 'lamp.set.extra', 'set', ROOM_VIEW_ID, 'rooms/*', 'rooms/kitchen/lamp.set', 'all', 'true', '']
  for (const kind of CONTROL_KINDS) {
    assert.equal(isEnabled(kind, lookalikes), false, kind)
    assert.equal(isEnabled(kind, ALL_CAPABILITIES.filter((id) => id !== ACTION_IDS[kind])), false, kind)
    for (const bad of [undefined, null, true, 'lamp.set', { 'lamp.set': true }, new Set(ALL_CAPABILITIES)]) {
      assert.equal(isEnabled(kind, bad as unknown as string[]), false, `${kind} ${String(bad)}`)
    }
  }
  const odd = room(SYNTHETIC_MODEL, lookalikes)
  for (const kind of CONTROL_KINDS) assert.equal(odd.controls[kind].press(), false)
  assert.equal(odd.commands().length, 0)

  // A disabled control stays disabled whatever the session does with that action elsewhere.
  const shared = room(SYNTHETIC_MODEL, ['lamp.set'])
  shared.session.command('scene.activate', {})
  assert.equal(shared.see('scene').status, 'disabled')
  assert.equal(shared.see('scene').canPress, false)
})

/** A hand-made session: states are set directly and `command` is scripted. */
function direct(base: Partial<SessionState> = {}) {
  const live = read(room().session.state)
  const store = writable<SessionState>({ ...live, ...base })
  const calls: [string, Model, Model | undefined][] = []
  let answer: string | null = 'x1'
  const session: ControlSession = {
    state: store,
    command(actionId, args, overlay) {
      calls.push([actionId, args, overlay])
      return answer
    },
  }
  return {
    session,
    calls,
    refuse: () => (answer = null),
    accept: () => (answer = 'x2'),
    set: (patch: Partial<SessionState>) => store.set({ ...store.get(), ...patch }),
    get: () => store.get(),
  }
}

test('a press the session refuses reads busy, sends nothing more and is not retried', () => {
  for (const kind of CONTROL_KINDS) {
    const fake = direct()
    fake.refuse()
    const control = createRoomControl(fake.session, kind, { capabilities: ALL_CAPABILITIES })
    assert.equal(control.press(), false, kind)
    assert.deepEqual(shown(read(control.view)).slice(0, 1).concat(read(control.view).note), ['busy', 'Busy'], kind)
    assert.equal(read(control.view).canPress, true)
    assert.equal(fake.calls.length, 1)
    mock.timers.tick(60_000)
    assert.equal(fake.calls.length, 1, 'no retry by itself')
    // The next session state clears it, and it was never a fault or a success.
    fake.set({ seq: 1 })
    assert.equal(read(control.view).status, 'ready', kind)

    // The call carries the typed arguments and no overlay.
    fake.accept()
    assert.equal(control.press(), true)
    assert.deepEqual(fake.calls[1], [ACTION_IDS[kind], kind === 'scene' ? {} : { on: true }, undefined])
    // The session took it but has published nothing yet: it is pending and cannot be pressed again.
    assert.equal(read(control.view).status, 'pending')
    assert.equal(control.press(), false)
    assert.equal(fake.calls.length, 2)
    control.destroy()
    assert.equal(control.press(), false, 'a destroyed control sends nothing')
  }
})

test('direct states: how a command leaves the pending list decides what is shown', () => {
  const grant = { capabilities: ALL_CAPABILITIES }
  const base = direct().get()
  const sent = (kind: ControlKind, target: boolean | null) => ({ ...INITIAL_MEMORY, inFlight: true, sent: true, target })
  const pending = (kind: ControlKind): SessionState => ({ ...base, pendingActions: [ACTION_IDS[kind]] })

  for (const kind of CONTROL_KINDS) {
    const target = kind === 'scene' ? null : true
    const model = kind === 'scene' ? base.model : { ...base.model, [kind]: { on: true } }
    const during = observe(sent(kind, target), pending(kind), kind)
    assert.equal(controlView(kind, pending(kind), during, grant).status, 'pending', kind)

    // Gone from the list with nothing else said: confirmed.
    const done = { ...base, model }
    assert.equal(controlView(kind, done, observe(during, done, kind), grant).status, 'confirmed', kind)

    // Gone with new feedback for this action: that fault.
    for (const reason of ['rejected', 'error', 'timeout', 'disconnected', 'unavailable'] as const) {
      const failed = { ...base, model, feedback: { id: 7, actionId: ACTION_IDS[kind], reason } }
      const view = controlView(kind, failed, observe(during, failed, kind), grant)
      assert.deepEqual([view.status, view.reason], ['fault', reason], `${kind} ${reason}`)
    }

    // Feedback already on screen before the command is not about it.
    const old = { id: 3, actionId: ACTION_IDS[kind], reason: 'rejected' as const }
    const seen = observe({ ...sent(kind, target), feedbackId: 3 }, { ...pending(kind), feedback: old }, kind)
    const after = { ...base, model, feedback: old }
    assert.equal(controlView(kind, after, observe(seen, after, kind), grant).status, 'confirmed', kind)

    // Another action's rejection in the same state is not this command's fault.
    const other = { ...base, model, feedback: { id: 8, actionId: 'other.set', reason: 'rejected' as const } }
    assert.equal(controlView(kind, other, observe(during, other, kind), grant).status, 'confirmed', kind)
    // Another action reported as cut off means every command was cut off.
    const cut = { ...base, model, feedback: { id: 9, actionId: 'other.set', reason: 'disconnected' as const } }
    assert.equal(observe(during, cut, kind).outcome?.status, 'fault', kind)

    // Gone while the link is stale, the epoch is gone or upstream is down: never a success.
    for (const patch of [{ stale: true }, { epoch: null }, { available: false }] as Partial<SessionState>[]) {
      const lost = { ...base, model, ...patch }
      assert.equal(observe(during, lost, kind).outcome?.status, 'fault', `${kind} ${JSON.stringify(patch)}`)
      assert.notEqual(controlView(kind, lost, observe(during, lost, kind), grant).status, 'confirmed')
    }

    // A command this control did not send is shown as work in progress and leaves no outcome.
    const foreign = observe(INITIAL_MEMORY, pending(kind), kind)
    assert.deepEqual(
      [controlView(kind, pending(kind), foreign, grant).status, controlView(kind, pending(kind), foreign, grant).note],
      ['pending', 'Working'],
    )
    assert.equal(observe(foreign, done, kind).outcome, null, kind)
    assert.equal(controlView(kind, done, observe(foreign, done, kind), grant).status, 'ready', kind)
  }
})

test('direct states: every reason a session cannot take a command disables the control', () => {
  const grant = { capabilities: ALL_CAPABILITIES }
  const base = direct().get()
  const cases: [patch: Partial<SessionState>, status: string][] = [
    [{}, 'ready'],
    [{ stale: true, controlsEnabled: false }, 'stale'],
    [{ stale: true }, 'stale'],
    [{ controlsEnabled: false }, 'stale'],
    [{ phase: 'syncing' }, 'stale'],
    [{ phase: 'connecting' }, 'stale'],
    [{ phase: 'offline' }, 'stale'],
    [{ epoch: null }, 'stale'],
    [{ available: false }, 'unavailable'],
    [{ available: false, stale: true }, 'unavailable'],
    [{ model: null }, 'unavailable'],
    [{ viewId: null }, 'unavailable'],
    [{ viewId: 'home' }, 'unavailable'],
    [{ requestedViewId: 'home' }, 'unavailable'],
    [{ denied: true }, 'unavailable'],
  ]
  for (const kind of CONTROL_KINDS) {
    for (const [patch, status] of cases) {
      const fake = direct(patch)
      const control = createRoomControl(fake.session, kind, grant)
      const view = read(control.view)
      assert.equal(view.status, status, `${kind} ${JSON.stringify(patch)}`)
      assert.equal(view.canPress, status === 'ready')
      assert.equal(control.press(), status === 'ready')
      assert.equal(fake.calls.length, status === 'ready' ? 1 : 0, `${kind} ${JSON.stringify(patch)}`)
      // The optimistic display model is never what is read.
      assert.equal(readControl({ ...fake.get(), model: {}, display: base.model }, kind), null)
    }
  }
  // Another view ID can be the room, and then the kitchen is not.
  const moved = direct({ viewId: 'rooms/sample', requestedViewId: 'rooms/sample' })
  assert.equal(read(createRoomControl(moved.session, 'lamp', { ...grant, viewId: 'rooms/sample' }).view).status, 'ready')
  assert.equal(read(createRoomControl(moved.session, 'lamp', grant).view).status, 'unavailable')
})

test('the synthetic gateway drives a real session through each scripted ending with no network', async () => {
  const gateway = new SyntheticGateway(SYNTHETIC_MODEL, {
    'lamp.set': ['accepted', 'confirmed'],
    'switch.set': ['rejected'],
    'scene.activate': ['accepted'],
  })
  let next = 0
  const session = new PanelSession({ connect: gateway.connect, initialViewId: ROOM_VIEW_ID, newRequestId: () => `s${++next}` })
  session.start()
  await flush()
  assert.equal(read(session.state).phase, 'live')
  assert.equal(read(session.state).viewId, ROOM_VIEW_ID)
  const controls = Object.fromEntries(
    CONTROL_KINDS.map((kind) => [kind, createRoomControl(session, kind, { capabilities: ALL_CAPABILITIES })]),
  ) as Record<ControlKind, RoomControl>
  const status = () => CONTROL_KINDS.map((kind) => read(controls[kind].view).status)

  for (const kind of CONTROL_KINDS) assert.equal(controls[kind].press(), true)
  assert.deepEqual(status(), ['pending', 'pending', 'pending', 'pending'])
  await flush()
  // Confirmed with the model changed, rejected, silent, and acknowledged only.
  assert.deepEqual(status(), ['confirmed', 'fault', 'pending', 'pending'])
  assert.equal(read(controls.lamp.view).value, 'On')
  assert.equal(read(controls.switch.view).value, 'Off')

  mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
  assert.deepEqual(status(), ['confirmed', 'fault', 'fault', 'fault'])
  assert.deepEqual(CONTROL_KINDS.map((kind) => read(controls[kind].view).reason), [null, 'rejected', 'timeout', 'timeout'])
  assert.deepEqual(gateway.commands.map((command) => [command.actionId, command.args]), [
    ['lamp.set', { on: true }],
    ['switch.set', { on: true }],
    ['fan.set', { on: true }],
    ['scene.activate', {}],
  ])

  // A manual result, a device change, an outage and a dropped link.
  assert.equal(controls.fan.press(), true)
  assert.equal(gateway.result('fan.set', 'accepted'), true)
  assert.equal(read(controls.fan.view).status, 'pending')
  assert.equal(gateway.result('fan.set', 'confirmed'), true)
  assert.deepEqual(shown(read(controls.fan.view)), ['confirmed', 'On', 'Confirmed', true])
  assert.equal(gateway.result('fan.set', 'confirmed'), true, 'an earlier, timed-out command is answered and the session drops it')
  assert.equal(gateway.result('fan.set', 'confirmed'), false, 'nothing is left to answer')
  assert.equal(read(controls.fan.view).status, 'confirmed')
  gateway.change({ switch: { on: true } })
  assert.equal(read(controls.switch.view).value, 'On')
  gateway.heartbeat(false)
  assert.deepEqual(status(), ['unavailable', 'unavailable', 'unavailable', 'unavailable'])
  gateway.drop()
  assert.equal(read(session.state).stale, true)
  assert.equal(gateway.connections, 1)
  assert.equal(gateway.commands.length, 5)
  session.stop()
})

const controlsDir = new URL('./controls/', import.meta.url)
const sourceOf = (name: string) => readFileSync(new URL(name, controlsDir), 'utf8')
const themeRoles = new Set(
  [...readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8').matchAll(/^\s*(--[a-z-]+):/gm)].map((match) => match[1]),
)

test('both components compile clean, keep their styles to themselves and use theme roles only', () => {
  for (const name of ['RoomControl.svelte', 'RoomControls.svelte']) {
    const source = sourceOf(name)
    const { warnings, css, js } = compile(source, { filename: name, generate: 'client' })
    assert.deepEqual(warnings.map((warning) => warning.code), [], name)
    assert.ok(js.code.length > 0)
    assert.ok(css?.code, `${name} has a scoped style block`)
    for (const rule of css.code.split('}').filter((part) => part.includes('{'))) {
      assert.match(rule.split('{')[0], /\.svelte-[a-z0-9]+/, `scoped selector: ${rule.split('{')[0].trim()}`)
    }
    // Every colour, font, radius and gap is a role the theme already defines.
    const roles = [...css.code.matchAll(/var\((--[a-z-]+)/g)].map((match) => match[1])
    assert.ok(roles.length > 0)
    for (const role of roles) assert.ok(themeRoles.has(role), `${name} uses ${role}, which app.css defines`)
    assert.doesNotMatch(css.code, /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|light-dark|color-mix|url\(|@import|@font-face/i, name)
    assert.doesNotMatch(css.code, /var\([^)]*,/, `${name} has no fallback value`)
    assert.doesNotMatch(css.code, /blur|backdrop-filter|transition|animation|@keyframes/, name)
    for (const declaration of css.code.matchAll(/(?:^|[;{\s])(color|background-color|border-color|border|background):\s*([^;}]+)/g)) {
      if (declaration[1] === 'border') assert.match(declaration[2], /var\(--/, declaration[0])
      else assert.match(declaration[2], /^var\(--[a-z-]+\)$/, declaration[0])
    }
  }
})

test('the components keep the agreed hooks, show no action or entity ID and reach for no runtime', () => {
  const control = sourceOf('RoomControl.svelte')
  for (const hook of [
    'data-testid="room-control-{kind}"',
    'data-control={kind}',
    'data-status={view.status}',
    'data-testid="room-control-label"',
    'data-testid="room-control-value"',
    'data-testid="room-control-note"',
    'disabled={!view.canPress}',
    'onclick={() => control?.press()}',
    '<button\n  type="button"',
  ]) {
    assert.ok(control.includes(hook), `the control keeps ${hook}`)
  }
  const controls = sourceOf('RoomControls.svelte')
  assert.ok(controls.includes('data-testid="room-controls"'))
  assert.ok(controls.includes('{#each CONTROL_KINDS as kind (kind)}'))
  assert.ok(controls.includes('<RoomControl {session} {kind} {capabilities} {viewId} />'))
  // One of each, in a fixed order.
  assert.deepEqual(CONTROL_KINDS, ['lamp', 'switch', 'fan', 'scene'])
  assert.deepEqual(ACTION_IDS, { lamp: 'lamp.set', switch: 'switch.set', fan: 'fan.set', scene: 'scene.activate' })
  assert.deepEqual(ALL_CAPABILITIES, ['lamp.set', 'switch.set', 'fan.set', 'scene.activate'])
  assert.deepEqual(SYNTHETIC_MODEL, { lamp: { on: false }, switch: { on: false }, fan: { on: false }, scene: { available: true } })

  for (const [name, source] of [['RoomControl.svelte', control], ['RoomControls.svelte', controls]] as const) {
    const markup = source.slice(source.indexOf('</script>'), source.indexOf('<style>'))
    // What is shown is the label, the value and the note: never an action, service or entity ID.
    assert.doesNotMatch(markup, /actionId|ACTION_IDS|capabilit(?:y|ies)\b[^}]*\}<|entity|service|\.set\b|\.activate\b|requestId|epoch/, name)
    assert.doesNotMatch(source, /<(?:img|picture|video|canvas|iframe|a|input|select|form|dialog)\b|\{@html/, name)
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|requestAnimationFrame|localStorage|sessionStorage|callService|location|import\(|console\./, name)
    assert.doesNotMatch(source, /style=|bind:|PanelSession|runtime/, name)
  }
  assert.deepEqual([...control.matchAll(/from '([^']+)'/g)].map((match) => match[1]), ['./room-control.ts'])
  assert.deepEqual([...controls.matchAll(/from '([^']+)'/g)].map((match) => match[1]), ['./RoomControl.svelte', './room-control.ts'])
})

test('the controls stay test code: no runtime, transport or timer, and nothing in src imports them', () => {
  const allowed: Record<string, string[]> = {
    'room-control.ts': ['../../src/core/protocol.ts', '../../src/core/session.ts', '../../src/core/store.ts'],
    'synthetic.ts': ['../../src/core/protocol.ts', '../../src/core/session.ts', './room-control.ts'],
    'mount.ts': ['svelte', './RoomControls.svelte', './room-control.ts'],
    'RoomControl.svelte': ['./room-control.ts'],
    'RoomControls.svelte': ['./RoomControl.svelte', './room-control.ts'],
  }
  assert.deepEqual(readdirSync(controlsDir).sort(), Object.keys(allowed).sort())
  for (const [name, imports] of Object.entries(allowed)) {
    const source = sourceOf(name)
    assert.deepEqual([...source.matchAll(/from '([^']+)'/g)].map((match) => match[1]), imports, name)
    assert.doesNotMatch(source, /\bfetch\b|new WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|localStorage|sessionStorage|callService|console\.|process\.env|https?:\/\//, name)
  }
  // The session types are imported as types: the policy module runs no session code of its own.
  assert.match(sourceOf('room-control.ts'), /^import type \{ FeedbackReason, SessionState \} from '..\/..\/src\/core\/session.ts'$/m)

  const src = new URL('../src/', import.meta.url)
  const files = readdirSync(src, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile())
  assert.ok(files.length > 20)
  for (const entry of files) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|room-control|RoomControl|SyntheticGateway/, `${entry.name} does not reach into the tests`)
  }
  assert.doesNotMatch(readFileSync(new URL('../index.html', import.meta.url), 'utf8'), /tests\/|room-control/i)
})
