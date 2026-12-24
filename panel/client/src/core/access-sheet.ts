import { accessCounts, accessFlag, accessRank, normallyUnlocked, type AccessCount, type AccessFlag, type AccessStatus } from './access-view.ts'
import { attributeRows } from './attribute-rows.ts'
import { accessState, describe, type Entry, type Tone } from './view-model.ts'

/** The tiles behind the garage and locks cards. `access-view.ts` holds what the cards on Home need. */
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

export interface AccessView {
  /** Typed exceptions first, followed by locked or closed readings and helpers. */
  tiles: AccessTile[]
  /** Entry-lock expectation summary or counts by status for generic groups. */
  counts: AccessCount[]
}

export function accessView(entries: readonly Entry[], now: number): AccessView {
  const matched = normallyUnlocked(entries)
  const tiles: AccessTile[] = []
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
  const priority = (tile: AccessTile) => accessRank(tile.status, tile.entry === matched)
  tiles.sort((a, b) => priority(a) - priority(b))
  const counts = accessCounts(entries)
  const [first] = counts
  const one = tiles.find(tile => tile.entry === first?.entry)
  if (one) {
    const { status, flag, value, entry: { label } } = one
    first.text = status === 'moving' ? `${label} ${value.toLowerCase()}` : flag === 'fail' ? `${label}: ${value}` : `Check ${label}`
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

/** The surface behind a status, as on Home: blue while it moves, red for a fault, amber for anything else to look at. */
export const surface = ({ status, flag }: { status: AccessStatus | null; flag: AccessFlag }) => status === 'moving' ? 'moving' : flag

/** A cover's own validated timestamp is the only source of elapsed time. */
export function doorTime({ entry, rows }: AccessTile, now: number): string {
  const changed = entry.attributes.last_changed
  if (typeof changed !== 'string' || entry.gone) return ''
  const seconds = Math.floor((now - Date.parse(changed)) / 1000)
  if (!(seconds >= 0)) return ''
  if (entry.state === 'open') {
    if (seconds < 60) return 'for <1m'
    const minutes = Math.floor(seconds / 60)
    return 'for ' + (minutes < 60 ? '' : Math.floor(minutes / 60) + 'h ') + minutes % 60 + 'm'
  }
  const at = rows.find(([name]) => name === 'Last changed')?.[1]
  return at && entry.state === 'closed' ? 'since ' + at : ''
}
