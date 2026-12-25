import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { PanelSession } from '../src/core/commands.ts'
import { ReadOnlyPanelSession } from '../src/core/session.ts'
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

const LEFT_MS = 10_000
const settled = async () => { for (let n = 0; n < 5; n++) await Promise.resolve() }
/** A live Home, on which commands are given and end when the test says so. */
function giving(finishes: object = { given: true }) {
  const ctx = boot()
  ctx.net.last.open()
  ctx.net.last.push({ ...snapshot('r1', 'home', 1), ...finishes })
  const ends: ((fault?: string) => void)[] = []
  const give = () => {
    ctx.session.give(() => new Promise<void>((resolve, reject) => ends.push(fault => fault ? reject(new Error(fault)) : resolve()))).catch(() => {})
  }
  return { ...ctx, give, ends, asked: () => ctx.net.last.sent.slice(1) }
}
const kitchen = { type: 'view', viewId: 'rooms/kitchen', requestId: 'r2' }

test('the next view is asked for at once, and names what was given on this one and has not ended', async () => {
  const { session, state, asked, give, ends, net } = giving()
  for (let n = 0; n < 4; n++) give()
  ends[0]()
  ends[2]('busy')
  await settled()
  assert.equal(session.keeps(1), false, 'nothing is left yet')
  session.setView('rooms/kitchen')
  assert.deepEqual(asked(), [{ ...kitchen, given: [2, 4] }])
  assert.deepEqual([state().phase, state().controlsEnabled, session.keeps(1)], ['syncing', false, true])
  // They are named once: the gateway knows them now.
  session.setView('rooms')
  net.last.push({ ...snapshot('r3', 'rooms', 2), given: true })
  session.setView('home')
  assert.deepEqual(asked().slice(1).map(message => 'given' in message), [false, false])
  assert.deepEqual([session.keeps(1), session.keeps(2)], [true, false], 'nothing was given in the other one')
  ends[1]()
  give()
  await settled()
  net.last.push({ ...snapshot('r4', 'home', 3), given: true })
  session.setView('rooms')
  assert.deepEqual(asked().at(-1), { ...kitchen, viewId: 'rooms', requestId: 'r5', given: [5] })
})

test('the epoch of a view that was left is kept for ten seconds, and not beyond the link or an outage', () => {
  const leave = () => {
    const ctx = giving()
    ctx.give()
    ctx.session.setView('rooms/kitchen')
    return ctx
  }
  const late = leave()
  late.net.last.push(snapshot('r2', 'rooms/kitchen', 2))
  mock.timers.tick(LEFT_MS / 2)
  late.net.last.push({ type: 'heartbeat', id: 'h1', available: true })
  mock.timers.tick(LEFT_MS / 2 - 1)
  assert.equal(late.session.keeps(1), true)
  mock.timers.tick(1)
  assert.equal(late.session.keeps(1), false)

  const out = leave()
  out.net.last.push(snapshot('r2', 'rooms/kitchen', 2))
  out.net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.equal(out.session.keeps(1), false)

  const cut = leave()
  cut.give()
  cut.net.last.handlers.onClose()
  assert.equal(cut.session.keeps(1), false)
  mock.timers.tick(1000)
  cut.net.last.open()
  assert.deepEqual(cut.asked(), [{ ...kitchen, requestId: 'r4' }], 'the next link knows of no command')
  const home = giving()
  home.give()
  home.net.last.handlers.onClose()
  mock.timers.tick(1000)
  home.net.last.open()
  home.net.last.push({ ...snapshot('r2', 'home', 1), given: true })
  home.session.setView('rooms/kitchen')
  assert.deepEqual(home.asked(), [{ ...kitchen, requestId: 'r3' }], 'nor when it opens on Home')
})

test('a gateway from before this is not told of any command, and none is taken for kept', () => {
  // It would refuse the request for the view, and with it the link.
  for (const older of [{}, { given: 1 }]) {
    const { session, asked, give } = giving(older)
    give()
    session.setView('rooms/kitchen')
    assert.deepEqual([asked(), session.keeps(1)], [[kitchen], false])
  }
  // A rollback comes with a new link. What the last gateway said does not hold for it.
  const { net, session, give, asked } = giving()
  net.last.handlers.onClose()
  mock.timers.tick(1000)
  net.last.open()
  net.last.push(snapshot('r2', 'home', 1))
  give()
  session.setView('rooms/kitchen')
  assert.deepEqual([asked(), session.keeps(1)], [[{ ...kitchen, requestId: 'r3' }], false])

  // Not even for the room that was opened before the new link was there.
  const away = giving()
  away.net.last.handlers.onClose()
  away.give()
  away.session.setView('rooms/kitchen')
  mock.timers.tick(1000)
  away.net.last.open()
  assert.deepEqual(away.asked(), [{ ...kitchen, requestId: 'r3' }])
})

test('what a device command came to after its view was left counts as no lost frame', () => {
  const { net, session, state } = live()
  session.command('lamp.set', { on: true })
  session.setView('rooms/kitchen')
  for (const status of ['accepted', 'confirmed']) net.last.push({ type: 'result', requestId: 'r2', status })
  assert.deepEqual([state().stats.dropped, state().feedback, state().pendingActions], [0, null, []])
})

test('of very many commands it names as many as the gateway takes', () => {
  const { session, asked, give } = giving()
  for (let n = 0; n < 40; n++) give()
  session.setView('rooms/kitchen')
  assert.deepEqual((asked()[0] as { given?: number[] }).given, Array.from({ length: 32 }, (_, n) => n + 1))
})

test('a new reading of the same view names them as well', () => {
  const { net, session, asked, give } = giving()
  give()
  net.last.push({ type: 'diff', epoch: 1, seq: 3, changes: lampOn, removed: [] })
  assert.deepEqual([asked(), session.keeps(1)], [[{ ...kitchen, viewId: 'home', given: [1] }], true])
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
