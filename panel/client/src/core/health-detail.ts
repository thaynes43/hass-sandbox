import { civilToday, monthDay } from './civil.ts'
import { attributeRows } from './attribute-rows.ts'
import { calendarInstant, describe, elapsed, type Entry, type HealthResult, type Reading, type Repair } from './view-model.ts'

/**
 * The Health board: Home's Health entries put in the order someone checking
 * on the house reads them. A rank only says how loudly a reading is shown.
 * Individual results come from the selected checker's current report. The
 * gateway has checked and bounded every part of that.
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

const homeTime = (time: string) => `${Number(time.slice(0, 2)) % 12 || 12}${time.slice(2, 5)} ${time < '12' ? 'AM' : 'PM'}`

/** "9:25 AM" today and "Dec 20, 9:25 AM" on another day. A published wall time is read as written, so no zone can move it. */
export function wallLabel(raw: string | null | undefined, now: number): string {
  if (!raw) return ''
  const [date, time] = raw.split('T')
  return date === civilToday(now) ? homeTime(time) : `${monthDay.format(Date.parse(date))}, ${homeTime(time)}`
}

/** The checks made since a round was asked for, of all that report a time. The stamps are the controller's own.
 *  Null while none reports one, as when the link is out, and 20 seconds after the last one. */
export function roundProgress(entries: readonly Entry[], asked: string, now: number): [done: number, all: number] | null {
  const times = entries.map(({ healthReport }) => healthReport?.checked).filter((time) => !!time).sort()
  const done = times.filter((time) => time! >= asked).length
  return done < times.length || now - (calendarInstant(times.at(-1) ?? '') ?? 0) < 20_000 ? [done, times.length] : null
}

/** What is wrong, from the failing results by name: "Ping: Timeout after 5s", with the number left out. */
export function faultText(results: readonly HealthResult[] = []): string {
  const [first, ...rest] = results.filter((row) => row.state && row.state !== 'ok')
  if (!first) return ''
  const reading = first.value && first.value !== first.state ? `${first.name}: ${first.value}` : first.name
  return rest.length ? `${reading} and ${rest.length} more` : reading
}

/** Let the controller lift a timed mute. The display's clock cannot confirm it. */
export function muteStatus({ healthReport }: Entry, now: number): string | null {
  if (!healthReport?.muted) return null
  return healthReport.until ? `Alerts muted until ${wallLabel(healthReport.until, now)}` : 'Alerts muted'
}

const REPAIR_WORDS = { idle: '', pending: 'Auto-repair is pending', in_progress: 'Repair in progress', success: 'Repair succeeded', failed: 'Repair failed' }

/** "Auto-repair in 4m 10s", or how the last repair went. Empty when there is nothing to tell. */
export function repairText({ status, due, says }: Repair, now: number): string {
  if (status !== 'pending' || due === null) return REPAIR_WORDS[status] + (says ? ` · ${says}` : '')
  const left = Math.ceil(due - now / 1000)
  if (left <= 0) return 'Starting repair…'
  return `Auto-repair in ${left < 60 ? '' : `${Math.floor(left / 60)}m `}${left % 60}s`
}

const stateText = (state = '') => state === 'ok' ? 'OK' : state.replace('_', ' ')

/** How many changes and notes the controller holds. The history shows the newest of them. */
export const alertCount = (entries: readonly Entry[]) => entries.reduce((sum, { healthReport }) => sum + (healthReport?.alerts ?? 0), 0)

/** Merge the current rows only. A lost heartbeat clears history along with the results. */
export const alertHistory = (entries: readonly Entry[]) => entries.flatMap(({ label, healthReport }) =>
  healthReport?.history?.map(({ time, name, note, before, after = '', seconds }) => ({
    time, label, name, sign: note ? 'note' : after,
    words: note ?? `${stateText(before)}${seconds ? ` for ${elapsed(seconds * 1000)}` : ''} → ${stateText(after)}`,
  })) ?? []).sort((a, b) => b.time.localeCompare(a.time))

/** The results of a check by name. */
export const resultsOf = ({ healthReport }: Entry) => healthReport?.results.toSorted((a, b) => a.name.localeCompare(b.name, 'en', { numeric: true }))
