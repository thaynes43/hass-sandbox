import { blank, chore, dayIso, localDay, readEvent, readEvents, timeLabel, WEEK_DAYS, type AgendaEvent } from './agenda.ts'
import { DAY_MS, longWeekday, utcFormat } from './civil.ts'
import type { Entry, Tone } from './view-model.ts'

/** The calendar detail's week and its single events. Home reads only `agenda.ts`. */
const dateFormat = utcFormat({ weekday: 'short', month: 'short', day: 'numeric' })

/** A day for reading, such as `Mon, Dec 7`. */
export function dateLabel(day: number): string {
  return dateFormat.format(day * DAY_MS)
}

/** True when the group has a calendar reading that says on or off, so an agenda can be drawn from it. */
export function hasCalendarReadings(entries: readonly Entry[]): boolean {
  return entries.some((entry) => entry.kind === 'calendar' && (entry.state === 'on' || entry.state === 'off'))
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
  const { events, empty, others, unavailable } = readEvents(entries, now, today)
  let count = 0
  for (const event of events) {
    // An event that is on counts for today even when its times say otherwise.
    const from = Math.min(event.firstDay ?? today, event.active ? today : Number.MAX_SAFE_INTEGER)
    const to = Math.max(event.lastDay ?? from, event.active ? today : from)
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
  // As on Home. The sort is stable, so what is on now and the start order stay.
  for (const { items } of days) items.sort((a, b) => Number(chore(a)) - Number(chore(b)))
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
