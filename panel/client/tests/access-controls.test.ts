import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { writable } from '../src/core/store.ts'
import {
  ACCESS_KINDS,
  ACCESS_VIEW_ID,
  ACTION_IDS,
  DEFAULT_ACCESS_TIMINGS,
  blankView,
  canSend,
  createAccessControl,
  isEnabled,
  readAccess,
  type AccessControl,
  type AccessGrant,
  type AccessKind,
  type AccessSession,
  type AccessView,
} from './access/access-control.ts'
import { ALL_CAPABILITIES, SYNTHETIC_MODEL } from './access/synthetic.ts'
import { MockNet, read } from './helpers.ts'

// Offline lock and garage controls (OP1184). Every model, ID and label here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const GUARD = DEFAULT_ACCESS_TIMINGS.lock.guardMs
const WINDOW = DEFAULT_ACCESS_TIMINGS.lock.confirmMs

function roomSnapshot(requestId: string, epoch: number, model: Model = SYNTHETIC_MODEL, viewId = ACCESS_VIEW_ID) {
  return { type: 'snapshot', requestId, viewId, epoch, seq: 0, available: true, model, schemaVersion: 1 }
}

/** A real session on the room view over a mock socket, with a lock and a garage control. */
function door(
  model: Model = SYNTHETIC_MODEL,
  capabilities: readonly string[] = ALL_CAPABILITIES,
  grant: Partial<AccessGrant> = {},
) {
  const net = new MockNet()
  let next = 0
  let seq = 0
  let beat = 0
  const session = new PanelSession({
    connect: net.connect,
    initialViewId: ACCESS_VIEW_ID,
    newRequestId: () => `r${++next}`,
    random: () => 1,
  })
  session.start()
  net.last.open()
  net.last.push(roomSnapshot('r2', 1, model))
  const controls = Object.fromEntries(
    ACCESS_KINDS.map((kind) => [kind, createAccessControl(session, kind, { capabilities, ...grant })]),
  ) as Record<AccessKind, AccessControl>
  const commands = () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command')
  const see = (kind: AccessKind): AccessView => read(controls[kind].view)
  const diff = (changes: Model, removed: string[] = []) =>
    net.last.push({ type: 'diff', epoch: 1, seq: ++seq, changes, removed })
  const result = (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status })
  /** Lets time pass with the link kept alive, as the gateway's heartbeats do. */
  const wait = (ms: number) => {
    for (let left = ms; left > 0; ) {
      const step = Math.min(left, 2000)
      mock.timers.tick(step)
      left -= step
      if (left > 0) net.last.push({ type: 'heartbeat', id: `hb${++beat}`, available: true })
    }
  }
  /** Both gestures, a real interval apart. */
  const act = (kind: AccessKind) => {
    assert.equal(controls[kind].intent(), true, `${kind} intent`)
    mock.timers.tick(GUARD)
    return controls[kind].confirm()
  }
  return { net, session, controls, commands, see, diff, result, wait, act, state: () => read(session.state) }
}

function shown(view: AccessView): [string, string, string] {
  return [view.status, view.value, view.note]
}

function buttons(view: AccessView): [boolean, boolean, boolean] {
  return [view.canIntent, view.canConfirm, view.canCancel]
}

test('the room starts locked and closed and an intent alone sends nothing', () => {
  const { controls, commands, see } = door()
  assert.deepEqual(SYNTHETIC_MODEL, { lock: { state: 'locked' }, garage: { state: 'closed' } })
  assert.deepEqual(shown(see('lock')), ['ready', 'Locked', ''])
  assert.deepEqual(shown(see('garage')), ['ready', 'Closed', ''])
  assert.deepEqual([see('lock').intentLabel, see('garage').intentLabel], ['Unlock', 'Open'])
  assert.deepEqual(buttons(see('lock')), [true, false, false])
  assert.deepEqual(buttons(see('garage')), [true, false, false])
  // Confirm and cancel do nothing before an intent.
  assert.equal(controls.lock.confirm(), false)
  assert.equal(controls.lock.cancel(), false)

  assert.equal(controls.lock.intent(), true)
  assert.deepEqual(shown(see('lock')), ['armed', 'Locked', 'Confirm to unlock'])
  assert.equal(see('lock').confirmLabel, 'Confirm unlock')
  // The garage is a separate control: arming the lock arms nothing else.
  assert.deepEqual(shown(see('garage')), ['ready', 'Closed', ''])
  assert.equal(controls.garage.confirm(), false)
  mock.timers.tick(WINDOW - 1)
  assert.equal(commands().length, 0, 'an intent that is never confirmed sends nothing')
})

