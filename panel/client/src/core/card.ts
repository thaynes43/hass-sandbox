import { isNote, type Entry } from './view-model.ts'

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
  /** Each reading has a second line for its value and supporting text. */
  tall: boolean
}

const ROW_PX = 30
const DENSE_PX = 22
/** Rows left under a text set large, and its lines with and without other entries below it. */
const LEAD_NOTE = { rows: 2, lines: 4, alone: 6 }

export function planCard(entries: readonly Entry[], room: number, hero: boolean, perLine: number): CardPlan {
  const first = hero ? entries[0] : undefined
  const rest = first ? entries.slice(1) : [...entries]
  let lead: CardRow | null = null
  let space = Math.max(0, room)
  if (first && isNote(first)) {
    lead = { entry: first, lines: rest.length > 0 ? LEAD_NOTE.lines : LEAD_NOTE.alone, dense: false }
    space = rest.length > 0 ? LEAD_NOTE.rows : 0
  } else if (first) {
    lead = { entry: first, lines: 1, dense: false }
  }
  // A group with more entries than rows shows one fewer and says how many are behind the card.
  const visible = rest.length > space ? rest.slice(0, Math.max(0, space - 1)) : rest
  const hidden = rest.length - visible.length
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
  return { lead, rows, hidden, tall }
}
