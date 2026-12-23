import { DAY_MS, HOME_ZONE, isoDate, monthDay, shortWeekday } from './civil.ts'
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
/** UniFi Connect shows four events and accounts for the rest of the fourth event’s local day. */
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
  if (day === today) return 'Today'
  return day - today < WEEK_DAYS ? shortWeekday.format(day * DAY_MS) : monthDay.format(day * DAY_MS)
}

export interface HomeRow {
  entry: Entry
  title: string
  date: string
  when: string
  tone: Tone
  /** The local day the row belongs to, as `YYYY-MM-DD`. */
  day: string
}

export interface HomeAgenda {
  rows: HomeRow[]
  /** Source notices and unavailable calendars, listed in detail. */
  others: Entry[]
  /** Further events on the last preview day, followed by the count on later days. */
  continued: number
  later: number
}

/** Keep the full final day in the count and the detail, even on a crowded day. */
export function homeAgenda(entries: readonly Entry[], now: number): HomeAgenda | null {
  const today = localDay(now)
  const { events: all, others } = readEvents(entries, now)
  const events = all.filter((event) => !event.ended)
  if (events.length === 0) return null
  const rows = events.slice(0, HOME_LIMIT).map((event): HomeRow => {
    const day = anchorDay(event, today)
    return {
      entry: event.entry,
      title: event.title,
      date: shortDay(day, today),
      when: event.allDay ? 'All day' : event.active || event.start === null ? 'Now' : timeLabel(event.start),
      tone: event.active ? 'on' : 'idle',
      day: dayIso(day),
    }
  })
  const last = anchorDay(events[rows.length - 1], today)
  let end = rows.length
  while (end < events.length && anchorDay(events[end], today) === last) end++
  return { rows, others, continued: end - rows.length, later: events.length - end }
}

/** Compact placements may have room for fewer complete rows. */
export function previewCue({ rows, others, continued, later }: HomeAgenda, visible: number): string {
  const hidden = Math.max(0, rows.length - visible)
  const more = hidden + continued + later
  if (others.length) return more ? `${more} more · Check feeds` : 'Check feeds'
  if (!hidden && continued) {
    const date = rows[rows.length - 1].date
    return `${continued} more ${date === 'Today' ? 'today' : date}${later ? ` · ${later} later` : ''}`
  }
  return more ? `${more} more` : 'View all'
}
