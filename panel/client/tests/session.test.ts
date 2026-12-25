import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS, ReadOnlyPanelSession } from '../src/core/session.ts'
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

test('hello names the build, and leaves it out for a gateway that refuses the field', () => {
  const net = new MockNet()
  let next = 0
  const session = new ReadOnlyPanelSession({
    connect: net.connect, build: '0.1.2+0a1b2c3d4e5f', newRequestId: () => `r${++next}`, random: () => 1,
  })
  const hello = { type: 'hello', version: 1, viewId: 'home' }
  const again = (code: number) => {
    net.last.handlers.onClose(code)
    mock.timers.tick(60_000)
    net.last.open()
  }
  session.start()
  net.last.open()
  assert.deepEqual(net.last.sent, [{ ...hello, requestId: 'r1', build: '0.1.2+0a1b2c3d4e5f' }])
  // A restart of the gateway is no reason to leave it out.
  again(1012)
  assert.deepEqual(net.last.sent, [{ ...hello, requestId: 'r2', build: '0.1.2+0a1b2c3d4e5f' }])
  again(4400)
  assert.equal(JSON.stringify(net.last.sent), JSON.stringify([{ ...hello, requestId: 'r3' }]))
})

test('the read-only session receives views, echoes heartbeats and drops unsolicited command results', () => {
  const net = new MockNet()
  let next = 0
  const session = new ReadOnlyPanelSession({ connect: net.connect, newRequestId: () => `r${++next}` })
  const state = () => read(session.state)
  session.start()
  net.last.open()
  net.last.push(snapshot('r1', 'home', 1))
  assert.equal(state().phase, 'live')
  assert.deepEqual(state().model, lampOff)
  assert.equal('command' in session, false)
  assert.equal('pendingActions' in state(), false)

  const heartbeat = { type: 'heartbeat', id: 'h1', available: true }
  net.last.push(heartbeat)
  assert.equal(session.sendTelemetry({ tapCount: 1, tapP95Ms: 12 }), true)
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.equal(state().stats.dropped, 1)
  assert.deepEqual(net.last.sent, [
    { type: 'hello', version: 1, viewId: 'home', requestId: 'r1' },
    heartbeat,
    { type: 'telemetry', metrics: { tapMs: 12 } },
  ])

  net.last.handlers.onClose(4403)
  assert.equal(state().denied, true)
  assert.equal(state().stale, true)
  assert.equal(state().model, null)
  assert.equal(state().viewId, null)
  session.stop()
})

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

const LEAVE_MS = DEFAULT_TIMINGS.leaveMs
const settled = async () => { for (let n = 0; n < 5; n++) await Promise.resolve() }
/** A live Home on which a command was given, and what ends it. */
function giving() {
  const ctx = live()
  let end = () => {}, fail = () => {}
  const command = ctx.session.finish(new Promise<void>((resolve, reject) => { end = resolve; fail = () => reject(new Error('busy')) }))
  command.catch(() => {})
  return { ...ctx, end, fail, asked: () => ctx.net.last.sent.slice(1) }
}
const kitchen = { type: 'view', viewId: 'rooms/kitchen', requestId: 'r2' }

test('the next view waits until a command given on this one has ended, however it ends', async () => {
  for (const how of ['end', 'fail'] as const) {
    const ctx = giving(), { net, session, state, asked } = ctx
    assert.equal(session.leaving, undefined, 'nobody is leaving yet')
    session.setView('rooms/kitchen')
    // For the page the change of view has begun, so nothing new is given on the old one.
    assert.deepEqual([state().requestedViewId, state().phase, state().asking, state().controlsEnabled], ['rooms/kitchen', 'syncing', true, false])
    assert.deepEqual([asked(), session.leaving], [[], 1])
    const before = state().model
    net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
    net.last.push(snapshot('r1', 'home', 2, true))
    assert.deepEqual([state().model, state().phase], [before, 'syncing'], 'nothing of the old view comes in')
    ctx[how]()
    await settled()
    assert.deepEqual([asked(), session.leaving], [[kitchen], undefined])
    mock.timers.tick(LEAVE_MS)
    assert.equal(asked().length, 1, 'and it is asked for once')
    net.last.push(snapshot('r2', 'rooms/kitchen', 3))
    assert.deepEqual([state().phase, state().viewId], ['live', 'rooms/kitchen'])
  }
})

