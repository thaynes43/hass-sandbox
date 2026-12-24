import { DAY_MS, civilToday, isoDate, monthDay, shortWeekday, utcFormat } from './civil.ts'
import type { Entry, LunchDay, LunchMenus, LunchSchool, ScheduleSheet } from './view-model.ts'

export const fullFormat = utcFormat({ weekday: 'long', month: 'long', day: 'numeric' })

/** Home's heading for the lunch menus. Its day words hold only while the card's day is today. */
export function lunchHeading({ schoolCard: card }: Entry, now: number): string {
  return card ? (card.today === civilToday(now) ? card.when : '') + card.title : ''
}

const monthFormat = utcFormat({ month: 'long', year: 'numeric' })
const WEEK_MS = 7 * DAY_MS

// The parser has checked these ISO dates. Date-only ISO strings parse at
// UTC midnight and retain years 0001–0099, which Date.UTC maps into the 1900s.

/** The column of a date in a week that begins on Monday, from 0. */
export const weekday = (date: string): number => (new Date(date).getUTCDay() + 6) % 7

/** UTC midnight on Monday of the week a date is in. */
export const monday = (date: string): number => Date.parse(date) - weekday(date) * DAY_MS

/** "Mon Dec 15". */
export const dayLabel = (date: string): string => `${shortWeekday.format(Date.parse(date))} ${monthDay.format(Date.parse(date))}`

/** The menu of a date. Undefined when nothing is published for it. */
export const lunchOn = ({ days }: LunchSchool, date: string): LunchDay | undefined => days.find((day) => day.date === date)

/**
 * Monday to Friday for every selected school, with blanks kept: the week of the date
 * Home shows, which is the next one with a menu, or the target while none is listed.
 * `page` counts weeks from there. `previous` and `next` say whether menus are listed that way.
 */
export function lunchWeek(menus: LunchMenus, now: number, page: number) {
  const today = civilToday(now)
  const schools = menus.schools.filter((school) => !school.other)
  const listed = schools.flatMap((school) => school.days.map((day) => day.date)).sort()
  const target = listed.find((date) => date >= menus.target) ?? menus.target
  const first = monday(target) + page * WEEK_MS
  return {
    target,
    previous: Date.parse(listed[0]) < first,
    next: Date.parse(listed[listed.length - 1]) >= first + WEEK_MS,
    label: today && monday(today) !== first ? `Week of ${monthDay.format(first)}` : 'This Week',
    dates: [0, 1, 2, 3, 4].map((offset) => isoDate(first + offset * DAY_MS)),
    schools,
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
  const reported = school.days.map((day) => day.date.slice(0, 7))
  const months = [...new Set(publishedMonth ? [...reported, publishedMonth] : reported)].sort()
  if (!months.length) return null
  const month = months.find((value) => value === pickedMonth) ?? months.find((value) => value >= menus.target.slice(0, 7)) ?? months[months.length - 1]
  const at = months.indexOf(month)
  const first = Date.parse(`${month}-01`)
  const own = school.days.map((day) => day.date).filter((date) => date.startsWith(month))
  // School weeks are Monday to Friday. Weekend columns appear only when one is published.
  const width = own.some((date) => weekday(date) > 4) ? 7 : 5
  const dates = Array.from({ length: 31 }, (_, offset) => isoDate(first + offset * DAY_MS))
    .filter((date) => date.startsWith(month) && weekday(date) < width)
  return {
    month,
    label: monthFormat.format(first),
    previous: months[at - 1],
    next: months[at + 1],
    weekdays: Array.from({ length: width }, (_, offset) => shortWeekday.format(monday(dates[0]) + offset * DAY_MS)),
    dates,
    /** The picked date, the target or the first with a menu, whichever is in this month. */
    shown: [pickedDate, menus.target, own[0]].find((date) => date && dates.includes(date)) ?? dates[0],
    today: civilToday(now),
  }
}

/**
 * Today, Tomorrow and every other mark hold only on the day they were made for. A new day brings a new sheet.
 * Without a link the old one stays over midnight: then each date stands alone, and none is called today.
 */
export const dated = (sheet: ScheduleSheet | undefined, now: number): ScheduleSheet | undefined =>
  !sheet || sheet.today === civilToday(now) ? sheet : {
    ...sheet, tags: [],
    days: sheet.days.map(({ date, name, heading }) => ({ date, name: name.replace(/^\w+ · /, ''), heading: heading.replace(/^\w+ · /, '') })),
  }
