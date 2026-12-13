import { TELEMETRY_WIRE_LIMITS, type TelemetryWireField, type TelemetryWireMetrics } from './protocol.ts'

/**
 * On-device telemetry. The collector keeps the fixed numeric aggregates below
 * for Diagnostics: no raw events, free text, URLs, entity IDs, user or device
 * identifiers. Every value is a finite integer clamped to its range. Only the
 * six gateway fields derived from them by `toWireMetrics` leave the client.
 */
export const METRIC_LIMITS = {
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
} as const

export type MetricName = keyof typeof METRIC_LIMITS
export type Metrics = Partial<Record<MetricName, number>>

const METRIC_NAMES = Object.keys(METRIC_LIMITS) as MetricName[]
const MAX_SAMPLES = 256
export const MIN_REPORT_INTERVAL_MS = 60_000

/** Returns only allowlisted keys holding finite numbers, rounded and clamped. */
export function sanitizeMetrics(input: unknown): Metrics {
  const clean: Metrics = {}
  if (typeof input !== 'object' || input === null) return clean
  const source = input as Record<string, unknown>
  for (const name of METRIC_NAMES) {
    const value = source[name]
    if (typeof value !== 'number' || !Number.isFinite(value)) continue
    clean[name] = Math.min(METRIC_LIMITS[name], Math.max(0, Math.round(value)))
  }
  return clean
}

/**
 * Which aggregate feeds each gateway field. `when` names the count that must be
 * above zero for the value to mean anything: with no tap in the window there is
 * no tap latency to report, and a zero would drag the gateway's sums down.
 */
const WIRE_SOURCES: Record<TelemetryWireField, { from: MetricName; when?: MetricName }> = {
  tapMs: { from: 'tapP95Ms', when: 'tapCount' },
  longTaskMs: { from: 'longTaskMaxMs', when: 'longTaskCount' },
  longTaskCount: { from: 'longTaskCount' },
  heapBytes: { from: 'heapUsedBytes' },
  reconnectCount: { from: 'reconnectCount' },
  reconnectMs: { from: 'reconnectMaxMs', when: 'reconnectCount' },
}

function validMetric(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
}

/**
 * Maps the collector's aggregates onto the gateway's telemetry fields. This is
 * the only shape that goes on the wire:
 *
 * | Wire field | Source | Meaning |
 * | --- | --- | --- |
 * | `tapMs` | `tapP95Ms` | 95th percentile tap to paint, when `tapCount > 0` |
 * | `longTaskMs` | `longTaskMaxMs` | longest long task, when `longTaskCount > 0` |
 * | `longTaskCount` | `longTaskCount` | long tasks in the window |
 * | `heapBytes` | `heapUsedBytes` | last heap reading, where the engine has one |
 * | `reconnectCount` | `reconnectCount` | reconnects in the window |
 * | `reconnectMs` | `reconnectMaxMs` | longest reconnect, when `reconnectCount > 0` |
 *
 * A source that is absent, not a number, not finite or negative is rejected:
 * its field is left out, never defaulted. A value above the gateway's maximum
 * is sent as that maximum. Values are integers. No other key can be produced,
 * whatever `input` holds. Returns null when no field is valid, so nothing is
 * sent.
 */
export function toWireMetrics(input: unknown): TelemetryWireMetrics | null {
  if (typeof input !== 'object' || input === null) return null
  const source = input as Record<string, unknown>
  const wire: TelemetryWireMetrics = {}
  let fields = 0
  for (const field of Object.keys(TELEMETRY_WIRE_LIMITS) as TelemetryWireField[]) {
    const { from, when } = WIRE_SOURCES[field]
    const value = source[from]
    if (!validMetric(value)) continue
    if (when !== undefined) {
      const count = source[when]
      if (!validMetric(count) || count < 1) continue
    }
    wire[field] = Math.min(TELEMETRY_WIRE_LIMITS[field], Math.round(value))
    fields += 1
  }
  return fields > 0 ? wire : null
}

function usable(value: number): boolean {
  return Number.isFinite(value) && value >= 0
}

export class TelemetryCollector {
  private readonly now: () => number
  private readonly minIntervalMs: number
  private lastReportAt = Number.NEGATIVE_INFINITY

  private tapSamples: number[] = []
  private tapCount = 0
  private tapMax = 0
  private longTaskCount = 0
  private longTaskMax = 0
  private longTaskTotal = 0
  private heapUsed: number | null = null
  private reconnectCount = 0
  private reconnectMax = 0
  private reconnectTotal = 0

  constructor(options: { now?: () => number; minIntervalMs?: number } = {}) {
    this.now = options.now ?? Date.now
    this.minIntervalMs = options.minIntervalMs ?? MIN_REPORT_INTERVAL_MS
  }

  get sampleCount(): number {
    return this.tapSamples.length
  }

  /** Tap to next paint, in milliseconds. */
  recordTap(ms: number): void {
    if (!usable(ms)) return
    this.tapCount += 1
    this.tapMax = Math.max(this.tapMax, ms)
    // A fixed ring keeps memory and the percentile cost bounded.
    if (this.tapSamples.length < MAX_SAMPLES) this.tapSamples.push(ms)
    else this.tapSamples[this.tapCount % MAX_SAMPLES] = ms
  }

  recordLongTask(ms: number): void {
    if (!usable(ms)) return
    this.longTaskCount += 1
    this.longTaskMax = Math.max(this.longTaskMax, ms)
    this.longTaskTotal += ms
  }

  recordHeap(bytes: number): void {
    if (usable(bytes)) this.heapUsed = bytes
  }

  recordReconnect(ms: number): void {
    if (!usable(ms)) return
    this.reconnectCount += 1
    this.reconnectMax = Math.max(this.reconnectMax, ms)
    this.reconnectTotal += ms
  }

  snapshot(): Metrics {
    const sorted = [...this.tapSamples].sort((a, b) => a - b)
    const p95 = sorted.length ? sorted[Math.max(0, Math.ceil(sorted.length * 0.95) - 1)] : 0
    return sanitizeMetrics({
      tapCount: this.tapCount,
      tapP95Ms: p95,
      tapMaxMs: this.tapMax,
      longTaskCount: this.longTaskCount,
      longTaskMaxMs: this.longTaskMax,
      longTaskTotalMs: this.longTaskTotal,
      heapUsedBytes: this.heapUsed ?? undefined,
      reconnectCount: this.reconnectCount,
      reconnectMaxMs: this.reconnectMax,
      reconnectTotalMs: this.reconnectTotal,
    })
  }

  /**
   * Hands one report to `send` at most once per interval. The window resets
   * only when `send` accepts the report, so nothing is lost while offline.
   * `send` receives the full aggregates; the session maps them to wire fields.
   */
  flush(send: (metrics: Metrics) => boolean): boolean {
    const now = this.now()
    if (now - this.lastReportAt < this.minIntervalMs) return false
    if (!send(this.snapshot())) return false
    this.lastReportAt = now
    this.tapSamples = []
    this.tapCount = 0
    this.tapMax = 0
    this.longTaskCount = 0
    this.longTaskMax = 0
    this.longTaskTotal = 0
    this.heapUsed = null
    this.reconnectCount = 0
    this.reconnectMax = 0
    this.reconnectTotal = 0
    return true
  }
}
