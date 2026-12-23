import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import { BUTTONS, CONFIRM_MS, SLOTS, TIMER_VIEW_ID, createTimerActions, formatRemaining, type Slot } from './timer-actions/timer-actions.ts'

// Offline kitchen timer actions (OP1206). Every model and ID here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const MODEL: Model = {
  timer1: { state: 'active', episode: 'e1', seconds: 245 },
  timer2: { state: 'paused', episode: 'e2', seconds: 59 },
  timer3: { state: 'ringing', episode: 'e3', seconds: 0 },
}
const GRANTS: readonly string[] = BUTTONS.map((button) => button.actionId)
const active = (episode: string, seconds = 245): Model => ({ state: 'active', episode, seconds })

/** A real session on the home view over a mock socket, with the controls bound to it. */
function rig(model: Model = MODEL, capabilities: readonly string[] = GRANTS) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, initialViewId: TIMER_VIEW_ID, newRequestId: () => `r${++next}`, random: () => 1 })
  /** Opens the newest socket and answers its view request with a snapshot. */
  const sync = (epoch: number, current: Model = model) => {
    if (net.last.sent.length === 0) net.last.open()
    const requestId = net.last.sent.at(-1)?.requestId
    net.last.push({ type: 'snapshot', requestId, viewId: TIMER_VIEW_ID, epoch, seq: 0, available: true, model: current, schemaVersion: 1 })
  }
  session.start()
  sync(1)
  const actions = createTimerActions(session, capabilities)
  return {
    net,
    session,
    actions,
    sync,
    press: (id: string) => actions.press(id),
    view: (slot: Slot) => read(actions.view)[slot],
    /** A slot's status, observed state, remaining time, note, and the verbs that take a press. */
    see: (slot: Slot) => {
      const { status, reading, remaining, note, enabled } = read(actions.view)[slot]
      return [status, reading?.state ?? null, remaining, note, enabled.join(' ')]
    },
    commands: () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command'),
    diff: (seq: number, changes: Model, removed: string[] = [], epoch = 1) => net.last.push({ type: 'diff', epoch, seq, changes, removed }),
    result: (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status }),
  }
}

