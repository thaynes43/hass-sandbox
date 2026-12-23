import { DAY_MS, HOME_ZONE, isoDate, monthDay, shortWeekday } from './civil.ts'
import { calendarColor } from './calendar-color.ts'
import { calendarInstant, type AttributeValue, type Entry, type Tone } from './view-model.ts'

/**
 * The family calendar as local days. Every value comes from the calendar
 * readings the gateway sent: one reading is one event, or one calendar with
 * nothing to show. A day is a civil date in the household's time zone. A time
 * with an offset is placed on the local day it falls on. A floating time and a
 * date without a time keep the date as written. An end is exclusive, so an
 * all-day event ending on the 10th last appears on the 9th.
 *
 * Nothing here knows whether the gateway sent every event of a calendar, so
 * nothing here says a day or a week is complete. `agenda-week.ts` builds the
 * detail's week from the same events.
 */
/** Today and the six days after it. */
export const WEEK_DAYS = 7
/** A further day is listed while fewer events than this are. */
export const HOME_LIMIT = 4

interface Stamp {
  at: number
  day: number
  dateOnly: boolean
}

// Match the server window even on a PC configured for another time zone.
// The ISO offsets in a feed event disambiguate both occurrences of a repeated hour.
const eastern = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

function wall(at: number): number {
  const parts: Record<string, number> = {}
  for (const part of eastern.formatToParts(at)) {
    if (part.type !== 'literal') parts[part.type] = Number(part.value)
  }
  return Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second)
}

export function localDay(at: number): number {
  return Math.floor(wall(at) / DAY_MS)
}

/** Resolve a floating HA state in New York. Reject nonexistent spring-forward times. */
function floating(value: string): number | null {
  const target = Date.parse(value.length === 10 ? value : value.replace(' ', 'T') + 'Z')
  if (!Number.isFinite(target)) return null
  const whole = Math.floor(target / 1000) * 1000
  let guess = whole
  for (let pass = 0; pass < 3; pass++) {
    const diff = whole - wall(guess)
    if (diff === 0) return guess + (target - whole)
    guess += diff
  }
  return null
}

/** The day as `YYYY-MM-DD`. */
export function dayIso(day: number): string {
  return isoDate(day * DAY_MS)
}

function stamp(value: AttributeValue | undefined): Stamp | null {
  const parsed = calendarInstant(value)
  if (typeof value !== 'string' || parsed === null) return null
  // Floating dates, including all-day midnight, already resolve in the household zone.
  const at = /(?:Z|[+-]\d{2}:?\d{2})$/.test(value) ? parsed : floating(value)
  return at === null ? null : { at, day: localDay(at), dateOnly: value.length === 10 }
}

/** A local time of day on a twelve-hour clock, such as `8:30 PM`. */
export function timeLabel(at: number): string {
  const date = new Date(wall(at))
  const hour = date.getUTCHours()
  return `${hour % 12 || 12}:${String(date.getUTCMinutes()).padStart(2, '0')} ${hour < 12 ? 'AM' : 'PM'}`
}

function unread(state: string | null): boolean {
  return state === null || state === 'unavailable' || state === 'unknown'
}

export function blank(value: AttributeValue | undefined): boolean {
  return value === undefined || (typeof value === 'string' && value.trim() === '')
}

/** A calendar that reported no event: off, with no start. */
export function isEmptySource(entry: Entry): boolean {
  return entry.kind === 'calendar' && entry.state === 'off' && blank(entry.attributes.start_time) && blank(entry.attributes.message)
}

export interface AgendaEvent {
  entry: Entry
  /** The event's own words, or the calendar's label when it sent none. */
  title: string
  /** The calendar the event came from, when the title is not already that. */
  source: string
  /** Null for a calendar that is on without a readable start. */
  start: number | null
  /** Exclusive, or null when no end later than the start was sent. */
  end: number | null
  allDay: boolean
  firstDay: number | null
  /** The last local day the event touches. */
  lastDay: number | null
  /** On, or inside its own start and end. */
  active: boolean
  /** Off and over. */
  ended: boolean
  /** One of a repeating series. The gateway sends the mark only, never the rule. */
  recurring: boolean
}

/** One reading as an event, or null when it is not a readable calendar event. */
export function readEvent(entry: Entry, now: number): AgendaEvent | null {
  const { state, attributes: a } = entry
  if (entry.kind !== 'calendar' || (state !== 'on' && state !== 'off')) return null
  const message = typeof a.message === 'string' && a.message.trim() !== '' ? a.message.trim() : null
  const named = { entry, title: message ?? entry.label, source: message === null ? '' : entry.label, recurring: a.recurring === true }
  const start = stamp(a.start_time)
  if (start === null) {
    // On without a start is happening now. Off without one is not an event.
    if (state !== 'on') return null
    return { ...named, start: null, end: null, allDay: false, firstDay: null, lastDay: null, active: true, ended: false }
  }
  const finish = stamp(a.end_time)
  const end = finish !== null && finish.at > start.at ? finish : null
  const lastDay = end === null ? start.day : Math.max(start.day, end.dateOnly ? end.day - 1 : localDay(end.at - 1))
  const active = end === null ? state === 'on' : start.at <= now && now < end.at
  const ended = !active && (end !== null ? end.at <= now : lastDay < localDay(now))
  return { ...named, start: start.at, end: end?.at ?? null, allDay: start.dateOnly, firstDay: start.day, lastDay, active, ended }
}

