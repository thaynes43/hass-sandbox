import assert from 'node:assert/strict'
import test from 'node:test'
import { gates, violations, loadViolations, measureScope, scopeEvidence, throttle } from './budget.mjs'

const reference = {
  evidence: 'integrated-fixture',
  chromiumMajor: 134,
  cpuThrottle: throttle,
  metrics: {
    initialJsGzipBytes: 60_000, initialCssGzipBytes: 15_000, transferBytes: 150_000,
    coldRequests: 10, warmMisses: 3, otherOriginRequests: 0,
    homeEntities: 150, unlistedEntities: 0, unfilteredSubscriptionsAccepted: 0, unfilteredSubscriptionChecks: 1,
    idleWindowMs: 60_000, idleLongestTaskMs: 100, idleTasksOver50PerMinute: 1,
    soakWindowMs: 7_200_000, soakHeapSamples: 3, burstsTested: 1, burstsWithoutFreshChange: 0, steadyHeapBytes: 50_000_000,
    heapGrowthBytesPerDay: 5_000_000, soakReloadsOrCrashes: 0,
    restartRecoveryMs: 10_000, dropWindowMs: 60_000, dropStaleMs: 10_000, dropRecoveryMs: 5000, wakeTapMs: 2000,
    homeViewsInspected: 1, forbiddenHomeFeatures: 0, styleTimerFilesInspected: 1, disallowedStylesOrTimers: 0,
    secretScanTargets: 3, secretFindings: 0,
  },
}

test('thresholds are inclusive for complete integrated evidence', () => {
  assert.deepEqual(violations(reference), [])
})

for (const [rule, metric, min, max] of gates) {
  test(`${rule} rejects seeded violation and missing/invalid ${metric}`, () => {
    for (const value of [Number.isFinite(max) ? max + 1 : min - 1, undefined, null, '0', NaN, Infinity]) {
      const candidate = { ...reference, metrics: { ...reference.metrics, [metric]: value } }
      assert.equal(violations(candidate).length, 1)
      assert.match(violations(candidate)[0], new RegExp(`^${rule} ${metric} `))
    }
  })
}

test('scaffold, empty, wrong browser and wrong throttle evidence all fail', () => {
  for (const report of [{}, { ...reference, evidence: 'scaffold' },
    { ...reference, chromiumMajor: 135 }, { ...reference, cpuThrottle: 1 }]) {
    assert.ok(violations(report).length)
  }
})

test('the desktop load subset requires each measured value and never certifies a soak', () => {
  const subset = gates.filter(([rule]) => ['R1', 'R2', 'R4'].includes(rule))
  const metrics = Object.fromEntries(subset.map(([, key]) => [key, reference.metrics[key]]))
  assert.deepEqual(loadViolations(metrics), [])
  assert.ok(violations({ ...reference, metrics }).length > 0)
  for (const [, key, min, max] of subset) {
    for (const value of [undefined, NaN, Number.isFinite(max) ? max + 1 : min - 1]) {
      assert.equal(loadViolations({ ...metrics, [key]: value }).length, 1, key)
    }
  }
})

const home = ['sensor.a', 'sensor.b', 'sensor.c']
const room = ['sensor.d', 'sensor.e']
const probes = [{ request: { type: 'subscribe_entities', id: 1 }, result: { type: 'result', id: 1, success: false } },
  { request: { type: 'subscribe_entities', id: 2, entity_ids: [] }, result: { type: 'result', id: 2, success: false } }]
const scopeReport = (frames, extra = {}) => ({
  evidence: scopeEvidence, probes, landing: 'home', active: [home], views: { home, 'rooms/shed': room }, frames, ...extra,
})
const frame = (ids, extra = {}) => ({ type: 'subscribe_entities', entity_ids: ids, accepted: true, ...extra })

test('R3 measures an exact landing Home scope and exact room scopes', () => {
  const { metrics, failures } = measureScope(scopeReport([frame([...home].reverse()), frame(room), frame(home)]))
  assert.deepEqual(failures, [])
  assert.deepEqual(metrics, {
    homeEntities: 3, unlistedEntities: 0, unfilteredSubscriptionChecks: 2, unfilteredSubscriptionsAccepted: 0,
  })
})