test('a lock is unlocked only by a separate confirm and stays pending until the model shows it', () => {
  const { controls, commands, see, diff, result, state } = door()
  assert.equal(controls.lock.intent(), true)
  // The same tap landing twice is not a confirmation.
  assert.deepEqual(buttons(see('lock')), [false, false, true])
  assert.equal(controls.lock.confirm(), false)
  mock.timers.tick(GUARD - 1)
  assert.equal(controls.lock.confirm(), false)
  assert.equal(see('lock').status, 'armed', 'an early confirm neither sends nor disarms')
  assert.equal(commands().length, 0)
  mock.timers.tick(1)
  assert.deepEqual(buttons(see('lock')), [false, true, true])

  assert.equal(controls.lock.confirm(), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'lock.set', args: { locked: false } }])
  // Pending at once, the reading is still the authoritative one and no optimistic value is laid over it.
  assert.deepEqual(shown(see('lock')), ['pending', 'Locked', 'Unlocking'])
  assert.equal(see('lock').waiting, 'result')
  assert.deepEqual(buttons(see('lock')), [false, false, false])
  assert.deepEqual(state().display, state().model)

  result('r3', 'accepted')
  assert.deepEqual(shown(see('lock')), ['pending', 'Locked', 'Unlocking'])
  // The gateway's confirmation alone is not the lock being seen unlocked.
  result('r3', 'confirmed')
  assert.deepEqual(shown(see('lock')), ['pending', 'Locked', 'Waiting to confirm'])
  assert.equal(see('lock').waiting, 'observation')
  assert.equal(see('lock').outcome, null)
  diff({ lock: { state: 'unlocking' } })
  assert.deepEqual(shown(see('lock')), ['pending', 'Unlocking', 'Waiting to confirm'])
  diff({ lock: { state: 'unlocked' } })
  assert.deepEqual(shown(see('lock')), ['confirmed', 'Unlocked', 'Confirmed'])
  assert.equal(see('lock').outcome, 'confirmed')
  assert.equal(see('lock').intentLabel, 'Lock')
  assert.deepEqual(buttons(see('lock')), [true, false, false])
  assert.equal(commands().length, 1)
  assert.deepEqual(shown(see('garage')), ['ready', 'Closed', ''], 'the garage was never touched')
})

test('a garage is opened and closed with its own verbs, and a change seen first still waits for the result', () => {
  const { controls, commands, see, diff, result, act } = door()
  assert.equal(controls.garage.intent(), true)
  assert.equal(see('garage').confirmLabel, 'Confirm open')
  mock.timers.tick(GUARD)
  assert.equal(controls.garage.confirm(), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'garage.set', args: { open: true } }])
  assert.deepEqual(shown(see('garage')), ['pending', 'Closed', 'Opening'])

  // The door is seen open before the gateway answers: still pending, because nothing confirmed the command.
  diff({ garage: { state: 'opening' } })
  diff({ garage: { state: 'open' } })
  assert.deepEqual(shown(see('garage')), ['pending', 'Open', 'Opening'])
  assert.equal(see('garage').waiting, 'result')
  result('r3', 'confirmed')
  assert.deepEqual(shown(see('garage')), ['confirmed', 'Open', 'Confirmed'])

  // The next intent asks for the opposite of what the model says, and needs its own confirmation.
  assert.equal(see('garage').intentLabel, 'Close')
  assert.equal(controls.garage.confirm(), false, 'the earlier confirmation is spent')
  assert.equal(act('garage'), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'garage.set', args: { open: false } })
  assert.deepEqual(shown(see('garage')), ['pending', 'Open', 'Closing'])
  diff({ garage: { state: 'closing' } })
  result('r4', 'confirmed')
  assert.deepEqual(shown(see('garage')), ['pending', 'Closing', 'Waiting to confirm'])
  diff({ garage: { state: 'closed' } })
  assert.deepEqual(shown(see('garage')), ['confirmed', 'Closed', 'Confirmed'])
  assert.equal(commands().length, 2)
  assert.equal(see('lock').status, 'ready')
})

