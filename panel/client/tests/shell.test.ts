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
import { parseServerMessage } from '../src/core/protocol.ts'
import { ROUTES, hrefFor, resolveRoute } from '../src/core/router.ts'
import { PanelSession } from '../src/core/session.ts'
import { TelemetryCollector, sanitizeMetrics } from '../src/core/telemetry.ts'
import { VersionWatcher, parseVersion } from '../src/core/version.ts'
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
  const sent: Record<string, number>[] = []
  const send = (metrics: Record<string, number>) => {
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

// Version reload

function watcher(versions: (string | null)[], busy = { value: false }) {
  let reloads = 0
  let calls = 0
  const watch = new VersionWatcher({
    fetchVersion: async () => versions[Math.min(calls++, versions.length - 1)],
    reload: () => (reloads += 1),
    isBusy: () => busy.value,
  })
  return { watch, reloads: () => reloads, calls: () => calls }
}

test('version strings are validated before use', () => {
  assert.equal(parseVersion({ version: '0.1.0+abc123' }), '0.1.0+abc123')
  assert.equal(parseVersion({ version: '<script>' }), null)
  assert.equal(parseVersion({ version: 'x'.repeat(65) }), null)
  assert.equal(parseVersion({}), null)
  assert.equal(parseVersion(null), null)
})

test('an unchanged or unreadable version never reloads', async () => {
  const { watch, reloads, calls } = watcher(['1', '1', null, '1'])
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
  const { watch, reloads } = watcher(['1', '2'], busy)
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
