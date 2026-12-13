import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { PanelSession } from '../src/core/session.ts'
import { MockNet, read, snapshot } from './helpers.ts'

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

function boot(initialViewId = 'home') {
  const net = new MockNet()
  const reconnects: number[] = []
  let next = 0
  const session = new PanelSession({
    connect: net.connect,
    initialViewId,
    newRequestId: () => `r${++next}`,
    random: () => 1,
    onReconnect: (ms) => reconnects.push(ms),
  })
  session.start()
  return { net, session, reconnects, state: () => read(session.state) }
}

function live() {
  const ctx = boot()
  ctx.net.last.open()
  ctx.net.last.push(snapshot('r1', 'home', 1))
  return ctx
}

const lampOn = { lamp: { on: true } }
const lampOff = { lamp: { on: false } }

test('hello offers protocol 1 and the home view, and controls wait for its snapshot', () => {
  const { net, state } = boot()
  assert.equal(state().phase, 'connecting')
  assert.equal(state().controlsEnabled, false)

  net.last.open()
  assert.deepEqual(net.last.sent, [{ type: 'hello', version: 1, viewId: 'home', requestId: 'r1' }])
  assert.equal(state().phase, 'syncing')
  assert.equal(state().controlsEnabled, false)

  net.last.push(snapshot('r1', 'home', 1))
  const s = state()
  assert.equal(s.phase, 'live')
  assert.equal(s.viewId, 'home')
  assert.equal(s.epoch, 1)
  assert.equal(s.seq, 0)
  assert.deepEqual(s.model, lampOff)
  assert.equal(s.controlsEnabled, true)
  assert.equal(s.stale, false)
})

test('a deep link sends hello for home, then a view request, and only the latest activates', () => {
  const { net, state } = boot('rooms/kitchen')
  net.last.open()
  assert.deepEqual(net.last.sent, [
    { type: 'hello', version: 1, viewId: 'home', requestId: 'r1' },
    { type: 'view', viewId: 'rooms/kitchen', requestId: 'r2' },
  ])

  net.last.push(snapshot('r1', 'home', 1, true))
  assert.equal(state().phase, 'syncing')
  assert.equal(state().model, null)

  net.last.push(snapshot('r2', 'rooms/kitchen', 2))
  assert.equal(state().phase, 'live')
  assert.equal(state().viewId, 'rooms/kitchen')
  assert.equal(state().epoch, 2)
})

test('rapid navigation: a delayed snapshot for an earlier request never replaces the model', () => {
  const { net, session, state } = live()
  session.setView('rooms')
  session.setView('rooms/kitchen')
  assert.deepEqual(net.last.sent.slice(1), [
    { type: 'view', viewId: 'rooms', requestId: 'r2' },
    { type: 'view', viewId: 'rooms/kitchen', requestId: 'r3' },
  ])
  assert.equal(state().controlsEnabled, false)

  net.last.push(snapshot('r2', 'rooms', 2, true))
  assert.equal(state().phase, 'syncing')
  assert.equal(state().viewId, 'home')
  assert.deepEqual(state().model, lampOff)

  // Right request ID with the wrong view, and the right pair on a stale epoch, are both refused.
  net.last.push(snapshot('r3', 'rooms', 3, true))
  net.last.push(snapshot('r3', 'rooms/kitchen', 1, true))
  assert.equal(state().phase, 'syncing')

  net.last.push(snapshot('r3', 'rooms/kitchen', 3))
  assert.equal(state().phase, 'live')
  assert.equal(state().viewId, 'rooms/kitchen')
  assert.equal(state().epoch, 3)
  assert.equal(state().controlsEnabled, true)

  // A replay of the accepted snapshot, or of an older one, changes nothing.
  net.last.push(snapshot('r3', 'rooms/kitchen', 3, true))
  net.last.push(snapshot('r1', 'home', 1, true))
  assert.deepEqual(state().model, lampOff)
  assert.equal(state().viewId, 'rooms/kitchen')
})

