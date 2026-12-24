import { DAY_MS, civilTime, isoDate, utcFormat } from './civil.ts'

/** Calendar bounds and all-day events both have an exclusive end on the wire. */
export interface Range { start: string; end: string }
export interface EventFields extends Range { title: string; location: string; notes: string }
/** An event with its words, as the gateway prepared them. */
export interface CalendarEvent extends EventFields {
  /** Its date, unless it lasts over several. */
  day: string
  /** Its time, with the dates when there are several. */
  when: string
  /** The time in the cell of its first day and of its last. */
  times: readonly [string, string]
  /** All-day events first and household chores last, as on Home. */
  rank: number
  recurring: boolean
  /** The repeat rule in words, when it is a plain one. */
  repeat?: string
  /** The rule for the form: unit, every, weekdays, end and limit. `KEEP` for one that the form cannot hold. */
  rule?: string
  revision: string | null
  edit: boolean
  remove: boolean
}
export interface CalendarSource {
  source: string
  label: string
  available: boolean
  create: boolean
  /** What a change costs in a calendar that cannot change an event in place. */
  replaces?: string
  revision: string | null
  events: CalendarEvent[]
}
/** What a display with controls may choose from: the value, its words and more words for some. */
type Choices = readonly (readonly string[])[]
export interface Page extends Range {
  today: string
  calendars: CalendarSource[]
  into?: Choices
  scopes?: Choices
  repeats?: Choices
  weekdays?: Choices
  ends?: Choices
}
export interface Choice { calendar: CalendarSource; event: CalendarEvent }
export interface Form extends EventFields {
  allDay: boolean; from: string; to: string
  repeat: string; every: string; days: string[]; ends: string; limit: string
}

const monthName = utcFormat({ month: 'long', year: 'numeric' })
const fullDay = utcFormat({ weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
export function shift(date: string, days: number): string {
  const at = civilTime(date)
  return at === null ? '' : isoDate(at + DAY_MS * days)
}

/** A month in whole weeks from Sunday, so its first and last rows show the days next to it. */
export function monthOf(date: string, offset = 0): Range {
  const [year, month] = date.split('-').map(Number)
  const first = Date.UTC(year, month - 1 + offset, 1), next = Date.UTC(year, month + offset, 1)
  const weekday = (at: number) => new Date(at).getUTCDay()
  return { start: isoDate(first - weekday(first) * DAY_MS), end: isoDate(next + (7 - weekday(next)) % 7 * DAY_MS) }
}

/** A date in the month of a page that `monthOf` or the gateway made. */
export function inMonth(range: Range): string {
  return shift(range.start, 7)
}

export function customRange(first: string, last: string): Range | undefined {
  const start = civilTime(first)
  const end = civilTime(last)
  if (start === null || end === null || end < start || end - start >= 42 * DAY_MS) return
  return { start: first, end: shift(last, 1) }
}

export function moveRange(range: Range, direction: -1 | 1, monthly: boolean): Range {
  if (monthly) return monthOf(inMonth(range), direction)
  const days = direction * (Date.parse(range.end) - Date.parse(range.start)) / DAY_MS
  return { start: shift(range.start, days), end: shift(range.end, days) }
}

/** The day a new event starts on: the open day, else today, else the first day on view. */
export function newDate(page: Page, picked: string, today: string, monthly: boolean): string {
  if (picked) return picked
  if (today >= page.start && today < page.end) return today
  return monthly ? inMonth(page).slice(0, 8) + '01' : page.start
}

export function dateLabel(date: string): string {
  return fullDay.format(Date.parse(date))
}

export function rangeLabel(range: Range, monthly: boolean): string {
  return monthly ? monthName.format(Date.parse(inMonth(range))) : `${dateLabel(range.start)} – ${dateLabel(shift(range.end, -1))}`
}

/** The words of a day's cell for an event that starts or ends on it. */
export function cellTime(event: CalendarEvent, date: string): string {
  return event.start.startsWith(date) ? event.times[0] : event.end.startsWith(date) ? event.times[1] : ''
}

/** Match CalendarBrowser's row gap, date header and event line heights. */
export function cellFit(height: number, weeks: number) {
  const row = Math.floor((height + 4) / weeks) - 4
  // Smaller text until the larger one can hold four events.
  const compact = row < 130
  const lines = Math.floor(compact ? (row - 22) / 18 : (row - 30) / 25)
  return { compact, limit: Math.max(1, Math.min(5, lines)) }
}

/**
 * A day's events for its cell with the lines each may use. The longest titles,
 * chores last, take the lines a day leaves empty. The lines never add up to
 * more than the cell holds.
 */
export function cellRows(events: readonly Choice[], limit: number): [Choice, number][] {
  const long = events.filter(({ event }) => event.title.length > 11)
    .sort((a, b) => Number(a.event.rank > 1) - Number(b.event.rank > 1) || b.event.title.length - a.event.title.length)
    .slice(0, Math.max(0, limit - events.length))
  return events.slice(0, limit).map(choice => [choice, long.includes(choice) ? 2 : 1])
}

/** The gateway supplies New York offsets. A timed event ending at midnight
 * does not appear on the new day. Earlier events today remain browsable. */
export function daysOf(page: Page, hidden: readonly string[]) {
  const items = page.calendars.flatMap(calendar =>
    calendar.available && !hidden.includes(calendar.source) ? calendar.events.map(event => ({ calendar, event })) : [],
  ).sort((a, b) => a.event.rank - b.event.rank || Date.parse(a.event.start) - Date.parse(b.event.start))
  const days = []
  for (let date = page.start; date < page.end && days.length < 42; date = shift(date, 1)) {
    const events = items.filter(({ event }) => {
      if (event.start.slice(0, 10) > date) return false
      if (event.start === event.end) return event.start.slice(0, 10) === date
      return event.end.slice(0, 10) > date ||
        (event.end.startsWith(date + 'T') && !/T00:00:00(?:\.0+)?[+-]/.test(event.end))
    })
    days.push({ date, events })
  }
  return days
}

export function formFor(date: string, event?: CalendarEvent): Form {
  const allDay = !event || event.start.length === 10
  const [repeat, every = '1', days, ends = '', limit = ''] = (event?.rule ?? '').split(' ')
  return {
    title: event?.title ?? '', location: event?.location ?? '', notes: event?.notes ?? '', allDay,
    start: event?.start.slice(0, 10) ?? date,
    end: event ? (allDay ? shift(event.end, -1) : event.end.slice(0, 10)) : date,
    from: allDay ? '09:00' : event!.start.slice(11, 16),
    to: allDay ? '10:00' : event!.end.slice(11, 16),
    repeat, every, days: days ? days.split(',') : [], ends, limit,
  }
}