test('a view does not wait long for a command, nor for one of an earlier view', async () => {
  const { session, asked, end, net } = giving()
  session.setView('rooms/kitchen')
  mock.timers.tick(LEAVE_MS - 1)
  assert.deepEqual(asked(), [])
  mock.timers.tick(1)
  assert.deepEqual([asked(), session.leaving], [[kitchen], undefined])
  // The gateway has left Home, so what is still on its way there holds nothing back.
  session.setView('rooms')
  assert.deepEqual([asked().length, session.leaving], [2, undefined])
  end()
  await settled()
  assert.equal(asked().length, 2)
  net.last.push(snapshot('r3', 'rooms', 2))
  session.setView('home')
  assert.equal(asked().length, 3, 'without a command it waits for nothing')
})

test('a command that never ends holds back one change of view, and none after it or on the next link', () => {
  const { net, session, asked } = giving()
  session.setView('rooms/kitchen')
  mock.timers.tick(LEAVE_MS)
  net.last.push(snapshot('r2', 'rooms/kitchen', 2))
  session.setView('rooms/living-room')
  assert.deepEqual(asked().map(({ viewId }) => viewId), ['rooms/kitchen', 'rooms/living-room'])

  const broken = giving()
  broken.net.last.handlers.onClose()
  mock.timers.tick(1000)
  broken.net.last.open()
  broken.net.last.push(snapshot('r2', 'home', 1))
  broken.session.setView('rooms/kitchen')
  assert.deepEqual(broken.asked().map(({ viewId }) => viewId), ['rooms/kitchen'])
})

test('of the views asked for while a command ends only the last is requested, also when that is the first again', async () => {
  for (const last of ['rooms', 'home']) {
    const { net, session, asked, end, state } = giving()
    let also = () => {}
    void session.finish(new Promise<void>(resolve => { also = resolve }))
    session.setView('rooms/kitchen')
    session.setView(last)
    // What the gateway says of Home by itself is not the answer to the view asked for now.
    net.last.push(snapshot('r1', 'home', 2, true))
    assert.deepEqual([state().phase, session.leaving], ['syncing', 1])
    end()
    await settled()
    assert.deepEqual(asked(), [], 'the other command is still on its way')
    also()
    await settled()
    assert.deepEqual(asked(), [{ ...kitchen, viewId: last }])
    assert.equal(state().phase, 'syncing')
  }
})

test('a broken link ends the wait, also for whoever came back to Home', () => {
  const { net, session } = giving()
  session.setView('rooms/kitchen')
  session.setView('home')
  net.last.handlers.onClose()
  mock.timers.tick(1000)
  net.last.open()
  net.last.push(snapshot('r2', 'home', 1))
  assert.equal(session.leaving, undefined)
  mock.timers.tick(LEAVE_MS)
  assert.deepEqual(net.last.sent.map(frame => frame.type), ['hello'])
})

test('after a broken link the next connection asks for the view itself', async () => {
  const { net, session, end } = giving()
  session.setView('rooms/kitchen')
  net.last.handlers.onClose()
  assert.equal(session.leaving, undefined)
  mock.timers.tick(1000)
  net.last.open()
  const frames = () => net.last.sent.map(frame => frame.type)
  assert.deepEqual(frames(), ['hello', 'view'])
  end()
  await settled()
  mock.timers.tick(LEAVE_MS)
  assert.deepEqual(frames(), ['hello', 'view'])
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

  // Upstream coming back does not make the pre-outage epoch usable again.
  net.last.push({ type: 'heartbeat', id: 'h3', available: true })
  assert.deepEqual(net.last.sent.at(-1), { type: 'heartbeat', id: 'h3', available: true })
  assert.equal(state().available, true)
  assert.equal(state().controlsEnabled, false)
})

