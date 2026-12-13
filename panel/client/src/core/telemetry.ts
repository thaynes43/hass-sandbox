/**
 * On-device telemetry. Only the fixed numeric aggregates below ever leave the
 * client: no raw events, free text, URLs, entity IDs, user or device
 * identifiers. Every value is a finite integer clamped to its range.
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
   */
  flush(send: (metrics: Record<string, number>) => boolean): boolean {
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
