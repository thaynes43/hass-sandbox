import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

export const throttle = 6
export const byteLimits = { initialJsGzipBytes: 60_000, initialCssGzipBytes: 15_000, transferBytes: 150_000 }
export const minimumSoakMs = 2 * 60 * 60_000
export const requiredDropMs = 60_000

// Readings must carry coverage as well as values. An empty report is a failure.
export const gates = [
  ['R1', 'initialJsGzipBytes', 1, byteLimits.initialJsGzipBytes],
  ['R1', 'initialCssGzipBytes', 0, byteLimits.initialCssGzipBytes],
  ['R1', 'transferBytes', 1, byteLimits.transferBytes],
  ['R2', 'coldRequests', 1, 10],
  ['R2', 'warmMisses', 1, 3],
  ['R2', 'otherOriginRequests', 0, 0],
  ['R3', 'homeEntities', 1, 150],
  ['R3', 'unlistedEntities', 0, 0],
  ['R3', 'unfilteredSubscriptionsAccepted', 0, 0],
  ['R3', 'unfilteredSubscriptionChecks', 1, Infinity],
  ['R4', 'idleWindowMs', 60_000, Infinity],
  ['R4', 'idleLongestTaskMs', 0, 100],
  ['R4', 'idleTasksOver50PerMinute', 0, 1],
  ['R9', 'soakWindowMs', minimumSoakMs, Infinity],
  ['R9', 'soakHeapSamples', 3, Infinity],
  ['R9', 'burstsTested', 1, Infinity],
  ['R9', 'burstsWithoutFreshChange', 0, 0],
  ['R9', 'steadyHeapBytes', 1, 50_000_000],
  ['R9', 'heapGrowthBytesPerDay', 0, 5_000_000],
  ['R9', 'soakReloadsOrCrashes', 0, 0],
  ['R10', 'restartRecoveryMs', 0, 10_000],
  ['R10', 'dropWindowMs', requiredDropMs, Infinity],
  ['R10', 'dropStaleMs', 0, 10_000],
  ['R10', 'dropRecoveryMs', 0, 5000],
  ['R10', 'wakeTapMs', 0, 2000],
  ['R11', 'homeViewsInspected', 1, Infinity],
  ['R11', 'forbiddenHomeFeatures', 0, 0],
  ['R12', 'styleTimerFilesInspected', 1, Infinity],
  ['R12', 'disallowedStylesOrTimers', 0, 0],
  ['R13', 'secretScanTargets', 3, Infinity],
  ['R13', 'secretFindings', 0, 0],
]

export function violations(report) {
  const failures = []
  if (report?.evidence !== 'integrated-fixture') failures.push('Full integrated-fixture evidence is required')
  if (report?.chromiumMajor !== 134 || report?.cpuThrottle !== throttle) {
    failures.push(`Chromium 134 and ${throttle}x CPU throttling are required`)
  }
  return failures.concat(metricViolations(report?.metrics, gates))
}

// This subset cannot stand in for the complete integrated-fixture report.
const loadGates = gates.filter(([rule]) => ['R1', 'R2', 'R4'].includes(rule))
export function loadViolations(metrics) {
  return metricViolations(metrics, loadGates)
}

// R3 is measured from the subscription frames the real gateway sent to the synthetic
// upstream. Each subscription must name a nonempty, duplicate-free set of entity IDs
// that is exactly one authorized view, and the first must be the landing view. Frames
// without an explicit filter fail even if the upstream rejects them.
export const scopeEvidence = 'gateway-upstream-frames'
const scopeGates = gates.filter(([rule]) => rule === 'R3')
const isEntityList = (ids) => Array.isArray(ids) && ids.length > 0 && ids.every((id) => typeof id === 'string' && id)

