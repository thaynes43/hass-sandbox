import { attributeRows, describe, type Entry, type Tone } from './view-model.ts'

/**
 * The read-only status of Home's garage and locks groups. A lock, a cover and
 * a door or lock sensor is picked by its kind and device class and read by its
 * explicit state, never by its key, label, group or position. A state that is
 * missing or not one named here is unavailable or unknown, never locked or
 * closed. Every other entry is shown as reported. Nothing here says a group is
 * secure: it counts what each entry reports and no more.
 */
export type AccessStatus = 'jammed' | 'unlocked' | 'open' | 'moving' | 'unavailable' | 'unknown' | 'locked' | 'closed'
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

type States = ReadonlyMap<string, AccessStatus>
const table = (states: Record<string, AccessStatus>): States => new Map(Object.entries(states))

const LOCK = table({ locked: 'locked', unlocked: 'unlocked', jammed: 'jammed', open: 'open', locking: 'moving', unlocking: 'moving', opening: 'moving' })
const COVER = table({ open: 'open', closed: 'closed', opening: 'moving', closing: 'moving' })
const OPENING = table({ on: 'open', off: 'closed' })
const LATCH = table({ on: 'unlocked', off: 'locked' })
const SENSORS: ReadonlyMap<unknown, readonly [string, States]> = new Map([
  ['door', ['Door sensor', OPENING]],
  ['garage_door', ['Garage door sensor', OPENING]],
  ['window', ['Window sensor', OPENING]],
  ['opening', ['Opening sensor', OPENING]],
  ['lock', ['Lock sensor', LATCH]],
])

function typed({ kind, attributes }: Entry): readonly [what: string, states: States] | undefined {
  if (kind === 'lock') return ['Lock', LOCK]
  if (kind === 'cover') return [attributes.device_class === 'garage' ? 'Garage door' : 'Cover', COVER]
  return kind === 'binary_sensor' ? SENSORS.get(attributes.device_class) : undefined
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
  /** Locks, covers and door sensors, then every other entry, each in the order they came. */
  tiles: AccessTile[]
  /** One count for each status reported, most urgent first. Empty when no entry is typed. */
  counts: AccessCount[]
}

export function accessView(entries: readonly Entry[], now: number): AccessView {
  const tiles: AccessTile[] = []
  const reported: AccessTile[] = []
  const tally = new Map<AccessStatus, number>()
  for (const entry of entries) {
    const reading = describe(entry, now)
    const { state } = entry
    const kind = typed(entry)
    // A blank state has nothing to read, even when a unit would be set beside it.
    const blank = (state ?? reading.value).replaceAll('_', ' ').trim() === '' || reading.value.trim() === ''
    let status: AccessStatus | null = null
    let flag: AccessFlag = ''
    let tone: Tone = blank ? 'na' : reading.tone
    if (kind) {
      status = state === null || state === 'unavailable' ? 'unavailable' : (kind[1].get(state) ?? 'unknown')
      flag = FLAGS.get(status) ?? ''
      // A flagged tile sets its own colors, so its text takes no tone of its own.
      tone = flag === 'quiet' ? 'na' : 'idle'
      tally.set(status, (tally.get(status) ?? 0) + 1)
    }
    // A text helper is read as written, not reshaped into a state word.
    const note = !kind && entry.kind === 'input_text' && tone !== 'na'
    const lines = [kind?.[0], reading.title !== entry.label && reading.title, reading.detail]
    ;(kind ? tiles : reported).push({
      entry,
      status,
      value: status === 'unknown' ? 'Unknown' : blank ? 'Nothing reported' : note ? (state ?? '').trim() : reading.value,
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
  return { tiles: [...tiles, ...reported], counts }
}
