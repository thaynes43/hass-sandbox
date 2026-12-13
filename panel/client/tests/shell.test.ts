import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { createFixtureGateway } from '../src/core/fixture-gateway.ts'
import {
  EVERYDAY_LAYOUT,
  layoutKey,
  loadOrder,
  moveSlot,
  resetOrder,
  resolveOrder,
  saveOrder,
} from '../src/core/layout.ts'
import { createModuleSlot } from '../src/core/modules.ts'
import { TELEMETRY_WIRE_LIMITS, parseServerMessage } from '../src/core/protocol.ts'
import { ROUTES, hrefFor, resolveRoute } from '../src/core/router.ts'
import { PanelSession } from '../src/core/session.ts'
import { TelemetryCollector, sanitizeMetrics, toWireMetrics, type Metrics } from '../src/core/telemetry.ts'
import { VersionWatcher, parseVersion, reloadTargetFrom, reloadUrl } from '../src/core/version.ts'
import { flush, read } from './helpers.ts'

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

// Protocol validation

test('server frames are validated field by field', () => {
  const good = { type: 'snapshot', requestId: 'a', viewId: 'home', epoch: 1, seq: 0, available: true, model: {}, schemaVersion: 1 }
  assert.deepEqual(parseServerMessage(JSON.stringify(good)), good)
  for (const patch of [
    { epoch: 0 },
    { epoch: 1.5 },
    { epoch: '1' },
    { seq: 1 },
    { schemaVersion: 2 },
    { model: [] },
    { model: null },
    { available: 'yes' },
    { requestId: '' },
    { viewId: 7 },
  ]) {
    assert.equal(parseServerMessage(JSON.stringify({ ...good, ...patch })), null, JSON.stringify(patch))
  }
  assert.equal(parseServerMessage('[]'), null)
  assert.equal(parseServerMessage('{'), null)
  assert.equal(parseServerMessage(JSON.stringify({ type: 'diff', epoch: 1, seq: 1, changes: {}, removed: [1] })), null)
  assert.equal(parseServerMessage(JSON.stringify({ type: 'diff', epoch: 1, seq: 0, changes: {}, removed: [] })), null)
  assert.equal(parseServerMessage(JSON.stringify({ type: 'heartbeat', id: 'h', available: 1 })), null)
  assert.equal(parseServerMessage(JSON.stringify({ type: 'command', requestId: 'a' })), null)
  assert.deepEqual(parseServerMessage(JSON.stringify({ type: 'result', requestId: 'a', status: 'confirmed', extra: 1 })), {
    type: 'result',
    requestId: 'a',
    status: 'confirmed',
  })
})

// Routing

test('routes resolve from the hash and unknown paths fall back to Home', () => {
  assert.equal(resolveRoute('').id, 'home')
  assert.equal(resolveRoute('#/').viewId, 'home')
  assert.equal(resolveRoute('#/rooms').viewId, 'rooms')
  assert.equal(resolveRoute('#/rooms/kitchen').viewId, 'rooms/kitchen')
  assert.equal(resolveRoute('#/rooms/attic').id, 'home')
  assert.equal(resolveRoute('#/features/calendar').kind, 'feature')
  assert.equal(resolveRoute('#/features/calendar').viewId, null)
  assert.equal(resolveRoute('#/diagnostics').kind, 'diagnostics')
  assert.equal(resolveRoute('#/%E0%A4%A').id, 'home')
  assert.equal(hrefFor('room.kitchen'), '#/rooms/kitchen')
  assert.equal(new Set(ROUTES.map((route) => route.id)).size, ROUTES.length)
  for (const route of ROUTES) assert.equal(resolveRoute(hrefFor(route.id)).id, route.id)
})

// Layout preferences

function memoryStorage(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    removeItem: (key: string) => void data.delete(key),
  }
}