/** Events in reading order: those happening now, then by start. Ties keep the order they came in. */
export function orderEvents(events: readonly AgendaEvent[]): AgendaEvent[] {
  const at = (event: AgendaEvent): number => event.start ?? Number.MAX_SAFE_INTEGER
  return [...events].sort((a, b) => Number(b.active) - Number(a.active) || at(a) - at(b))
}

/** Parse each reading once. In the week, past events stay in the list of sources. */
export function readEvents(entries: readonly Entry[], now: number, pastBefore = -Infinity) {
  const events: AgendaEvent[] = []
  const empty: Entry[] = []
  const others: Entry[] = []
  let unavailable = 0
  for (const entry of entries) {
    const event = readEvent(entry, now)
    if (event && (event.active || (event.lastDay ?? pastBefore) >= pastBefore)) events.push(event)
    else if (isEmptySource(entry)) empty.push(entry)
    else others.push(entry)
    if (entry.kind === 'calendar' && unread(entry.state)) unavailable++
  }
  return { events: orderEvents(events), empty, others, unavailable }
}

/** The day an event counts for from today on: today while it is happening, otherwise the day it starts. */
function anchorDay(event: AgendaEvent, today: number): number {
  return event.firstDay === null || event.active || event.firstDay < today ? today : event.firstDay
}

function shortDay(day: number, today: number): string {
  return (day - today < WEEK_DAYS ? shortWeekday : monthDay).format(day * DAY_MS)
}

/** A time as people say it: 4 PM, 4:45 PM. */
function clock(at: number): string {
  return timeLabel(at).replace(':00', '')
}

/** When it is, in full and for a narrow card: a range, what is left of it, or its last day. */
function homeWhen({ start, end, allDay, active, lastDay }: AgendaEvent, day: number, today: number): [string, string?] {
  if (lastDay !== null && lastDay > day && (allDay || active)) return [`until ${shortDay(lastDay, today)}`]
  if (allDay) return ['All day']
  if (start === null || (active && end === null)) return ['Now']
  const from = clock(start)
  if (end === null) return [from]
  const to = clock(end)
  if (active) return [`until ${to}`]
  if (lastDay !== day) return [`${from} – ${shortDay(lastDay!, today)} ${to}`, from]
  return [`${from.slice(-2) === to.slice(-2) ? from.slice(0, -3) : from} – ${to}`, from]
}

export interface HomeRow {
  entry: Entry
  title: string
  when: string
  /** The start alone, for a card too narrow for the range. */
  short: string
  tone: Tone
  /** Its place among all rows, to hide the ones that do not fit. */
  at: number
}

export interface HomeDay {
  iso: string
  name: string
  number: number
  today: boolean
  rows: HomeRow[]
}

export interface HomeAgenda {
  days: HomeDay[]
  rows: number
  /** Every event from now on, shown or not. */
  events: number
  /** Calendars without a reading, by name. */
  down: string
  /** The feed itself left events out, so a count is a minimum. */
  partial: boolean
}

/** A household chore, listed after what people have to be at. */
export function chore({ entry }: { entry: Entry }): boolean {
  return calendarColor(entry.label) === 6
}

/**
 * Whole days, as the household's own card: a day is started while fewer than
 * four events are listed, and a started day is listed to its end.
 */
export function homeAgenda(entries: readonly Entry[], now: number): HomeAgenda | null {
  if (!entries.some((entry) => entry.kind === 'calendar')) return null
  const today = localDay(now)
  const { events: all, others } = readEvents(entries, now)
  // The sort is stable: within a day, what is on now and then the start order stay.
  const events = all.filter((event) => !event.ended).map((event) => ({ event, day: anchorDay(event, today) }))
    .sort((a, b) => a.day - b.day || Number(chore(a.event)) - Number(chore(b.event)))
  const days: HomeDay[] = []
  let rows = 0
  let last = NaN
  for (const { event, day } of events) {
    if (day !== last) {
      if (rows >= HOME_LIMIT) break
      last = day
      const at = day * DAY_MS
      days.push({ iso: isoDate(at), name: shortWeekday.format(at), number: new Date(at).getUTCDate(), today: day === today, rows: [] })
    }
    const [when, short = when] = homeWhen(event, day, today)
    days[days.length - 1].rows.push({ entry: event.entry, title: event.title, when, short, tone: event.active ? 'on' : 'idle', at: rows++ })
  }
  const down = others.filter((entry) => unread(entry.state))
  return { days, rows, events: events.length, down: down.map((entry) => entry.label).join(', '), partial: down.length < others.length }
}

/** What the card does not show. A calendar without a reading is named on the card itself. */
export function previewCue({ events, partial }: HomeAgenda, visible: number): string {
  const more = events - visible
  return more > 0 ? `${more}${partial ? '+' : ''} more this week` : 'Open'
}
