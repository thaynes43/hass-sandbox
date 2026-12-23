import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import { TRANSPORT_VIEW_ID, createTransport, type Speaker } from './transport/playback.ts'

// Offline speaker transport (OP1190). Every model and ID here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const MODEL: Model = { kitchen: { state: 'paused' }, den: { state: 'playing' } }
const GRANTS: readonly string[] = ['kitchen.playback', 'den.playback']

/** A real session on the room view over a mock socket, with the one control bound to it. */
function rig(model: Model = MODEL, capabilities: readonly string[] = GRANTS) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({
    connect: net.connect,
    initialViewId: TRANSPORT_VIEW_ID,
    newRequestId: () => `r${++next}`,
    random: () => 1,
  })
  /** Opens the newest socket and answers its view request with a snapshot. */
  const sync = (epoch: number, current: Model = model) => {
    net.last.open()
    const requestId = net.last.sent.at(-1)?.requestId
    net.last.push({ type: 'snapshot', requestId, viewId: TRANSPORT_VIEW_ID, epoch, seq: 0, available: true, model: current, schemaVersion: 1 })
  }
  session.start()
  sync(1)
  const transport = createTransport(session, capabilities)
  return {
    net,
    session,
    transport,
    sync,
    view: () => read(transport.view),
    /** Selected speaker, status, observed value, note, what a press asks for, and whether it is taken. */
    see: () => {
      const { selected, status, value, note, action, canPress } = read(transport.view)
      return [selected, status, value, note, action, canPress]
    },
    commands: () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command'),
    diff: (seq: number, changes: Model, removed: string[] = []) => net.last.push({ type: 'diff', epoch: 1, seq, changes, removed }),
    result: (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status }),
  }
}

test('selecting a speaker sends nothing, and a press sends one typed command to the speaker selected', () => {
  const { net, session, transport, see, commands, diff, result } = rig()
  assert.deepEqual(see(), ['kitchen', 'ready', 'Paused', '', 'Play', true])

  const sent = structuredClone(net.last.sent)
  // Selection, a repeat of it and a speaker that does not exist: no frame leaves.
  assert.equal(transport.select('den'), true)
  assert.equal(transport.select('den'), false)
  assert.equal(transport.select('attic' as Speaker), false)
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])
  assert.deepEqual(net.last.sent, sent)
  assert.deepEqual(commands(), [])

  assert.equal(transport.press(), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'den.playback', args: { playing: false } }])
  // Pending at once, the state shown is still the observed one, and no optimistic overlay is laid.
  assert.deepEqual(see(), ['den', 'pending', 'Playing', 'Pausing', 'Pause', false])
  assert.deepEqual(read(session.state).display, read(session.state).model)
  // A second press while pending is not taken.
  assert.equal(transport.press(), false)
  assert.equal(commands().length, 1)

  // Neither the acknowledgement nor the confirmation is read as paused: only the model is.
  result('r3', 'accepted')
  assert.deepEqual(see(), ['den', 'pending', 'Playing', 'Pausing', 'Pause', false])
  result('r3', 'confirmed')
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])
  diff(1, { den: { state: 'paused' } })
  assert.deepEqual(see(), ['den', 'ready', 'Paused', '', 'Play', true])

  // The next press asks for the opposite of what the model says. An idle speaker is asked to play.
  diff(2, { den: { state: 'idle' } })
  assert.deepEqual(see(), ['den', 'ready', 'Idle', '', 'Play', true])
  assert.equal(transport.press(), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'den.playback', args: { playing: true } })

  // After destroy nothing is selected or sent.
  transport.destroy()
  assert.equal(transport.select('kitchen'), false)
  assert.equal(transport.press(), false)
  assert.equal(commands().length, 2)
})