test('saved order keeps eligible IDs, drops duplicates and unknowns, and appends new defaults', () => {
  const defaults = ['a', 'b', 'c', 'd']
  assert.deepEqual(resolveOrder(defaults, ['c', 'a', 'c', 'zz', 7, 'b']), ['c', 'a', 'b', 'd'])
  assert.deepEqual(resolveOrder(defaults, 'nope'), defaults)
  assert.deepEqual(resolveOrder(defaults, null), defaults)
})

test('layout preferences are stored per display and layout, and reset restores the default', () => {
  const defaults = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  assert.equal(new Set(defaults).size, defaults.length)
  const storage = memoryStorage()
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), defaults)

  const moved = moveSlot(defaults, defaults[0], 1)
  assert.deepEqual(moved.slice(0, 2), [defaults[1], defaults[0]])
  assert.deepEqual(moveSlot(defaults, defaults[0], -1), defaults)
  assert.deepEqual(moveSlot(defaults, 'unknown', 1), defaults)

  assert.equal(saveOrder(storage, 'd1', EVERYDAY_LAYOUT, moved), true)
  assert.deepEqual([...storage.data.keys()], [layoutKey('d1', EVERYDAY_LAYOUT.id)])
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), moved)
  assert.deepEqual(loadOrder(storage, 'd2', EVERYDAY_LAYOUT), defaults)

  assert.deepEqual(resetOrder(storage, 'd1', EVERYDAY_LAYOUT), defaults)
  assert.equal(storage.data.size, 0)
})

test('missing, unreadable or throwing storage loads the default layout', () => {
  const defaults = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  const key = layoutKey('d1', EVERYDAY_LAYOUT.id)
  assert.deepEqual(loadOrder(null, 'd1', EVERYDAY_LAYOUT), defaults)
  assert.deepEqual(loadOrder(memoryStorage({ [key]: '{oops' }), 'd1', EVERYDAY_LAYOUT), defaults)
  assert.deepEqual(loadOrder(memoryStorage({ [key]: '{"v":99,"order":[]}' }), 'd1', EVERYDAY_LAYOUT), defaults)
  const broken = {
    getItem: () => {
      throw new Error('denied')
    },
    setItem: () => {
      throw new Error('denied')
    },
    removeItem: () => {
      throw new Error('denied')
    },
  }
  assert.deepEqual(loadOrder(broken, 'd1', EVERYDAY_LAYOUT), defaults)
  assert.equal(saveOrder(broken, 'd1', EVERYDAY_LAYOUT, defaults), false)
  assert.deepEqual(resetOrder(broken, 'd1', EVERYDAY_LAYOUT), defaults)
})

// Module fault isolation

test('a module that fails to load faults only its own slot and can be retried', async () => {
  let faults = 0
  let attempts = 0
  const good = createModuleSlot(async () => ({ name: 'good' }), () => (faults += 1))
  const bad = createModuleSlot(
    async () => {
      attempts += 1
      if (attempts === 1) throw new Error('chunk failed')
      return { name: 'recovered' }
    },
    () => (faults += 1),
  )
  const sync = createModuleSlot<{ name: string }>(() => {
    throw new Error('sync failure')
  })
  assert.equal(read(good.state).status, 'loading')
  await flush()
  assert.deepEqual(read(good.state), { status: 'ready', module: { name: 'good' } })
  assert.deepEqual(read(bad.state), { status: 'faulted' })
  assert.deepEqual(read(sync.state), { status: 'faulted' })
  assert.equal(faults, 1)

  bad.retry()
  assert.equal(read(bad.state).status, 'loading')
  await flush()
  assert.deepEqual(read(bad.state), { status: 'ready', module: { name: 'recovered' } })
  assert.deepEqual(read(good.state), { status: 'ready', module: { name: 'good' } })
})

// Telemetry sanitation

test('telemetry keeps only allowlisted, finite, bounded integers', () => {
  const metrics = sanitizeMetrics({
    tapCount: 3.6,
    tapP95Ms: -5,
    tapMaxMs: 9e12,
    longTaskCount: Number.NaN,
    longTaskMaxMs: Number.POSITIVE_INFINITY,
    heapUsedBytes: '12',
    reconnectCount: 2,
    url: 'http://example.invalid/',
    entityId: 'light.fixture_lamp',
    userAgent: 'x',
    nested: { tapCount: 1 },
  })
  assert.deepEqual(metrics, { tapCount: 4, tapP95Ms: 0, tapMaxMs: 60_000, reconnectCount: 2 })
  assert.deepEqual(sanitizeMetrics('tapCount'), {})
  assert.deepEqual(sanitizeMetrics(null), {})
})