test('nine buttons, each on its own slot, send one exact action with the episode only', () => {
  assert.deepEqual(BUTTONS.map((button) => [button.id, button.actionId]), [
    ['timer1-add', 'timer1.add'], ['timer1-cancel', 'timer1.cancel'], ['timer1-stop', 'timer1.stop'],
    ['timer2-add', 'timer2.add'], ['timer2-cancel', 'timer2.cancel'], ['timer2-stop', 'timer2.stop'],
    ['timer3-add', 'timer3.add'], ['timer3-cancel', 'timer3.cancel'], ['timer3-stop', 'timer3.stop'],
  ])
  assert.deepEqual([0, 59.9, 245, 3600, 3725].map(formatRemaining), ['0:00', '0:59', '4:05', '1:00:00', '1:02:05'])
  const { session, press, view, see, commands, diff, result } = rig()
  // Running and paused timers offer +1 min and Cancel. A ringing one offers only Stop.
  assert.deepEqual(see(1), ['ready', 'active', '4:05', '', 'add cancel'])
  assert.deepEqual(see(2), ['ready', 'paused', '0:59', '', 'add cancel'])
  assert.deepEqual(see(3), ['ready', 'ringing', '0:00', '', 'stop'])
  assert.deepEqual([view(1).label, view(2).label, view(3).label], ['Running', 'Paused', 'Done'])
  for (const id of ['timer1-stop', 'timer2-stop', 'timer3-add', 'timer3-cancel', 'timer4-add', 'add']) assert.equal(press(id), false, id)
  assert.deepEqual(commands(), [])

  assert.equal(press('timer2-add'), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r2', epoch: 1, actionId: 'timer2.add', args: { episode: 'e2' } }])
  // Pending at once, nothing shown has changed, and no optimistic overlay is laid.
  assert.deepEqual(see(2), ['pending', 'paused', '0:59', '+1 min sent', ''])
  assert.equal(view(2).action, 'add')
  assert.deepEqual(read(session.state).display, read(session.state).model)
  // The whole slot is held while one of its commands is pending. The other slots are their own.
  for (const id of ['timer2-add', 'timer2-cancel', 'timer2-stop']) assert.equal(press(id), false, id)
  assert.deepEqual(see(1), ['ready', 'active', '4:05', '', 'add cancel'])
  assert.equal(press('timer1-add'), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r3', epoch: 1, actionId: 'timer1.add', args: { episode: 'e1' } })

  // Only the source moves what is shown: the acknowledgement does not, and nothing counts down here.
  result('r2', 'accepted')
  assert.deepEqual(see(2), ['pending', 'paused', '0:59', '+1 min sent', ''])
  mock.timers.tick(1000)
  assert.deepEqual(see(2), ['pending', 'paused', '0:59', '+1 min sent', ''])
  diff(1, { timer2: { state: 'paused', episode: 'e2', seconds: 119 } })
  result('r2', 'confirmed')
  assert.deepEqual(see(2), ['ready', 'paused', '1:59', '', 'add cancel'])
  assert.deepEqual(see(1), ['pending', 'active', '4:05', '+1 min sent', ''])
  assert.equal(commands().length, 2)
})

test('cancel needs a second press on the same timer strictly inside three seconds', () => {
  const { press, view, see, commands } = rig()
  assert.equal(CONFIRM_MS, 3000)
  assert.equal(press('timer1-cancel'), false)
  assert.deepEqual(see(1), ['armed', 'active', '4:05', 'Tap again to cancel', 'add cancel'])
  assert.equal(view(1).action, 'cancel')
  // Arming one slot arms no other: a first press there only arms it too.
  assert.equal(see(2)[0], 'ready')
  assert.equal(press('timer2-cancel'), false)
  assert.deepEqual(commands(), [])

  mock.timers.tick(CONFIRM_MS - 1)
  assert.equal(see(1)[0], 'armed')
  assert.equal(press('timer1-cancel'), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r2', epoch: 1, actionId: 'timer1.cancel', args: { episode: 'e1' } }])
  assert.deepEqual(see(1), ['pending', 'active', '4:05', 'Cancel sent', ''])

  // Slot 2 was armed at the same moment and is one millisecond from its limit.
  assert.equal(see(2)[0], 'armed')
  mock.timers.tick(1)
  assert.deepEqual(see(2), ['ready', 'paused', '0:59', '', 'add cancel'])
  // A press at the limit or after it is a first press again.
  assert.equal(press('timer2-cancel'), false)
  assert.equal(see(2)[0], 'armed')
  mock.timers.tick(CONFIRM_MS)
  assert.equal(see(2)[0], 'ready')
  assert.equal(commands().length, 1)
})

test('the cancel window is measured on the injected clock, and a late or backwards press only arms again', () => {
  const { net, session } = rig()
  let at = 0
  const actions = createTimerActions(session, GRANTS, () => at)
  const status = () => read(actions.view)[1].status
  for (const elapsed of [CONFIRM_MS, CONFIRM_MS + 1, -1]) {
    assert.equal(actions.press('timer1-cancel'), false)
    at += elapsed
    assert.equal(actions.press('timer1-cancel'), false, `${elapsed} ms`)
    assert.equal(status(), 'armed', 're-armed, from the late press')
    at += CONFIRM_MS - 1
    assert.equal(actions.press('timer1-cancel'), true)
    assert.equal(read(session.state).pendingActions.length, 1)
    mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
    net.last.push({ type: 'heartbeat', id: `h${elapsed}`, available: true })
    assert.equal(status(), 'fault')
  }
  // Removed controls take no press and leave no timer behind.
  assert.equal(actions.press('timer2-cancel'), false)
  actions.destroy()
  assert.equal(actions.press('timer2-cancel'), false)
  assert.equal(actions.press('timer2-add'), false)
  mock.timers.tick(CONFIRM_MS)
  assert.equal(read(actions.view)[2].status, 'armed', 'nothing is published after the controls are removed')
})

test('an armed cancel ends when its timer is replaced, changes state, or the epoch or view changes', () => {
  const changes: Record<string, (r: ReturnType<typeof rig>) => void> = {
    'a new episode': (r) => r.diff(1, { timer1: active('e9') }),
    'a new state': (r) => r.diff(1, { timer1: { state: 'paused', episode: 'e1', seconds: 245 } }),
    'ringing': (r) => r.diff(1, { timer1: { state: 'ringing', episode: 'e1', seconds: 0 } }),
    'removal': (r) => r.diff(1, {}, ['timer1']),
    'a new epoch': (r) => {
      r.session.setView(TIMER_VIEW_ID)
      r.net.last.push({ type: 'snapshot', requestId: r.net.last.sent.at(-1)?.requestId, viewId: TIMER_VIEW_ID, epoch: 2, seq: 0, available: true, model: MODEL, schemaVersion: 1 })
    },
    'another view': (r) => r.session.setView('rooms'),
    'a lost link': (r) => r.net.last.drop(),
    'upstream down': (r) => r.net.last.push({ type: 'heartbeat', id: 'h1', available: false }),
    '+1 min': (r) => assert.equal(r.press('timer1-add'), true),
  }
  for (const [name, change] of Object.entries(changes)) {
    const r = rig()
    assert.equal(r.press('timer1-cancel'), false)
    assert.equal(r.press('timer2-cancel'), false)
    change(r)
    assert.notEqual(r.see(1)[0], 'armed', name)
    assert.equal(r.commands().filter((frame) => frame.actionId !== 'timer1.add').length, 0, name)
    r.actions.destroy()
  }

  // A timer replaced while its cancel was armed: the next press arms the new one, and only a second sends for it.
  const { press, see, commands, diff } = rig()
  press('timer1-cancel')
  diff(1, { timer1: active('e9', 600), timer2: { state: 'paused', episode: 'e2', seconds: 58 } })
  assert.deepEqual(see(1), ['ready', 'active', '10:00', '', 'add cancel'])
  assert.equal(press('timer1-cancel'), false)
  assert.deepEqual(commands(), [])
  // A new remaining time is the same timer, so it does not disarm.
  diff(2, { timer1: active('e9', 599) })
  assert.deepEqual(see(1), ['armed', 'active', '9:59', 'Tap again to cancel', 'add cancel'])
  assert.equal(press('timer1-cancel'), true)
  assert.deepEqual(commands().map((frame) => [frame.actionId, frame.args]), [['timer1.cancel', { episode: 'e9' }]])
})

test('a ringing timer stops on one press, and only it', () => {
  const ringing: Model = { ...MODEL, timer1: { state: 'ringing', episode: 'e1', seconds: 0 } }
  const { press, see, commands, diff, result } = rig(ringing)
  assert.equal(press('timer3-stop'), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r2', epoch: 1, actionId: 'timer3.stop', args: { episode: 'e3' } }])
  assert.deepEqual(see(3), ['pending', 'ringing', '0:00', 'Stop sent', ''])
  // More taps while it is pending send nothing, and the other ringing timer keeps ringing.
  for (let tap = 0; tap < 3; tap += 1) assert.equal(press('timer3-stop'), false)
  assert.deepEqual(see(1), ['ready', 'ringing', '0:00', '', 'stop'])
  result('r2', 'accepted')
  diff(1, { timer3: { state: 'idle', episode: 'e3', seconds: 0 } })
  result('r2', 'confirmed')
  // An idle timer and an absent one offer nothing.
  assert.deepEqual(see(3), ['ready', 'idle', '0:00', '', ''])
  diff(2, {}, ['timer3'])
  assert.deepEqual(see(3), ['missing', null, '', '', ''])
  for (const id of ['timer3-stop', 'timer3-add', 'timer3-cancel']) assert.equal(press(id), false, id)
  assert.equal(commands().length, 1)
})

test('a command that fails is shown as a fault on its slot and is never sent again', () => {
  for (const ending of ['rejected', 'error', 'timeout'] as const) {
    const { net, press, view, see, commands, diff, result } = rig()
    press('timer1-cancel')
    assert.equal(press('timer1-cancel'), true)
    if (ending === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
    else result('r2', ending)
    assert.deepEqual([view(1).status, view(1).reason, view(1).action], ['fault', ending, 'cancel'], ending)
    assert.deepEqual(see(1).slice(1), ['active', '4:05', { rejected: 'Not accepted', error: 'Failed', timeout: 'No confirmation' }[ending], 'add cancel'])
    assert.equal(see(2)[0], 'ready', 'the fault is on one slot')
    // The fault outlives the session's own feedback, and time alone sends nothing.
    net.last.push({ type: 'heartbeat', id: 'h1', available: true })
    mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
    assert.equal(view(1).status, 'fault')
    assert.equal(commands().length, 1, 'no retry')
    // A cancel after a fault starts over: it needs both presses again.
    assert.equal(press('timer1-cancel'), false)
    assert.equal(view(1).status, 'armed')
    net.last.push({ type: 'heartbeat', id: 'h2', available: true })
    mock.timers.tick(CONFIRM_MS)
    assert.equal(view(1).status, 'fault')
    // A new run of the timer ends the fault. A new remaining time does not.
    diff(1, { timer1: active('e1', 244) })
    assert.equal(view(1).status, 'fault')
    diff(2, { timer1: active('e9') })
    assert.equal(view(1).status, 'ready')
    assert.equal(commands().length, 1)
  }
})

test('nothing is sent while stale, offline, out of view or denied, and a lost command is a fault', () => {
  const { net, session, sync, press, view, see, commands } = rig()
  assert.equal(press('timer3-stop'), true)
  net.last.drop()
  // The last readings stay up as stale. Nothing takes a press.
  assert.deepEqual(see(1), ['stale', 'active', '4:05', 'Last known', ''])
  assert.deepEqual(see(3), ['stale', 'ringing', '0:00', 'Last known', ''])
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  sync(2)
  // Back on a new epoch: the command lost with the link is a fault, and it was not replayed.
  assert.deepEqual([view(3).status, view(3).reason, view(3).action], ['fault', 'disconnected', 'stop'])
  assert.deepEqual(see(1), ['ready', 'active', '4:05', '', 'add cancel'])
  assert.deepEqual(commands().map((frame) => [frame.epoch, frame.actionId]), [[1, 'timer3.stop']])
  // The next press goes out on the new epoch.
  assert.equal(press('timer3-stop'), true)
  assert.deepEqual(commands().map((frame) => [frame.epoch, frame.actionId]), [[1, 'timer3.stop'], [2, 'timer3.stop']])

  // Upstream down: the reading is the last known and nothing is taken.
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.deepEqual(see(1), ['stale', 'active', '4:05', 'Last known', ''])
  assert.equal(view(3).status, 'stale')
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)

  // Another view: nothing is shown and nothing is taken, before and after its snapshot.
  const away = rig()
  away.session.setView('rooms')
  for (const slot of SLOTS) assert.deepEqual(away.see(slot), ['missing', null, '', '', ''], `slot ${slot}`)
  away.net.last.push({ type: 'snapshot', requestId: away.net.last.sent.at(-1)?.requestId, viewId: 'rooms', epoch: 2, seq: 0, available: true, model: MODEL, schemaVersion: 1 })
  for (const slot of SLOTS) assert.equal(away.view(slot).status, 'missing')
  for (const button of BUTTONS) assert.equal(away.press(button.id), false, button.id)
  assert.deepEqual(away.commands(), [])

  // A display the gateway refuses is denied whatever it was granted.
  net.last.handlers.onClose(4403)
  for (const slot of SLOTS) assert.deepEqual(see(slot), ['denied', null, '', 'Not enabled here', ''], `slot ${slot}`)
  for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
  assert.equal(commands().length, 2)
  assert.equal(read(session.state).denied, true)
})

test('a button without an exact grant is never enabled, and entries that are not timers are missing', () => {
  const some = rig(MODEL, ['timer1.add', 'timer1.*', 'timer2', 'timer3.stop ', 'timer.cancel', '*'])
  assert.deepEqual(some.see(1), ['ready', 'active', '4:05', '', 'add'])
  assert.deepEqual(some.see(2), ['denied', 'paused', '0:59', 'Not enabled here', ''])
  assert.deepEqual(some.see(3), ['denied', 'ringing', '0:00', 'Not enabled here', ''])
  for (const id of ['timer1-cancel', 'timer2-add', 'timer3-stop']) assert.equal(some.press(id), false, id)
  assert.equal(some.press('timer1-add'), true)
  assert.deepEqual(some.commands().map((frame) => frame.actionId), ['timer1.add'])

  const bad: Model[] = [
    { state: 'done', episode: 'e1', seconds: 5 },
    { state: 'active', episode: '', seconds: 5 },
    { state: 'active', seconds: 5 },
    { state: 'active', episode: 7, seconds: 5 },
    active('bad episode'), active('x'.repeat(33)), active('e1', 5.2), active('e1', 43_201),
    { state: 'active', episode: 'e1', seconds: -1 },
    { state: 'active', episode: 'e1', seconds: '5' },
    { state: 'toString', episode: 'e1', seconds: 5 },
  ]
  for (const entry of bad) {
    const { see, press, commands } = rig({ timer1: entry, timer2: 'active', timer3: [entry] })
    for (const slot of SLOTS) assert.deepEqual(see(slot), ['missing', null, '', '', ''], JSON.stringify(entry))
    for (const button of BUTTONS) assert.equal(press(button.id), false, button.id)
    assert.deepEqual(commands(), [])
  }
})

test('the component compiles clean on theme roles, keeps the agreed hooks and stays test code', () => {
  const dir = new URL('./timer-actions/', import.meta.url)
  const sources = Object.fromEntries(readdirSync(dir).map((name) => [name, readFileSync(new URL(name, dir), 'utf8')]))
  assert.deepEqual(Object.keys(sources).sort(), ['TimerActions.svelte', 'mount.ts', 'timer-actions.ts'])
  for (const [name, source] of Object.entries(sources)) {
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setInterval|Audio|Storage\b|callService|console\.|https?:\/\/|\{@html|runtime/, name)
  }
  assert.equal(sources['timer-actions.ts'].match(/setTimeout\(/g)?.length, 1, 'one timer: the end of the cancel window')
  assert.doesNotMatch(sources['TimerActions.svelte'] + sources['mount.ts'], /setTimeout|Date\b/)
  assert.match(sources['mount.ts'], /export function mountTimerActions\(target: Element, props: TimerActionsProps\): \(\) => Promise<void>/)
  assert.match(sources['timer-actions.ts'], /^import type \{[^}]+\} from '..\/..\/src\/core\/session.ts'$/m)
  assert.match(sources['timer-actions.ts'], /session\.command\(button\.actionId, \{ episode: reading\.episode \}\)/)
  assert.equal(sources['timer-actions.ts'].match(/\.command\(/g)?.length, 1, 'one place sends, and it passes no overlay')

  const component = sources['TimerActions.svelte']
  for (const hook of ['data-testid="timer{slot}-status"', 'data-status={timer.status}', 'data-state={timer.reading?.state}', 'data-testid={button.id}', 'disabled={!timer.enabled.includes(button.verb)}']) {
    assert.ok(component.includes(hook), hook)
  }
  assert.equal(component.match(/onclick=/g)?.length, 1, 'one handler, and it only presses the button it is on')
  const { warnings, css } = compile(component, { filename: 'TimerActions.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  const app = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const roles = [...(css?.code ?? '').matchAll(/var\((--[a-z-]+)\)/g)].map((match) => match[1])
  assert.ok(roles.length > 10)
  for (const role of roles) assert.ok(app.includes(`${role}:`), `${role} is a theme role`)
  assert.doesNotMatch(css?.code ?? '', /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|color-mix|var\([^)]*,|transition|animation/i)

  const src = new URL('../src/', import.meta.url)
  for (const entry of readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|mountTimerActions|createTimerActions/, `${entry.name} does not reach into the tests`)
  }
})

test('a minute can only be added within the existing twelve-hour remaining limit', () => {
  const { press, diff, commands } = rig({ timer1: active('e1', 43_141) })
  assert.equal(press('timer1-add'), false)
  assert.deepEqual(commands(), [])
  diff(1, { timer1: active('e1', 43_140) })
  assert.equal(press('timer1-add'), true)
})

test('an add failure stays visible across a pause in the same run', () => {
  for (const reason of ['error', 'timeout'] as const) {
    const { press, diff, result, view, commands } = rig()
    assert.equal(press('timer1-add'), true)
    diff(1, { timer1: { state: 'paused', episode: 'e1', seconds: 243 } })
    assert.equal(view(1).status, 'pending')
    if (reason === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
    else result('r2', reason)
    assert.deepEqual([view(1).status, view(1).reason, view(1).action], ['fault', reason, 'add'])
    diff(2, { timer1: active('e1') })
    assert.equal(view(1).status, 'fault')
    diff(3, { timer1: active('e2') })
    assert.equal(view(1).status, 'ready')
    assert.equal(commands().length, 1)
  }
})
