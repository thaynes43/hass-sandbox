import assert from 'node:assert/strict'
import test from 'node:test'
import {
  gates, violations, loadViolations, measureScope, scopeEvidence, throttle, measureRecovery, recoveryEvidence, recoveryClock,
} from './budget.mjs'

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

// Synthetic boundary timestamps in ms on one monotonic clock, at each limit.
const recovery = () => ({
  evidence: recoveryEvidence,
  clock: recoveryClock,
  restart: { faultAt: 1000, servingAt: 2000, freshAt: 12_000, before: '73', after: '61' },
  drop: { downAt: 20_000, staleAt: 30_000, upAt: 80_000, freshAt: 85_000, before: '61', after: '62', refused: 1, asked: 2, admitted: 0 },
  wake: { frozenAt: 90_000, activeAt: 95_000, tapAt: 95_100, shownAt: 97_000 },
})
const seed = (path, value) => {
  const report = recovery()
  const [fault, key] = path.split('.')
  report[fault][key] = value
  return report
}

test('R10 measures restart, continuous drop and wake tap at inclusive limits', () => {
  const { metrics, failures } = measureRecovery(recovery())
  assert.deepEqual(failures, [])
  assert.deepEqual(metrics, {
    restartRecoveryMs: 10_000, dropWindowMs: 60_000, dropStaleMs: 10_000, dropRecoveryMs: 5000, wakeTapMs: 2000,
  })
  // The subset never stands in for the complete report or a soak.
  assert.ok(violations({ ...reference, metrics }).length > 0)
})

test('R10 rejects each seeded limit violation', () => {
  for (const [path, value, metric] of [
    ['restart.freshAt', 12_001, 'restartRecoveryMs'],
    ['drop.downAt', 20_001, 'dropWindowMs'],
    ['drop.staleAt', 30_001, 'dropStaleMs'],
    ['drop.freshAt', 85_001, 'dropRecoveryMs'],
    ['wake.shownAt', 97_001, 'wakeTapMs'],
  ]) {
    const { failures } = measureRecovery(seed(path, value))
    assert.deepEqual(failures, [`R10 ${metric} requires a finite value in [${gates.find(([, m]) => m === metric).slice(2).join(', ')}]`], path)
  }
})

test('R10 rejects absent, mislabelled, unmeasured and reordered evidence', () => {
  const bad = [undefined, {}, { ...recovery(), evidence: 'integrated-fixture' }, { ...recovery(), clock: 'Date.now' },
    { ...recovery(), restart: undefined }, { ...recovery(), drop: undefined }, { ...recovery(), wake: undefined }]
  for (const key of ['restart.faultAt', 'restart.servingAt', 'restart.freshAt', 'drop.downAt', 'drop.staleAt',
    'drop.upAt', 'drop.freshAt', 'wake.frozenAt', 'wake.activeAt', 'wake.tapAt', 'wake.shownAt']) {
    for (const value of [undefined, null, '1', NaN, Infinity]) bad.push(seed(key, value))
  }
  bad.push(seed('restart.freshAt', 1999), seed('drop.staleAt', 80_001), seed('drop.staleAt', 19_999),
    seed('drop.freshAt', 79_000), seed('wake.tapAt', 94_000), seed('wake.shownAt', 95_000))
  for (const report of bad) assert.ok(measureRecovery(report).failures.length, JSON.stringify(report))
})

test('R10 rejects unchanged values, an interrupted drop and no self-retry or a row of sockets', () => {
  for (const report of [seed('restart.after', '73'), seed('drop.after', '61'), seed('drop.before', undefined),
    seed('restart.after', ''), seed('drop.admitted', 1), seed('drop.admitted', undefined),
    seed('drop.asked', 1), seed('drop.asked', 2.5), seed('drop.asked', undefined),
    seed('drop.refused', 2), seed('drop.refused', 0.5), seed('drop.refused', undefined)]) {
    const { metrics, failures } = measureRecovery(report)
    assert.ok(failures.length, JSON.stringify(report))
    assert.ok(failures.some((f) => /R10 (restart|drop) (evidence|was not)/.test(f)), failures.join('; '))
    assert.ok(!('restartRecoveryMs' in metrics && 'dropRecoveryMs' in metrics))
  }
})