test('the collector aggregates bounded samples and rate-limits reports', () => {
  const telemetry = new TelemetryCollector()
  const sent: Metrics[] = []
  const send = (metrics: Metrics) => {
    sent.push(metrics)
    return true
  }
  for (let ms = 1; ms <= 100; ms += 1) telemetry.recordTap(ms)
  telemetry.recordTap(Number.NaN)
  telemetry.recordLongTask(120)
  telemetry.recordLongTask(80)
  telemetry.recordReconnect(400)
  telemetry.recordHeap(20_000_000.4)

  assert.equal(telemetry.flush(send), true)
  assert.deepEqual(sent[0], {
    tapCount: 100,
    tapP95Ms: 95,
    tapMaxMs: 100,
    longTaskCount: 2,
    longTaskMaxMs: 120,
    longTaskTotalMs: 200,
    heapUsedBytes: 20_000_000,
    reconnectCount: 1,
    reconnectMaxMs: 400,
    reconnectTotalMs: 400,
  })
  for (const value of Object.values(sent[0])) assert.equal(Number.isInteger(value), true)
  // What the session puts on the wire for that report.
  assert.equal(
    JSON.stringify(toWireMetrics(sent[0])),
    '{"tapMs":95,"longTaskMs":120,"longTaskCount":2,"heapBytes":20000000,"reconnectCount":1,"reconnectMs":400}',
  )

  telemetry.recordTap(10)
  assert.equal(telemetry.flush(send), false)
  mock.timers.tick(60_000)
  assert.equal(telemetry.flush(() => false), false)
  assert.equal(telemetry.flush(send), true)
  assert.equal(sent.length, 2)
  assert.equal(sent[1].tapCount, 1)
  assert.equal(sent[1].longTaskCount, 0)

  // Sample storage is capped, so a tap storm cannot grow memory or the payload.
  for (let i = 0; i < 5000; i += 1) telemetry.recordTap(5)
  assert.equal(telemetry.sampleCount <= 256, true)
  assert.equal(JSON.stringify(telemetry.snapshot()).length < 400, true)
})

// Telemetry wire contract. The allowlist is the gateway's TELEMETRY_FIELDS
// (panel/gateway/panel_gateway/protocol.py at f7ec213), copied here so a drift
// on either side fails a test: the gateway drops a whole report for one unknown
// key or one out-of-range value.

const GATEWAY_TELEMETRY_FIELDS: Record<string, [number, number]> = {
  tapMs: [0, 60_000],
  longTaskMs: [0, 60_000],
  longTaskCount: [0, 10_000],
  heapBytes: [0, 8 * 1024 ** 3],
  reconnectCount: [0, 10_000],
  reconnectMs: [0, 600_000],
}

/** The gateway's own acceptance rule for a telemetry `metrics` object. */
function gatewayAccepts(metrics: unknown): boolean {
  if (typeof metrics !== 'object' || metrics === null || Array.isArray(metrics)) return false
  return Object.entries(metrics).every(([name, value]) => {
    const bounds = GATEWAY_TELEMETRY_FIELDS[name]
    return bounds !== undefined && typeof value === 'number' && Number.isFinite(value) && bounds[0] <= value && value <= bounds[1]
  })
}

test('the wire limits are exactly the gateway allowlist', () => {
  assert.deepEqual(
    Object.entries(TELEMETRY_WIRE_LIMITS),
    Object.entries(GATEWAY_TELEMETRY_FIELDS).map(([name, [, max]]) => [name, max]),
  )
})

