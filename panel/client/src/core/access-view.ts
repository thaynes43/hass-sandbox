import { accessState, attributeRows, describe, type AccessStatus, type Entry, type Tone } from './view-model.ts'

/**
 * The read-only status of Home's garage and locks groups. A lock, a cover and
 * a door or lock sensor is picked by its kind and device class and read by its
 * explicit state, never by its key, label, group or position. A state that is
 * missing or not one named here is unavailable or unknown, never locked or
 * closed. Every other entry is shown as reported. Only the complete entry-lock set
 * uses the wall display's expected states. Tiles always report the real state.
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

/** Gateway marker only. Do not infer this from the label or state. */
export function normallyUnlocked(entries: readonly Entry[]): Entry | undefined {
  if (entries[0]?.group !== 'locks') return
  const locks = entries.filter(entry => entry.kind === 'lock')
  const marked = locks.filter(entry => entry.expectUnlocked)
  if (locks.length === 4 && marked.length === 1) return marked[0]
}

/** Only the priority changes. Keep the actual reading on the tile. */
function priorityStatus(status: AccessStatus, exception: boolean): AccessStatus {
  if (exception && status === 'unlocked') return 'locked'
  if (exception && status === 'locked') return 'unlocked'
  return status
}

export function accessFlag(status: AccessStatus | null, exception: boolean): AccessFlag {
  return status === null ? '' : FLAGS.get(priorityStatus(status, exception)) ?? ''
}

export function accessRank(status: AccessStatus | null, exception = false): number {
  if (status === null) return ACCESS_ORDER.length
  return RANKS.get(status === 'closed' ? 'locked' : priorityStatus(status, exception)) ?? ACCESS_ORDER.length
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
  /** Entry-lock expectation summary or counts by status for generic groups. */
  counts: AccessCount[]
}

export function accessView(entries: readonly Entry[], now: number): AccessView {
  const matched = normallyUnlocked(entries)
  const tiles: AccessTile[] = []
  const tally = new Map<AccessStatus, number>()
  for (const entry of entries) {
    const reading = describe(entry, now)
    const { state } = entry
    const exception = entry === matched
    const access = accessState(entry)
    const status = access?.status ?? null
    // A blank state has nothing to read, even when a unit would be set beside it.
    const blank = (state ?? reading.value).replaceAll('_', ' ').trim() === '' || reading.value.trim() === ''
    let flag: AccessFlag = ''
    let tone: Tone = blank ? 'na' : reading.tone
    if (status !== null) {
      flag = accessFlag(status, exception)
      // A flagged tile sets its own colors, so its text takes no tone of its own.
      tone = flag === 'quiet' ? 'na' : 'idle'
      tally.set(status, (tally.get(status) ?? 0) + 1)
    }
    // A text helper is read as written, not reshaped into a state word.
    const note = status === null && entry.kind === 'input_text' && tone !== 'na'
    const lines = [exception && 'Normally unlocked', access?.label, reading.title !== entry.label && reading.title, reading.detail]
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
  // Only the gateway can identify the four locks. A missing reading, open
  // contact or fault must still override an otherwise normal set of states.
  const priority = (tile: AccessTile) => accessRank(tile.status, tile.entry === matched)
  tiles.sort((a, b) => priority(a) - priority(b))
  if (matched) {
    const count = tiles.filter(tile => accessFlag(tile.status, tile.entry === matched)).length
    const first = tiles[0]
    const text = !count ? 'All OK' : first.flag === 'fail' ? 'Jammed' :
      count === 1 && first.entry.label.length <= 12 ? 'Check ' + first.entry.label : count + ' to check'
    return { tiles, counts: [{ status: first.status ?? 'locked', flag: first.flag || (count ? 'quiet' : ''), count, text }] }
  }
  const counts: AccessCount[] = []
  for (const [status, flag] of ACCESS_ORDER) {
    const count = tally.get(status)
    if (count) counts.push({ status, flag, count, text: `${count} ${status}` })
  }
  return { tiles, counts }
}

/** The sheet keeps controls ahead of sensors, in their original order, through every state change.
 * The four-lock summary is computed from readings, not the wall's input helpers. */
export function accessSheet(entries: readonly Entry[], now: number): AccessView {
  const rows = normallyUnlocked(entries)
    ? entries.filter(e => e.kind !== 'input_select' && e.kind !== 'input_text') : entries
  const view = accessView(rows, now)
  const rank = (tile: AccessTile) => (tile.entry.kind === 'lock' || tile.entry.kind === 'cover' ? 0 : rows.length)
    + rows.indexOf(tile.entry)
  view.tiles.sort((a, b) => rank(a) - rank(b))
  return view
}

export function garageName(entry: Entry): string {
  return entry.label.replace(/\s+garage door$/i, '') || entry.label
}

/** A cover's own validated timestamp is the only source of elapsed time. */
export function doorTime({ entry, rows }: AccessTile, now: number): string {
  const changed = entry.attributes.last_changed
  if (typeof changed !== 'string') return ''
  const seconds = Math.floor((now - Date.parse(changed)) / 1000)
  if (!(seconds >= 0)) return ''
  if (entry.state === 'open') {
    if (seconds < 60) return 'for <1m'
    const minutes = Math.floor(seconds / 60)
    return 'for ' + (minutes < 60 ? '' : Math.floor(minutes / 60) + 'h ') + minutes % 60 + 'm'
  }
  const at = rows.find(([name]) => name === 'Last changed')?.[1]
  return at && entry.state === 'closed' ? 'at ' + at : ''
}