test('navigating to the view that is already live sends nothing', () => {
  const { net, session } = live()
  session.setView('home')
  assert.equal(net.last.sent.length, 1)
})

test('diffs apply only in contiguous order for the active epoch', () => {
  const { net, state } = live()
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: { ...lampOn, extra: { n: 1 } }, removed: [] })
  assert.deepEqual(state().model, { lamp: { on: true }, extra: { n: 1 } })
  assert.equal(state().seq, 1)

  net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: {}, removed: ['extra'] })
  assert.deepEqual(state().model, lampOn)

  // Wrong epoch and a duplicate sequence are ignored without a resync.
  net.last.push({ type: 'diff', epoch: 2, seq: 3, changes: lampOff, removed: [] })
  net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: lampOff, removed: [] })
  assert.deepEqual(state().model, lampOn)
  assert.equal(state().seq, 2)
  assert.equal(net.last.sent.length, 1)
})

test('a sequence gap requests a fresh snapshot and holds controls until it arrives', () => {
  const { net, state } = live()
  net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: lampOn, removed: [] })
  assert.deepEqual(state().model, lampOff)
  assert.deepEqual(net.last.sent.at(-1), { type: 'view', viewId: 'home', requestId: 'r2' })
  assert.equal(state().phase, 'syncing')
  assert.equal(state().controlsEnabled, false)

  // Diffs for the old stream are ignored while the snapshot is outstanding.
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  assert.deepEqual(state().model, lampOff)

  net.last.push(snapshot('r2', 'home', 2, true))
  assert.deepEqual(state().model, lampOn)
  assert.equal(state().epoch, 2)
  assert.equal(state().controlsEnabled, true)
  assert.equal(state().stats.resyncs, 1)
})

test('heartbeat is echoed unchanged and carries upstream availability', () => {
  const { net, state } = live()
  net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  assert.deepEqual(net.last.sent.at(-1), { type: 'heartbeat', id: 'h1', available: true })
  assert.equal(state().controlsEnabled, true)

  net.last.push({ type: 'heartbeat', id: 'h2', available: false })
  assert.deepEqual(net.last.sent.at(-1), { type: 'heartbeat', id: 'h2', available: false })
  assert.equal(state().available, false)
  assert.equal(state().controlsEnabled, false)
  assert.equal(state().stale, false)

  net.last.push({ type: 'heartbeat', id: 'h3', available: true })
  assert.equal(state().controlsEnabled, true)
})

test('a snapshot that reports upstream unavailable keeps controls disabled', () => {
  const { net, state } = boot()
  net.last.open()
  net.last.push(snapshot('r1', 'home', 1, false, false))
  assert.equal(state().phase, 'live')
  assert.equal(state().controlsEnabled, false)
})

test('lost liveness shows stale inside ten seconds and reconnects', () => {
  const { net, state } = live()
  mock.timers.tick(7000)
  net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  mock.timers.tick(7999)
  assert.equal(state().stale, false)
  mock.timers.tick(1)
  assert.equal(state().stale, true)
  assert.equal(state().phase, 'offline')
  assert.equal(state().controlsEnabled, false)
  assert.deepEqual(state().model, lampOff)
  assert.equal(net.sockets[0].closed, true)
  mock.timers.tick(250)
  assert.equal(net.sockets.length, 2)
})

