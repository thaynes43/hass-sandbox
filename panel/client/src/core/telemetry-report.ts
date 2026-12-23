import type { MetricName, Metrics } from './telemetry.ts'

/** What Diagnostics shows of the telemetry aggregates, and the most each can be. */
export const METRIC_LIMITS: Readonly<Record<MetricName, number>> = {
  tapCount: 10_000,
  tapP95Ms: 60_000,
  tapMaxMs: 60_000,
  longTaskCount: 10_000,
  longTaskMaxMs: 60_000,
  longTaskTotalMs: 600_000,
  heapUsedBytes: 4_000_000_000,
  reconnectCount: 1_000,
  reconnectMaxMs: 3_600_000,
  reconnectTotalMs: 3_600_000,
}

/** Returns only allowlisted keys holding finite numbers, rounded and clamped. */
export function sanitizeMetrics(input: unknown): Metrics {
  const clean: Metrics = {}
  if (typeof input !== 'object' || input === null) return clean
  const source = input as Record<string, unknown>
  for (const name of Object.keys(METRIC_LIMITS) as MetricName[]) {
    const value = source[name]
    if (typeof value !== 'number' || !Number.isFinite(value)) continue
    clean[name] = Math.min(METRIC_LIMITS[name], Math.max(0, Math.round(value)))
  }
  return clean
}