test('R3 rejects absent, empty and mislabelled evidence', () => {
  for (const report of [undefined, {}, scopeReport([]), scopeReport(undefined), scopeReport([frame(home)], { evidence: 'mock' }),
    scopeReport([frame(home)], { views: {} }), scopeReport([frame(home)], { views: { home, 'rooms/shed': [] } }),
    scopeReport([frame(home)], { views: [home] })]) {
    const { failures } = measureScope(report)
    assert.ok(failures.length, JSON.stringify(report))
  }
})

test('R3 rejects unfiltered subscriptions and counts the accepted ones', () => {
  const unfiltered = [{ type: 'subscribe_entities', accepted: true }, frame([]), frame('sensor.a'), frame([null]),
    { type: 'subscribe_events', accepted: true }, { type: 'subscribe_entities', accepted: false }]
  const { metrics, failures } = measureScope(scopeReport([frame(home), ...unfiltered]))
  assert.equal(metrics.unfilteredSubscriptionChecks, 2)
  assert.equal(metrics.unfilteredSubscriptionsAccepted, 5)
  assert.equal(failures.filter((f) => /has no explicit entity filter/.test(f)).length, 6)
  assert.ok(failures.includes('R3 unfilteredSubscriptionsAccepted requires a finite value in [0, 0]'))
})

test('R3 rejects unlisted, extra, missing and duplicate entities', () => {
  const cases = [
    [[...home, 'sensor.secret'], 'R3 unlistedEntities requires a finite value in [0, 0]'],
    [[...home, 'sensor.d'], 'R3 subscription 0 is not exactly one authorized view'],
    [home.slice(1), 'R3 subscription 0 is not exactly one authorized view'],
    [[...home, 'sensor.a'], 'R3 subscription 0 repeats an entity'],
  ]
  for (const [ids, expected] of cases) {
    const { metrics, failures } = measureScope(scopeReport([frame(ids)]))
    assert.ok(failures.includes(expected), `${ids}: ${failures}`)
    assert.equal(metrics.homeEntities, undefined)
    assert.ok(failures.includes('R3 homeEntities requires a finite value in [1, 150]'))
  }
  const later = measureScope(scopeReport([frame(home), frame([...room, 'sensor.x'])]))
  assert.equal(later.metrics.unlistedEntities, 1)
})

test('R3 requires the landing view first and rejects an oversized Home', () => {
  assert.ok(measureScope(scopeReport([frame(room), frame(home)])).failures
    .includes('R3 first subscription is not the home landing view'))
  assert.ok(measureScope(scopeReport([frame(home)], { landing: undefined })).failures.length)
  const big = Array.from({ length: 151 }, (_, i) => `sensor.n${i}`)
  const { metrics, failures } = measureScope(scopeReport([frame(big)], { views: { home: big }, active: [big] }))
  assert.equal(metrics.homeEntities, 151)
  assert.deepEqual(failures, ['R3 homeEntities requires a finite value in [1, 150]'])
})

test('R3 requires confirmed Home and two matched rejection results, independently of normal frames', () => {
  for (const report of [
    scopeReport([frame(room)], { landing: 'rooms/shed' }),
    scopeReport([frame(home, { accepted: false })]),
    scopeReport([frame(home, { accepted: undefined })]),
    scopeReport([frame(home)], { active: [room] }),
    scopeReport([frame(home)], { active: [home, room] }),
    scopeReport([frame(home)], { probes: undefined }),
    scopeReport([frame(home)], { probes: [probes[0], probes[0]] }),
    scopeReport([frame(home)], { probes: [{ ...probes[0], result: probes[1].result }, probes[1]] }),
    scopeReport([frame(home)], { probes: [{ ...probes[0], result: { type: 'result', id: 1 } }, probes[1]] }),
  ]) assert.ok(measureScope(report).failures.length)
  const accepted = { ...probes[0], result: { ...probes[0].result, success: true } }
  const { metrics, failures } = measureScope(scopeReport([frame(home)], { probes: [accepted, probes[1]] }))
  assert.equal(metrics.unfilteredSubscriptionsAccepted, 1)
  assert.ok(failures.length)
})