test('a command in flight stays with its speaker when the selection changes', () => {
  const { transport, see, commands, result } = rig()
  assert.equal(transport.press(), true)
  assert.deepEqual(see(), ['kitchen', 'pending', 'Paused', 'Starting', 'Play', false])

  // The other speaker shows its own state, and choosing it neither sends nor moves anything.
  assert.equal(transport.select('den'), true)
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])
  assert.deepEqual(commands().map((frame) => [frame.actionId, frame.args]), [['kitchen.playback', { playing: true }]])

  // Its own press is its own command. The kitchen's rejection is not shown on the den.
  assert.equal(transport.press(), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'den.playback', args: { playing: false } })
  result('r3', 'rejected')
  assert.deepEqual(see(), ['den', 'pending', 'Playing', 'Pausing', 'Pause', false])
  result('r4', 'confirmed')
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])

  // Back on the kitchen the rejection is still there, and it is not retried.
  assert.equal(transport.select('kitchen'), true)
  assert.deepEqual(see(), ['kitchen', 'fault', 'Paused', 'Not accepted', 'Play', true])

  // A timeout that lands while the other speaker is selected also stays with the kitchen.
  assert.equal(transport.press(), true)
  transport.select('den')
  mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])
  transport.select('kitchen')
  assert.deepEqual(see(), ['kitchen', 'fault', 'Paused', 'No confirmation', 'Play', true])
  assert.equal(commands().length, 3)
})

test('a rejection, an error and a timeout each end as their own fault, show the observed state and retry nothing', () => {
  for (const [ending, note] of [['rejected', 'Not accepted'], ['error', 'Failed'], ['timeout', 'No confirmation']] as const) {
    const { net, transport, view, see, commands, result } = rig()
    transport.press()
    result('r3', 'accepted')
    if (ending === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
    else result('r3', ending)
    assert.deepEqual(see(), ['kitchen', 'fault', 'Paused', note, 'Play', true], ending)
    assert.equal(view().reason, ending)
    // An inbound frame keeps the link live while the session's own feedback expires.
    net.last.push({ type: 'heartbeat', id: 'h1', available: true })
    mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
    assert.equal(view().status, 'fault', 'the fault outlives the session feedback')
    assert.equal(commands().length, 1, ending)

    // A late result for the ended command changes nothing. The next press starts clean.
    result('r3', 'confirmed')
    assert.equal(view().status, 'fault', ending)
    assert.equal(transport.press(), true)
    assert.deepEqual(see(), ['kitchen', 'pending', 'Paused', 'Starting', 'Play', false], ending)
    assert.equal(view().reason, null)
  }
})

test('a speaker without an exact grant is denied and is never sent a command', () => {
  for (const capabilities of [['den.playback'], ['kitchen.*', 'playback', 'kitchen.playback.set', ' kitchen.playback'], []]) {
    const { transport, see, commands } = rig(MODEL, capabilities)
    assert.deepEqual(see(), ['kitchen', 'denied', 'Paused', 'Not enabled here', 'Play', false])
    assert.equal(transport.press(), false)
    transport.select('den')
    assert.equal(see()[1], capabilities.includes('den.playback') ? 'ready' : 'denied')
    assert.equal(commands().length, 0)
  }
  // A display the gateway refuses is denied whatever it was granted.
  const { net, transport, see, commands } = rig()
  net.last.handlers.onClose(4403)
  assert.deepEqual(see(), ['kitchen', 'denied', 'Unavailable', 'Not enabled here', 'Play', false])
  assert.equal(transport.press(), false)
  assert.equal(commands().length, 0)
})

test('a missing, invalid or buffering speaker takes no press', () => {
  const { net, session, transport, see, commands, diff } = rig({ kitchen: { state: 'stopped' }, den: { state: 'buffering' } })
  assert.deepEqual(see(), ['kitchen', 'missing', 'Unavailable', '', 'Play', false])
  assert.equal(transport.press(), false)
  transport.select('den')
  assert.deepEqual(see(), ['den', 'buffering', 'Buffering', '', 'Play', false])
  assert.equal(transport.press(), false)

  // The model decides: buffering ends, the entry goes, the entry comes back.
  diff(1, { den: { state: 'playing' } })
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])
  diff(2, {}, ['den'])
  assert.deepEqual(see(), ['den', 'missing', 'Unavailable', '', 'Play', false])
  diff(3, { den: { state: 'paused' }, kitchen: 'playing' })
  assert.deepEqual(see(), ['den', 'ready', 'Paused', '', 'Play', true])
  transport.select('kitchen')
  assert.equal(see()[1], 'missing', 'an entry that is not an object is not a reading')

  // Upstream down, and a view that is not the room, leave nothing to press.
  transport.select('den')
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.deepEqual(see(), ['den', 'missing', 'Unavailable', '', 'Play', false])
  const other = rig()
  other.session.setView('home')
  assert.deepEqual(other.see(), ['kitchen', 'missing', 'Unavailable', '', 'Play', false])
  assert.equal(other.transport.press(), false)
  assert.equal(commands().length + other.commands().length, 0)
  session.stop()
})

