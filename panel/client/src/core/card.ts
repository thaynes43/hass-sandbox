import { accessFlag, accessRank, normallyUnlocked } from './access-view.ts'
import { accessState, type Entry } from './view-model.ts'

/**
 * How one Home card spends its fixed height. A place holds a set number of
 * 30 px rows under its heading. A text entry takes the rows left over as
 * wrapped lines, and a card with rows to spare gives each reading two.
 */
export interface CardRow {
  entry: Entry
  /** Lines of text the row may use before it ends in an ellipsis. */
  lines: number
  /** Smaller type, for a text too long for its rows at the normal size. */
  dense: boolean
}

export interface CardPlan {
  rows: CardRow[]
  /** Entries that did not fit and are behind the card. */
  hidden: number
  /** Hidden typed access exceptions. */
  hiddenAttention?: number
  /** Each reading has a second line for its value and supporting text. */
  tall: boolean
}

const ROW_PX = 30
const DENSE_PX = 22

/** A text to be read. It is one also while it is missing. */
const isNote = ({ said }: Entry) => said?.note !== undefined

function accessRow(entry: Entry, exception?: Entry): number {
  return accessRank(accessState(entry)?.status ?? null, entry === exception)
}

/**
 * Which of a group's entries a Home card lists first, lowest number first. A
 * card has only a few rows, and key order can hide important readings. The
 * rank comes from the typed reading, never from its key, label or position.
 */
const FIRST_ROWS: ReadonlyMap<string, (entry: Entry, exception?: Entry) => number> = new Map([
  // Thermostats, then the sensors beside them.
  ['climate', ({ kind }: Entry) => (kind === 'climate' ? 0 : 1)],
  // Keep the heartbeat and its stale warning visible even in a compact place.
  ['health', ({ healthHeartbeat }: Entry) => (healthHeartbeat ? 0 : 1)],
  ['garage', accessRow],
  ['locks', accessRow],
  // The frame that names the filter it has on display, then the rest.
  ['photos', ({ photoFilter }: Entry) => (photoFilter ? 0 : 1)],
  // Indicators that are on, running and paused timers, the other timers, then the rest.
  [
    'timers',
    ({ kind, state }: Entry) =>
      kind === 'input_boolean' && state === 'on' ? 0 : kind !== 'timer' ? 3 : state === 'active' || state === 'paused' ? 1 : 2,
  ],
])

/**
 * A group's entries in the order its Home card lists them, as a new list.
 * Entries of equal rank, and every entry of a group with no rule, keep the
 * order they came in. The list handed in is not changed.
 */
export function cardOrder(entries: readonly Entry[], exception = normallyUnlocked(entries)): Entry[] {
  const rank = (entry: Entry): number => FIRST_ROWS.get(entry.group)?.(entry, exception) ?? 0
  return [...entries].sort((a, b) => rank(a) - rank(b))
}

export function planCard(entries: readonly Entry[], room: number, perLine: number): CardPlan {
  const exception = normallyUnlocked(entries)
  const ordered = cardOrder(entries, exception)
  const group = ordered[0]?.group
  const exceptions = group === 'garage' || group === 'locks'
    ? ordered.filter((entry) => accessFlag(accessState(entry)?.status ?? null, entry === exception)).length
    : 0
  // A text helper can repeat an old all-clear. Keep it in the detail when any typed reading needs attention.
  const candidates = exceptions ? ordered.filter((entry) => entry.kind !== 'input_text') : ordered
  const space = Math.max(0, room)
  // In the smallest Climate slots keep both thermostats. The header already counts all readings.
  const reserve = space === 2 && ordered[1]?.kind === 'climate' && ordered[1].group === 'climate' ? 0 : 1
  const visible = ordered.length > space ? candidates.slice(0, Math.max(0, space - reserve)) : candidates
  const hidden = ordered.length - visible.length
  const hiddenAttention = Math.max(0, exceptions - visible.length)
  const notes = visible.filter(isNote).length
  const spare = Math.max(0, space - visible.length - (hidden > 0 ? 1 : 0))
  const extra = notes > 0 ? Math.floor(spare / notes) : 0
  const rows = visible.map((entry): CardRow => {
    if (!isNote(entry)) return { entry, lines: 1, dense: false }
    const lines = 1 + extra
    const dense = (entry.state ?? '').trim().length > lines * perLine
    return { entry, lines: dense ? Math.floor((lines * ROW_PX) / DENSE_PX) : lines, dense }
  })
  const tall = notes === 0 && hidden === 0 && visible.length > 0 && visible.length * 2 <= space
  return { rows, hidden, tall, ...(hiddenAttention > 0 ? { hiddenAttention } : {}) }
}