// The gateway's recovery sequence (panel/gateway at f7ec213, "Recovery"): a probe
// with available:false, a probe with available:true, then a snapshot of the
// current view under a new epoch that reuses the requestId of the hello or view
// that opened the view.

test('recovery: the snapshot reusing the hello requestId under a newer epoch replaces the model', () => {
  const { net, session, state } = live()
  net.last.push({ type: 'heartbeat', id: 'hb-1', available: false })
  assert.equal(state().phase, 'live')
  assert.equal(state().controlsEnabled, false)
  assert.equal(session.command('lamp.set', { on: true }, lampOn), null)

  net.last.push({ type: 'heartbeat', id: 'hb-2', available: true })
  assert.equal(state().available, true)
  assert.equal(state().phase, 'syncing')
  assert.equal(state().controlsEnabled, false)
  assert.equal(session.command('lamp.set', { on: true }, lampOn), null)
  assert.equal(state().epoch, 1)

  net.last.push(snapshot('r1', 'home', 2, true))
  const s = state()
  assert.equal(s.phase, 'live')
  assert.equal(s.epoch, 2)
  assert.equal(s.seq, 0)
  assert.deepEqual(s.model, lampOn)
  assert.equal(s.controlsEnabled, true)
  assert.equal(s.stats.dropped, 0)

  // The next command carries the new epoch, and diffs continue on it only.
  session.command('lamp.set', { on: false }, lampOff)
  assert.equal(net.last.sent.at(-1)?.epoch, 2)
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOff, removed: [] })
  assert.deepEqual(state().model, lampOn)
  net.last.push({ type: 'diff', epoch: 2, seq: 1, changes: lampOff, removed: [] })
  assert.deepEqual(state().model, lampOff)

  // No request, resync or reconnect was needed, and none follows.
  mock.timers.tick(4000)
  assert.equal(net.sockets.length, 1)
  assert.deepEqual(
    net.last.sent.map((frame) => frame.type),
    ['hello', 'heartbeat', 'heartbeat', 'command'],
  )
})

test('recovery: a snapshot with no preceding unavailable probe is accepted on a newer epoch only', () => {
  const { net, state } = live()
  // The gateway coalesces a short outage into one available:true probe.
  net.last.push({ type: 'heartbeat', id: 'hb-1', available: true })
  net.last.push(snapshot('r1', 'home', 5, true))
  assert.equal(state().epoch, 5)
  assert.deepEqual(state().model, lampOn)
  assert.equal(state().controlsEnabled, true)

  // A replay, an earlier epoch and another request's ID are all dropped.
  net.last.push(snapshot('r1', 'home', 5, false))
  net.last.push(snapshot('r1', 'home', 4, false))
  net.last.push(snapshot('r0', 'home', 6, false))
  net.last.push(snapshot('r1', 'rooms', 6, false))
  assert.equal(state().epoch, 5)
  assert.deepEqual(state().model, lampOn)
  assert.equal(state().stats.dropped, 4)
  assert.equal(state().phase, 'live')
  assert.equal(net.sockets.length, 1)
  assert.equal(net.last.sent.filter((frame) => frame.type === 'view').length, 0)
})

