import { TELEMETRY_WIRE_LIMITS, type TelemetryWireField, type TelemetryWireMetrics } from './protocol.ts'

/**
 * On-device telemetry. The collector keeps the fixed numeric aggregates below:
 * no raw events, free text, URLs, entity IDs, user or device identifiers. Only
 * the six gateway fields that `toWireMetrics` makes of them leave the client.
 * Home loads this file. What only Diagnostics shows is in telemetry-report.ts.
 */
export interface Metrics {
  tapCount?: number
  tapP95Ms?: number
  tapMaxMs?: number
  longTaskCount?: number
  longTaskMaxMs?: number
  longTaskTotalMs?: number
  heapUsedBytes?: number
  reconnectCount?: number
  reconnectMaxMs?: number
  reconnectTotalMs?: number
}
export type MetricName = keyof Metrics

const MAX_SAMPLES = 256
export const MIN_REPORT_INTERVAL_MS = 60_000

/** A number that can be a reading at all: finite and not negative. */
function usable(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
}

/**
 * Which aggregate feeds each gateway field. The third name is the count that
 * must be above zero for the value to mean anything: with no tap in the window
 * there is no tap latency to report, and a zero would drag the gateway's sums down.
 *
 * | Wire field | Meaning |
 * | --- | --- |
 * | `tapMs` | 95th percentile tap to paint |
 * | `longTaskMs` | longest long task |
 * | `longTaskCount` | long tasks in the window |
 * | `heapBytes` | last heap reading, where the engine has one |
 * | `reconnectCount` | reconnects in the window |
 * | `reconnectMs` | longest reconnect |
 */
const WIRE: readonly (readonly [TelemetryWireField, from: MetricName, when?: MetricName])[] = [
  ['tapMs', 'tapP95Ms', 'tapCount'],
  ['longTaskMs', 'longTaskMaxMs', 'longTaskCount'],
  ['longTaskCount', 'longTaskCount'],
  ['heapBytes', 'heapUsedBytes'],
  ['reconnectCount', 'reconnectCount'],
  ['reconnectMs', 'reconnectMaxMs', 'reconnectCount'],
]

/**
 * Maps the collector's aggregates onto the gateway's telemetry fields. This is
 * the only shape that goes on the wire.
 *
 * A source that is absent, not a number, not finite or negative is rejected:
 * its field is left out, never defaulted. A value above the gateway's maximum
 * is sent as that maximum. Values are integers. No other key can be produced,
 * whatever `input` holds. Returns null when no field is valid, so nothing is
 * sent.
 */
export function toWireMetrics(input: unknown): TelemetryWireMetrics | null {
  const source = (input ?? {}) as Record<string, unknown>
  const wire: TelemetryWireMetrics = {}
  for (const [field, from, when] of WIRE) {
    const value = source[from]
    const count = when ? source[when] : 1
    if (usable(value) && usable(count) && count >= 1) wire[field] = Math.min(TELEMETRY_WIRE_LIMITS[field], Math.round(value))
  }
  return Object.keys(wire).length ? wire : null
}

/** One kind of event: how many, the longest and all together. */
const tally = () => ({ count: 0, max: 0, total: 0 })
const blank = () => ({ taps: [] as number[], tap: tally(), longTask: tally(), reconnect: tally(), heap: undefined as number | undefined })

export class TelemetryCollector {
  readonly #now: () => number
  readonly #minIntervalMs: number
  #lastReportAt = Number.NEGATIVE_INFINITY
  #seen = blank()

  constructor(options: { now?: () => number; minIntervalMs?: number } = {}) {
    this.#now = options.now ?? Date.now
    this.#minIntervalMs = options.minIntervalMs ?? MIN_REPORT_INTERVAL_MS
  }

  get sampleCount(): number {
    return this.#seen.taps.length
  }

  #add(kind: 'tap' | 'longTask' | 'reconnect', ms: number): boolean {
    if (!usable(ms)) return false
    const sum = this.#seen[kind]
    sum.count += 1
    sum.max = Math.max(sum.max, ms)
    sum.total += ms
    return true
  }

  /** Tap to next paint, in milliseconds. */
  recordTap(ms: number): void {
    if (!this.#add('tap', ms)) return
    const { taps, tap } = this.#seen
    // A fixed ring keeps memory and the percentile cost bounded.
    if (taps.length < MAX_SAMPLES) taps.push(ms)
    else taps[tap.count % MAX_SAMPLES] = ms
  }

  recordLongTask(ms: number): void {
    this.#add('longTask', ms)
  }

  recordHeap(bytes: number): void {
    if (usable(bytes)) this.#seen.heap = bytes
  }

  recordReconnect(ms: number): void {
    this.#add('reconnect', ms)
  }

  /** The aggregates as measured. telemetry-report.ts rounds and limits them for Diagnostics. */
  snapshot(): Metrics {
    const { taps, tap, longTask, reconnect, heap } = this.#seen
    const sorted = [...taps].sort((a, b) => a - b)
    return {
      tapCount: tap.count,
      tapP95Ms: sorted[Math.max(0, Math.ceil(sorted.length * 0.95) - 1)] ?? 0,
      tapMaxMs: tap.max,
      longTaskCount: longTask.count,
      longTaskMaxMs: longTask.max,
      longTaskTotalMs: longTask.total,
      // These two stay below what the gateway would take.
      heapUsedBytes: heap && Math.min(4e9, heap),
      reconnectCount: Math.min(1000, reconnect.count),
      reconnectMaxMs: reconnect.max,
      reconnectTotalMs: reconnect.total,
    }
  }

  /**
   * Hands one report to `send` at most once per interval. The window resets
   * only when `send` accepts the report, so nothing is lost while offline.
   * `send` receives the full aggregates; the session maps them to wire fields.
   */
  flush(send: (metrics: Metrics) => boolean): boolean {
    const now = this.#now()
    if (now - this.#lastReportAt < this.#minIntervalMs || !send(this.snapshot())) return false
    this.#lastReportAt = now
    this.#seen = blank()
    return true
  }
}