export function measureScope(report) {
  const failures = []
  const metrics = {}
  const views = report?.views
  const frames = report?.frames
  const viewSets = views && typeof views === 'object' && !Array.isArray(views)
    ? Object.entries(views).filter(([, ids]) => isEntityList(ids)).map(([view, ids]) => [view, new Set(ids)])
    : []
  if (report?.evidence !== scopeEvidence) failures.push(`R3 evidence must be ${scopeEvidence}`)
  if (!viewSets.length || viewSets.length !== Object.keys(views).length) failures.push('R3 authorized views are missing or empty')
  if (!Array.isArray(frames) || !frames.length) failures.push('R3 subscription frames are missing')
  if (report?.landing !== 'home' || !Object.hasOwn(views ?? {}, 'home')) failures.push('R3 requires Home as the landing view')
  if (failures.length) return { metrics, failures }

  const active = report.active
  const home = new Set(views.home)
  if (!Array.isArray(active) || active.length !== 1 || !isEntityList(active[0]) ||
    active[0].length !== home.size || new Set(active[0]).size !== home.size || !active[0].every((id) => home.has(id))) {
    failures.push('R3 final active scope must be Home alone')
  }

  const listed = new Set(viewSets.flatMap(([, ids]) => [...ids]))
  const unlisted = new Set()
  let unfilteredAccepted = 0
  const probes = report.probes
  let checked = 0
  if (!Array.isArray(probes) || probes.length !== 2) {
    failures.push('R3 requires both omitted and empty filter probes')
  } else {
    for (const [n, probe] of probes.entries()) {
      const { request, result } = probe ?? {}
      const expectedFilter = n === 0 ? !Object.hasOwn(request ?? {}, 'entity_ids')
        : Array.isArray(request?.entity_ids) && request.entity_ids.length === 0
      if (!expectedFilter || request?.type !== 'subscribe_entities' || request.id !== n + 1 ||
        result?.type !== 'result' || result.id !== request.id || typeof result.success !== 'boolean') {
        failures.push('R3 missing or mismatched probe result')
        continue
      }
      checked++
      if (result.success) unfilteredAccepted++
    }
  }
  for (const [n, frame] of frames.entries()) {
    const ids = frame?.entity_ids
    if (frame?.type !== 'subscribe_entities' || !isEntityList(ids)) {
      failures.push(`R3 subscription ${n} has no explicit entity filter`)
      if (frame?.accepted !== false) unfilteredAccepted += 1
      continue
    }
    if (frame.accepted !== true) failures.push(`R3 subscription ${n} was not confirmed`)
    for (const id of ids) if (!listed.has(id)) unlisted.add(id)
    const unique = new Set(ids)
    if (unique.size !== ids.length) failures.push(`R3 subscription ${n} repeats an entity`)
    const match = viewSets.filter(([, set]) => set.size === ids.length && unique.size === ids.length && [...unique].every((id) => set.has(id)))
    if (match.length !== 1) failures.push(`R3 subscription ${n} is not exactly one authorized view`)
    if (n === 0) {
      if (match.length === 1 && match[0][0] === 'home' && frame.accepted === true) metrics.homeEntities = ids.length
      else failures.push(`R3 first subscription is not the ${report.landing} landing view`)
    }
  }
  metrics.unlistedEntities = unlisted.size
  metrics.unfilteredSubscriptionChecks = checked
  metrics.unfilteredSubscriptionsAccepted = unfilteredAccepted
  return { metrics, failures: failures.concat(metricViolations(metrics, scopeGates)) }
}

// R10 is computed from boundary timestamps on one host monotonic clock. Each
// interval starts at the fault boundary or the request to resume JavaScript
// and ends when the browser was observed showing the result, so observation
// latency can only lengthen a reading. Each fault must deliver a value that
// differs from the one shown before it. A drop must stay continuous and no
// admission may occur. The display asks with plain requests while the link is
// down. The first follows the failure itself, so two prove that it retried by
// itself. It may try one socket: after a row of failed ones Chromium holds back
// the one that has to work once the link returns.
export const recoveryEvidence = 'loopback-r10-faults'
export const recoveryClock = 'CLOCK_MONOTONIC'
const recoveryGates = gates.filter(([rule]) => rule === 'R10')
const ordered = (...times) => times.every(Number.isFinite) && times.every((t, i) => i === 0 || t >= times[i - 1])
const changed = (fault) => typeof fault?.before === 'string' && typeof fault?.after === 'string' &&
  fault.before !== '' && fault.after !== '' && fault.before !== fault.after

export function measureRecovery(report) {
  const failures = []
  const metrics = {}
  if (report?.evidence !== recoveryEvidence) failures.push(`R10 evidence must be ${recoveryEvidence}`)
  if (report?.clock !== recoveryClock) failures.push(`R10 timestamps must share ${recoveryClock}`)
  if (failures.length) return { metrics, failures }
  const { restart, drop, wake } = report
  if (!ordered(restart?.faultAt, restart?.servingAt, restart?.freshAt) || !changed(restart)) {
    failures.push('R10 restart evidence is missing, out of order or unchanged')
  } else metrics.restartRecoveryMs = restart.freshAt - restart.servingAt
  if (!ordered(drop?.downAt, drop?.staleAt, drop?.upAt, drop?.freshAt) || !changed(drop)) {
    failures.push('R10 drop evidence is missing, out of order or unchanged')
  } else if (!Number.isInteger(drop.asked) || drop.asked < 2 || drop.admitted !== 0) {
    failures.push('R10 drop was not continuous or the display did not retry by itself')
  } else if (!Number.isInteger(drop.refused) || drop.refused < 0 || drop.refused > 1) {
    failures.push('R10 drop was not limited to one socket while the link was down')
  } else {
    metrics.dropWindowMs = drop.upAt - drop.downAt
    metrics.dropStaleMs = drop.staleAt - drop.downAt
    metrics.dropRecoveryMs = drop.freshAt - drop.upAt
  }
  if (!ordered(wake?.frozenAt, wake?.activeAt, wake?.tapAt, wake?.shownAt) || wake.activeAt - wake.frozenAt < 5000) {
    failures.push('R10 wake evidence is missing or out of order')
  } else metrics.wakeTapMs = wake.shownAt - wake.activeAt
  return { metrics, failures: failures.concat(metricViolations(metrics, recoveryGates)) }
}

