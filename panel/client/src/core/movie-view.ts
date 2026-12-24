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
  readonly details?: MovieDetails
}

/** What the gateway says of a title, in finished words. Only bounded text, and only what the publisher lists. */
export interface MovieDetails {
  readonly subtitle?: string
  readonly liked?: string
  readonly tagline?: string
  readonly showing?: string
  readonly summary?: string
  /** Certification, length and genres, then who made it and when, then the subtitle. */
  readonly lines?: readonly string[]
  /** A score with the name and the place of its logo. */
  readonly ratings?: readonly (readonly [label: string, value: string, logo: string])[]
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

/** How long the Home card stays on one shelf before it shows the next. */
export const GLANCE_MS = 15_000

export function populatedShelves(entries: readonly MovieEntry[]) {
  return movieShelves(entries).filter((shelf): shelf is Shelf & { rows: readonly MovieRow[] } => !!shelf.rows?.length)
}

/** How long the card stays on a shelf after a touch before the shelves take turns again. */
export const HOLD_MS = 30_000

/** The shelf the reader last touched, by name, and when the stay ends. */
export interface ShelfHold {
  readonly label: string
  readonly until: number
}

/** How many titles a place shows at once: four posters, three larger ones in a tall place, one line of text in a short one. */
export function titlesShown(room: number): number {
  return room < 3 ? 1 : room < 5 ? 4 : 3
}

/** The turns the card has made, as a time of its own, and the first slot of the clock in which it may turn again. */
export interface ShelfTurn {
  time: number
  next: number
}

/**
 * Moves on to the shelf after this one, at most once in each slot of the clock, so none is passed over.
 * Under a cover the shelf stays, and it stays for one whole turn after the cover closes.
 */
export function turnShelf(turn: ShelfTurn, now: number, covered: boolean): number {
  const slot = Math.floor(now / GLANCE_MS)
  if (covered) turn.next = 0
  else if (slot >= (turn.next ||= slot + 2)) {
    turn.next = slot + 1
    turn.time += GLANCE_MS
  }
  return turn.time
}

/**
 * What the Home card shows at a time of its own. The shelves that list a title take turns in shelf
 * order, one for each fifteen seconds of the time handed in, and the first follows the last.
 * While a `hold` lasts and its shelf still lists a title, that shelf stays. Null when no shelf
 * lists a title, and the card then shows its usual readings.
 */
export function movieGlance(entries: readonly MovieEntry[], now: number, hold?: ShelfHold | null) {
  const shelves = populatedShelves(entries)
  const held = hold && now < hold.until ? shelves.find((shelf) => shelf.label === hold.label) : undefined
  const shelf = held ?? shelves[Math.floor(now / GLANCE_MS) % shelves.length] ?? shelves[0]
  return shelf ? { shelf, shelves, held: !!held } : null
}
