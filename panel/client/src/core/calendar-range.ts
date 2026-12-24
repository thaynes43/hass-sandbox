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
/** The calendar and the event by their places in the answer, and the time in the cell. For a week also the place
 * over the hours, as `inset`, and the share of them. An event that takes the whole day has no place there. */
type Row = readonly [number, number, string, string?, number?]
/** A day with its name, the two parts of its heading and its rows. `out` is a day next to the month. */
interface Day { date: string; name: string; head: readonly string[]; rows: readonly Row[]; out?: boolean }
export type View = 'month' | 'week' | 'list' | 'dates'
/** What to read: a view with a date in it, or the one before or after. Without a date it is today's. */
export interface Ask { view?: View; at?: string; last?: string; go?: number }
/** From, to and the name of an hour of the week. */
type Hour = readonly string[]
export interface Page extends Range {
  view: View; label: string; at: string; last?: string
  /** The day a new event starts on, and the one that another view opens on. */
  fresh: string; near: string
  days: readonly Day[]
  hours?: readonly Hour[]
  /** The place of the time now, in this week. */
  now?: string
  today: string
  calendars: CalendarSource[]
  into?: Choices
  scopes?: Choices
  repeats?: Choices
  weekdays?: Choices
  ends?: Choices
}
export interface Choice { calendar: CalendarSource; event: CalendarEvent; time: string; inset?: string; share?: number }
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

/** The month of a date in whole weeks from Sunday, or that date alone. It stands in the sheet until the answer has come. */
export function frame(date: string, today: string): Page {
  const [year, month] = date.split('-').map(Number)
  const first = Date.UTC(year, month - 1), next = Date.UTC(year, month)
  const weekday = (at: number) => new Date(at).getUTCDay()
  const start = isoDate(first - weekday(first) * DAY_MS), end = isoDate(next + (7 - weekday(next)) % 7 * DAY_MS)
  const days = []
  for (let at = start; at < end; at = shift(at, 1)) {
    days.push({ date: at, name: fullDay.format(Date.parse(at)), head: ['', String(Number(at.slice(8)))], rows: [], out: at.slice(0, 7) !== date.slice(0, 7) })
  }
  return { view: 'month', label: monthName.format(first), start, end, at: date, fresh: date, near: date, today, days, calendars: [] }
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

/**
 * The days from Home with what the calendar's own answer says of their events: the place, the notes and what
 * may be done with them. Home knows none of that. An event that the answer does not have stays as Home sent it.
 */
export function known(week: Page, own: Page): Page {
  return {
    ...week, calendars: week.calendars.map((calendar) => {
      const real = own.calendars.find(({ source }) => source === calendar.source)
      const rest = [...real?.events ?? []]
      return {
        ...calendar, ...real, available: calendar.available, events: calendar.events.map((event) => {
          // Each one once: two events can have the same name and time. Home cuts a long name.
          const at = rest.findIndex(({ title, start, end }) =>
            title.slice(0, 100) === event.title.slice(0, 100) && start === event.start && end === event.end)
          return at < 0 ? event : rest.splice(at, 1)[0]
        }),
      }
    }),
  }
}

/** The days with their events, without those of the calendars that this display hides. */
export function daysOf(page: Page, hidden: readonly string[]) {
  return page.days.map(day => ({
    ...day, events: day.rows.map(([from, index, time, inset, share]): Choice => {
      const calendar = page.calendars[from]
      return { calendar, event: calendar.events[index], time, inset, share }
    }).filter(({ calendar }) => !hidden.includes(calendar.source)),
  }))
}

/** The form for an event, or for a new one on that day, in the hour that was tapped. */
export function formFor(date: string, event?: CalendarEvent, hour?: Hour): Form {
  const allDay = event ? event.start.length === 10 : !hour
  const [repeat, every = '1', days, ends = '', limit = ''] = (event?.rule ?? '').split(' ')
  return {
    title: event?.title ?? '', location: event?.location ?? '', notes: event?.notes ?? '', allDay,
    start: event?.start.slice(0, 10) ?? date,
    end: event ? (allDay ? shift(event.end, -1) : event.end.slice(0, 10)) : date,
    from: event && !allDay ? event.start.slice(11, 16) : hour?.[0] ?? '09:00',
    to: event && !allDay ? event.end.slice(11, 16) : hour?.[1] ?? '10:00',
    repeat, every, days: days ? days.split(',') : [], ends, limit,
  }
}