test('cancel withdraws the confirmation and sends nothing', () => {
  for (const kind of ACCESS_KINDS) {
    const { controls, commands, see, act, wait } = door()
    assert.equal(controls[kind].intent(), true)
    // Cancel needs no wait: it is always safe.
    assert.equal(controls[kind].cancel(), true)
    assert.deepEqual([see(kind).status, see(kind).note, see(kind).outcome], ['ready', 'Cancelled', 'cancelled'])
    assert.deepEqual(buttons(see(kind)), [true, false, false])
    mock.timers.tick(GUARD)
    assert.equal(controls[kind].confirm(), false)
    assert.equal(controls[kind].cancel(), false)
    wait(WINDOW)
    assert.equal(see(kind).outcome, 'cancelled', 'the withdrawn confirmation does not expire later')
    assert.equal(commands().length, 0, kind)
    // A fresh intent starts over.
    assert.equal(act(kind), true)
    assert.equal(commands().length, 1, kind)
  }
})

test('a confirmation expires and the clock, not the timer, decides', () => {
  const { controls, commands, see, wait } = door()
  assert.equal(controls.lock.intent(), true)
  wait(WINDOW - 1)
  assert.deepEqual(buttons(see('lock')), [false, true, true])
  mock.timers.tick(1)
  assert.deepEqual([see('lock').status, see('lock').note, see('lock').outcome], ['ready', 'Confirmation expired', 'expired'])
  assert.deepEqual(buttons(see('lock')), [true, false, false])
  assert.equal(controls.lock.confirm(), false)
  assert.equal(commands().length, 0)

  // Timers that never ran, as after a sleep: the confirm is still refused once the window has passed.
  let clock = 5000
  const late = door(SYNTHETIC_MODEL, ALL_CAPABILITIES, { now: () => clock })
  assert.equal(late.controls.garage.intent(), true)
  clock += GUARD - 1
  mock.timers.tick(GUARD)
  assert.equal(late.see('garage').canConfirm, false, 'the timer alone does not open the guard')
  assert.equal(late.controls.garage.confirm(), false)
  assert.equal(late.see('garage').status, 'armed')
  clock = 5000 + WINDOW
  assert.equal(late.controls.garage.confirm(), false)
  assert.equal(late.see('garage').outcome, 'expired')
  // A clock that went backwards proves nothing about the wait.
  assert.equal(late.controls.garage.intent(), true)
  clock -= 1
  assert.equal(late.controls.garage.confirm(), false)
  assert.equal(late.see('garage').outcome, 'expired')
  assert.equal(late.commands().length, 0)
})

test('anything that changes under an armed confirmation clears it', () => {
  type Room = ReturnType<typeof door>
  const causes: Record<string, (room: Room) => void> = {
    'the lock was unlocked elsewhere': (room) => room.diff({ lock: { state: 'unlocked' } }),
    'the lock started moving': (room) => room.diff({ lock: { state: 'unlocking' } }),
    'the lock jammed': (room) => room.diff({ lock: { state: 'jammed' } }),
    'the lock left the model': (room) => room.diff({}, ['lock']),
    'the link dropped': (room) => room.net.last.drop(),
    'upstream went down': (room) => room.net.last.push({ type: 'heartbeat', id: 'down', available: false }),
    'another view was asked for': (room) => room.session.setView('home'),
    'the display was refused': (room) => room.net.last.handlers.onClose(4403),
    'a resync started': (room) => room.net.last.push({ type: 'diff', epoch: 1, seq: 9, changes: {}, removed: [] }),
  }
  for (const [name, cause] of Object.entries(causes)) {
    const room = door()
    assert.equal(room.controls.lock.intent(), true, name)
    mock.timers.tick(GUARD)
    assert.equal(room.see('lock').canConfirm, true, name)
    cause(room)
    assert.notEqual(room.see('lock').status, 'armed', name)
    assert.equal(room.see('lock').outcome, 'invalidated', name)
    assert.deepEqual(buttons(room.see('lock')).slice(1), [false, false], name)
    assert.equal(room.controls.lock.confirm(), false, name)
    assert.equal(room.controls.lock.cancel(), false, name)
    assert.equal(room.commands().length, 0, name)
  }

  // A change to the other control is not a change to this one.
  const room = door()
  assert.equal(room.controls.lock.intent(), true)
  mock.timers.tick(GUARD)
  room.diff({ garage: { state: 'opening' } })
  assert.equal(room.see('lock').status, 'armed')
  assert.equal(room.controls.lock.confirm(), true)
  assert.equal(room.commands().length, 1)
})