test('reconnect keeps retrying on a capped backoff with a single socket', () => {
  const { net, state, reconnects } = live()
  net.last.drop()
  assert.equal(state().phase, 'offline')
  assert.equal(state().stale, true)
  assert.equal(state().controlsEnabled, false)

  const waits = [250, 500, 1000, 2000, 2000, 2000]
  let count = 1
  for (const wait of waits) {
    mock.timers.tick(wait - 1)
    assert.equal(net.sockets.length, count)
    mock.timers.tick(1)
    count += 1
    assert.equal(net.sockets.length, count)
    assert.equal(net.openCount, 1)
    net.last.drop()
  }

  mock.timers.tick(2000)
  net.last.open()
  assert.deepEqual(net.last.sent, [{ type: 'hello', version: 1, viewId: 'home', requestId: 'r2' }])
  // A restarted gateway may count epochs from one again on the new connection.
  net.last.push(snapshot('r2', 'home', 1, true))
  assert.equal(state().phase, 'live')
  assert.equal(state().stale, false)
  assert.deepEqual(state().model, lampOn)
  assert.deepEqual(reconnects, [9750])
  assert.equal(state().stats.reconnects, 1)

  // After recovery the backoff starts from its base again.
  net.last.drop()
  mock.timers.tick(250)
  assert.equal(net.openCount, 1)
})

test('a stalled attempt times out and is retried', () => {
  const { net, state } = boot()
  mock.timers.tick(4999)
  assert.equal(net.sockets[0].closed, false)
  mock.timers.tick(1)
  assert.equal(net.sockets[0].closed, true)
  assert.equal(state().phase, 'offline')
  mock.timers.tick(250)
  assert.equal(net.sockets.length, 2)

  // An open socket whose snapshot never arrives is treated the same way.
  net.last.open()
  mock.timers.tick(5000)
  assert.equal(net.sockets[1].closed, true)
})

test('link return or wake reconnects at once, and events from a dead socket are ignored', () => {
  const { net, session, state } = live()
  const first = net.last
  first.drop()
  session.wake()
  assert.equal(net.sockets.length, 2)
  session.wake()
  assert.equal(net.sockets.length, 2)
  mock.timers.tick(2000)
  assert.equal(net.sockets.length, 2)

  first.handlers.onOpen()
  first.handlers.onMessage(JSON.stringify(snapshot('r1', 'home', 9, true)))
  first.handlers.onClose()
  assert.equal(state().phase, 'connecting')
  assert.equal(net.last.closed, false)

  net.last.open()
  net.last.push(snapshot('r2', 'home', 1))
  assert.equal(state().phase, 'live')
})

test('wake after sleep replaces a socket whose liveness is overdue', () => {
  const { net, session, state } = live()
  // Timers do not run during sleep: only the wall clock moves.
  mock.timers.setTime(1_000_000 + 60_000)
  session.wake()
  assert.equal(net.sockets[0].closed, true)
  assert.equal(net.sockets.length, 2)
  assert.equal(state().controlsEnabled, false)
  assert.equal(state().stale, true)
})

test('command shows pending at the tap and stays pending after acceptance', () => {
  const { net, session, state } = live()
  const id = session.command('lamp.set', { on: true }, lampOn)
  assert.equal(id, 'r2')
  assert.deepEqual(net.last.sent.at(-1), {
    type: 'command',
    requestId: 'r2',
    epoch: 1,
    actionId: 'lamp.set',
    args: { on: true },
  })
  assert.deepEqual(state().pendingActions, ['lamp.set'])
  assert.deepEqual(state().display, lampOn)
  assert.deepEqual(state().model, lampOff)

  net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
  assert.deepEqual(state().pendingActions, ['lamp.set'])

  // A second tap on the pending action sends nothing.
  assert.equal(session.command('lamp.set', { on: false }, lampOff), null)
  assert.equal(net.last.sent.length, 2)

  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().display, lampOn)
  assert.equal(state().feedback, null)

  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  assert.deepEqual(state().model, lampOn)
  mock.timers.tick(3000)
  assert.deepEqual(state().display, lampOn)
  assert.equal(state().feedback, null)
})

