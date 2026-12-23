import { isModel } from './protocol.ts'
import { attributeRows } from './attribute-rows.ts'
import { calendarInstant, describe, type Entry, type Reading } from './view-model.ts'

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

interface Result {
  name: string
  state: 'ok' | 'critical' | 'warning' | 'degraded' | null
  value: string | null
  changed: string | null
}

interface Report {
  checked: string | null
  passing: number | null
  total: number | null
  clipped: boolean
  results: Result[]
}

function wallTime(raw: unknown): string | null {
  return typeof raw === 'string' && /^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d$/.test(raw) && calendarInstant(raw) !== null
    ? raw.replace('T', ' ') : null
}

function publishedReport(entry: Entry) {
  const raw = entry.healthReport
  return entry.group === 'health' && (entry.kind === 'checker' || entry.kind === 'dependency') && isModel(raw)
    ? raw : null
}

/** Let the controller lift a timed mute. The display's clock cannot confirm it. */
export function muteStatus(entry: Entry): string | null {
  const raw = publishedReport(entry)
  if (raw?.muted !== true) return null
  const until = wallTime(raw.until)
  return until ? `Alerts muted until ${until}` : 'Alerts muted'
}

const validName = (name: unknown): name is string => typeof name === 'string' && /^[A-Za-z][A-Za-z0-9 -]{0,39}$/.test(name)

function transitionState(raw: unknown, name: string): string | null {
  if (typeof raw !== 'string') return null
  const allowed = name === 'Alerts' ? ['muted', 'unmuted']
    : name === 'Auto-repair' ? ['idle', 'pending', 'in_progress', 'success', 'failed']
      : ['ok', 'warning', 'critical', 'degraded', 'unknown']
  if (!allowed.includes(raw)) return null
  return raw === 'ok' ? 'OK' : raw.replace('_', ' ')
}

function duration(seconds: unknown): string {
  if (typeof seconds !== 'number' || !Number.isInteger(seconds) || seconds < 1 || seconds > 31_536_000) return ''
  if (seconds < 60) return seconds + 's'
  if (seconds < 3600) return Math.floor(seconds / 60) + 'm'
  if (seconds < 86400) return Math.floor(seconds / 3600) + 'h'
  return Math.floor(seconds / 86400) + 'd'
}

/** Merge the current rows only. A lost heartbeat clears history along with the results. */
export function alertHistory(entries: readonly Entry[]) {
  const alerts = []
  for (const entry of entries) {
    const history = publishedReport(entry)?.history
    if (!Array.isArray(history) || history.length > 20) continue
    for (const event of history) {
      if (!isModel(event) || !validName(event.name)) continue
      const time = wallTime(event.time)
      const before = transitionState(event.before, event.name)
      const after = transitionState(event.after, event.name)
      if (!time || !before || !after || before === after) continue
      alerts.push({ time, label: entry.label, name: event.name, before, after, elapsed: duration(event.seconds) })
    }
  }
  return alerts.sort((a, b) => b.time.localeCompare(a.time)).slice(0, 20)
}

/** Only read the sanitized result vocabulary. Keep the checker usable if its optional report is absent. */
export function checkerReport(entry: Entry): Report | null {
  const raw = publishedReport(entry)
  if (!raw) return null
  const { checked, passing, total, clipped, results } = raw
  if (!Array.isArray(results) || results.length > 20 || typeof clipped !== 'boolean') return null
  const rows: Result[] = []
  for (const row of results) {
    if (!isModel(row)) return null
    const { name, state, value, changed } = row
    if (!validName(name)) return null
    if (state !== 'ok' && state !== 'critical' && state !== 'warning' && state !== 'degraded' && state !== null) return null
    const reading = typeof value === 'string' && /^[A-Za-z0-9 %./-]{1,48}$/.test(value) && !/[a-z][./]|[./][a-z]/i.test(value)
      ? value : null
    rows.push({ name, state, value: reading, changed: wallTime(changed) })
  }
  const hits = rows.filter(row => row.state === 'ok').length
  const counted = typeof total === 'number' && typeof passing === 'number' && Number.isInteger(total) &&
    Number.isInteger(passing) && passing >= hits && total <= 9999 && total - passing >= rows.length - hits
  return {
    checked: wallTime(checked), passing: counted ? passing : null, total: counted ? total : null,
    clipped, results: rows.sort((a, b) => a.name.localeCompare(b.name, 'en', { numeric: true })),
  }
}
