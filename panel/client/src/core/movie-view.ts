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
  readonly art?: string
  /** Facts for the chosen title, by name. Only bounded text, and only what the publisher lists. */
  readonly details?: Readonly<Record<string, string>>
}

/** An entry that may carry the rows. The parser owns the field: this file only reads it. */
export type MovieEntry = Entry & { readonly movieRows?: readonly MovieRow[] }

/** The most titles one shelf lists. The gateway holds the same cap; it is held again here. */
export const SHELF_ROWS = 20

/** The four published categories, in the order the gateway sends them. */
export const SHELVES: readonly (readonly [id: string, label: string, tab: string, icon: string])[] = [
  ['in_theaters', 'In theaters', 'Theaters', 'movies'],
  ['plex_movies', 'Movies on Plex', 'Movies', 'plex'],
  ['plex_shows', 'Shows on Plex', 'Shows', 'plex'],
  ['coming_soon', 'Coming soon', 'Soon', 'calendar-clock'],
]

export interface Shelf {
  readonly id: string
  readonly label: string
  readonly tab: string
  readonly icon: string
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
  return SHELVES.map(([id, label, tab, icon]) => ({
    id,
    label,
    tab,
    icon,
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
  return movieShelves(entries).filter((shelf): shelf is Shelf & { rows: readonly MovieRow[] } => !!shelf.rows?.length)
}

/** How long the card stays on a shelf after a category choice, swipe or arrow key before the shelves take turns again. */
export const HOLD_MS = 30_000

/** The shelf the card was last paged on, by name, the page it was left at and when the stay ends. */
export interface ShelfHold {
  readonly label: string
  readonly page: number
  readonly until: number
}

/**
 * The Home card's preview at a clock time: one shelf's name and a page of its
 * titles. The shelves that list a title take turns in shelf order, one for each
 * fifteen seconds of the clock handed in, and the first follows the last. The
 * normal place fits four portrait covers. Taller places fit three larger covers
 * and compact places have one text title. A turn starts on the first page. While a `hold`
 * lasts and its shelf still lists a title, that shelf stays and shows the held
 * page, or its last page when titles have gone. Null when no shelf lists a
 * title, and the card then shows its usual readings.
 */
export function movieGlance(entries: readonly MovieEntry[], now: number, room: number, hold?: ShelfHold | null) {
  const shelves = populatedShelves(entries)
  const held = hold && now < hold.until ? shelves.find((shelf) => shelf.label === hold.label) : undefined
  const shelf = held ?? shelves[Math.floor(now / GLANCE_MS) % shelves.length] ?? shelves[0]
  if (!shelf) return null
  const size = room < 3 ? 1 : room < 5 ? 4 : 3
  const pages = Math.ceil(shelf.rows.length / size)
  const page = (held && Math.min(pages - 1, Math.max(0, Math.floor(hold?.page ?? 0)))) || 0
  // Keep the row intact. Title, year and artwork must all refer to the same
  // release when a shelf has two editions with identical captions.
  // The original carousel stops as the last poster enters, keeping the row full.
  const end = Math.min((page + 1) * size, shelf.rows.length)
  return { label: shelf.label, rows: shelf.rows.slice(Math.max(0, end - size), end), shelves, page, pages }
}

/**
 * The hold after one step from what the card shows now: 1 for the next page of
 * the shelf, -1 for the one before. A step past either end stays on that end.
 * The shelf shown is kept for thirty seconds of the same clock, counted from
 * this step. Null when no shelf lists a title.
 */
export function movieTurn(entries: readonly MovieEntry[], now: number, room: number, hold: ShelfHold | null, step: number, until = now + HOLD_MS): ShelfHold | null {
  const glance = movieGlance(entries, now, room, hold)
  return glance && { label: glance.label, page: Math.min(glance.pages - 1, Math.max(0, glance.page + step)), until }
}
