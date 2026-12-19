import { accessException, accessRank } from './access-view.ts'
import { accessState, isNote, type Entry } from './view-model.ts'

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
  /** The entry set large in the first place, or null. */
  lead: CardRow | null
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
/** Rows left under a text set large, and its lines with and without other entries below it. */
const LEAD_NOTE = { rows: 2, lines: 4, alone: 6 }

function accessRow(entry: Entry): number {
  return accessRank(accessState(entry)?.status ?? null)
}

/**
 * Which of a group's entries a Home card lists first, lowest number first. A
 * card has only a few rows, and key order can hide important readings. The
 * rank comes from the typed reading, never from its key, label or position.
 */
const FIRST_ROWS: ReadonlyMap<string, (entry: Entry) => number> = new Map([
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
export function cardOrder(entries: readonly Entry[]): Entry[] {
  const rank = (entry: Entry): number => FIRST_ROWS.get(entry.group)?.(entry) ?? 0
  return [...entries].sort((a, b) => rank(a) - rank(b))
}

export function planCard(entries: readonly Entry[], room: number, hero: boolean, perLine: number): CardPlan {
  const ordered = cardOrder(entries)
  const group = ordered[0]?.group
  const exceptions = group === 'garage' || group === 'locks'
    ? ordered.filter((entry) => accessException(accessState(entry)?.status ?? null)).length
    : 0
  const first = hero ? ordered[0] : undefined
  const rest = first ? ordered.slice(1) : ordered
  // A text helper can repeat an old all-clear. Keep it in the detail when any typed reading needs attention.
  const candidates = exceptions ? rest.filter((entry) => entry.kind !== 'input_text') : rest
  let lead: CardRow | null = null
  let space = Math.max(0, room)
  if (first && isNote(first)) {
    lead = { entry: first, lines: rest.length > 0 ? LEAD_NOTE.lines : LEAD_NOTE.alone, dense: false }
    space = rest.length > 0 ? LEAD_NOTE.rows : 0
  } else if (first) {
    lead = { entry: first, lines: 1, dense: false }
  }
  // In the smallest Climate slots keep both thermostats. The header already counts all readings.
  const reserve = !hero && space === 2 && rest[1]?.kind === 'climate' && rest[1].group === 'climate' ? 0 : 1
  const visible = rest.length > space ? candidates.slice(0, Math.max(0, space - reserve)) : candidates
  const hidden = rest.length - visible.length
  const hiddenAttention = Math.max(0, exceptions - visible.length - (first ? 1 : 0))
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
  return { lead, rows, hidden, tall, ...(hiddenAttention > 0 ? { hiddenAttention } : {}) }
}
