import type { RoomSection } from './room-order.ts'

/**
 * Tiles across the top of a room, and in a list that has the whole width, where
 * that is not 2 and 4. Primary has one more than the original's three, or its
 * television would take a row for itself and the room would scroll at 720p.
 */
const TOP: Record<string, number> = { 'kitchen-dining': 4, 'living-room': 4, primary: 4, 'bed-bath-beyond': 3 }
const WIDE: Record<string, number> = { 'living-room': 3, shed: 2 }
/** The areas the original puts on the right. Everything else reads down the left. */
const RIGHT = new Set(['Dining', 'Mudroom', 'Driveway', 'Study', 'Primary Bathroom', 'Primary Closet', 'Pink Room', 'White Room'])

/** A touch target for the heading, which also opens the whole area. */
export const HEAD = 48
/** The most a row may take, as a part of the sheet: a room with four devices gets four large targets. */
const MOST = .27
/** The least a row may take: a 48 px tile and the space around it. */
export const MIN_STEP = 56

export interface Bank<S> {
  section: S
  cols: number
  /** Rows each tile takes, in order: a graph, or a shade with its own buttons, takes two. */
  spans: number[]
  rows: number
  headed: boolean
}
export interface RoomPlan<S> {
  /** One row of tiles, in whole pixels, so a scroll can stop on one. */
  step: number
  head: number
  /** The height of the whole room when all of it shows, or 0 when it has to scroll. */
  height: number
  /** Side by side within a band, one band under the other. */
  bands: Bank<S>[][][]
}

/**
 * Where the grid puts each tile, so that a short last row does not leave a hole
 * beside a tall one. Two tall tiles never overlap by half: each graph in the
 * shed stays beside its own switch.
 */
export function spans(tall: readonly boolean[], cols: number): { spans: number[]; rows: number } {
  const result = tall.map(big => big ? 2 : 1)
  const taken: number[][] = []
  const starts = new Set<number>()
  let row = 0
  let col = 0
  tall.forEach((big, index) => {
    while (taken[row]?.[col] !== undefined || (big && taken[row] && !starts.has(row))) if (++col === cols) { col = 0; row++ }
    starts.add(row)
    for (let r = row; r < row + (big ? 2 : 1); r++) (taken[r] ??= [])[col] = index
    if (++col === cols) { col = 0; row++ }
  })
  // A row that continues a tall tile has no empty places: the tiles above fill them.
  taken.forEach((cells, r) => {
    if (!cells.some(tile => taken[r - 1]?.includes(tile))) return
    for (let c = 0; c < cols; c++) {
      const above = taken[r - 1][c]
      if (cells[c] === undefined && above !== undefined) result[above] = 2
    }
  })
  return { spans: result, rows: taken.length }
}

/**
 * Lay a room out as the original does, then give its rows the most height that
 * still shows all of them. Only a room that cannot fit at the smallest usable
 * size scrolls, and then its headings take a whole row so that every stop is
 * between two rows.
 */
export function planRoom<S extends Pick<RoomSection, 'id' | 'label' | 'entries'>>(
  slug: string, sections: readonly S[], height: number, tall: (entry: S['entries'][number]) => boolean,
): RoomPlan<S> {
  const bank = (section: S, cols: number): Bank<S> =>
    ({ section, cols, headed: section.id !== 'overview', ...spans(section.entries.map(tall), cols) })
  const areas = sections.filter(s => s.id.startsWith('area'))
  const right = areas.filter(s => RIGHT.has(s.label))
  const left = areas.filter(s => !RIGHT.has(s.label))
  const wide = (s: S) => [[bank(s, s.id === 'overview' ? TOP[slug] ?? 2 : WIDE[slug] ?? 4)]]
  const paired = left.length && right.length
  const bands = [
    ...sections.filter(s => s.id === 'overview').map(wide),
    ...(paired ? [[left, right].map(side => side.map(s => bank(s, 2)))] : areas.map(wide)),
    ...sections.filter(s => s.id === 'readings' || s.id === 'scenes').map(wide),
  ]
  const need = (step: number, head: number) => bands.reduce((sum, band) => sum + Math.max(...band.map(side =>
    side.reduce((n, b) => n + b.rows * step + (b.headed ? head : 0), 0))), 0)
  for (let step = Math.max(MIN_STEP, Math.floor(height * MOST)); step >= MIN_STEP; step--) {
    if (need(step, HEAD) <= height) return { step, head: HEAD, height: need(step, HEAD), bands }
  }
  return { step: MIN_STEP, head: MIN_STEP, height: 0, bands }
}