test('recovery: the view request ID is the one reused after navigation, and the hello ID is obsolete', () => {
  const { net, session, state } = live()
  session.setView('rooms/kitchen')
  net.last.push(snapshot('r2', 'rooms/kitchen', 2))
  assert.equal(state().controlsEnabled, true)

  net.last.push({ type: 'heartbeat', id: 'hb-1', available: false })
  net.last.push({ type: 'heartbeat', id: 'hb-2', available: true })
  // A recovery snapshot for the view that was navigated away from.
  net.last.push(snapshot('r1', 'home', 3, true))
  assert.equal(state().epoch, 2)
  assert.equal(state().viewId, 'rooms/kitchen')
  assert.equal(state().controlsEnabled, false)

  net.last.push(snapshot('r2', 'rooms/kitchen', 4, true))
  assert.equal(state().epoch, 4)
  assert.equal(state().viewId, 'rooms/kitchen')
  assert.deepEqual(state().model, lampOn)
  assert.equal(state().controlsEnabled, true)
})

test('recovery during rapid navigation: only the latest request activates, with no resync or reconnect', () => {
  const { net, session, state } = live()
  net.last.push({ type: 'heartbeat', id: 'hb-1', available: false })
  session.setView('rooms')
  net.last.push({ type: 'heartbeat', id: 'hb-2', available: true })
  session.setView('rooms/kitchen')
  session.setView('home')

  // The recovery snapshot of the first view, then answers to superseded requests.
  net.last.push(snapshot('r1', 'home', 2, true))
  net.last.push(snapshot('r2', 'rooms', 3, true))
  net.last.push(snapshot('r3', 'rooms/kitchen', 4, true))
  assert.equal(state().phase, 'syncing')
  assert.equal(state().epoch, 1)
  assert.deepEqual(state().model, lampOff)
  assert.equal(state().controlsEnabled, false)

  net.last.push(snapshot('r4', 'home', 5, true))
  assert.equal(state().phase, 'live')
  assert.equal(state().epoch, 5)
  assert.equal(state().controlsEnabled, true)

  mock.timers.tick(4000)
  net.last.push({ type: 'heartbeat', id: 'hb-3', available: true })
  mock.timers.tick(4000)
  assert.equal(net.sockets.length, 1)
  assert.equal(net.last.closed, false)
  assert.deepEqual(
    net.last.sent.filter((frame) => frame.type === 'view').map((frame) => frame.requestId),
    ['r2', 'r3', 'r4'],
  )
  assert.equal(state().stats.resyncs, 0)
  assert.equal(state().stats.reconnects, 0)
})

test('recovery: a snapshot taken while upstream is down waits for the next one', () => {
  const { net, state } = boot()
  net.last.open()
  net.last.push(snapshot('r1', 'home', 1, false, false))
  net.last.push({ type: 'heartbeat', id: 'hb-1', available: true })
  assert.equal(state().controlsEnabled, false)
  net.last.push(snapshot('r1', 'home', 2, true, true))
  assert.equal(state().controlsEnabled, true)
  assert.equal(state().epoch, 2)
})

test('recovery: if the snapshot never comes the view is requested once, then the connection is replaced', () => {
  const { net, state } = live()
  net.last.push({ type: 'heartbeat', id: 'hb-1', available: false })
  net.last.push({ type: 'heartbeat', id: 'hb-2', available: true })
  mock.timers.tick(4000)
  net.last.push({ type: 'heartbeat', id: 'hb-3', available: true })
  mock.timers.tick(999)
  assert.equal(net.last.sent.filter((frame) => frame.type === 'view').length, 0)
  mock.timers.tick(1)
  assert.deepEqual(net.last.sent.at(-1), { type: 'view', viewId: 'home', requestId: 'r2' })
  assert.equal(state().stats.resyncs, 1)
  assert.equal(state().controlsEnabled, false)

  // The late recovery snapshot carries the superseded ID and is dropped.
  net.last.push(snapshot('r1', 'home', 2, true))
  assert.equal(state().epoch, 1)
  net.last.push(snapshot('r2', 'home', 3, true))
  assert.equal(state().epoch, 3)
  assert.equal(state().controlsEnabled, true)
  assert.equal(net.sockets.length, 1)

  // Unanswered, the same request falls to the ordinary sync deadline: one reconnect.
  net.last.push({ type: 'heartbeat', id: 'hb-4', available: false })
  net.last.push({ type: 'heartbeat', id: 'hb-5', available: true })
  // Heartbeats keep liveness up throughout, so only the two deadlines can act.
  for (let i = 0; i < 10 && !net.sockets[0].closed; i += 1) {
    mock.timers.tick(1000)
    if (!net.sockets[0].closed) net.last.push({ type: 'heartbeat', id: `hb-${6 + i}`, available: true })
  }
  assert.equal(net.sockets[0].closed, true)
  assert.equal(net.last.sent.filter((frame) => frame.type === 'view').length, 2)
  mock.timers.tick(250)
  assert.equal(net.sockets.length, 2)
})