test('R10 wake cannot hide a slow resume before a quick tap', () => {
  const { metrics, failures } = measureRecovery({ ...recovery(), wake: { frozenAt: 85_000, activeAt: 91_000, tapAt: 95_100, shownAt: 97_000 } })
  assert.equal(metrics.wakeTapMs, 6000)
  assert.ok(measureRecovery(seed('wake.frozenAt', 95_000)).failures.length)
  assert.ok(failures.length)
})

// R9: synthetic reports only. These tests never wait, load a page or simulate the soak.
const { measureSoak, measureBurst, soakEvidence, soakClock, soakPlan, minimumSoakMs } = await import('./budget.mjs')
const day = 86_400_000
const goodBurst = (from, k = 0) => {
  const base = (k + 1) * 100_000
  const changes = soakPlan.burstChanges
  const startAt = from + 1000
  const firstSentAt = startAt + 1
  const lastSentAt = firstSentAt + ((changes - 1) * 1000) / soakPlan.burstRate
  const observed = ['20', ...[0, 40, 120, 200, 260, 330, 410, 470, changes - 1].map((n) => String(base + n))]
  const observedAt = observed.map((v, n) => n === 0 ? startAt - 5 : firstSentAt + (Number(v) - base) * 20 + 5)
  const sentAt = Array.from({ length: changes }, (_, n) => firstSentAt + n * 20)
  return { sentAt, observedAt, base, count: changes, sent: changes, deliveries: changes, startAt, firstSentAt, lastSentAt,
    endAt: lastSentAt + 1, convergedAt: lastSentAt + 400, before: '20', observed, final: String(base + changes - 1), onHome: true }
}
const soak = () => {
  const startedAt = 1_000_000
  const warmupEndAt = startedAt + soakPlan.warmupMs
  const endedAt = startedAt + soakPlan.durationMs
  const step = (endedAt - warmupEndAt) / (soakPlan.samples - 1)
  return {
    evidence: soakEvidence, clock: soakClock, chromiumMajor: 134, cpuThrottle: throttle,
    startedAt, warmupEndAt, endedAt, wallStartedAt: 5e12, wallEndedAt: 5e12 + soakPlan.durationMs,
    samples: Array.from({ length: soakPlan.samples }, (_, i) => ({
      at: warmupEndAt + i * step, heapBytes: 20_000_000 + i * 1000, gc: true, onHome: true })),
    bursts: [goodBurst(startedAt), goodBurst(warmupEndAt + step / 2, 1)],
    reloads: 0, crashes: 0, pageErrors: 0,
  }
}

test('R9 accepts a complete synthetic soak report and reports every R9 metric', () => {
  const { metrics, failures } = measureSoak(soak())
  assert.deepEqual(failures, [])
  for (const [rule, metric] of gates) if (rule === 'R9') assert.ok(Number.isFinite(metrics[metric]), metric)
  assert.ok(metrics.soakWindowMs >= minimumSoakMs)
  assert.equal(metrics.burstsTested, 2)
})

const r9Seeds = {
  'missing evidence': (r) => { delete r.evidence },
  'wrong clock': (r) => { r.clock = 'Date.now' },
  'wrong browser': (r) => { r.chromiumMajor = 135 },
  'wrong throttle': (r) => { r.cpuThrottle = 1 },
  'short duration': (r) => { r.endedAt = r.startedAt + minimumSoakMs - 1; r.wallEndedAt = r.wallStartedAt + minimumSoakMs - 1 },
  'out-of-order window': (r) => { r.warmupEndAt = r.endedAt + 1 },
  'short warmup': (r) => { r.warmupEndAt = r.startedAt + 1000 },
  'wall clock disagrees': (r) => { r.wallEndedAt = r.wallStartedAt + 1000 },
  'two samples': (r) => { r.samples = r.samples.slice(0, 2) },
  'no samples': (r) => { r.samples = [] },
  'sample without GC': (r) => { r.samples[1].gc = false },
  'sample off Home': (r) => { r.samples[1].onHome = false },
  'sample during warmup': (r) => { r.samples[0].at = r.warmupEndAt - 1 },
  'non-monotonic samples': (r) => { [r.samples[1].at, r.samples[2].at] = [r.samples[2].at, r.samples[1].at] },
  'uneven samples': (r) => { r.samples[1].at = r.samples[0].at + 1000 },
  'samples bunched together': (r) => { r.samples = r.samples.map((s, i) => ({ ...s, at: r.warmupEndAt + i * 60_000 })) },
  'nonnumeric heap': (r) => { r.samples[2].heapBytes = '1' },
  'heap over 50 MB': (r) => { r.samples[3].heapBytes = 50_000_001 },
  'heap growth over 5 MB/day': (r) => { r.samples = r.samples.map((s) => ({ ...s, heapBytes: 20_000_000 + Math.round((s.at * 6_000_000) / day) })) },
  'no bursts': (r) => { r.bursts = [] },
  'missing bursts': (r) => { delete r.bursts },
  'reload': (r) => { r.reloads = 1 },
  'crash': (r) => { r.crashes = 1 },
  'missing crash count': (r) => { delete r.crashes },
  'page error': (r) => { r.pageErrors = 1 },
}
for (const [name, seed] of Object.entries(r9Seeds)) {
  test(`R9 rejects seeded ${name}`, () => {
    const report = soak()
    seed(report)
    assert.ok(measureSoak(report).failures.length > 0)
  })
}