test('a confirmation does not survive a reconnect, even when the state reads the same', () => {
  const { net, controls, commands, see } = door()
  assert.equal(controls.lock.intent(), true)
  mock.timers.tick(GUARD)
  net.last.drop()
  assert.deepEqual(shown(see('lock')), ['stale', 'Locked', 'Last known'])
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  net.last.open()
  net.last.push(roomSnapshot('r4', 1))
  assert.deepEqual(shown(see('lock')), ['ready', 'Locked', 'Confirmation cleared'])
  assert.deepEqual(buttons(see('lock')), [true, false, false])
  assert.equal(controls.lock.confirm(), false)
  assert.equal(commands().length, 0)
})

test('a moving, faulted, absent or unreadable device offers nothing', () => {
  const settled: [AccessKind, string, string, string][] = [
    ['lock', 'locking', 'moving', 'Locking'],
    ['lock', 'unlocking', 'moving', 'Unlocking'],
    ['lock', 'jammed', 'fault', 'Jammed'],
    ['garage', 'opening', 'moving', 'Opening'],
    ['garage', 'closing', 'moving', 'Closing'],
  ]
  for (const [kind, state, status, value] of settled) {
    const { controls, commands, see } = door({ ...SYNTHETIC_MODEL, [kind]: { state } })
    assert.deepEqual([see(kind).status, see(kind).value, see(kind).reading], [status, value, state])
    assert.equal(see(kind).intentLabel, 'Not available')
    assert.deepEqual(buttons(see(kind)), [false, false, false], state)
    assert.equal(controls[kind].intent(), false, state)
    mock.timers.tick(GUARD)
    assert.equal(controls[kind].confirm(), false, state)
    assert.equal(commands().length, 0, state)
  }

  const unreadable: Model[] = [
    {},
    { lock: null, garage: null },
    { lock: {}, garage: {} },
    { lock: 'locked', garage: 'closed' },
    { lock: ['locked'], garage: ['closed'] },
    { lock: { state: 1 }, garage: { state: true } },
    { lock: { state: 'ajar' }, garage: { state: 'stopped' } },
    { lock: { state: 'constructor' }, garage: { state: 'toString' } },
    // Each control knows only its own states.
    { lock: { state: 'closed' }, garage: { state: 'locked' } },
    { lock: { locked: true }, garage: { open: false } },
  ]
  for (const model of unreadable) {
    const { controls, commands, see } = door(model)
    for (const kind of ACCESS_KINDS) {
      assert.deepEqual(shown(see(kind)), ['unavailable', 'Unavailable', 'Unavailable'], JSON.stringify(model))
      assert.equal(see(kind).reading, null)
      assert.equal(controls[kind].intent(), false)
    }
    assert.equal(commands().length, 0)
  }
})

test('a stale, down, unsynced or other-view session offers nothing', () => {
  const stale = door()
  stale.net.last.drop()
  const down = door()
  down.net.last.push({ type: 'heartbeat', id: 'down', available: false })
  const away = door()
  away.session.setView('home')
  for (const [room, status] of [[stale, 'stale'], [down, 'unavailable'], [away, 'unavailable']] as const) {
    for (const kind of ACCESS_KINDS) {
      assert.equal(room.see(kind).status, status)
      assert.equal(room.controls[kind].intent(), false)
      assert.equal(room.controls[kind].confirm(), false)
    }
    assert.equal(room.commands().length, 0)
  }
  // Upstream coming back does not make the old epoch usable: only a new snapshot does.
  down.net.last.push({ type: 'heartbeat', id: 'up', available: true })
  assert.equal(down.see('lock').status, 'stale')
  assert.equal(down.controls.lock.intent(), false)

  // Before any snapshot, and on a snapshot of another view.
  const net = new MockNet()
  const session = new PanelSession({ connect: net.connect, initialViewId: 'home' })
  const early = createAccessControl(session, 'lock', { capabilities: ALL_CAPABILITIES })
  assert.deepEqual(read(early.view), blankView('lock'))
  session.start()
  net.last.open()
  assert.equal(early.intent(), false)
  assert.equal(readAccess(read(session.state), 'lock'), null)
  assert.equal(canSend(read(session.state)), false)
  early.destroy()
  session.stop()
})