for (const status of ['rejected', 'error'] as const) {
  test(`a ${status} result clears pending, reverts and shows feedback`, () => {
    const { net, session, state } = live()
    session.command('lamp.set', { on: true }, lampOn)
    net.last.push({ type: 'result', requestId: 'r2', status })
    assert.deepEqual(state().pendingActions, [])
    assert.deepEqual(state().display, lampOff)
    assert.equal(state().feedback?.reason, status)
    assert.equal(state().feedback?.actionId, 'lamp.set')
  })
}

test('no confirmation inside three seconds reverts, and later state still applies', () => {
  const { net, session, state } = live()
  session.command('lamp.set', { on: true }, lampOn)
  net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
  mock.timers.tick(2999)
  assert.deepEqual(state().display, lampOn)
  mock.timers.tick(1)
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().display, lampOff)
  assert.equal(state().feedback?.reason, 'timeout')

  // A late result is ignored. Authoritative state arriving later still wins.
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.deepEqual(state().display, lampOff)
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  assert.deepEqual(state().display, lampOn)

  mock.timers.tick(5000)
  assert.equal(state().feedback, null)
})

test('a disconnect clears pending with feedback and the command is never replayed', () => {
  const { net, session, state } = live()
  session.command('lamp.set', { on: true }, lampOn)
  net.last.drop()
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().display, lampOff)
  assert.equal(state().feedback?.reason, 'disconnected')

  mock.timers.tick(250)
  net.last.open()
  net.last.push(snapshot('r3', 'home', 1))
  mock.timers.tick(4000)
  net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  assert.deepEqual(
    net.last.sent.map((frame) => frame.type),
    ['hello', 'heartbeat'],
  )
})

test('commands are refused without a frame whenever controls are disabled', () => {
  const { net, session } = boot()
  assert.equal(session.command('lamp.set', { on: true }, lampOn), null)
  net.last.open()
  assert.equal(session.command('lamp.set', { on: true }, lampOn), null)
  net.last.push(snapshot('r1', 'home', 1))
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.equal(session.command('lamp.set', { on: true }, lampOn), null)
  session.setView('rooms')
  assert.equal(session.command('lamp.set', { on: true }, lampOn), null)
  assert.equal(net.last.sent.filter((frame) => frame.type === 'command').length, 0)
})

test('an optimistic value from another epoch is not shown after navigation', () => {
  const { net, session, state } = live()
  session.command('lamp.set', { on: true }, lampOn)
  session.setView('rooms')
  net.last.push(snapshot('r3', 'rooms', 2))
  assert.deepEqual(state().display, lampOff)
  net.last.push({ type: 'result', requestId: 'r2', status: 'rejected' })
  assert.equal(state().feedback?.reason, 'rejected')
})

test('malformed and unknown frames are counted and change nothing', () => {
  const { net, state } = live()
  const before = state()
  net.last.push('not json')
  net.last.push({ type: 'snapshot', requestId: 'r1', viewId: 'home', epoch: 0, seq: 0, available: true, model: {}, schemaVersion: 1 })
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: [], removed: [] })
  net.last.push({ type: 'result', requestId: 'r9', status: 'maybe' })
  net.last.push({ type: 'reboot' })
  const after = state()
  assert.deepEqual(after.model, before.model)
  assert.equal(after.seq, 0)
  assert.equal(after.phase, 'live')
  assert.equal(after.stats.dropped, 5)
})

test('telemetry is sent only on a live session', () => {
  const { net, session } = boot()
  assert.equal(session.sendTelemetry({ tapCount: 1 }), false)
  net.last.open()
  net.last.push(snapshot('r1', 'home', 1))
  assert.equal(session.sendTelemetry({ tapCount: 1 }), true)
  assert.deepEqual(net.last.sent.at(-1), { type: 'telemetry', metrics: { tapCount: 1 } })
})

test('stop closes the socket and cancels every timer', () => {
  const { net, session } = live()
  session.stop()
  assert.equal(net.last.closed, true)
  mock.timers.tick(60_000)
  assert.equal(net.sockets.length, 1)
})