// R9 is measured from one isolated, hosted soak of the real client and gateway
// against the loopback upstream. Every timestamp shares the host monotonic clock.
// Heap readings follow a forced GC, start after warmup and are evenly spaced across
// at least half the minimum window. Growth is the least-squares slope scaled to a
// day. Each burst sends unique, increasing readings at 50 changes/s through the
// real upstream while Home is shown. Delivery counts only when the page showed
// intermediate readings in each third of the burst, never out of order, and then
// converged to the last one. The final value alone never proves delivery.
export const soakEvidence = 'loopback-r9-soak'
export const soakClock = 'CLOCK_MONOTONIC'
export const soakPlan = {
  durationMs: minimumSoakMs + 5 * 60_000,
  warmupMs: 10 * 60_000,
  samples: 7,
  burstChanges: 500,
  burstRate: 50,
}
export const minimumWarmupMs = 5 * 60_000
export const burstRateTolerance = 0.1
export const burstConvergenceMs = 5000
export const minimumIntermediates = 3
export const sampleSpacingTolerance = 0.2
const soakGates = gates.filter(([rule]) => rule === 'R9')
const count = (n) => Number.isSafeInteger(n) && n >= 0

export function measureBurst(burst, window = {}) {
  const failures = []
  const { base, count: changes, sent, deliveries, startAt, firstSentAt, lastSentAt, endAt, convergedAt } = burst ?? {}
  if (!Number.isSafeInteger(base) || !Number.isSafeInteger(changes) || changes < soakPlan.burstRate ||
    sent !== changes || deliveries !== changes) {
    return ['burst did not send every unique change through the upstream subscription']
  }
  if (!ordered(window.from ?? startAt, startAt, firstSentAt, lastSentAt, endAt, convergedAt, window.to ?? convergedAt)) {
    return ['burst timestamps are missing, out of order or outside the soak window']
  }
  const rate = ((changes - 1) * 1000) / (lastSentAt - firstSentAt)
  if (!(Math.abs(rate - soakPlan.burstRate) <= soakPlan.burstRate * burstRateTolerance)) {
    failures.push(`burst rate ${Number.isFinite(rate) ? rate.toFixed(1) : rate}/s is not ${soakPlan.burstRate}/s`)
  }
  if (burst.onHome !== true) failures.push('burst ran while Home was not shown')
  const last = changes - 1
  const observed = Array.isArray(burst.observed) ? burst.observed : []
  const { before, sentAt, observedAt } = burst
  if (!Array.isArray(sentAt) || sentAt.length !== changes || !ordered(...sentAt) ||
    sentAt[0] !== firstSentAt || sentAt.at(-1) !== lastSentAt) return ['missing or invalid send times']
  // Verify a sustained rate, including catch-up after a scheduler stall.
  for (let i = soakPlan.burstRate; i < changes; i++) {
    const interval = sentAt[i] - sentAt[i - soakPlan.burstRate]
    if (Math.abs(1000 / interval - 1) > burstRateTolerance) {
      failures.push('burst rate was not sustained')
      break
    }
  }
  if (typeof before !== 'string' || !/^-?\d+$/.test(before) || observed[0] !== before ||
    !Array.isArray(observedAt) || observedAt.length !== observed.length || !ordered(...observedAt)) {
    return ['missing or invalid baseline or observation times']
  }
  const indexes = []
  const fresh = new Set()
  for (const [i, value] of observed.entries()) {
    if (value === burst.before && indexes.length === 0) continue
    const n = typeof value === 'string' && /^-?\d+$/.test(value) ? Number(value) - base : NaN
    if (!Number.isInteger(n) || n < 0 || n > last) {
      failures.push('burst showed a reading that was not sent in it')
      break
    }
    if (indexes.length && n <= indexes.at(-1)) {
      failures.push('burst readings went backwards or repeated')
      break
    }
    const interval = Math.floor((3 * (observedAt[i] - firstSentAt)) / (lastSentAt - firstSentAt))
    if (n < last && interval === Math.floor((3 * n) / last)) fresh.add(interval)
    indexes.push(n)
  }
  const intermediates = indexes.filter((n) => n < last)
  if (intermediates.length < minimumIntermediates || fresh.size !== 3) {
    failures.push('burst lacks fresh intermediate readings in each third')
  }
  if (indexes.at(-1) !== last || burst.final !== String(base + last) || convergedAt - lastSentAt > burstConvergenceMs) {
    failures.push(`burst did not converge to its last reading within ${burstConvergenceMs} ms`)
  }
  return failures
}