test('each gesture counts once: no repeat, no double tap and no second command', () => {
  const { session, controls, commands, see, diff, result, act } = door()
  assert.equal(controls.lock.intent(), true)
  for (let i = 0; i < 3; i += 1) assert.equal(controls.lock.intent(), false, 'a repeated intent is ignored')
  mock.timers.tick(GUARD - 1)
  assert.equal(controls.lock.intent(), false)
  mock.timers.tick(1)
  assert.equal(see('lock').canConfirm, true, 'a repeated intent did not restart the wait')

  assert.equal(controls.lock.confirm(), true)
  for (let i = 0; i < 5; i += 1) {
    assert.equal(controls.lock.confirm(), false)
    assert.equal(controls.lock.intent(), false)
    assert.equal(controls.lock.cancel(), false, 'a sent command cannot be cancelled here')
  }
  result('r3', 'accepted')
  assert.equal(controls.lock.confirm(), false)
  assert.equal(controls.lock.intent(), false)
  assert.equal(commands().length, 1)

  // A second control for the same action is busy with it too, says it did not send it, and cannot arm.
  const twin = createAccessControl(session, 'lock', { capabilities: ALL_CAPABILITIES })
  assert.deepEqual(shown(read(twin.view)), ['pending', 'Locked', 'Working'])
  assert.equal(twin.intent(), false)
  twin.destroy()

  result('r3', 'confirmed')
  assert.equal(controls.lock.intent(), false, 'still waiting to see the change')
  assert.equal(controls.lock.confirm(), false)
  diff({ lock: { state: 'unlocked' } })
  assert.equal(see('lock').status, 'confirmed')
  // Done: the next command needs both gestures again.
  mock.timers.tick(GUARD)
  assert.equal(controls.lock.confirm(), false)
  assert.equal(commands().length, 1)
  assert.equal(act('lock'), true)
  assert.deepEqual(commands()[1].args, { locked: true })
  assert.equal(commands().length, 2)
})

