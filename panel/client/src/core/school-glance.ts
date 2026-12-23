import { DAY_MS, civilTime, civilToday, isoDate, monthDay, shortWeekday, utcFormat } from './civil.ts'
import type { Entry as SchoolEntry, GlanceDay, LunchDay, SchoolDay } from './view-model.ts'

export const WEEK_DAYS = 7
export const fullFormat = utcFormat({ weekday: 'long', month: 'long', day: 'numeric' })

/** The civil date a number of whole days away, or null when the date is not valid. */
export function shiftDate(date: string, days: number): string | null {
  const at = civilTime(date)
  return at === null ? null : isoDate(at + days * DAY_MS)
}

export type DayRelation = 'earlier' | 'today' | 'tomorrow' | 'later' | 'undated'

/** The word that places a day next to today. Days later in the week need none. */
export const RELATION_TAG: Readonly<Record<DayRelation, string>> = {
  earlier: 'Earlier',
  today: 'Today',
  tomorrow: 'Tomorrow',
  later: '',
  undated: '',
}

/** The civil date a published lunch summary opens with, after an optional stale mark. */
export const SUMMARY_DATE = /^(Stale · )?(\d{4}-\d{2}-\d{2}) · /

type LunchRow = Omit<SchoolDay, 'status'> & { status: SchoolDay['status'] | 'unavailable' }

export interface LunchGlance {
  /** The date of the menus shown, including when the next listing follows a break. */
  date: string
  /** "Tuesday, December 15" or "Next · Monday, January 5". */
  heading: string
  stale: boolean
  /** Every selected school, including those with no listing on that date. */
  rows: readonly LunchRow[]
  /** Changes with the date or the schools listed, and with nothing else. */
  mark: string
}

function lunchText(day: LunchDay | undefined): string {
  if (day?.unreadable) return 'Menu could not be read'
  return [
    day?.notice,
    ...(day?.options ?? []).map((option, index) => `${index + 1}. ${option}`),
    day?.includes?.length && `Includes: ${day.includes.join(' & ')}`,
  ].filter(Boolean).join('\n') || 'No menu listed'
}

/** Use the gateway's cutoff. Only a gap across all schools permits a later
 * date. Notices and unreadable days count as listings and stay in place.
 * Older gateways supply just the dated summary and seven-day rows. */
export function lunchGlance(entries: readonly SchoolEntry[]): LunchGlance | null {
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
  const heading = (next ? 'Next · ' : '') + fullFormat.format(at)
  stale ||= rows.some(row => row.status === 'stale')
  return { date, heading, stale, rows, mark: JSON.stringify([date, ...rows.map(row => row.title)]) }
}

export interface ScheduleRow extends GlanceDay {
  /** "Today", the weekday of a date in the next six days, or the month and day of a later one. */
  when: string
  dateLabel: string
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
      when: day.date === today ? RELATION_TAG.today : (day.date < week ? shortWeekday : monthDay).format(civilTime(day.date) ?? 0),
      dateLabel: monthDay.format(civilTime(day.date) ?? 0),
    })),
    partial: !!entries[0].state?.startsWith('Partial · ') || !!entries[0].schoolDays?.some((row) => row.status === 'partial'),
  }
}
