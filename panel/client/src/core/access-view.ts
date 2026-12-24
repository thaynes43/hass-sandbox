import { accessState, type AccessStatus, type Entry } from './view-model.ts'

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
  ['failed', 'fail'],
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

export interface AccessCount {
  status: AccessStatus
  flag: AccessFlag
  count: number
  text: string
  /** The one lock, contact or fault that is not as expected. */
  entry?: Entry
}

/**
 * The card's summary: one entry-lock expectation, or counts by status for
 * generic groups. Only the gateway can identify the four locks. A missing
 * reading, open contact or fault must still override an otherwise normal set.
 */
export function accessCounts(entries: readonly Entry[]): AccessCount[] {
  if (entries.some(entry => entry.gone)) return [{ status: 'unknown', flag: '', count: 0, text: 'Last known' }]
  const matched = normallyUnlocked(entries)
  const states = entries.map((entry) => ({ entry, status: accessState(entry)?.status ?? null }))
  if (matched) {
    const flagOf = (row: (typeof states)[number]) => accessFlag(row.status, row.entry === matched)
    const count = states.filter(flagOf).length
    const rank = (row: (typeof states)[number]) => accessRank(row.status, row.entry === matched)
    const first = states.reduce((lead, row) => (rank(row) < rank(lead) ? row : lead))
    const flag = flagOf(first)
    // One exception has no text here: its own name and reading say more.
    const text = !count ? 'All OK' : count === 1 ? ''
      : flag === 'fail' ? `${first.status === 'failed' ? 'Error' : 'Jammed'} +${count - 1}`
      : states.every((row) => !flagOf(row) || row.status === first.status) ? `${count} ${first.status}`
      : `${count} to check`
    return [{ status: first.status ?? 'locked', flag, count, text, ...(count === 1 && { entry: first.entry }) }]
  }
  return ACCESS_ORDER.flatMap(([status, flag]) => {
    const count = states.filter((row) => row.status === status).length
    return count ? [{ status, flag, count, text: `${count} ${status}` }] : []
  })
}

export function garageName(entry: Entry): string {
  return entry.label.replace(/\s+garage door$/i, '') || entry.label
}
