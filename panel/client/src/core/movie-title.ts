import { movieShelves, type MovieEntry, type MovieRow } from './movie-view.ts'

/**
 * One chosen title in the Movies detail. It loads with that view, not with Home.
 * Everything comes from the rows Home already holds: choosing a title asks for
 * nothing, and a fact the publisher left out is left out here too.
 */
export interface MoviePick {
  readonly category: string
  readonly title: string
  readonly year: string
}

export interface ChosenTitle {
  /** The shelf's readable name. */
  readonly shelf: string
  /** The title as it is listed now, or null when it is not. */
  readonly row: MovieRow | null
  /** False while its shelf is not reported, so an outage is not read as a removal. */
  readonly reported: boolean
}

export function pickOf({ category, title, year }: MovieRow): MoviePick {
  return { category, title, year }
}

/**
 * The chosen title in the current rows. A category lists a title once per year, so
 * the three fields name one row without an ID. Only a missing year can be filled
 * in later. A different known year could be a remake.
 */
export function chosenTitle(entries: readonly MovieEntry[], pick: MoviePick): ChosenTitle {
  const shelf = movieShelves(entries).find(({ id }) => id === pick.category)
  const same = shelf?.rows?.filter((row) => row.title === pick.title) ?? []
  const row = same.find((each) => each.year === pick.year) ?? (!pick.year && same.length === 1 ? same[0] : null)
  return { shelf: shelf?.label ?? '', row, reported: !!shelf?.rows }
}

export function isPicked(row: MovieRow, chosen: ChosenTitle | null): boolean {
  return !!chosen?.row && chosen.row.category === row.category && chosen.row.title === row.title && chosen.row.year === row.year
}

/** The year and the runtime on one line, leaving out whichever is not known. */
export function movieMeta(row: MovieRow): string {
  return [row.year, row.runtime && `${row.runtime} min`].filter(Boolean).join(' · ')
}
