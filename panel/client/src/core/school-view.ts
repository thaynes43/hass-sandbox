import { DAY_MS, HOME_ZONE, civilTime, civilToday, isoDate, monthDay, shortWeekday, utcFormat } from './civil.ts'
import type { Entry, GlanceDay, LunchDay, LunchMenus, LunchSchool, SchoolDay } from './view-model.ts'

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
export const SCHOOL_ZONE = HOME_ZONE
export const WEEK_DAYS = 7
const fullFormat = utcFormat({ weekday: 'long', month: 'long', day: 'numeric' })

/** The civil date in the school's zone at this instant, or null without a usable clock. */
export { civilToday }

/** The civil date a number of whole days away, or null when the date is not valid. */
export function shiftDate(date: string, days: number): string | null {
  const at = civilTime(date)
  return at === null ? null : isoDate(at + days * DAY_MS)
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
export function schoolBoard(rows: readonly SchoolDay[] | undefined, now: number, includeEmptyDays = true): Board | null {
  if (!rows || rows.length === 0) return null
  const today = civilToday(now)
  const tomorrow = today === null ? null : shiftDate(today, 1)
  const byDate = new Map<string, SchoolDay[]>()
  if (includeEmptyDays && today !== null) {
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
      weekday: shortWeekday.format(at),
      monthDay: monthDay.format(at),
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

/** Lunch browsing is limited to the schools and dates the gateway reports. */
export function lunchDetail(entry: SchoolEntry, now: number, pickedSchool?: string, pickedDate?: string) {
  // A missing summary can still have published menus for later dates.
  if (entry.state === 'unknown' || entry.state === 'unavailable') return null
  const rows = entry.schoolDays ?? []
  const schools = [...new Set(rows.map((row) => row.title))].sort()
  const school = schools.find((name) => name === pickedSchool)
  const board = schoolBoard(school === undefined ? rows : rows.filter((row) => row.title === school), now, false)
  if (!board) return null
  // The publisher chooses the target day, including its after-school cutoff.
  const target = SUMMARY_DATE.exec(entry.state ?? '')?.[2]
  const preferred = board.days.some((day) => day.date === pickedDate) ? pickedDate : target
  return { schools, school, board, shown: pickDay(board, preferred) }
}

export interface LunchCell {
  date: string
  /** "Mon". */
  weekday: string
  /** "Dec 15". */
  monthDay: string
  /** "15". */
  number: string
  /** "Monday, December 15". */
  heading: string
  /** The publisher's target day. */
  target: boolean
  today: boolean
  /** Undefined when nothing is published for the date. */
  day?: LunchDay
}

const monthFormat = utcFormat({ month: 'long', year: 'numeric' })

// The parser has checked these ISO dates. Date-only ISO strings parse at
// UTC midnight and retain years 0001–0099, which Date.UTC maps into the 1900s.
function lunchCell(date: string, school: LunchSchool | undefined, target: string, today: string | null): LunchCell {
  const at = Date.parse(date)
  return {
    date,
    weekday: shortWeekday.format(at),
    monthDay: monthDay.format(at),
    number: String(Number(date.slice(8))),
    heading: fullFormat.format(at),
    target: date === target,
    today: date === today,
    day: school?.days.find((day) => day.date === date),
  }
}

/** UTC midnight on Monday of the week a date is in. */
function monday(date: string): number {
  const at = Date.parse(date)
  return at - ((new Date(at).getUTCDay() + 6) % 7) * DAY_MS
}

/** Monday to Friday of the target's week for every selected school, with blanks kept. */
export function lunchWeek(menus: LunchMenus, now: number) {
  const today = civilToday(now)
  const first = monday(menus.target)
  const dates = [0, 1, 2, 3, 4].map((offset) => isoDate(first + offset * DAY_MS))
  return {
    days: dates.map((date) => lunchCell(date, undefined, menus.target, today)),
    schools: menus.schools.map((school) => ({
      title: school.title,
      status: school.status,
      cells: dates.map((date) => lunchCell(date, school, menus.target, today)),
    })),
  }
}

export type LunchIntent =
  | { op: 'read' | 'settings' }
  | { op: 'save'; revision: string; indices: number[] }
  | { op: 'month'; revision: string; school: string; direction: 'previous' | 'next' }

export interface LunchAccess {
  revision: string
  months: { title: string; month: string; previous: boolean; next: boolean }[]
  choices?: { title: string; selected: boolean }[]
}

/** Keep the selection in the editor's displayed order and never remove its final school. */
export function lunchChoice(indices: number[], index: number): number[] {
  if (!indices.includes(index)) return [...indices, index].sort((a, b) => a - b)
  return indices.length > 1 ? indices.filter((value) => value !== index) : indices
}

export function lunchMonthLabel(month: string): string {
  return monthFormat.format(Date.parse(`${month}-01`))
}

/**
 * One school's month, from the menus already reported. `previous` and `next`
 * are the neighbouring months the report covers, so browsing asks for nothing.
 * A picked month or date that is gone falls back to the target's month, then
 * to the nearest reported one. An explicitly reported month can have
 * no dated menu items, for example during a break.
 */
export function lunchMonth(
  menus: LunchMenus, school: LunchSchool, now: number, pickedMonth?: string, pickedDate?: string, publishedMonth?: string,
) {
  const reported = new Set(school.days.map((day) => day.date.slice(0, 7)))
  if (publishedMonth && /^(?!0000)\d{4}-(?:0[1-9]|1[0-2])$/.test(publishedMonth)) reported.add(publishedMonth)
  const months = [...reported].sort()
  if (!months.length) return null
  const home = menus.target.slice(0, 7)
  const month = months.find((value) => value === pickedMonth) ?? months.find((value) => value >= home) ?? months[months.length - 1]
  const at = months.indexOf(month)
  const today = civilToday(now)
  const own = school.days.filter((day) => day.date.startsWith(month))
  // School weeks are Monday to Friday. Weekend columns appear only when one is published.
  const width = own.some((day) => new Date(day.date).getUTCDay() % 6 === 0) ? 7 : 5
  const weeks: { current: boolean; cells: (LunchCell | null)[] }[] = []
  const currentWeek = today === null ? null : monday(today)
  const first = monday(`${month}-01`)
  // A month fits in six rows. Never parse an out-of-range week back into
  // the loop, even if the December grid crosses into the five-digit year 10000.
  for (let row = 0; row < 6; row++) {
    const start = first + row * 7 * DAY_MS
    const cells = Array.from({ length: width }, (_, offset) => {
      const date = isoDate(start + offset * DAY_MS)
      return date.startsWith(month) ? lunchCell(date, school, menus.target, today) : null
    })
    if (cells.some(Boolean)) weeks.push({ current: start === currentWeek, cells })
  }
  const cells = weeks.flatMap((week) => week.cells).filter((cell) => cell !== null)
  const shown = cells.find((cell) => cell.date === pickedDate) ?? cells.find((cell) => cell.target) ??
    cells.find((cell) => cell.day) ?? cells[0]
  return {
    month,
    label: lunchMonthLabel(month),
    previous: months[at - 1],
    next: months[at + 1],
    weekdays: Array.from({ length: width }, (_, offset) => shortWeekday.format(first + offset * DAY_MS)),
    weeks,
    shown,
  }
}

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