test('telemetry maps aggregates to the six gateway fields and nothing else', () => {
  const full = {
    tapCount: 12,
    tapP95Ms: 48,
    tapMaxMs: 300,
    longTaskCount: 3,
    longTaskMaxMs: 140,
    longTaskTotalMs: 320,
    heapUsedBytes: 31_000_000,
    reconnectCount: 2,
    reconnectMaxMs: 900,
    reconnectTotalMs: 1300,
  }
  // tapMs is the p95, the durations are the maxima, and counts pass through.
  assert.equal(
    JSON.stringify({ type: 'telemetry', metrics: toWireMetrics(full) }),
    '{"type":"telemetry","metrics":{"tapMs":48,"longTaskMs":140,"longTaskCount":3,"heapBytes":31000000,"reconnectCount":2,"reconnectMs":900}}',
  )
  assert.equal(gatewayAccepts(toWireMetrics(full)), true)
  // The old client shape is what the gateway refused.
  assert.equal(gatewayAccepts(full), false)

  // Extra and hostile keys never reach the wire, including wire names passed straight in.
  const noisy = { ...full, tapMs: 1, heapBytes: 1, url: 'http://example.invalid/', entityId: 'light.fixture_lamp', __proto__: { x: 1 } }
  assert.deepEqual(toWireMetrics(noisy), toWireMetrics(full))
})

test('telemetry rejects absent and invalid metrics instead of defaulting them', () => {
  // An idle window: counts are real zeros, durations and heap are absent.
  assert.deepEqual(toWireMetrics(new TelemetryCollector().snapshot()), { longTaskCount: 0, reconnectCount: 0 })
  // A duration without its count is absent too.
  assert.deepEqual(toWireMetrics({ tapP95Ms: 40, longTaskMaxMs: 90, reconnectMaxMs: 10 }), null)
  assert.deepEqual(toWireMetrics({ tapCount: 0, tapP95Ms: 40, longTaskCount: 1, longTaskMaxMs: 90 }), {
    longTaskMs: 90,
    longTaskCount: 1,
  })

  const invalid = {
    tapCount: 1,
    tapP95Ms: Number.NaN,
    longTaskCount: -1,
    longTaskMaxMs: 50,
    heapUsedBytes: '12',
    reconnectCount: Number.POSITIVE_INFINITY,
    reconnectMaxMs: 10,
  }
  assert.equal(toWireMetrics(invalid), null)
  for (const input of [null, undefined, 'tapMs', 7, [], {}]) assert.equal(toWireMetrics(input), null)
})

test('telemetry values sit inside the gateway limits at both ends', () => {
  const at = (value: number) =>
    toWireMetrics({
      tapCount: 1,
      tapP95Ms: value,
      longTaskCount: value,
      longTaskMaxMs: value,
      heapUsedBytes: value,
      reconnectCount: value,
      reconnectMaxMs: value,
    })
  assert.deepEqual(at(1), { tapMs: 1, longTaskMs: 1, longTaskCount: 1, heapBytes: 1, reconnectCount: 1, reconnectMs: 1 })
  for (const [name, [, max]] of Object.entries(GATEWAY_TELEMETRY_FIELDS)) {
    assert.equal((at(max) as Record<string, number>)[name], max)
    assert.equal((at(max + 1) as Record<string, number>)[name], max)
    assert.equal((at(max - 0.4) as Record<string, number>)[name], max)
  }
  // Far above every limit still yields a report the gateway accepts, in integers.
  const huge = at(9e15) as Record<string, number>
  assert.deepEqual(huge, { ...TELEMETRY_WIRE_LIMITS })
  assert.equal(gatewayAccepts(huge), true)
  assert.equal(Object.values(at(12.6) as Record<string, number>).every(Number.isInteger), true)

  // The collector's own, wider diagnostic ranges are clamped again at the wire.
  const telemetry = new TelemetryCollector()
  telemetry.recordReconnect(3_000_000)
  for (let i = 0; i < 20_000; i += 1) telemetry.recordLongTask(70_000)
  const wire = toWireMetrics(telemetry.snapshot())
  assert.deepEqual(wire, { longTaskMs: 60_000, longTaskCount: 10_000, reconnectCount: 1, reconnectMs: 600_000 })
  assert.equal(gatewayAccepts(wire), true)
})

