import { DAY_MS, civilTime, civilToday, isoDate, longWeekday, monthDay, shortWeekday, utcFormat } from './civil.ts'
import type { Entry as SchoolEntry, GlanceDay, LunchDay, SchoolDay } from './view-model.ts'

export const WEEK_DAYS = 7
export const fullFormat = utcFormat({ weekday: 'long', month: 'long', day: 'numeric' })

/** The civil date a number of whole days away, or null when the date is not valid. */
export function shiftDate(date: string, days: number): string | null {
  const at = civilTime(date)
  return at === null ? null : isoDate(at + days * DAY_MS)
}

/** The civil date a published lunch summary opens with, after an optional stale mark. */
export const SUMMARY_DATE = /^(Stale · )?(\d{4}-\d{2}-\d{2}) · /

type LunchRow = Omit<SchoolDay, 'status'> & { status: SchoolDay['status'] | 'unavailable' }

export interface LunchGlance {
  /** The date of the menus shown, including when the next listing follows a break. */
  date: string
  /** "Today · Tuesday, December 15", "Next · Monday, January 5" or, on a day off, "No school today · Next Mon, Jan 5". */
  heading: string
  /** A day off with no later menu listed. The rows would only repeat that they are empty. */
  out: boolean
  stale: boolean
  /** Every selected school, including those with no listing on that date. */
  rows: readonly LunchRow[]
  /** Changes with the date or the schools listed, and with nothing else. */
  mark: string
}

const NO_MENU = 'No menu listed'

function lunchText(day: LunchDay | undefined): string {
  if (day?.unreadable) return 'Menu could not be read'
  return [
    day?.notice,
    // A lone dish needs no number.
    ...(day?.options ?? []).map((option, index, all) => (all[1] ? `${index + 1}. ` : '') + option),
    day?.includes?.length && `Includes: ${day.includes.join(' & ')}`,
  ].filter(Boolean).join('\n') || NO_MENU
}

/** Use the gateway's cutoff. Only a gap across all schools permits a later
 * date. Notices and unreadable days count as listings and stay in place.
 * Older gateways supply just the dated summary and seven-day rows. The clock
 * and a day off only word the heading; neither chooses a date. The class
 * calendar knows its own day, so it goes before the wider season input. */
export function lunchGlance(entries: readonly SchoolEntry[], now = NaN, off = entries.some((entry) => entry.schoolOut)): LunchGlance | null {
  let date = ''
  let stale = false
  let next = false
  const rows: LunchRow[] = []
  for (const { state, schoolDays, lunchMenus } of entries) {
    const match = SUMMARY_DATE.exec(state ?? '')
    let chosen = match?.[2]
    if (lunchMenus) {
      const { target, schools } = lunchMenus
      if (state !== null && state !== 'error' && chosen !== target) return null
      // The wire reader verifies chronological order within each school.
      chosen = schools.map(school => school.status === 'unavailable' ? undefined :
        school.days.find(day => day.date >= target)?.date).sort()[0] ?? target
      next ||= chosen > target
      for (const { title, status, days } of schools) {
        const text = status === 'unavailable' ? 'Menu unavailable' : lunchText(days.find(day => day.date === chosen))
        rows.push({ date: chosen, title, status, text })
      }
    } else {
      const dated = schoolDays?.filter(row => row.date === chosen)
      if (!chosen || !dated?.length) return null
      rows.push(...dated)
    }
    if (date && date !== chosen) return null
    date = chosen
    stale ||= state === 'error' || !!match?.[1]
  }
  const at = civilTime(date)
  if (at === null) return null
  const today = civilToday(now) ?? ''
  const empty = rows.every((row) => row.text === NO_MENU)
  off &&= empty || date > today
  const out = off && empty
  const heading = off
    ? 'No school today' + (out ? '' : ` · Next ${shortWeekday.format(at)}, ${monthDay.format(at)}`)
    : (date === today ? 'Today · ' : today && date === shiftDate(today, 1) ? 'Tomorrow · ' : next || (today && date > today) ? 'Next · ' : '') + fullFormat.format(at)
  stale ||= rows.some(row => row.status === 'stale')
  return { date, heading, out, stale, rows, mark: JSON.stringify([date, ...rows.map(row => row.title)]) }
}

export interface ScheduleRow extends GlanceDay {
  /** "Today", "Tomorrow" or the weekday. The date stands beside it. */
  when: string
  dateLabel: string
}

export interface ScheduleGlance {
  rows: readonly ScheduleRow[]
  /** The summary or one of the week's rows is marked partial. */
  partial: boolean
  /** Today is reported as a day off. */
  off: boolean
}

/** The calendar joins an occasion and its label with hyphens: "Winter Break --No School". A word such as make-up keeps its own. */
const noteText = (note: string) => note.trim().replace(/\s*-+\s*(?=no school)|\s*--+\s*|\s+-+\s*|\s*-+\s+/gi, ' · ')

/**
 * Today and the next rotation for the Schedule card. The rows are the
 * publisher's and each is true for its own date, so after midnight the day that
 * is over leaves and the next one is named again. Null when the group is not one
 * entry, the clock is not usable or no row is left. The card then shows the
 * summary text as before.
 */
export function scheduleGlance(entries: readonly SchoolEntry[], now: number): ScheduleGlance | null {
  const today = civilToday(now)
  if (entries.length !== 1 || today === null) return null
  const [{ scheduleGlance: days = [], schoolDays, state }] = entries
  const tomorrow = shiftDate(today, 1)
  const rows = days.filter((day) => day.date >= today).map((day) => {
    const at = civilTime(day.date) ?? 0
    return {
      ...day,
      note: noteText(day.note),
      when: day.date === today ? 'Today' : day.date === tomorrow ? 'Tomorrow' : longWeekday.format(at),
      dateLabel: monthDay.format(at),
    }
  })
  return rows.length ? {
    rows,
    partial: !!state?.startsWith('Partial · ') || !!schoolDays?.some((row) => row.status === 'partial'),
    off: rows[0].date === today && rows[0].day === null && !rows[0].icons.length,
  } : null
}
