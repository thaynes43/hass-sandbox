import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { createFixtureGateway } from './fixture-gateway.ts'
import {
  EVERYDAY_LAYOUT,
  layoutKey,
  loadOrder,
  resolveOrder,
} from '../src/core/layout.ts'
import { moveSlot, resetOrder, saveOrder } from '../src/core/layout-change.ts'
import { createModuleSlot } from '../src/core/modules.ts'
import { TELEMETRY_WIRE_LIMITS, parseServerMessage } from '../src/core/protocol.ts'
import { ROUTES, hrefFor, resolveRoute } from '../src/core/router.ts'
import { PanelSession } from '../src/core/commands.ts'
import { TelemetryCollector, toWireMetrics, type Metrics } from '../src/core/telemetry.ts'
import { reportText } from '../src/core/telemetry-report.ts'
import {
  VersionWatcher,
  draftHold, heldFor,
  parseVersion,
  reloadAttemptsFrom,
  reloadTargetFrom,
  reloadUrl,
  fileMissing,
} from '../src/core/version.ts'
import { writable } from '../src/core/store.ts'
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
  assert.equal(resolveRoute('#/rooms/kitchen-dining').viewId, 'rooms/kitchen-dining')
  assert.equal(resolveRoute('#/rooms/kitchen-dining/').slug, 'kitchen-dining')
  // There is no room list view and no view outside the twelve rooms.
  assert.equal(resolveRoute('#/rooms').id, 'home')
  assert.equal(resolveRoute('#/rooms/attic').id, 'home')
  assert.equal(resolveRoute('#/features/calendar').id, 'home')
  assert.equal(resolveRoute('#/diagnostics').kind, 'diagnostics')
  assert.equal(resolveRoute('#/diagnostics').viewId, null)
  assert.equal(resolveRoute('#/%E0%A4%A').id, 'home')
  assert.equal(hrefFor('rooms/shed'), '#/rooms/shed')
  assert.equal(hrefFor('nowhere'), '#/')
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

test('a module that hangs says so after ten seconds and still opens when it comes after all', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let faults = 0
  let arrive: (module: { name: string }) => void = () => {}
  const slot = createModuleSlot(() => new Promise<{ name: string }>((resolve) => { arrive = resolve }), () => (faults += 1))
  await flush()
  t.mock.timers.tick(9999)
  assert.deepEqual([read(slot.state).status, faults], ['loading', 0])
  t.mock.timers.tick(1)
  assert.deepEqual([read(slot.state).status, faults], ['faulted', 1])
  arrive({ name: 'late' })
  await flush()
  assert.deepEqual(read(slot.state), { status: 'ready', module: { name: 'late' } })
  t.mock.timers.tick(20_000)
  assert.equal(read(slot.state).status, 'ready')
})

test('a room that was left while its file was on the way counts no fault', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let faults = 0
  let lose: (error: Error) => void = () => {}
  const load = () => new Promise<never>((_resolve, reject) => { lose = reject })
  const slots = [createModuleSlot(load, () => (faults += 1)), createModuleSlot(load, () => (faults += 1))]
  await flush()
  slots[1].stop()
  lose(new Error('made up'))
  await flush()
  t.mock.timers.tick(20_000)
  assert.deepEqual([faults, ...slots.map(slot => read(slot.state).status)], [1, 'faulted', 'loading'])
  assert.match(readFileSync(new URL('../src/shell/ModuleSlot.svelte', import.meta.url), 'utf8'), /onMount\(\(\) => slot\.stop\)/)
})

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

// Telemetry

/** One visit, recorded as the page does it, and the report that comes of it. */
function visit({ tap = [], task = [], reconnect = [], heap = [] }: Partial<Record<'tap' | 'task' | 'reconnect' | 'heap', readonly unknown[]>>): Metrics {
  const telemetry = new TelemetryCollector()
  for (const ms of tap) telemetry.recordTap(ms as number)
  for (const ms of task) telemetry.recordLongTask(ms as number)
  for (const ms of reconnect) telemetry.recordReconnect(ms as number)
  for (const bytes of heap) telemetry.recordHeap(bytes as number)
  return telemetry.snapshot()
}

