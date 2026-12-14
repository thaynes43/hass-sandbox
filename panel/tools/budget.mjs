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
