import { accessState, attributeRows, describe, type AccessStatus, type Entry, type Tone } from './view-model.ts'

/**
 * The read-only status of Home's garage and locks groups. A lock, a cover and
 * a door or lock sensor is picked by its kind and device class and read by its
 * explicit state, never by its key, label, group or position. A state that is
 * missing or not one named here is unavailable or unknown, never locked or
 * closed. Every other entry is shown as reported. Nothing here says a group is
 * secure: it counts what each entry reports and no more.
 */
export type { AccessStatus } from './view-model.ts'
/** The stylesheet class that sets a status apart: a fault, one to notice, one not known, or none. */
export type AccessFlag = 'fail' | 'warn' | 'quiet' | ''

/** Every status in the order the summary counts them, with its flag. */
export const ACCESS_ORDER: readonly (readonly [AccessStatus, AccessFlag])[] = [
  ['jammed', 'fail'],
  ['unlocked', 'warn'],
  ['open', 'warn'],
  ['moving', 'warn'],
  ['unavailable', 'quiet'],
  ['unknown', 'quiet'],
  ['locked', ''],
  ['closed', ''],
]
const FLAGS = new Map(ACCESS_ORDER)
const RANKS = new Map(ACCESS_ORDER.map(([status], index) => [status, index]))

export function accessException(status: AccessStatus | null): boolean {
  return status !== null && status !== 'locked' && status !== 'closed'
}

export function accessRank(status: AccessStatus | null): number {
  if (status === null) return ACCESS_ORDER.length
  return RANKS.get(status === 'closed' ? 'locked' : status) ?? ACCESS_ORDER.length
}

export interface AccessTile {
  entry: Entry
  /** Null for an entry that is not a lock, a cover or a door or lock sensor. */
  status: AccessStatus | null
  /** The state in the words it was reported in. Never blank. */
  value: string
  /** What the entry is and its supporting text, one line each. */
  lines: string[]
  tone: Tone
  /** The tile's surface: a fault, one to notice, or the plain one. */
  flag: 'fail' | 'warn' | ''
  /** The value is a text helper's own words, to wrap over lines. */
  note: boolean
  rows: [name: string, value: string][]
}

export interface AccessCount {
  status: AccessStatus
  flag: AccessFlag
  count: number
  text: string
}

export interface AccessView {
  /** Typed exceptions first, followed by locked or closed readings and helpers. */
  tiles: AccessTile[]
  /** One count for each status reported, most urgent first. Empty when no entry is typed. */
  counts: AccessCount[]
}

export function accessView(entries: readonly Entry[], now: number): AccessView {
  const tiles: AccessTile[] = []
  const tally = new Map<AccessStatus, number>()
  for (const entry of entries) {
    const reading = describe(entry, now)
    const { state } = entry
    const access = accessState(entry)
    const status = access?.status ?? null
    // A blank state has nothing to read, even when a unit would be set beside it.
    const blank = (state ?? reading.value).replaceAll('_', ' ').trim() === '' || reading.value.trim() === ''
    let flag: AccessFlag = ''
    let tone: Tone = blank ? 'na' : reading.tone
    if (status !== null) {
      flag = FLAGS.get(status) ?? ''
      // A flagged tile sets its own colors, so its text takes no tone of its own.
      tone = flag === 'quiet' ? 'na' : 'idle'
      tally.set(status, (tally.get(status) ?? 0) + 1)
    }
    // A text helper is read as written, not reshaped into a state word.
    const note = status === null && entry.kind === 'input_text' && tone !== 'na'
    const lines = [access?.label, reading.title !== entry.label && reading.title, reading.detail]
    tiles.push({
      entry,
      status,
      value: status === null && blank ? 'Nothing reported' : note ? (state ?? '').trim() : reading.value,
      lines: [...new Set(lines.filter((line): line is string => Boolean(line)))],
      tone,
      flag: flag === 'quiet' ? '' : flag,
      note,
      rows: attributeRows(entry, now),
    })
  }
  const counts: AccessCount[] = []
  for (const [status, flag] of ACCESS_ORDER) {
    const count = tally.get(status)
    if (count) counts.push({ status, flag, count, text: `${count} ${status}` })
  }
  tiles.sort((a, b) => accessRank(a.status) - accessRank(b.status))
  return { tiles, counts }
}
