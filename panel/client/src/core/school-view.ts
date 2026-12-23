import { DAY_MS, HOME_ZONE, civilTime, civilToday, isoDate, monthDay, shortWeekday, utcFormat } from './civil.ts'
import type { Entry, LunchDay, LunchMenus, LunchSchool, SchoolDay } from './view-model.ts'

export const WEEK_DAYS = 7
export const fullFormat = utcFormat({ weekday: 'long', month: 'long', day: 'numeric' })

/** The civil date a number of whole days away, or null when the date is not valid. */
export function shiftDate(date: string, days: number): string | null {
  const at = civilTime(date)
  return at === null ? null : isoDate(at + days * DAY_MS)
}

/** The civil date a published lunch summary opens with, after an optional stale mark. */
export const SUMMARY_DATE = /^(Stale · )?(\d{4}-\d{2}-\d{2}) · /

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

/** The civil date in the school's zone at this instant, or null without a usable clock. */
export { civilToday }

export type DayRelation = 'earlier' | 'today' | 'tomorrow' | 'later' | 'undated'

/** The word that places a day next to today. Days later in the week need none. */
export const RELATION_TAG: Readonly<Record<DayRelation, string>> = {
  earlier: 'Earlier',
  today: 'Today',
  tomorrow: 'Tomorrow',
  later: '',
  undated: '',
}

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

function dayStatus(rows: readonly SchoolDay[]): BoardDay['status'] {
  if (rows.length === 0) return 'empty'
  if (rows.some((row) => row.status === 'stale')) return 'stale'
  return rows.some((row) => row.status === 'partial') ? 'partial' : 'normal'
}

/** The week for one entry, or null when it has no rows. */
/** Home's heading for the lunch menus. Its day words hold only while the card's day is today. */
export function lunchHeading({ schoolCard: card }: Entry, now: number): string {
  return card ? (card.today === civilToday(now) ? card.when : '') + card.title : ''
}

/** "No school" and its reason for a day off, in Home's words. Empty for a school day and where nobody knows. */
export function dayOff({ schoolCard: card, scheduleGlance: glance }: Entry, date: string): string {
  if (!card || !glance) return ''
  const next = glance.find((day) => day.date > card.today)
  if (date > card.today && next && date < next.date) return 'No school'
  const row = date === card.today && glance[0].date === date ? card.rows[0] : undefined
  return row && row.day === null && !row.icons.length && row.text.includes('No school') ? row.text : ''
}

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

/**
 * Monday to Friday for every selected school, with blanks kept: the week of the date
 * Home shows, which is the next one with a menu, or the target while none is listed.
 */
export function lunchWeek(menus: LunchMenus, now: number) {
  const today = civilToday(now)
  const listed = menus.schools.flatMap((school) => school.days.map((day) => day.date)).filter((date) => date >= menus.target).sort()
  const target = listed[0] ?? menus.target
  const first = monday(target)
  const dates = [0, 1, 2, 3, 4].map((offset) => isoDate(first + offset * DAY_MS))
  return {
    target,
    label: today && monday(today) !== first ? `Week of ${monthDay.format(first)}` : 'This Week',
    days: dates.map((date) => lunchCell(date, undefined, target, today)),
    schools: menus.schools.map((school) => ({
      title: school.title,
      status: school.status,
      cells: dates.map((date) => lunchCell(date, school, target, today)),
    })),
  }
}

export type LunchIntent =
  | { op: 'read' | 'settings'; wait?: true }
  | { op: 'save'; revision: string; indices: number[] }
  | { op: 'month'; revision: string; school: string; direction: 'previous' | 'next' }

export interface LunchAccess {
  revision: string
  months: { title: string; month: string; previous: boolean; next: boolean }[]
  choices?: { title: string; selected: boolean }[]
  /** The menu that was sent for is still on its way. */
  waiting?: boolean
  note?: string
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
