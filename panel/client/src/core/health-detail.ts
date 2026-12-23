import { attributeRows } from './attribute-rows.ts'
import { describe, type Entry, type Reading } from './view-model.ts'

/**
 * The Health board: Home's Health entries put in the order someone checking
 * on the house reads them. A rank only says how loudly a reading is shown.
 * Individual results come from the selected checker's current report.
 *
 * A reading is ranked from what it says outright, never from its key, label
 * or position. The heartbeat is overdue when `describe` calls it stale. A
 * typed binary sensor, or a state that is exactly one of a few plain status
 * words, is a reported problem or a reported OK. A state that is missing,
 * unavailable or unknown has no reading. Anything else, such as a number, a
 * free text or an untyped on or off, is shown as reported and is never called
 * healthy.
 */
export type HealthRank = 'overdue' | 'fault' | 'missing' | 'reported' | 'ok'

/** Most pressing first. The lanes and the worst rank follow this order. */
export const HEALTH_RANKS: readonly HealthRank[] = ['overdue', 'fault', 'missing', 'reported', 'ok']

export interface HealthCheck {
  entry: Entry
  reading: Reading
  rows: [name: string, value: string][]
  rank: HealthRank
  /** The rank in words, so that it never rests on color alone. */
  word: string
  /** Some text is longer than a closed check shows, so the check can be opened. */
  long: boolean
  /** The value is a sentence, not a figure, and is set in reading type. */
  wordy: boolean
}

export interface HealthLane {
  rank: HealthRank
  title: string
  checks: HealthCheck[]
}

export interface HealthTally {
  rank: HealthRank
  count: number
  /** What the count is of, to be read after the number. */
  words: string
}

export interface HealthBoard {
  /** The one date reading the view marked as the heartbeat, or null when it marked none. */
  heartbeat: HealthCheck | null
  /** Every other entry, in lanes that have at least one check, most pressing first. */
  lanes: HealthLane[]
  tally: HealthTally[]
  /** The most pressing rank on the board, or null when nothing is reported. */
  worst: HealthRank | null
  total: number
}

/** The state of a typed binary sensor that is a problem in itself. The other of on and off is its OK. */
const BINARY_FAULT: Readonly<Record<string, 'on' | 'off'>> = {
  problem: 'on',
  battery: 'on',
  smoke: 'on',
  gas: 'on',
  moisture: 'on',
  connectivity: 'off',
}

/** Whole states that name a problem or its absence by themselves. Any other text is left as reported. */
const FAULT_WORDS: ReadonlySet<string> = new Set(['critical', 'degraded', 'warning', 'error', 'failed', 'failing', 'problem', 'fault'])
const OK_WORDS: ReadonlySet<string> = new Set(['ok', 'healthy'])

const TITLES: Readonly<Record<HealthRank, string>> = {
  overdue: 'Overdue',
  fault: 'Needs attention',
  missing: 'No reading',
  reported: 'Reported as is',
  ok: 'Reported OK',
}

/** Letters of a value that fit in large type, and of any text that fit in a closed check. */
const FIGURE = 24
const CLOSED = 96

function rankOf(entry: Entry, reading: Reading): HealthRank {
  if (reading.tone === 'na') return 'missing'
  if (entry.healthHeartbeat) return reading.tone === 'on' ? 'overdue' : 'ok'
  const state = entry.state ?? ''
  if (entry.kind === 'binary_sensor') {
    const device = String(entry.attributes.device_class)
    const fault = Object.hasOwn(BINARY_FAULT, device) ? BINARY_FAULT[device] : undefined
    if (fault === undefined || (state !== 'on' && state !== 'off')) return 'reported'
    return state === fault ? 'fault' : 'ok'
  }
  const word = state.trim().toLowerCase()
  return FAULT_WORDS.has(word) ? 'fault' : OK_WORDS.has(word) ? 'ok' : 'reported'
}

function check(entry: Entry, now: number): HealthCheck {
  const reading = describe(entry, now)
  const rows = attributeRows(entry, now)
  const rank = rankOf(entry, reading)
  const texts = [reading.value, reading.title, reading.detail, ...rows.map(([, value]) => value)]
  return {
    entry,
    reading,
    rows,
    rank,
    word: entry.healthHeartbeat && rank === 'ok' ? 'On time' : TITLES[rank],
    long: texts.some((text) => text.length > CLOSED),
    wordy: reading.value.length > FIGURE,
  }
}

function tallyWords(rank: HealthRank, count: number): string {
  if (rank === 'fault') return count === 1 ? 'needs attention' : 'need attention'
  if (rank === 'missing') return 'with no reading'
  return rank === 'ok' ? 'reported OK' : rank === 'overdue' ? 'overdue' : 'reported as is'
}

/** The board for a list of Health entries at a clock time. The list handed in is not changed. */
export function healthBoard(entries: readonly Entry[], now: number): HealthBoard {
  const checks = entries.map((entry) => check(entry, now))
  const heartbeat = checks.find(({ entry }) => entry.healthHeartbeat) ?? null
  const lanes = HEALTH_RANKS.map((rank): HealthLane => ({
    rank,
    title: TITLES[rank],
    checks: checks.filter((item) => item !== heartbeat && item.rank === rank),
  })).filter((lane) => lane.checks.length > 0)
  return {
    heartbeat,
    lanes,
    tally: lanes.map(({ rank, checks: { length } }) => ({ rank, count: length, words: tallyWords(rank, length) })),
    worst: HEALTH_RANKS.find((rank) => checks.some((item) => item.rank === rank)) ?? null,
    total: entries.length,
  }
}

/** A checker's report in the gateway's own words and order (gateway/panel_gateway/checker_rows.py). */
interface Report {
  checked: string | null
  passing: number | null
  total: number | null
  clipped: boolean
  results: { name: string; state: string | null; value: string | null; changed: string | null }[]
  /** That alerts are muted, and until when if that is known. */
  muted?: string
  history?: { time: string; name: string; change: string }[]
}

export const checkerReport = (entry?: Entry) => entry?.healthReport as Report | undefined

/** Merge the current rows only. A lost heartbeat clears history along with the results. */
export function alertHistory(entries: readonly Entry[]) {
  return entries.flatMap((entry) => (checkerReport(entry)?.history ?? []).map((event) => ({ ...event, label: entry.label })))
    .sort((a, b) => b.time.localeCompare(a.time))
}
