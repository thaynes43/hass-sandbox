import type { Entry, GlanceDay, SchoolDay } from './view-model.ts'

/**
 * The weekly board of the Lunch and Schedule detail. The gateway sends the
 * rows; this module only groups them by date and names the dates. A date is a
 * civil day (`YYYY-MM-DD`) and is never passed through a local clock, so it
 * cannot move to a neighbouring day. Nothing is invented and no row is left
 * out: a row outside the week or without a valid date is still listed.
 */
export type SchoolStatus = 'normal' | 'partial' | 'stale'

export type { SchoolDay }
export type SchoolEntry = Entry

/** The schools publish in this zone, so "today" is its civil date wherever the display is. */
export const SCHOOL_ZONE = 'America/New_York'
export const WEEK_DAYS = 7

const DAY_MS = 86_400_000
const CIVIL_DATE = /^(\d{4})-(\d{2})-(\d{2})$/

const zoneDate = new Intl.DateTimeFormat('en-US', { timeZone: SCHOOL_ZONE, year: 'numeric', month: '2-digit', day: '2-digit' })
// Labels are read from UTC midnight of the civil date, in UTC, so no offset can shift them.
const weekdayFormat = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', weekday: 'short' })
const monthDayFormat = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' })
const fullFormat = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric' })

/** UTC midnight of a civil date, or null when the text is not a real date. */
function civilTime(date: string): number | null {
  const match = CIVIL_DATE.exec(date)
  if (match === null) return null
  const at = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  // Date normalizes impossible days such as February 30. Only accept a date that reads back the same.
  return Number.isNaN(at) || new Date(at).toISOString().slice(0, 10) !== date ? null : at
}

/** The civil date in the school's zone at this instant, or null without a usable clock. */
export function civilToday(now: number): string | null {
  if (!Number.isFinite(now)) return null
  const parts: Record<string, string> = {}
  try {
    for (const { type, value } of zoneDate.formatToParts(now)) parts[type] = value
  } catch {
    return null
  }
  const date = `${parts.year}-${parts.month}-${parts.day}`
  return civilTime(date) === null ? null : date
}

/** The civil date a number of whole days away, or null when the date is not valid. */
export function shiftDate(date: string, days: number): string | null {
  const at = civilTime(date)
  return at === null ? null : new Date(at + days * DAY_MS).toISOString().slice(0, 10)
}

export type DayRelation = 'earlier' | 'today' | 'tomorrow' | 'later' | 'undated'

export interface BoardDay {
  /** The civil date, or an empty string for rows that carry no valid date. */
  date: string
  relation: DayRelation
  /** "Mon". Empty for the undated day. */
  weekday: string
  /** "Dec 15". "No date" for the undated day. */
  monthDay: string
  /** "Today · Monday, December 15". */
  heading: string
  rows: readonly SchoolDay[]
  /** The most serious status among the rows, or `empty` when nothing is listed. */
  status: SchoolStatus | 'empty'
}

export interface Board {
  /** Earlier dates that still have rows, the seven dates from today, later dates with rows, then undated rows. */
  days: readonly BoardDay[]
  today: string | null
  stale: number
  partial: number
}

/** The word that places a day next to today. Days later in the week need none. */
export const RELATION_TAG: Readonly<Record<DayRelation, string>> = {
  earlier: 'Earlier',
  today: 'Today',
  tomorrow: 'Tomorrow',
  later: '',
  undated: '',
}

function dayStatus(rows: readonly SchoolDay[]): BoardDay['status'] {
  if (rows.length === 0) return 'empty'
  if (rows.some((row) => row.status === 'stale')) return 'stale'
  return rows.some((row) => row.status === 'partial') ? 'partial' : 'normal'
}

/** The week for one entry, or null when it has no rows. */
export function schoolBoard(rows: readonly SchoolDay[] | undefined, now: number): Board | null {
  if (!rows || rows.length === 0) return null
  const today = civilToday(now)
  const tomorrow = today === null ? null : shiftDate(today, 1)
  const byDate = new Map<string, SchoolDay[]>()
  if (today !== null) {
    for (let offset = 0; offset < WEEK_DAYS; offset += 1) byDate.set(shiftDate(today, offset) ?? today, [])
  }
  const undated: SchoolDay[] = []
  for (const row of rows) {
    if (civilTime(row.date) === null) undated.push(row)
    else byDate.set(row.date, [...(byDate.get(row.date) ?? []), row])
  }
  // The fixed-width form sorts as text in date order.
  const days: BoardDay[] = [...byDate.keys()].sort().map((date) => {
    const at = civilTime(date) ?? 0
    const dated = byDate.get(date) ?? []
    let relation: DayRelation = 'later'
    if (today !== null && date < today) relation = 'earlier'
    else if (date === today) relation = 'today'
    else if (date === tomorrow) relation = 'tomorrow'
    return {
      date,
      relation,
      weekday: weekdayFormat.format(at),
      monthDay: monthDayFormat.format(at),
      heading: (RELATION_TAG[relation] && `${RELATION_TAG[relation]} · `) + fullFormat.format(at),
      rows: dated,
      status: dayStatus(dated),
    }
  })
  if (undated.length > 0) {
    days.push({ date: '', relation: 'undated', weekday: '', monthDay: 'No date', heading: 'No date', rows: undated, status: dayStatus(undated) })
  }
  return {
    days,
    today,
    stale: rows.filter((row) => row.status === 'stale').length,
    partial: rows.filter((row) => row.status === 'partial').length,
  }
}

