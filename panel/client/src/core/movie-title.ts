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

function whole(text: string | undefined, max: number): number {
  const value = /^[1-9]\d*$/.test(text ?? '') ? Number(text) : 0
  return value <= max ? value : 0
}

function length(text: string): string {
  const minutes = whole(text, 1440)
  const hours = Math.floor(minutes / 60)
  return [hours && `${hours}h`, minutes % 60 && `${minutes % 60}m`].filter(Boolean).join(' ')
}

/** The calendar date as written, with no time zone applied. */
function day(text: string | undefined): string {
  const date = new Date(`${text}T00:00:00Z`)
  if (Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== text) return ''
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
}

function money(text: string | undefined): string {
  const amount = whole(text, 99_999_999_999)
  if (!amount) return ''
  if (amount >= 999_500_000) return `$${(amount / 1e9).toFixed(1)}B`
  return amount >= 1e6 ? `$${Math.round(amount / 1e6)}M` : `$${amount.toLocaleString('en-US')}`
}

/** The chosen title's lines, in the order the Home Assistant card shows them. Empty lines are left out. */
export function titleFacts(row: MovieRow) {
  const facts = row.details ?? {}
  const score = (name: string) => (/^(?:\d\.\d|10\.0)$/.test(facts[name] ?? '') ? facts[name] : '')
  const percent = (name: string) => whole(facts[name], 100)
  const released = day(facts.released)
  const revenue = money(facts.revenue)
  const join = (parts: readonly (string | undefined)[]) => parts.filter(Boolean).join(' · ')
  // The gateway picks the logo, so it knows which score is fresh.
  const ratings = ([
    ['TMDb', 'tmdb', score('tmdb')],
    ['IMDb', 'imdb', score('imdb')],
    ['RT critics', 'critics', percent('critics') && `${percent('critics')}%`],
    ['RT audience', 'audience', percent('audience') && `${percent('audience')}%`],
  ] as const).flatMap(([label, source, value]) => (value ? [{ label, value, logo: `./assets/rating/${source}/${facts[source]}` }] : []))
  const lines = [
    join([facts.certification, length(row.runtime), facts.genres]),
    join([facts.director && `Dir. ${facts.director}`, released || row.year, revenue && `${revenue} box office`]),
    facts.subtitle ?? '',
  ].filter(Boolean)
  return { ratings, lines, tagline: facts.tagline ?? '', showing: facts.showing === 'yes' }
}