test('Diagnostics shows the ten aggregates in whole numbers, and nothing that is not a number from 0', () => {
  const wrong = [-5, Number.NaN, Number.POSITIVE_INFINITY, '12', null, undefined, { tapCount: 1 }]
  assert.equal(
    reportText(visit({ tap: [3.6, ...wrong], task: wrong, reconnect: [0.4, ...wrong], heap: wrong })),
    '{"tapCount":1,"tapP95Ms":4,"tapMaxMs":4,"longTaskCount":0,"longTaskMaxMs":0,"longTaskTotalMs":0,"reconnectCount":1,"reconnectMaxMs":0,"reconnectTotalMs":0}',
  )
  // A value above what the gateway takes is shown as it was measured.
  assert.match(reportText(visit({ tap: [70_000.4], heap: [20_000_000.4] })), /"tapMaxMs":70000,.*"heapUsedBytes":20000000,/)
  // Before the first report.
  assert.equal(reportText({}), '{}')
})

test('what goes to the gateway stays the same number for number, also after Diagnostics has shown it', () => {
  // The right side is what the release before the shorter Diagnostics sent for these visits.
  for (const [seen, wire] of [
    [{}, '{"longTaskCount":0,"reconnectCount":0}'],
    [{ tap: [48.5, 12.4, 300.5] }, '{"tapMs":301,"longTaskCount":0,"reconnectCount":0}'],
    [{ tap: Array.from({ length: 40 }, (_, i) => 40 - i) }, '{"tapMs":38,"longTaskCount":0,"reconnectCount":0}'],
    [{ tap: [70_000], task: [60_000.4, 59.5] }, '{"tapMs":60000,"longTaskMs":60000,"longTaskCount":2,"reconnectCount":0}'],
    [{ reconnect: [599_999.6, 0], heap: [31_000_000.5] }, '{"longTaskCount":0,"heapBytes":31000001,"reconnectCount":2,"reconnectMs":600000}'],
    [{ task: [0], heap: [9e9] }, '{"longTaskMs":0,"longTaskCount":1,"heapBytes":4000000000,"reconnectCount":0}'],
    [{ tap: [Number.NaN, -5, '12', Number.POSITIVE_INFINITY], task: [-0.1], reconnect: [null], heap: [-1] }, '{"longTaskCount":0,"reconnectCount":0}'],
    [{ tap: [0.4], reconnect: [900_000, 1] }, '{"tapMs":0,"longTaskCount":0,"reconnectCount":2,"reconnectMs":600000}'],
  ] as const) {
    const report = visit(seen)
    assert.equal(JSON.stringify(toWireMetrics(report)), wire)
    reportText(report)
    assert.equal(JSON.stringify(toWireMetrics(report)), wire)
  }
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
  // The report as Diagnostics shows it.
  const shown = JSON.parse(reportText(sent[0])) as Metrics
  assert.deepEqual(shown, {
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
  for (const value of Object.values(shown)) assert.equal(Number.isInteger(value), true)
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
  {
    current = '1',
    reloadedFor = null as string | null,
    reloadAttempts = undefined as number | undefined,
    busy = { value: false },
    open = { value: false },
  } = {},
) {
  const targets: string[] = []
  const attempts: number[] = []
  let calls = 0
  const watch = new VersionWatcher({
    current,
    reloadedFor,
    reloadAttempts,
    fetchVersion: async () => versions[Math.min(calls++, versions.length - 1)],
    reload: (target, attempt) => {
      targets.push(target)
      attempts.push(attempt)
    },
    isBusy: () => busy.value,
    isOpen: () => open.value,
  })
  return { watch, reloads: () => targets.length, targets, attempts, calls: () => calls }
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

test('a reload that came back with the old index is retried after a delay, and only when idle', async () => {
  // The reload for v2 came back with the cached v1 shell, and v2 is still served.
  const busy = { value: false }
  const { watch, reloads, targets, attempts } = watcher(['2'], { current: '1', reloadedFor: '2', reloadAttempts: 1, busy })
  watch.start()
  await flush()
  assert.equal(read(watch.state).updateAvailable, true)

  // Idle for well over the idle window, but the retry delay has not passed.
  await idle(115_000)
  assert.equal(reloads(), 0)

  // The delay passes while someone is using the display, then a command is pending.
  watch.noteActivity()
  await idle(55_000)
  assert.equal(reloads(), 0)
  busy.value = true
  await idle(10_000)
  assert.equal(reloads(), 0)

  busy.value = false
  await idle(5000)
  assert.deepEqual(targets, ['2'])
  assert.deepEqual(attempts, [2])
  await idle(3_600_000)
  assert.equal(reloads(), 1)
})

test('a retry reads the version again first and does not reload a page that is no longer behind', async () => {
  // By the time the delay has passed the rollout was withdrawn: v1 is served again.
  const { watch, reloads } = watcher(['2', '1'], { current: '1', reloadedFor: '2', reloadAttempts: 1 })
  watch.start()
  await flush()
  await idle(3_600_000)
  assert.equal(reloads(), 0)
  assert.equal(read(watch.state).updateAvailable, false)
})

/** Runs `body` with browser storage unusable, as in a private or locked-down webview. */
async function withStorageDisabled(body: () => Promise<void>): Promise<void> {
  const names = ['localStorage', 'sessionStorage'] as const
  const saved = names.map((name) => Object.getOwnPropertyDescriptor(globalThis, name))
  for (const name of names) {
    Object.defineProperty(globalThis, name, {
      configurable: true,
      get() {
        throw new Error('storage is disabled')
      },
    })
  }
  try {
    await body()
  } finally {
    names.forEach((name, index) => {
      const descriptor = saved[index]
      if (descriptor) Object.defineProperty(globalThis, name, descriptor)
      else delete (globalThis as Record<string, unknown>)[name]
    })
  }
}

test('reloads for one version are bounded across page loads with spaced retries, storage disabled', async () => {
  await withStorageDisabled(async () => {
    // Every page load gets the old v1 index while v2 stays served. Each loop
    // turn is one page life, opened by the address the page before it loaded.
    const loads: { target: string; attempt: number; waitedMs: number }[] = []
    let search = ''
    for (let page = 0; page < 8; page += 1) {
      const opened = Date.now()
      const { watch, targets, attempts } = watcher(['2'], {
        current: '1',
        reloadedFor: reloadTargetFrom(search),
        reloadAttempts: reloadAttemptsFrom(search),
      })
      watch.start()
      await flush()
      await idle(7_200_000)
      watch.stop()
      // One page never reloads more than once.
      assert.ok(targets.length <= 1)
      if (targets.length === 0) continue
      search = new URL(reloadUrl('http://panel.invalid/ui/', targets[0], attempts[0])).search
      loads.push({ target: targets[0], attempt: attempts[0], waitedMs: Date.now() - opened })
    }
    assert.deepEqual(
      loads.map((load) => load.attempt),
      [1, 2, 3, 4],
    )
    assert.ok(loads.every((load) => load.target === '2'))
    // The first reload only waits for idle. Each retry waits twice as long as the one before.
    assert.ok(loads[1].waitedMs >= 120_000)
    assert.ok(loads[2].waitedMs >= 240_000)
    assert.ok(loads[3].waitedMs >= 480_000)

    // The address still carries the spent count: the page stays put for v2,
    // and a later, different version is new information that starts again.
    const { watch, targets, attempts, calls } = watcher(['2', '2', '3'], {
      current: '1',
      reloadedFor: reloadTargetFrom(search),
      reloadAttempts: reloadAttemptsFrom(search),
    })
    watch.start()
    await flush()
    await idle(595_000)
    assert.equal(targets.length, 0)
    assert.equal(calls(), 2)
    await idle(65_000)
    assert.deepEqual(targets, ['3'])
    assert.deepEqual(attempts, [1])
  })
})

test('the reload address carries its target and is read back on the next page', () => {
  const next = reloadUrl('http://panel.invalid/ui/?x=1#/rooms/kitchen', '0.1.0+abc123')
  assert.equal(next, 'http://panel.invalid/ui/?x=1&panelVersion=0.1.0%2Babc123&panelReload=1#/rooms/kitchen')
  assert.equal(reloadTargetFrom(new URL(next).search), '0.1.0+abc123')
  assert.equal(reloadAttemptsFrom(new URL(next).search), 1)
  // A retry replaces the count, and another version the target, rather than growing the address.
  const retry = reloadUrl(next, '0.1.0+abc123', 2)
  assert.equal(retry, 'http://panel.invalid/ui/?x=1&panelVersion=0.1.0%2Babc123&panelReload=2#/rooms/kitchen')
  assert.equal(reloadAttemptsFrom(new URL(retry).search), 2)
  assert.equal(
    reloadUrl(retry, '0.2.0'),
    'http://panel.invalid/ui/?x=1&panelVersion=0.2.0&panelReload=1#/rooms/kitchen',
  )
  assert.equal(reloadTargetFrom(''), null)
  assert.equal(reloadTargetFrom('?panelVersion=%3Cscript%3E'), null)
})

test('the attempt count is read strictly: no reload is zero, no count is one, an unreadable one is used up', async () => {
  assert.equal(reloadAttemptsFrom(''), 0)
  assert.equal(reloadAttemptsFrom('?panelReload=3'), 0)
  // An address written by a build that did not count yet: one reload was made.
  assert.equal(reloadAttemptsFrom('?panelVersion=2'), 1)
  for (const bad of ['0', '-1', '1.5', 'abc', '', '99999', '%3Cscript%3E']) {
    assert.equal(reloadAttemptsFrom(`?panelVersion=2&panelReload=${bad}`), Number.MAX_SAFE_INTEGER)
  }

  // A page given a count that bounds nothing does not reload for that version at all.
  for (const reloadAttempts of [Number.MAX_SAFE_INTEGER, 0, -1, 1.5, Number.NaN]) {
    const { watch, reloads } = watcher(['2'], { current: '1', reloadedFor: '2', reloadAttempts })
    watch.start()
    await flush()
    await idle(3_600_000)
    watch.stop()
    assert.equal(reloads(), 0)
  }
  // A target with no count at all is the old address format: it retries from one.
  const { watch, attempts } = watcher(['2'], { current: '1', reloadedFor: '2' })
  watch.start()
  await flush()
  await idle(120_000)
  assert.deepEqual(attempts, [2])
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

  // Idle and free: the version is read once more, and that read is what reloads.
  busy.value = false
  mock.timers.tick(5000)
  assert.equal(reloads(), 0)
  await flush()
  assert.equal(reloads(), 1)
  mock.timers.tick(600_000)
  await flush()
  assert.equal(reloads(), 1)
})

test('a reload that waited for idle reloads for the version served then, not the one first seen', async () => {
  // v2 is seen while the display is in use. By the time it is idle, v3 is served.
  const { watch, targets, attempts, calls } = watcher(['2', '3'], { current: '1', reloadedFor: '2', reloadAttempts: 4 })
  watch.start()
  await flush()
  // v2 has no attempts left, so nothing waits. A touch, then v3 shows up at the next poll.
  watch.noteActivity()
  await idle(295_000)
  watch.noteActivity()
  await idle(5000)
  assert.equal(read(watch.state).served, '3')
  assert.equal(calls(), 2)
  await idle(60_000)
  assert.deepEqual(targets, ['3'])
  assert.deepEqual(attempts, [1])
  assert.equal(calls(), 3)
})

test('a delayed reload is dropped when the version it waited for is no longer served', async () => {
  for (const later of ['1', null]) {
    // v2 is seen during use. At idle v1 is served again, or the file cannot be read.
    const { watch, reloads, calls } = watcher(['2', later, '1'], { current: '1' })
    watch.noteActivity()
    watch.start()
    await flush()
    assert.equal(read(watch.state).updateAvailable, true)
    await idle(60_000)
    assert.equal(calls(), 2)
    assert.equal(reloads(), 0)
    await idle(3_600_000)
    watch.stop()
    assert.equal(reloads(), 0)
    assert.equal(read(watch.state).updateAvailable, false)
  }
})

test('a delayed reload moves to the newer version read at idle', async () => {
  const { watch, targets, attempts } = watcher(['2', '3'], { current: '1' })
  watch.start()
  await flush()
  await idle(60_000)
  assert.deepEqual(targets, ['3'])
  assert.deepEqual(attempts, [1])
})

test('Music Assistant holds a waiting version for two hours after it opened, and stays open without one', async () => {
  const hour = 3_600_000
  const open = writable<object | null>(null)
  const targets: string[] = []
  let served = '1'
  const watch = new VersionWatcher({
    current: '1', fetchVersion: async () => served, reload: target => targets.push(target), isBusy: heldFor(open, 2 * hour),
  })
  watch.start()
  await flush()
  // Nothing new: hours pass and it stays.
  open.set({})
  await idle(5 * hour)
  assert.deepEqual(targets, [])
  // Closed and opened again: the two hours start over, and the new version comes in between.
  open.set(null)
  open.set({})
  await idle(hour)
  served = '2'
  await idle(hour - 5000)
  assert.deepEqual(targets, [])
  await idle(10_000)
  assert.deepEqual(targets, ['2'])
})

test('closing Music Assistant lets a waiting version in at once', async () => {
  const open = writable<object | null>({})
  const hold = heldFor(open, 7_200_000)
  assert.equal(hold(), true)
  open.set(null)
  assert.equal(hold(), false)
})

/** A display with a new version waiting, and a sheet that can be typed in. */
async function typist() {
  const sheet = writable<object | null>(null)
  const form = { unsaved: false }
  const targets: string[] = []
  const draft = draftHold(sheet, () => form.unsaved, 600_000)
  const watch = new VersionWatcher({
    current: '1', fetchVersion: async () => '2', reload: target => targets.push(target), isBusy: draft.holds,
  })
  watch.start()
  await flush()
  return { sheet, form, reloads: () => targets.length, touch: (typing = false) => {
    watch.noteActivity()
    draft.touch(typing)
  } }
}

test('what was typed in an open sheet holds a new version, for ten minutes after the last touch', async () => {
  const { sheet, reloads, touch } = await typist()
  sheet.set({})
  touch(true)
  await idle(300_000)
  assert.equal(reloads(), 0, 'five quiet minutes')
  // Another touch, also one that types nothing, starts the ten minutes over.
  touch()
  await idle(595_000)
  assert.equal(reloads(), 0)
  await idle(10_000)
  assert.equal(reloads(), 1, 'a forgotten form does not keep the old build')
})

test('without typing, or once the sheet is closed, a new version comes after the usual minute', async () => {
  const quiet = await typist()
  quiet.sheet.set({})
  quiet.touch()
  await idle(55_000)
  assert.equal(quiet.reloads(), 0)
  await idle(10_000)
  assert.equal(quiet.reloads(), 1, 'nothing typed')

  const left = await typist()
  left.sheet.set({})
  left.touch(true)
  await idle(120_000)
  assert.equal(left.reloads(), 0)
  left.sheet.set(null)
  await idle(5000)
  assert.equal(left.reloads(), 1, 'the minute was over already when the sheet closed')

  // Typing outside a sheet is not a draft, and it does not wait for the next sheet either.
  const outside = await typist()
  outside.touch(true)
  outside.sheet.set({})
  await idle(65_000)
  assert.equal(outside.reloads(), 1)
})

test('a form that marks its changes holds a new version as typing does', async () => {
  const { sheet, form, reloads, touch } = await typist()
  sheet.set({})
  form.unsaved = true
  touch()
  await idle(300_000)
  assert.equal(reloads(), 0)
  form.unsaved = false
  await idle(5000)
  assert.equal(reloads(), 1, 'saved')
})

test('a touch or a command that lands while the version is being read again holds the reload', async () => {
  const busy = { value: false }
  const targets: string[] = []
  let calls = 0
  let release: (version: string | null) => void = () => {}
  const watch = new VersionWatcher({
    current: '1',
    // The first read answers at once. Later reads stay open until the test answers them.
    fetchVersion: () => (calls++ === 0 ? Promise.resolve('2') : new Promise((resolve) => (release = resolve))),
    reload: (target) => targets.push(target),
    isBusy: () => busy.value,
  })
  watch.start()
  await flush()
  await idle(60_000)
  assert.equal(calls, 2)

  // A touch arrives while the read is in flight: no reload, and the idle wait starts over.
  watch.noteActivity()
  release('2')
  await flush()
  assert.deepEqual(targets, [])
  await idle(55_000)
  assert.equal(calls, 2)
  await idle(5000)
  assert.equal(calls, 3)

  // A command becomes pending while this read is in flight: no reload either.
  busy.value = true
  release('2')
  await flush()
  assert.deepEqual(targets, [])
  busy.value = false
  await idle(5000)
  assert.equal(calls, 4)

  // Idle and free at the moment the read returns: this is the one that reloads.
  release('2')
  await flush()
  assert.deepEqual(targets, ['2'])
  await idle(3_600_000)
  assert.deepEqual(targets, ['2'])
  assert.equal(calls, 4)
})

test('a failed script or style file is told apart from a delivered one, with or without an error page', () => {
  const entry = (name: string, responseStatus: number | undefined, decodedBodySize: number) =>
    fileMissing({ name: 'https://panel.invalid/assets/' + name, responseStatus, decodedBodySize })
  // The gateway answers 403 and 404 with JSON, and an ingress answers 502 and 503 with a page.
  for (const status of [403, 404, 502, 503]) for (const size of [0, 22, 2048]) {
    assert.ok(entry('c-1.js', status, size))
    assert.ok(entry('c-1.css', status, size))
  }
  assert.ok(entry('c-1.js', 0, 0), 'no answer at all')
  assert.ok(entry('c-1.css', 0, 0))
  assert.ok(!entry('c-1.js', 0, 900), 'a delivered file without a readable status')
  assert.ok(!entry('c-1.js', 200, 900))
  assert.ok(!entry('c-1.css', 200, 900))
  assert.ok(!entry('c-1.js', 304, 0))
  assert.ok(!entry('c-1.js', undefined, 0), 'a browser that reports no status')
  assert.ok(!entry('Roboto-1.woff2', 503, 0), 'the page can be read without its font')
  assert.ok(!entry('frame/1', 503, 0))
})

test('a script that failed to load brings a new page as soon as the server answers again', async () => {
  // The running build is the served one, so only the missing script asks for a new page.
  const { watch, targets, attempts, calls } = watcher(['1', null, null, '1'], { current: '1' })
  watch.start()
  await flush()
  await idle(60_000)
  watch.noteActivity()
  watch.fileFailed()
  await flush()
  assert.equal(calls(), 2)
  // The network is down: a reload now would leave the display on an error page.
  await idle(5000)
  assert.equal(calls(), 3)
  assert.deepEqual(targets, [])
  await idle(5000)
  assert.deepEqual(targets, ['1'])
  assert.deepEqual(attempts, [1])
  assert.equal(read(watch.state).updateAvailable, false)
  await idle(3_600_000)
  assert.deepEqual(targets, ['1'])
})

test('asking for a missing file again brings the new page at once, however many the page already had', async () => {
  // This page was itself opened by the second reload for the version it runs.
  const open = { value: false }
  const { watch, targets, attempts, calls } = watcher(['1', '1', null, '1'], { current: '1', reloadedFor: '1', reloadAttempts: 2, open })
  watch.start()
  await flush()
  watch.fileFailed()
  await flush()
  await idle(20_000)
  assert.deepEqual([calls(), targets], [2, []], 'by itself the third comes minutes later')
  watch.noteActivity()
  watch.again()
  await flush()
  assert.deepEqual([calls(), targets], [3, []], 'no server, no reload')
  await idle(5000)
  assert.deepEqual([targets, attempts], [['1'], [1]])
})

test('asking again for a file that hangs, which nobody has reported as missing, brings the new page too', async () => {
  const { watch, reloads } = watcher(['1'], { current: '1' })
  watch.start()
  await flush()
  await idle(1000)
  assert.equal(reloads(), 0)
  watch.again()
  await flush()
  assert.equal(reloads(), 1)
})

test('a file that is only late brings a new page while someone is told so, and not after it has come', async () => {
  const { watch, reloads } = watcher(['1'], { current: '1' })
  watch.start()
  await flush()
  watch.noteActivity()
  const came = watch.fileLate()
  await flush()
  mock.timers.tick(1000)
  await flush()
  came()
  await idle(300_000)
  assert.equal(reloads(), 0, 'nothing is wrong with this page')
  watch.noteActivity()
  watch.fileLate()
  await flush()
  await idle(5000)
  assert.equal(reloads(), 1)
})

test('a file that failed stays missing when its message is closed', async () => {
  const { watch, reloads } = watcher(['1'], { current: '1' })
  watch.start()
  await flush()
  watch.noteActivity()
  const closed = watch.fileLate()
  watch.fileFailed()
  closed()
  await flush()
  await idle(5000)
  assert.equal(reloads(), 1)
})

test('asking for a missing file again leaves a sheet that opened meanwhile its idle minute', async () => {
  const { watch, reloads } = watcher(['1'], { current: '1', open: { value: true } })
  watch.start()
  await flush()
  watch.fileFailed()
  watch.noteActivity()
  watch.again()
  await flush()
  await idle(50_000)
  assert.equal(reloads(), 0)
  await idle(10_000)
  assert.equal(reloads(), 1)
})

test('a missing script does not reload under an open sheet or a pending command', async () => {
  const open = { value: true }
  const busy = { value: true }
  const { watch, reloads } = watcher(['1'], { current: '1', open, busy })
  watch.start()
  await flush()
  watch.noteActivity()
  watch.fileFailed()
  await flush()
  await idle(30_000)
  assert.equal(reloads(), 0)
  // The sheet closes, but its command is still pending.
  open.value = false
  watch.noteActivity()
  await idle(10_000)
  assert.equal(reloads(), 0)
  busy.value = false
  await idle(5000)
  assert.equal(reloads(), 1)
})

test('an open sheet that nobody touches is reloaded after the idle minute', async () => {
  const { watch, reloads } = watcher(['1'], { current: '1', open: { value: true } })
  watch.start()
  await flush()
  watch.noteActivity()
  watch.fileFailed()
  await idle(55_000)
  assert.equal(reloads(), 0)
  await idle(5000)
  assert.equal(reloads(), 1)
})

test('a script that keeps failing spaces its reloads and never loops', async () => {
  // Every page misses the script again at once. Each turn is one page life.
  const waits: number[] = []
  const counts: number[] = []
  let search = ''
  for (let page = 0; page < 6; page += 1) {
    const opened = Date.now()
    const { watch, targets, attempts } = watcher(['1'], {
      current: '1', reloadedFor: reloadTargetFrom(search), reloadAttempts: reloadAttemptsFrom(search),
    })
    watch.start()
    watch.fileFailed()
    watch.fileFailed()
    await flush()
    while (!targets.length) await idle(5000)
    watch.stop()
    waits.push(Date.now() - opened)
    counts.push(attempts[0])
    search = new URL(reloadUrl('http://panel.invalid/ui/', targets[0], attempts[0])).search
  }
  assert.deepEqual(counts, [1, 2, 3, 4, 1, 2])
  assert.ok(waits[1] >= 120_000 && waits[2] >= 240_000 && waits[3] >= 480_000 && waits[5] >= 120_000)
  // After four, the page must have run for half an hour before a new fault counts as new.
  assert.ok(waits[4] >= 1_800_000)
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