/**
 * The day to show in full. A tapped day wins while it is still on the board.
 * Otherwise it is the first day from today on that has rows, so a weekend
 * opens on the next school day, then today, then the first day there is.
 */
export function pickDay(board: Board, picked: string | undefined): BoardDay {
  const current = (day: BoardDay) => day.relation !== 'earlier' && day.relation !== 'undated'
  return board.days.find((day) => day.date === picked) ??
    board.days.find((day) => current(day) && day.rows.length > 0) ??
    board.days.find((day) => day.relation === 'today') ??
    board.days[0]
}

export const STATUS_LABEL: Readonly<Record<SchoolStatus, string>> = { normal: '', partial: 'Partial', stale: 'Stale' }

export interface BoardNotice {
  status: 'stale' | 'partial'
  text: string
}

function listings(count: number): string {
  return count === 1 ? '1 listing' : `${count} listings`
}

/** What is wrong with the week in words, most serious first. Empty when every row is normal. */
export function boardNotices(board: Board): BoardNotice[] {
  const notices: BoardNotice[] = []
  if (board.stale > 0) notices.push({ status: 'stale', text: `Stale: ${listings(board.stale)} may be out of date.` })
  if (board.partial > 0) notices.push({ status: 'partial', text: `Partial: ${listings(board.partial)} may be incomplete.` })
  return notices
}

/** The civil date a published lunch summary opens with, after an optional stale mark. */
const SUMMARY_DATE = /^(Stale · )?(\d{4}-\d{2}-\d{2}) · /

export interface LunchGlance {
  /** The date the publisher chose. The display's clock never moves it. */
  date: string
  /** "Tuesday, December 15". */
  heading: string
  stale: boolean
  /** Every selected school's menu for that date, as reported. */
  rows: readonly SchoolDay[]
  /** Changes with the date or the schools listed, and with nothing else. */
  mark: string
}

/**
 * The whole menu for the date of the Home summary, for the Lunch card. The
 * date is read from the summary and from nowhere else. Null when any entry has
 * no summary date or no row for it, or when two entries name different dates:
 * the card then shows the summaries as before.
 */
export function lunchGlance(entries: readonly SchoolEntry[]): LunchGlance | null {
  let date = ''
  let stale = false
  const rows: SchoolDay[] = []
  for (const entry of entries) {
    const match = SUMMARY_DATE.exec(entry.state ?? '')
    const dated = match ? (entry.schoolDays ?? []).filter((row) => row.date === match[2]) : []
    if (!match || !dated.length || (date && date !== match[2])) return null
    date = match[2]
    stale ||= !!match[1] || dated.some((row) => row.status === 'stale')
    rows.push(...dated)
  }
  const at = civilTime(date)
  return at === null ? null : { date, heading: fullFormat.format(at), stale, rows, mark: JSON.stringify([date, ...rows.map((row) => row.title)]) }
}

export interface ScheduleRow extends GlanceDay {
  /** "Today", the weekday of a date in the next six days, or the month and day of a later one. */
  when: string
}

export interface ScheduleGlance {
  rows: readonly ScheduleRow[]
  /** The summary or one of the week's rows is marked partial. */
  partial: boolean
}

/**
 * Today and the next rotation for the Schedule card. The rows are the
 * publisher's. The clock only names them, and only refuses them: null when the
 * group is not one entry, the clock is not usable or a row is before today in
 * the school's zone. The card then shows the summary text as before.
 */
export function scheduleGlance(entries: readonly SchoolEntry[], now: number): ScheduleGlance | null {
  const today = civilToday(now)
  const days = entries[0]?.scheduleGlance
  if (entries.length !== 1 || !days || today === null || days[0].date < today) return null
  const week = shiftDate(today, WEEK_DAYS) ?? ''
  return {
    rows: days.map((day) => ({
      ...day,
      when: day.date === today ? RELATION_TAG.today : (day.date < week ? weekdayFormat : monthDayFormat).format(civilTime(day.date) ?? 0),
    })),
    partial: !!entries[0].state?.startsWith('Partial · ') || !!entries[0].schoolDays?.some((row) => row.status === 'partial'),
  }
}