test('upstream unavailable cancels pending commands with feedback and never replays them', () => {
  const { net, session, state } = live()
  session.command('lamp.set', { on: true }, lampOn)
  net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
  assert.deepEqual(state().display, lampOn)

  net.last.push({ type: 'heartbeat', id: 'hb-1', available: false })
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().display, lampOff)
  assert.equal(state().feedback?.reason, 'unavailable')
  assert.equal(state().feedback?.actionId, 'lamp.set')

  // The gateway's own verdict for the cancelled command changes nothing, and its timer is gone.
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.deepEqual(state().display, lampOff)
  mock.timers.tick(3000)
  assert.equal(state().feedback?.reason, 'unavailable')

  net.last.push({ type: 'heartbeat', id: 'hb-2', available: true })
  net.last.push(snapshot('r1', 'home', 2))
  assert.equal(state().controlsEnabled, true)
  assert.equal(net.last.sent.filter((frame) => frame.type === 'command').length, 1)
  // The action is free again on the new epoch.
  assert.equal(session.command('lamp.set', { on: true }, lampOn), 'r3')
  assert.equal(net.last.sent.at(-1)?.epoch, 2)
})

test('a confirmed command is finished: an outage after it shows the model and no feedback', () => {
  const { net, session, state } = live()
  session.command('lamp.set', { on: true }, lampOn)
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  net.last.push({ type: 'heartbeat', id: 'hb-1', available: false })
  assert.deepEqual(state().model, lampOn)
  assert.deepEqual(state().display, lampOn)
  assert.equal(state().feedback, null)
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

test('jitter shortens the waits of the first forty attempts, and later ones take the full cap', () => {
  const net = new MockNet()
  const session = new ReadOnlyPanelSession({ connect: net.connect, random: () => 0 })
  session.start()
  let count = 1
  for (const wait of [125, 250, 500, ...Array(37).fill(1000), 2000, 2000]) {
    net.last.drop()
    mock.timers.tick(wait - 1)
    assert.equal(net.sockets.length, count)
    mock.timers.tick(1)
    assert.equal(net.sockets.length, ++count)
  }
  session.stop()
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

  // The gateway sends the state change it observed, then the confirmation.
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  assert.deepEqual(state().model, lampOn)
  assert.deepEqual(state().pendingActions, ['lamp.set'])

  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().display, lampOn)
  assert.equal(state().feedback, null)

  mock.timers.tick(3000)
  assert.deepEqual(state().display, lampOn)
  assert.equal(state().feedback, null)
})

/** Every lamp value put on screen, in order, starting with the current one. */
function lampHistory(session: PanelSession): unknown[] {
  const shown: unknown[] = []
  session.state.subscribe((next) => shown.push((next.display?.lamp as { on?: unknown } | undefined)?.on))
  return shown
}

/** Taps the lamp the way the tile does: it asks for the opposite of what is on screen. */
function tapLamp(session: PanelSession): string | null {
  const lamp = read(session.state).display?.lamp as { on: boolean }
  return session.command('lamp.set', { on: !lamp.on }, { lamp: { on: !lamp.on } })
}

test('a late confirmation after an external reversal shows the latest model, and the next tap acts on it', () => {
  const { net, session, state } = live()
  const shown = lampHistory(session)
  assert.equal(tapLamp(session), 'r2')
  net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  // Someone switches the lamp back before the gateway reports the command confirmed.
  net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: lampOff, removed: [] })
  assert.deepEqual(state().model, lampOff)
  assert.deepEqual(state().pendingActions, ['lamp.set'])

  // The confirmation is about the past. What is shown is the latest model.
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().model, lampOff)
  assert.deepEqual(state().display, lampOff)
  assert.equal(state().seq, 2)
  assert.equal(state().feedback, null)
  // Initial, tap, accepted, on, off under the optimistic value, confirmed.
  assert.deepEqual(shown, [false, true, true, true, true, false])

  // The next tap starts from the lamp being off, so it turns it on.
  assert.equal(tapLamp(session), 'r3')
  assert.deepEqual(net.last.sent.at(-1), {
    type: 'command',
    requestId: 'r3',
    epoch: 1,
    actionId: 'lamp.set',
    args: { on: true },
  })
  assert.deepEqual(state().display, lampOn)
  assert.deepEqual(state().pendingActions, ['lamp.set'])
})

