import type { MovieDetails, MovieRow } from './movie-view.ts'

/**
 * What the Movies sheet can ask for, and how its answers are read (OP1420). It
 * loads with that sheet, not with Home. The gateway names each title with an
 * opaque key; the choice on screen stays category, title and year.
 */
export type Send = <T>(name: string, epoch: number, body: Record<string, unknown>) => Promise<T>

export interface MovieTitle {
  readonly key: string
  readonly category: string
  readonly title: string
  readonly year: string
  readonly liked: boolean
}

/** A hidden title is in no row of Home, so it brings its poster and its line of text. */
export interface HiddenTitle extends MovieTitle {
  readonly art: string | null
  readonly note: string
}

export interface MovieLists {
  readonly titles: readonly MovieTitle[]
  readonly hidden: readonly HiddenTitle[]
  /** When the publisher last wrote its lists, in Unix seconds. */
  readonly updated: number | null
  readonly actions: readonly string[]
}

export interface ShowDay {
  readonly date: string
  readonly theaters: readonly { readonly name: string; readonly times: readonly string[] }[]
}

export interface MovieExtra {
  readonly key: string
  /** What a title's own detail adds. It takes the place of what its row says. */
  readonly facts: MovieDetails
  readonly showtimes: { readonly note: string; readonly days: readonly ShowDay[] }
}

export type Write = 'like' | 'dismiss' | 'restore' | 'refresh'

/** The key for a listed row, or none when the gateway's list has moved on from it. */
export function titleOf(lists: MovieLists | null, row: MovieRow | null | undefined): MovieTitle | undefined {
  return row ? lists?.titles.find((each) => each.category === row.category && each.title === row.title && each.year === row.year) : undefined
}

/** Changes when Home's titles change, and so when the keys and likes need reading again. */
export function listMark(rows: readonly MovieRow[] | undefined): string {
  return JSON.stringify(rows?.map(({ category, title, year }) => [category, title, year]) ?? null)
}

function dayNumber(date: string): number {
  return Date.parse(`${date}T00:00:00Z`) / 86_400_000
}

function todayNumber(now: number): number {
  const here = new Date(now)
  return Date.UTC(here.getFullYear(), here.getMonth(), here.getDate()) / 86_400_000
}

/** The days still to come, so a sheet left open past midnight drops the day that ended. */
export function daysLeft(extra: MovieExtra | null, now: number): readonly ShowDay[] {
  return extra?.showtimes.days.filter(({ date }) => dayNumber(date) >= todayNumber(now)) ?? []
}

/** "Today", "Tomorrow" or the weekday, with the date, against the display's own calendar day. */
export function showDay(date: string, now: number): string {
  const written = new Date(`${date}T00:00:00Z`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })
  const near = ['Today', 'Tomorrow'][dayNumber(date) - todayNumber(now)]
  return near ? `${near} · ${written}` : written
}

export function ago(updated: number | null | undefined, now: number): string {
  if (!updated) return ''
  const minutes = Math.max(0, Math.floor((now / 1000 - updated) / 60))
  if (minutes < 1) return 'Updated just now'
  if (minutes < 60) return `Updated ${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  return hours < 48 ? `Updated ${hours} hr ago` : `Updated ${Math.floor(hours / 24)} days ago`
}

/** What a failed request says. Only an unconfirmed write may still have happened. */
export function failure(error: unknown, op: Write | 'detail'): string {
  const code = error instanceof Error ? error.message : ''
  if (op === 'detail') return 'More details are not available right now.'
  if (code === 'conflict') return 'The list changed first. Nothing was sent.'
  if (code === 'busy') return op === 'refresh' ? 'The lists were refreshed within the last minute.' : 'Another display is changing the list. Try again.'
  if (code === 'unavailable' || code === 'rejected') return 'The movie list did not accept that.'
  return 'Not confirmed. Check the list before trying again.'
}

/**
 * The sheet's requests, all under the epoch it opened with. A read waits for the one before it, and may
 * be asked for twice: another display can hold the one place in line. A write is sent once, and at once:
 * the sheet may be closed before a slow title has its details.
 */
export function movieRequests(send: Send, epoch: number, pause: () => Promise<void>) {
  let line: Promise<unknown> = Promise.resolve()
  let open = true
  let written = 0
  function next<T>(wanted: () => boolean, body: Record<string, unknown>): Promise<T | undefined> {
    const turn = line.then(() => (open && wanted() ? send<T>('movie', epoch, body) : undefined))
    line = turn.catch(() => {})
    return turn
  }
  return {
    /** The lists, or none when a write has brought newer ones meanwhile. */
    async read(): Promise<MovieLists | undefined> {
      const before = written
      const lists = await next<MovieLists>(() => true, { op: 'read' }).catch(async error => {
        if (!(error instanceof Error) || error.message !== 'busy') throw error
        await pause()
        return next<MovieLists>(() => true, { op: 'read' })
      })
      return before === written ? lists : undefined
    },
    /** `wanted` is asked again when its turn comes, so a title already left is not looked up. */
    detail: (key: string, wanted: () => boolean) => next<MovieExtra>(wanted, { op: 'detail', key }),
    write(body: { op: Write; key?: string; on?: boolean }): Promise<MovieLists> {
      const turn = send<MovieLists>('movie', epoch, body)
      line = Promise.allSettled([line, turn.then(() => written++)])
      return turn
    },
    close() {
      open = false
    },
  }
}