const leastSquaresSlope = (points) => {
  const mx = points.reduce((a, [x]) => a + x, 0) / points.length
  const my = points.reduce((a, [, y]) => a + y, 0) / points.length
  const sxy = points.reduce((a, [x, y]) => a + (x - mx) * (y - my), 0)
  const sxx = points.reduce((a, [x]) => a + (x - mx) ** 2, 0)
  return sxy / sxx
}

export function measureSoak(report) {
  const failures = []
  const metrics = {}
  if (report?.evidence !== soakEvidence) failures.push(`R9 evidence must be ${soakEvidence}`)
  if (report?.clock !== soakClock) failures.push(`R9 timestamps must share ${soakClock}`)
  if (report?.chromiumMajor !== 134 || report?.cpuThrottle !== throttle) {
    failures.push(`R9 requires Chromium 134 and ${throttle}x CPU throttling`)
  }
  if (failures.length) return { metrics, failures }
  const { startedAt, warmupEndAt, endedAt, wallStartedAt, wallEndedAt } = report
  if (!ordered(startedAt, warmupEndAt, endedAt) || warmupEndAt - startedAt < minimumWarmupMs) {
    failures.push('R9 window or warmup is missing or out of order')
    return { metrics, failures: failures.concat(metricViolations(metrics, soakGates)) }
  }
  metrics.soakWindowMs = endedAt - startedAt
  const wall = wallEndedAt - wallStartedAt
  if (!Number.isFinite(wall) || Math.abs(wall - metrics.soakWindowMs) > Math.max(60_000, metrics.soakWindowMs * 0.01)) {
    failures.push('R9 monotonic and wall-clock elapsed time disagree')
  }

  const samples = Array.isArray(report.samples) ? report.samples : []
  metrics.soakHeapSamples = samples.length
  const valid = samples.every((s) => s?.gc === true && s.onHome === true && Number.isSafeInteger(s.heapBytes) && s.heapBytes > 0)
  const times = samples.map((s) => s?.at)
  if (!valid || !ordered(warmupEndAt, ...times, endedAt) || new Set(times).size !== times.length) {
    failures.push('R9 heap samples must be post-GC on Home, ordered and after warmup')
  } else if (samples.length >= 3) {
    const gaps = times.slice(1).map((t, i) => t - times[i])
    const mean = gaps.reduce((a, b) => a + b, 0) / gaps.length
    if (gaps.some((g) => Math.abs(g - mean) > mean * sampleSpacingTolerance)) failures.push('R9 heap samples are not evenly spaced')
    else if (times.at(-1) - times[0] < minimumSoakMs / 2) failures.push('R9 heap samples cover too little of the window')
    else {
      metrics.steadyHeapBytes = Math.max(...samples.map((s) => s.heapBytes))
      const slope = leastSquaresSlope(samples.map((s) => [s.at, s.heapBytes]))
      metrics.heapGrowthBytesPerDay = Math.max(0, Math.round(slope * 86_400_000))
    }
  }

  const bursts = Array.isArray(report.bursts) ? report.bursts : []
  metrics.burstsTested = bursts.length
  metrics.burstsWithoutFreshChange = 0
  for (const [n, burst] of bursts.entries()) {
    const problems = measureBurst(burst, { from: startedAt, to: endedAt })
    if (problems.length) {
      metrics.burstsWithoutFreshChange++
      failures.push(...problems.map((p) => `R9 burst ${n}: ${p}`))
    }
  }

  const { reloads, crashes, pageErrors } = report
  if (!count(reloads) || !count(crashes) || !count(pageErrors)) failures.push('R9 reload, crash and page error counts are required')
  else {
    metrics.soakReloadsOrCrashes = reloads + crashes
    if (pageErrors) failures.push(`R9 saw ${pageErrors} page errors`)
  }
  return { metrics, failures: failures.concat(metricViolations(metrics, soakGates)) }
}

function metricViolations(metrics, required) {
  const failures = []
  for (const [rule, metric, min, max] of required) {
    const value = metrics?.[metric]
    if (!Number.isFinite(value) || value < min || value > max) {
      failures.push(`${rule} ${metric} requires a finite value in [${min}, ${max}]`)
    }
  }
  return failures
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const report = JSON.parse(readFileSync(process.argv[2], 'utf8'))
  for (const [rule, metric] of gates) {
    const value = report?.metrics?.[metric]
    console.log(`${rule} ${metric}: ${Number.isFinite(value) ? value : 'MISSING'}`)
  }
  for (const failure of violations(report)) console.error(failure)
  process.exitCode = Number(violations(report).length > 0)
}