test('a confirmation with both diffs coalesced away shows the unchanged model, and the next tap acts on it', () => {
  const { net, session, state } = live()
  const shown = lampHistory(session)
  assert.equal(tapLamp(session), 'r2')
  net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
  // On, then switched back externally: the gateway sent no diff for the pair.
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().model, lampOff)
  assert.deepEqual(state().display, lampOff)
  assert.equal(state().seq, 0)
  assert.equal(state().feedback, null)
  assert.deepEqual(shown, [false, true, true, false])

  // The finished command leaves no timer behind: no timeout feedback, no change.
  mock.timers.tick(3000)
  assert.deepEqual(state().display, lampOff)
  assert.equal(state().feedback, null)
  assert.equal(state().stats.dropped, 0)

  assert.equal(tapLamp(session), 'r3')
  assert.deepEqual(net.last.sent.at(-1), {
    type: 'command',
    requestId: 'r3',
    epoch: 1,
    actionId: 'lamp.set',
    args: { on: true },
  })
  // Diffs keep their order after it: the next one is still seq 1.
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: lampOn, removed: [] })
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.deepEqual(state().model, lampOn)
  assert.deepEqual(state().display, lampOn)
  // Nothing was published while the old deadline passed: tap, on, confirmed follow directly.
  assert.deepEqual(shown, [false, true, true, false, true, true, true])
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
  const report = { tapCount: 3, tapP95Ms: 40, tapMaxMs: 90, longTaskCount: 0, reconnectCount: 0, url: 'x' }
  assert.equal(session.sendTelemetry(report), false)
  net.last.open()
  net.last.push(snapshot('r1', 'home', 1))
  assert.equal(session.sendTelemetry(report), true)
  // Only gateway fields cross the wire, whatever the caller passes.
  assert.deepEqual(net.last.sent.at(-1), {
    type: 'telemetry',
    metrics: { tapMs: 40, longTaskCount: 0, reconnectCount: 0 },
  })

  // A report with no valid field is not sent at all.
  const frames = net.last.sent.length
  assert.equal(session.sendTelemetry({ tapCount: 1, url: 'x' }), false)
  assert.equal(session.sendTelemetry(null), false)
  assert.equal(net.last.sent.length, frames)

  // Not while the pre-outage epoch is waiting to be replaced either.
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  net.last.push({ type: 'heartbeat', id: 'h2', available: true })
  assert.equal(session.sendTelemetry(report), false)
})

test('stop closes the socket and cancels every timer', () => {
  const { net, session } = live()
  session.stop()
  assert.equal(net.last.closed, true)
  mock.timers.tick(60_000)
  assert.equal(net.sockets.length, 1)
})