test('a lost link shows the last state as stale, ends a command in flight as a fault and replays nothing', () => {
  const { net, transport, sync, see, commands } = rig()
  transport.press()
  transport.select('den')
  net.last.drop()
  assert.deepEqual(see(), ['den', 'stale', 'Playing', 'Last known', 'Pause', false])
  assert.equal(transport.press(), false)
  transport.select('kitchen')
  assert.deepEqual(see(), ['kitchen', 'stale', 'Paused', 'Last known', 'Play', false])

  // Reconnected: the kitchen's command is a fault, the den never had one, and no command was sent again.
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  sync(1)
  assert.deepEqual(see(), ['kitchen', 'fault', 'Paused', 'Connection lost', 'Play', true])
  transport.select('den')
  assert.deepEqual(see(), ['den', 'ready', 'Playing', '', 'Pause', true])
  assert.deepEqual(commands().map((frame) => frame.actionId), ['kitchen.playback'])
})

test('the component compiles clean on theme roles, keeps the agreed hooks and stays test code', () => {
  const dir = new URL('./transport/', import.meta.url)
  const sources = Object.fromEntries(readdirSync(dir).map((name) => [name, readFileSync(new URL(name, dir), 'utf8')]))
  assert.deepEqual(Object.keys(sources).sort(), ['Transport.svelte', 'mount.ts', 'playback.ts'])
  for (const [name, source] of Object.entries(sources)) {
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|Storage\b|callService|console\.|https?:\/\/|\{@html|runtime/, name)
  }
  assert.match(sources['mount.ts'], /export function mountTransport\(target: Element, props: TransportProps\): \(\) => Promise<void>/)
  assert.match(sources['playback.ts'], /^import type \{[^}]+\} from '..\/..\/src\/core\/session.ts'$/m)

  const component = sources['Transport.svelte']
  for (const hook of ['data-testid="select-{speaker}"', 'data-testid="playback"', 'data-testid="playback-status"', 'disabled={!view.canPress}']) {
    assert.ok(component.includes(hook), hook)
  }
  // Volume steps (OP1225): the agreed hooks, each button off exactly when its step is not taken.
  for (const hook of [
    'data-testid="volume-up"',
    'data-testid="volume-down"',
    'data-testid="volume-value"',
    'data-testid="volume-status"',
    'disabled={volume.up === null}',
    'disabled={volume.down === null}',
    '{#if view.volume}',
  ]) {
    assert.ok(component.includes(hook), hook)
  }
  assert.equal(component.match(/onclick=/g)?.length, 4, 'one selector handler, one playback handler and two volume steps')
  assert.deepEqual(component.match(/transport\?\.step\([^)]*\)/g), ['transport?.step(-1)', 'transport?.step(1)'])
  const { warnings, css } = compile(component, { filename: 'Transport.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  const app = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const roles = [...(css?.code ?? '').matchAll(/var\((--[a-z-]+)\)/g)].map((match) => match[1])
  assert.ok(roles.length > 10)
  for (const role of roles) assert.ok(app.includes(`${role}:`), `${role} is a theme role`)
  assert.doesNotMatch(css?.code ?? '', /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|color-mix|var\([^)]*,|transition|animation/i)

  const src = new URL('../src/', import.meta.url)
  for (const entry of readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|mountTransport|createTransport/, `${entry.name} does not reach into the tests`)
  }
})
