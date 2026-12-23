import { DAY_MS, HOME_ZONE, isoDate, longWeekday, monthDay, shortWeekday, utcFormat } from './civil.ts'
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
 * nothing here says a day or a week is complete.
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

/** A civil date as a day count. It has no time zone, so daylight saving cannot move it. */
function civilDay(year: number, month: number, day: number): number {
  return Math.round(Date.UTC(year, month - 1, day) / DAY_MS)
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
  if (typeof value !== 'string' || calendarInstant(value) === null) return null
  const at = /(?:Z|[+-]\d{2}:?\d{2})$/.test(value) ? calendarInstant(value) : floating(value)
  if (at === null) return null
  const dateOnly = value.length === 10
  if (!dateOnly) return { at, day: localDay(at), dateOnly }
  const [year, month, day] = value.split('-').map(Number)
  return { at, day: civilDay(year, month, day), dateOnly }
}

const dateFormat = utcFormat({ weekday: 'short', month: 'short', day: 'numeric' })

/** A day for reading, such as `Mon, Dec 7`. */
export function dateLabel(day: number): string {
  return dateFormat.format(day * DAY_MS)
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

function blank(value: AttributeValue | undefined): boolean {
  return value === undefined || (typeof value === 'string' && value.trim() === '')
}

/** True when the group has a calendar reading that says on or off, so an agenda can be drawn from it. */
export function hasCalendarReadings(entries: readonly Entry[]): boolean {
  return entries.some((entry) => entry.kind === 'calendar' && (entry.state === 'on' || entry.state === 'off'))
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

function readEvents(entries: readonly Entry[], now: number): AgendaEvent[] {
  const events: AgendaEvent[] = []
  for (const entry of entries) {
    const event = readEvent(entry, now)
    if (event !== null) events.push(event)
  }
  return orderEvents(events)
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
  const events = readEvents(entries, now).filter((event) => !event.ended)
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
  const others = entries.filter((entry) => readEvent(entry, now) === null && !isEmptySource(entry))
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

export interface AgendaItem {
  entry: Entry
  title: string
  source: string
  /** The time on this day: a clock time, a range, or all day. */
  when: string
  /** The whole span of an event that covers more than one day, or an empty string. */
  span: string
  state: 'now' | 'ended' | ''
  tone: Tone
  /** The first place the event is listed. Later days of the same event repeat it. */
  first: boolean
  recurring: boolean
}

export interface AgendaDay {
  day: number
  iso: string
  /** Today, Tomorrow or the weekday. */
  name: string
  /** The date, such as `Mon, Dec 7`. */
  date: string
  today: boolean
  items: AgendaItem[]
}

export interface WeekAgenda {
  /** Seven local days from today, each listed even when nothing is reported for it. */
  days: AgendaDay[]
  /** Events that start after the seven days. */
  later: AgendaItem[]
  /** Calendars that reported no event. */
  empty: Entry[]
  /** Every other reading: unavailable, not readable as an event, or over before today. */
  others: Entry[]
  /** Different events listed in the seven days. */
  events: number
  /** Calendars with no state to read. Their events, if any, are not shown. */
  unavailable: number
  /** The seven days, such as `Mon, Dec 7 – Sun, Dec 13`. */
  range: string
  /** What the seven days hold, in words that claim only what was reported. */
  summary: string
  /** What may be missing, or an empty string. */
  caution: string
}

function span(from: number, to: number): string {
  return to > from ? `${dateLabel(from)} – ${dateLabel(to)}` : ''
}

function dayWhen(event: AgendaEvent, day: number, from: number, to: number): string {
  if (event.start === null) return 'Now'
  if (event.allDay) return 'All day'
  // On outside its own times: the times do not describe this day, so only say it is on.
  if (event.firstDay !== null && event.lastDay !== null && (day < event.firstDay || day > event.lastDay)) return 'Now'
  const start = timeLabel(event.start)
  if (from === to) return event.end === null ? start : `${start} – ${timeLabel(event.end)}`
  if (day === event.firstDay) return `From ${start}`
  if (day === event.lastDay && event.end !== null) return `Until ${timeLabel(event.end)}`
  return 'All day'
}

/**
 * The detail agenda: today and the next six local days, the events after
 * them, and every reading that is not an event. An event covering several
 * days is listed on each of them. Every reading handed in appears once in
 * `days`, `later`, `empty` or `others` as its first listing, so no value the
 * generic detail showed is dropped.
 */
export function weekAgenda(entries: readonly Entry[], now: number): WeekAgenda {
  const today = localDay(now)
  const last = today + WEEK_DAYS - 1
  const days: AgendaDay[] = []
  for (let day = today; day <= last; day += 1) {
    const name = day === today ? 'Today' : day === today + 1 ? 'Tomorrow' : longWeekday.format(day * DAY_MS)
    days.push({ day, iso: dayIso(day), name, date: dateLabel(day), today: day === today, items: [] })
  }
  const later: AgendaItem[] = []
  const past = new Set<Entry>()
  let count = 0
  for (const event of readEvents(entries, now)) {
    // An event that is on counts for today even when its times say otherwise.
    const from = Math.min(event.firstDay ?? today, event.active ? today : Number.MAX_SAFE_INTEGER)
    const to = Math.max(event.lastDay ?? from, event.active ? today : from)
    if (to < today) {
      past.add(event.entry)
      continue
    }
    const base = { entry: event.entry, title: event.title, source: event.source, span: span(from, to), recurring: event.recurring }
    if (!event.allDay && event.start !== null && (from < today || to > last)) {
      const begin = dateLabel(localDay(event.start)) + ' ' + timeLabel(event.start)
      base.span = event.end === null ? begin : begin + ' – ' + dateLabel(localDay(event.end)) + ' ' + timeLabel(event.end)
    }
    if (from > last) {
      const time = event.allDay || event.start === null ? 'All day' : timeLabel(event.start)
      later.push({ ...base, when: `${dateLabel(from)} · ${time}`, state: '', tone: 'idle', first: true })
      continue
    }
    count += 1
    const firstShown = Math.max(from, today)
    for (let day = firstShown; day <= Math.min(to, last); day += 1) {
      const current = event.active && day === today
      days[day - today].items.push({
        ...base,
        when: dayWhen(event, day, from, to),
        state: current ? 'now' : event.ended ? 'ended' : '',
        tone: current ? 'on' : 'idle',
        first: day === firstShown,
      })
    }
  }
  const empty: Entry[] = []
  const others: Entry[] = []
  let unavailable = 0
  for (const entry of entries) {
    if (isEmptySource(entry)) empty.push(entry)
    else if (past.has(entry) || readEvent(entry, now) === null) others.push(entry)
    if (entry.kind === 'calendar' && unread(entry.state)) unavailable += 1
  }
  const range = `${dateLabel(today)} – ${dateLabel(last)}`
  const summary = count === 0 ? 'No events reported for these seven days' : count === 1 ? '1 event reported' : `${count} events reported`
  const caution =
    unavailable === 0
      ? ''
      : unavailable === 1
        ? '1 calendar is unavailable, so its events are not shown'
        : `${unavailable} calendars are unavailable, so their events are not shown`
  return { days, later, empty, others, events: count, unavailable, range, summary, caution }
}

const fullDate = utcFormat({ weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })

/** Elapsed time between two instants, so a night that changes the clocks keeps its true length. */
function lengthText(ms: number): string {
  const minutes = Math.round(ms / 60_000)
  if (minutes < 1) return 'Less than a minute'
  const hours = Math.floor(minutes / 60)
  return [hours && `${hours} h`, minutes % 60 && `${minutes % 60} min`].filter(Boolean).join(' ')
}

export interface EventDetail {
  title: string
  status: 'Now' | 'Ended' | 'Upcoming'
  rows: [name: string, value: string][]
}

/**
 * One event in full, from the fields the gateway already sends. Null when the
 * reading is no longer an event. A missing or unusable end is named as such.
 */
export function eventDetail(entry: Entry, now: number): EventDetail | null {
  const event = readEvent(entry, now)
  if (event === null) return null
  const { start, end, allDay, firstDay, lastDay } = event
  const { start_time: from, end_time: to } = entry.attributes
  const point = (at: number, day = localDay(at)): string =>
    `${fullDate.format(day * DAY_MS)} · ${allDay ? 'All day' : timeLabel(at)}`
  const rows: EventDetail['rows'] = [['Calendar', entry.label]]
  if (start === null || firstDay === null || lastDay === null) {
    rows.push(['Starts', blank(from) ? 'Not reported' : 'Not readable'])
  } else {
    rows.push(['Starts', point(start, firstDay)])
    if (end !== null) {
      rows.push(['Ends', allDay ? point(end, lastDay) : point(end)])
      const days = lastDay - firstDay + 1
      rows.push(['Length', allDay ? `${days} day${days === 1 ? '' : 's'}` : lengthText(end - start)])
    } else {
      // An event may end the moment it starts. Any other end that was refused is not guessed at.
      rows.push(['Ends', blank(to) ? 'Not reported' : !allDay && to === from ? point(start) : 'Not readable'])
    }
  }
  if (event.recurring) rows.push(['Repeats', 'Repeating event'])
  return { title: event.title, status: event.active ? 'Now' : event.ended ? 'Ended' : 'Upcoming', rows }
}