// Version reload

function watcher(
  versions: (string | null)[],
  { current = '1', reloadedFor = null as string | null, busy = { value: false } } = {},
) {
  const targets: string[] = []
  let calls = 0
  const watch = new VersionWatcher({
    current,
    reloadedFor,
    fetchVersion: async () => versions[Math.min(calls++, versions.length - 1)],
    reload: (target) => void targets.push(target),
    isBusy: () => busy.value,
  })
  return { watch, reloads: () => targets.length, targets, calls: () => calls }
}

/** Runs polls until the idle window has passed with no touch. */
async function idle(ms: number): Promise<void> {
  for (let elapsed = 0; elapsed < ms; elapsed += 5000) {
    mock.timers.tick(5000)
    await flush()
  }
}

test('the baseline is the running build: an old build served a new version.json reloads once idle', async () => {
  // A cached or in-flight v1 page whose first read of version.json is already v2.
  const { watch, reloads, targets } = watcher(['2'], { current: '1' })
  watch.start()
  await flush()
  assert.deepEqual(read(watch.state), { current: '1', served: '2', updateAvailable: true })
  assert.equal(reloads(), 0)
  await idle(60_000)
  assert.deepEqual(targets, ['2'])
  await idle(900_000)
  assert.equal(reloads(), 1)
})

test('an unreadable version file at boot changes nothing and the next read still compares to the build', async () => {
  const { watch, reloads, targets } = watcher([null, null, '2'], { current: '1' })
  watch.start()
  await flush()
  assert.deepEqual(read(watch.state), { current: '1', served: null, updateAvailable: false })
  await idle(300_000)
  assert.equal(read(watch.state).served, null)
  assert.equal(reloads(), 0)
  await idle(300_000)
  assert.equal(read(watch.state).updateAvailable, true)
  await idle(60_000)
  assert.deepEqual(targets, ['2'])
})

test('a page already reloaded for a version does not reload for it again', async () => {
  // The reload for v2 came back with the cached v1 shell.
  const { watch, reloads, targets, calls } = watcher(['2', '2', '2', '3'], { current: '1', reloadedFor: '2' })
  watch.start()
  await flush()
  await idle(600_000)
  assert.equal(reloads(), 0)
  assert.equal(read(watch.state).updateAvailable, true)
  assert.equal(calls(), 3)

  // A later, different version is new information and earns one reload.
  await idle(300_000)
  await idle(60_000)
  assert.deepEqual(targets, ['3'])
})

test('the reload address carries its target and is read back on the next page', () => {
  const next = reloadUrl('http://panel.invalid/ui/?x=1#/rooms/kitchen', '0.1.0+abc123')
  assert.equal(next, 'http://panel.invalid/ui/?x=1&panelVersion=0.1.0%2Babc123#/rooms/kitchen')
  assert.equal(reloadTargetFrom(new URL(next).search), '0.1.0+abc123')
  // A second reload replaces the target rather than growing the address.
  assert.equal(reloadUrl(next, '0.2.0'), 'http://panel.invalid/ui/?x=1&panelVersion=0.2.0#/rooms/kitchen')
  assert.equal(reloadTargetFrom(''), null)
  assert.equal(reloadTargetFrom('?panelVersion=%3Cscript%3E'), null)
})

test('version strings are validated before use', () => {
  assert.equal(parseVersion({ version: '0.1.0+abc123' }), '0.1.0+abc123')
  assert.equal(parseVersion({ version: '<script>' }), null)
  assert.equal(parseVersion({ version: 'x'.repeat(65) }), null)
  assert.equal(parseVersion({}), null)
  assert.equal(parseVersion(null), null)
})

test('an unchanged or unreadable version never reloads', async () => {
  const { watch, reloads, calls } = watcher(['1', '1', null, '1'], { current: '1' })
  watch.start()
  await flush()
  for (let i = 0; i < 3; i += 1) {
    mock.timers.tick(300_000)
    await flush()
  }
  assert.equal(calls(), 4)
  assert.equal(reloads(), 0)
  assert.equal(read(watch.state).updateAvailable, false)
})