test('a rejection, an error and a timeout each end as their own failure and nothing is retried', () => {
  const endings: [string, string, string][] = [
    ['rejected', 'rejected', 'Not accepted'],
    ['error', 'error', 'Failed'],
    ['timeout', 'timeout', 'No confirmation'],
  ]
  for (const kind of ACCESS_KINDS) {
    for (const [how, reason, note] of endings) {
      const { controls, commands, see, diff, result, act, wait } = door()
      const value = see(kind).value
      assert.equal(act(kind), true)
      result('r3', 'accepted')
      if (how === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
      else result('r3', how)
      assert.deepEqual(shown(see(kind)), ['failed', value, note], `${kind} ${how}`)
      assert.deepEqual([see(kind).outcome, see(kind).reason], ['failed', reason])
      assert.deepEqual(buttons(see(kind)), [true, false, false])
      // Nothing is sent again without both gestures.
      assert.equal(controls[kind].confirm(), false)
      wait(WINDOW)
      assert.equal(commands().length, 1, `${kind} ${how}`)
      // A late answer to the ended command changes nothing.
      result('r3', 'confirmed')
      assert.equal(see(kind).status, 'failed')
      // The failure is old news once the device reads differently.
      diff({ [kind]: { state: kind === 'lock' ? 'unlocking' : 'opening' } })
      assert.deepEqual([see(kind).status, see(kind).outcome, see(kind).reason], ['moving', null, null])
    }
  }
})

test('a confirmed command that is never seen to happen ends as a failure', () => {
  const never = door()
  assert.equal(never.act('lock'), true)
  never.result('r3', 'confirmed')
  never.wait(DEFAULT_ACCESS_TIMINGS.lock.observeMs - 1)
  assert.deepEqual(shown(never.see('lock')), ['pending', 'Locked', 'Waiting to confirm'])
  mock.timers.tick(1)
  assert.deepEqual(shown(never.see('lock')), ['failed', 'Locked', 'No confirmation'])
  assert.equal(never.see('lock').reason, 'timeout')
  assert.equal(never.commands().length, 1)

  // A garage door is given longer.
  const slow = door()
  assert.equal(slow.act('garage'), true)
  slow.result('r3', 'confirmed')
  slow.diff({ garage: { state: 'opening' } })
  slow.wait(DEFAULT_ACCESS_TIMINGS.lock.observeMs + 1)
  assert.deepEqual(shown(slow.see('garage')), ['pending', 'Opening', 'Waiting to confirm'])
  slow.diff({ garage: { state: 'open' } })
  assert.deepEqual(shown(slow.see('garage')), ['confirmed', 'Open', 'Confirmed'])
  slow.wait(DEFAULT_ACCESS_TIMINGS.garage.observeMs)
  assert.equal(slow.see('garage').status, 'confirmed', 'the wait ended with the observation')

  const jammed = door()
  assert.equal(jammed.act('lock'), true)
  jammed.result('r3', 'confirmed')
  jammed.diff({ lock: { state: 'unlocking' } })
  jammed.diff({ lock: { state: 'jammed' } })
  assert.deepEqual(shown(jammed.see('lock')), ['fault', 'Jammed', 'Needs attention'])
  assert.deepEqual([jammed.see('lock').outcome, jammed.see('lock').reason], ['failed', 'incomplete'])
  assert.equal(jammed.controls.lock.intent(), false)

  const reversed = door()
  assert.equal(reversed.act('garage'), true)
  reversed.result('r3', 'confirmed')
  reversed.diff({ garage: { state: 'opening' } })
  reversed.diff({ garage: { state: 'closing' } })
  assert.deepEqual([reversed.see('garage').status, reversed.see('garage').outcome, reversed.see('garage').reason], ['moving', 'failed', 'incomplete'])

  const back = door()
  assert.equal(back.act('lock'), true)
  back.result('r3', 'confirmed')
  back.diff({ lock: { state: 'unlocking' } })
  back.diff({ lock: { state: 'locked' } })
  assert.deepEqual(shown(back.see('lock')), ['failed', 'Locked', 'Did not complete'])
  assert.equal(back.commands().length, 1)

  const gone = door()
  assert.equal(gone.act('lock'), true)
  gone.result('r3', 'confirmed')
  gone.net.last.push({ type: 'heartbeat', id: 'down', available: false })
  assert.deepEqual([gone.see('lock').status, gone.see('lock').outcome, gone.see('lock').reason], ['unavailable', 'failed', 'unavailable'])

  const cut = door()
  assert.equal(cut.act('garage'), true)
  cut.result('r3', 'confirmed')
  cut.net.last.drop()
  assert.deepEqual([cut.see('garage').status, cut.see('garage').outcome, cut.see('garage').reason], ['stale', 'failed', 'disconnected'])
})

test('a lost link ends the command in flight as a failure and replays nothing', () => {
  const { net, controls, commands, see, act, result } = door()
  assert.equal(act('lock'), true)
  result('r3', 'accepted')
  net.last.drop()
  assert.deepEqual(shown(see('lock')), ['stale', 'Locked', 'Last known'])
  assert.deepEqual([see('lock').outcome, see('lock').reason], ['failed', 'disconnected'])
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  net.last.open()
  net.last.push(roomSnapshot('r5', 1))
  assert.deepEqual(shown(see('lock')), ['failed', 'Locked', 'Connection lost'])
  assert.deepEqual(buttons(see('lock')), [true, false, false])
  assert.equal(controls.lock.confirm(), false)
  assert.equal(commands().length, 1, 'the command is not sent again on the new connection')
  assert.equal(net.sockets.length, 2)
})

test('a confirm the session refuses reads busy, sends nothing more and is not retried', () => {
  const live = door()
  let asked = 0
  const refusing: AccessSession = {
    state: writable(live.state()),
    command: () => {
      asked += 1
      return null
    },
  }
  const control = createAccessControl(refusing, 'garage', { capabilities: ALL_CAPABILITIES })
  assert.equal(control.intent(), true)
  mock.timers.tick(GUARD)
  assert.equal(control.confirm(), false)
  assert.deepEqual(shown(read(control.view)), ['busy', 'Closed', 'Busy'])
  assert.deepEqual(buttons(read(control.view)), [true, false, false])
  assert.equal(control.confirm(), false)
  mock.timers.tick(WINDOW)
  assert.equal(asked, 1)
  control.destroy()
})

test('only an explicitly listed action enables its control, and a removed control sends nothing', () => {
  const partial = door(SYNTHETIC_MODEL, ['lock.set'])
  assert.equal(partial.see('lock').status, 'ready')
  assert.deepEqual(shown(partial.see('garage')), ['disabled', 'Closed', 'Not enabled here'])
  assert.deepEqual(buttons(partial.see('garage')), [false, false, false])
  assert.equal(partial.controls.garage.intent(), false)
  assert.equal(partial.controls.garage.confirm(), false)
  assert.equal(partial.commands().length, 0)

  for (const capabilities of [[], ['*'], ['lock'], ['lock.*'], ['LOCK.SET'], ['lock.set '], ['set'], [ACCESS_VIEW_ID], ['lock.set.now', 'garage']]) {
    const room = door(SYNTHETIC_MODEL, capabilities)
    for (const kind of ACCESS_KINDS) {
      assert.equal(room.see(kind).status, 'disabled', JSON.stringify(capabilities))
      assert.equal(room.controls[kind].intent(), false)
    }
  }
  assert.equal(isEnabled('lock', 'lock.set' as unknown as string[]), false)
  assert.equal(isEnabled('garage', undefined as unknown as string[]), false)
  assert.deepEqual(ACTION_IDS, { lock: 'lock.set', garage: 'garage.set' })
  assert.deepEqual(ALL_CAPABILITIES, ['lock.set', 'garage.set'])

  // A control that is removed, as on a change of session or grant, takes its confirmation with it.
  const room = door()
  assert.equal(room.controls.lock.intent(), true)
  mock.timers.tick(GUARD)
  room.controls.lock.destroy()
  assert.equal(room.controls.lock.confirm(), false)
  assert.equal(room.controls.lock.intent(), false)
  mock.timers.tick(WINDOW)
  assert.equal(room.commands().length, 0)
})

test('the controls belong to the kitchen view only', () => {
  assert.equal(ACCESS_VIEW_ID, 'rooms/kitchen')
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, initialViewId: 'rooms/garage', newRequestId: () => `r${++next}` })
  session.start()
  net.last.open()
  net.last.push(roomSnapshot('r2', 1, SYNTHETIC_MODEL, 'rooms/garage'))
  const kitchen = createAccessControl(session, 'lock', { capabilities: ALL_CAPABILITIES })
  assert.equal(read(kitchen.view).status, 'unavailable')
  assert.equal(kitchen.intent(), false)
  // The view a control is for is explicit, never inferred from the model.
  const other = createAccessControl(session, 'lock', { capabilities: ALL_CAPABILITIES, viewId: 'rooms/garage' })
  assert.equal(read(other.view).status, 'ready')
  kitchen.destroy()
  other.destroy()
  session.stop()
})