test('R9 accepts a falling heap as zero growth', () => {
  const report = soak()
  report.samples = report.samples.map((s, i) => ({ ...s, heapBytes: 30_000_000 - i * 100_000 }))
  const { metrics, failures } = measureSoak(report)
  assert.deepEqual(failures, [])
  assert.equal(metrics.heapGrowthBytesPerDay, 0)
})

const burstSeeds = {
  'missing send times': (b) => { delete b.sentAt },
  'stall and catch-up': (b) => { b.sentAt.fill(b.sentAt[75], 55, 75) },
  'buffered replay after sending ended': (b) => { b.observedAt = b.observed.map((_, i) => b.lastSentAt + i) },
  'no observation times': (b) => { delete b.observedAt },
  'missing observation time': (b) => { b.observedAt.pop() },
  'invalid baseline': (b) => { b.before = null },
  'no fresh delivery': (b) => { b.observed = [b.before, b.final] },
  'nothing observed': (b) => { b.observed = [] },
  'final value only': (b) => { b.observed = [b.final] },
  'intermediates in one third only': (b) => { b.observed = [0, 1, 2, b.count - 1].map((n) => String(b.base + n)) },
  'too few intermediates': (b) => { b.observed = [0, 250, b.count - 1].map((n) => String(b.base + n)) },
  'reading never sent': (b) => { b.observed.splice(3, 0, '999') },
  'reading from another burst': (b) => { b.observed.splice(3, 0, String(b.base + b.count + 5)) },
  'reading went backwards': (b) => { b.observed.splice(4, 0, String(b.base + 10)) },
  'no convergence': (b) => { b.final = String(b.base + b.count - 2) },
  'late convergence': (b) => { b.convergedAt = b.lastSentAt + 5001; b.endAt = b.lastSentAt + 1 },
  'slow rate': (b) => { b.lastSentAt = b.firstSentAt + (b.count - 1) * 40; b.endAt = b.lastSentAt + 1; b.convergedAt = b.endAt + 1 },
  'fast rate': (b) => { b.lastSentAt = b.firstSentAt + (b.count - 1) * 10; b.endAt = b.lastSentAt + 1; b.convergedAt = b.endAt + 1 },
  'changes not all sent': (b) => { b.sent = b.count - 1 },
  'no upstream subscriber': (b) => { b.deliveries = 0 },
  'too short': (b) => { b.count = 10; b.sent = 10; b.deliveries = 10 },
  'off Home': (b) => { b.onHome = false },
  'timestamps out of order': (b) => { b.firstSentAt = b.startAt - 1 },
  'missing timestamp': (b) => { delete b.convergedAt },
}
for (const [name, seed] of Object.entries(burstSeeds)) {
  test(`R9 burst rejects seeded ${name}`, () => {
    const b = goodBurst(0)
    assert.deepEqual(measureBurst(b), [])
    seed(b)
    assert.ok(measureBurst(b).length > 0)
    const report = soak()
    seed(report.bursts[1])
    const { metrics, failures } = measureSoak(report)
    assert.ok(failures.length > 0)
    assert.equal(metrics.burstsWithoutFreshChange, 1)
  })
}

test('R9 burst outside the soak window fails', () => {
  const report = soak()
  report.bursts[0] = goodBurst(report.endedAt)
  assert.ok(measureSoak(report).failures.length > 0)
})
