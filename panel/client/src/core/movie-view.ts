import type { Entry } from './view-model.ts'

/**
 * The Movies detail's reading of the title rows one sensor publishes. The
 * gateway sends the rows already bounded and in order; this module only sorts
 * them onto four fixed shelves. Nothing is fetched, kept or invented.
 */
export interface MovieRow {
  readonly category: string
  readonly title: string
  /** Four digits, or empty when the year is not known. */
  readonly year: string
  /** Whole minutes in digits, or empty when the runtime is not known. */
  readonly runtime: string
}

/** An entry that may carry the rows. The parser owns the field: this file only reads it. */
export type MovieEntry = Entry & { readonly movieRows?: readonly MovieRow[] }

/** The most titles one shelf lists. The gateway holds the same cap; it is held again here. */
export const SHELF_ROWS = 20

/** The four published categories, in the order the gateway sends them. */
export const SHELVES: readonly (readonly [id: string, label: string])[] = [
  ['in_theaters', 'In theaters'],
  ['plex_movies', 'Movies on Plex'],
  ['plex_shows', 'Shows on Plex'],
  ['coming_soon', 'Coming soon'],
]

export interface Shelf {
  readonly id: string
  readonly label: string
  /** The shelf's titles in publisher order, or null when no sensor reports a list. */
  readonly rows: readonly MovieRow[] | null
}

/**
 * All four shelves, always, so the view keeps its shape whatever arrives. Only
 * one sensor supplies the list: the first entry that carries one is read and a
 * second list is not merged into it. A row of any other category has no shelf.
 */
export function movieShelves(entries: readonly MovieEntry[]): Shelf[] {
  const source = entries.find((entry) => Array.isArray(entry.movieRows))
  const rows = source?.movieRows
  return SHELVES.map(([id, label]) => ({
    id,
    label,
    rows: rows && (!source?.movieCategories || source.movieCategories.includes(id))
      ? rows.filter((row) => row.category === id).slice(0, SHELF_ROWS) : null,
  }))
}

/** The year and the runtime on one line, leaving out whichever is not known. */
export function movieMeta(row: MovieRow): string {
  return [row.year, row.runtime && `${row.runtime} min`].filter(Boolean).join(' · ')
}

/** How long the Home card stays on one shelf before it shows the next. */
export const GLANCE_MS = 15_000

export function populatedShelves(entries: readonly MovieEntry[]) {
  return movieShelves(entries).flatMap(({ label, rows }) => (rows?.length ? [{ label, rows }] : []))
}

/**
 * The Home card's preview at a clock time: one shelf's name and its first
 * titles. The shelves that list a title take turns in shelf order, one for each
 * fifteen seconds of the clock handed in, and the first follows the last. `room`
 * is the rows the card has, one of them for the name: one to three titles show.
 * Null when no shelf lists a title, and the card then shows its usual readings.
 */
export function movieGlance(entries: readonly MovieEntry[], now: number, room: number): { label: string; titles: string[] } | null {
  const shelves = populatedShelves(entries)
  const shelf = shelves[Math.floor(now / GLANCE_MS) % shelves.length] ?? shelves[0]
  return shelf ? { label: shelf.label, titles: shelf.rows.slice(0, Math.min(3, Math.max(1, room - 1))).map((row) => row.title) } : null
}