const accessDir = new URL('./access/', import.meta.url)
const sourceOf = (name: string) => readFileSync(new URL(name, accessDir), 'utf8')
const themeRoles = new Set(
  [...readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8').matchAll(/^\s*(--[a-z-]+):/gm)].map((match) => match[1]),
)

test('both components compile clean, keep their styles to themselves and use theme roles only', () => {
  for (const name of ['AccessControl.svelte', 'AccessControls.svelte']) {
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
  const control = sourceOf('AccessControl.svelte')
  for (const hook of [
    'data-testid="access-control-{kind}"',
    'data-testid="{kind}-intent"',
    'data-testid="{kind}-confirm"',
    'data-testid="{kind}-cancel"',
    'data-testid="{kind}-status"',
    'data-testid="{kind}-value"',
    'data-status={view.status}',
    'data-outcome={view.outcome ?? undefined}',
    'data-reason={view.reason ?? undefined}',
    'data-waiting={view.waiting ?? undefined}',
    'disabled={!view.canIntent}',
    'disabled={!view.canConfirm}',
    'disabled={!view.canCancel}',
    'onclick={() => control?.intent()}>{view.intentLabel}<',
    'onclick={() => control?.confirm()}>{view.confirmLabel}<',
    'onclick={() => control?.cancel()}>Cancel<',
  ]) {
    assert.ok(control.includes(hook), `the control keeps ${hook}`)
  }
  // Three separate buttons, always present, so the confirm is never the element the intent was.
  assert.equal(control.match(/<button\b/g)?.length, 3)
  assert.equal(control.match(/type="button"/g)?.length, 3)
  assert.doesNotMatch(control, /\{#if|\{:else|\bhidden=|\bhidden\b(?!;)/)
  // The kinds are what make `lock-intent`, `garage-status` and the rest.
  assert.deepEqual(ACCESS_KINDS, ['lock', 'garage'])

  const controls = sourceOf('AccessControls.svelte')
  assert.ok(controls.includes('data-testid="access-controls"'))
  assert.ok(controls.includes('{#each ACCESS_KINDS as kind (kind)}'))
  assert.ok(controls.includes('<AccessControl {session} {kind} {capabilities} {viewId} />'))

  for (const [name, source] of [['AccessControl.svelte', control], ['AccessControls.svelte', controls]] as const) {
    const markup = source.slice(source.indexOf('</script>'), source.indexOf('<style>'))
    // What is shown is the label, the value, the note and a verb: never an action, service or entity ID.
    assert.doesNotMatch(markup, /actionId|ACTION_IDS|capabilit(?:y|ies)\b[^}]*\}<|entity|service|\.set\b|requestId|epoch/, name)
    assert.doesNotMatch(source, /<(?:img|picture|video|canvas|iframe|a|input|select|form|dialog)\b|\{@html/, name)
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|requestAnimationFrame|localStorage|sessionStorage|callService|location|import\(|console\./, name)
    assert.doesNotMatch(source, /style=|bind:|PanelSession|runtime/, name)
  }
  // Nothing a person reads names an action either.
  const policy = sourceOf('access-control.ts')
  const texts = [...policy.matchAll(/(?:value|verb|doing|note|intentLabel|confirmLabel): [`']([^`']*)[`']/g)].map((match) => match[1])
  assert.ok(texts.length > 20)
  for (const text of texts) assert.doesNotMatch(text, /\.set\b|[a-z]\.[a-z]|_/, text)
})

test('the controls stay test code: no runtime or transport, and nothing in src imports them', () => {
  const allowed: Record<string, string[]> = {
    'access-control.ts': ['../../src/core/protocol.ts', '../../src/core/session.ts', '../../src/core/store.ts'],
    'synthetic.ts': ['../../src/core/protocol.ts', './access-control.ts'],
    'mount.ts': ['svelte', './AccessControls.svelte', './access-control.ts'],
    'AccessControl.svelte': ['./access-control.ts'],
    'ConfirmActions.svelte': ['svelte', './access-control.ts'],
    'Sheet.svelte': [
      '../../src/views/AccessDetail.svelte', '../../src/core/commands.ts', '../../src/core/store.ts',
      '../../src/core/view-model.ts', './access-control.ts', './ConfirmActions.svelte',
    ],
    'AccessControls.svelte': ['./AccessControl.svelte', './access-control.ts'],
  }
  assert.deepEqual(readdirSync(accessDir).sort(), Object.keys(allowed).sort())
  for (const [name, imports] of Object.entries(allowed)) {
    const source = sourceOf(name)
    assert.deepEqual([...source.matchAll(/from '([^']+)'/g)].map((match) => match[1]), imports, name)
    assert.doesNotMatch(source, /\bfetch\b|new WebSocket|XMLHttpRequest|EventSource|setInterval|localStorage|sessionStorage|callService|console\.|process\.env|https?:\/\//, name)
    // Only the policy module keeps time, for the guard, the expiry and the wait to see the change.
    if (name !== 'access-control.ts') assert.doesNotMatch(source, /setTimeout|Date\.now/, name)
  }
  // The session types are imported as types: the policy module runs no session code of its own.
  assert.match(sourceOf('access-control.ts'), /^import type \{ FeedbackReason, SessionState \} from '..\/..\/src\/core\/session.ts'$/m)
  assert.match(
    sourceOf('mount.ts'),
    /^export function mountAccessControls\(target: Element, props: AccessControlsProps\): \(\) => Promise<void> \{$/m,
  )

  const src = new URL('../src/', import.meta.url)
  const files = readdirSync(src, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile())
  assert.ok(files.length > 20)
  for (const entry of files) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|access-control|AccessControl|mountAccessControls/, `${entry.name} does not reach into the tests`)
  }
  assert.doesNotMatch(readFileSync(new URL('../index.html', import.meta.url), 'utf8'), /tests\/|access-control/i)
})