test('a new version reloads only once the display is idle and not busy', async () => {
  const busy = { value: false }
  const { watch, reloads } = watcher(['1', '2'], { current: '1', busy })
  watch.start()
  await flush()
  mock.timers.tick(290_000)
  watch.noteActivity()
  mock.timers.tick(10_000)
  await flush()
  assert.equal(read(watch.state).updateAvailable, true)
  assert.equal(reloads(), 0)

  // Activity keeps pushing the reload out.
  mock.timers.tick(40_000)
  watch.noteActivity()
  mock.timers.tick(59_000)
  assert.equal(reloads(), 0)

  // Idle, but a command is pending.
  busy.value = true
  mock.timers.tick(10_000)
  assert.equal(reloads(), 0)

  busy.value = false
  mock.timers.tick(5000)
  assert.equal(reloads(), 1)
  mock.timers.tick(600_000)
  await flush()
  assert.equal(reloads(), 1)
})

// Fixture gateway, end to end through the same session code

/** Node's fake timers date a nested timer from the end of the tick, so step in small ticks. */
function advance(ms: number): void {
  for (let elapsed = 0; elapsed < ms; elapsed += 10) mock.timers.tick(10)
}

function fixtureSession() {
  const gateway = createFixtureGateway()
  let next = 0
  const session = new PanelSession({ connect: gateway.connect, newRequestId: () => `f${++next}`, random: () => 0 })
  session.start()
  advance(100)
  return { gateway, session, state: () => read(session.state) }
}

test('the fixture gateway serves the synthetic lamp and confirms lamp.set', () => {
  const { session, state } = fixtureSession()
  assert.equal(state().phase, 'live')
  assert.deepEqual(state().model, { lamp: { on: false } })

  assert.notEqual(session.command('lamp.set', { on: true }, { lamp: { on: true } }), null)
  assert.deepEqual(state().pendingActions, ['lamp.set'])
  advance(1000)
  assert.deepEqual(state().pendingActions, [])
  assert.deepEqual(state().model, { lamp: { on: true } })
  assert.equal(state().feedback, null)

  // State survives navigation and several heartbeats keep the session live.
  session.setView('rooms/kitchen')
  advance(30_000)
  assert.equal(state().phase, 'live')
  assert.equal(state().viewId, 'rooms/kitchen')
  assert.equal(state().stale, false)
  assert.deepEqual(state().model, { lamp: { on: true } })
})

test('the fixture gateway rejects unknown actions, bad arguments and stale epochs', () => {
  const { gateway, session, state } = fixtureSession()
  session.command('lamp.dim', { on: true }, {})
  advance(100)
  assert.equal(state().feedback?.reason, 'rejected')

  session.command('lamp.set', { on: 'yes' }, {})
  advance(100)
  assert.equal(state().feedback?.reason, 'rejected')
  assert.deepEqual(state().model, { lamp: { on: false } })

  const frames: Record<string, unknown>[] = []
  const socket = gateway.connect({
    onOpen: () => {},
    onMessage: (text) => frames.push(JSON.parse(text) as Record<string, unknown>),
    onClose: () => {},
  })
  advance(100)
  socket.send(JSON.stringify({ type: 'hello', version: 1, viewId: 'home', requestId: 'x1' }))
  advance(100)
  const epoch = frames[0].epoch as number
  socket.send(JSON.stringify({ type: 'view', viewId: 'rooms', requestId: 'x2' }))
  socket.send(JSON.stringify({ type: 'command', requestId: 'x3', epoch, actionId: 'lamp.set', args: { on: true } }))
  advance(1000)
  assert.deepEqual(
    frames.filter((frame) => frame.type === 'result'),
    [{ type: 'result', requestId: 'x3', status: 'rejected' }],
  )
  assert.equal(frames.some((frame) => frame.type === 'diff'), false)
  socket.close()
})
