import assert from 'node:assert/strict'
import test from 'node:test'
import { gates, violations, loadViolations, throttle } from './budget.mjs'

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
