import { calendarColor } from './calendar-color.ts'
import { DAY_MS, HOME_ZONE, civilTime, isoDate, utcFormat } from './civil.ts'

/** Calendar bounds and all-day events both have an exclusive end on the wire. */
export interface Range { start: string; end: string }
export interface EventFields extends Range { title: string; location: string; notes: string }
export interface CalendarEvent extends EventFields {
  recurring: boolean
  /** The repeat rule in words, when it is a plain one. */
  repeat?: string
  revision: string | null
  edit: boolean
  remove: boolean
}
export interface CalendarSource {
  source: string
  label: string
  available: boolean
  create: boolean
  revision: string | null
  events: CalendarEvent[]
}
export interface Page extends Range { today: string; calendars: CalendarSource[] }
export interface Choice { calendar: CalendarSource; event: CalendarEvent }
export interface Form extends EventFields { allDay: boolean; from: string; to: string }

const monthName = utcFormat({ month: 'long', year: 'numeric' })
const fullDay = utcFormat({ weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
const clock = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, hour: 'numeric', minute: '2-digit',
})
const zoned = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
})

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

/** The gateway already rendered timed starts in the household's zone. */
export function cellTime(event: Range, date: string): string {
  if (event.start.length === 10) return ''
  const starts = event.start.startsWith(date)
  if (!starts && !event.end.startsWith(date)) return ''
  const at = starts ? event.start : event.end
  const hour = Number(at.slice(11, 13))
  const minutes = at.slice(14, 16)
  return `${starts ? '' : 'until '}${hour % 12 || 12}${minutes === '00' ? '' : ':' + minutes}${hour < 12 ? 'am' : 'pm'}`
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
    .sort((a, b) => Number(rank(a) > 1) - Number(rank(b) > 1) || b.event.title.length - a.event.title.length)
    .slice(0, Math.max(0, limit - events.length))
  return events.slice(0, limit).map(choice => [choice, long.includes(choice) ? 2 : 1])
}

/** The day view already names the day. The zone is named only when the clock changes during the event. */
export function when(event: EventFields, date = ''): string {
  // The day view also names the year.
  const label = (day: string) => date ? dateLabel(day).slice(0, -6) : dateLabel(day)
  if (event.start.length === 10) {
    const last = shift(event.end, -1)
    if (last !== event.start) return `All day · ${label(event.start)} – ${label(last)}`
    return last === date ? 'All day' : label(last) + ' · All day'
  }
  const from = event.start.slice(0, 10)
  const to = event.end.slice(0, 10)
  const until = from === to ? '' : `${label(to)} · `
  const time = event.start.slice(-6) === event.end.slice(-6) ? clock : zoned
  return `${from === date ? '' : label(from) + ' · '}${time.format(Date.parse(event.start))} – ${until}${time.format(Date.parse(event.end))}`
}

/** All-day events first and household chores last, as on Home. */
function rank({ calendar, event }: Choice): number {
  return calendarColor(calendar.label) === 6 ? 2 : event.start.length === 10 ? 0 : 1
}

/** The gateway supplies New York offsets. A timed event ending at midnight
 * does not appear on the new day. Earlier events today remain browsable. */
export function daysOf(page: Page, hidden: readonly string[]) {
  const items = page.calendars.flatMap(calendar =>
    calendar.available && !hidden.includes(calendar.source) ? calendar.events.map(event => ({ calendar, event })) : [],
  ).sort((a, b) => rank(a) - rank(b) || Date.parse(a.event.start) - Date.parse(b.event.start))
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
  return {
    title: event?.title ?? '', location: event?.location ?? '', notes: event?.notes ?? '', allDay,
    start: event?.start.slice(0, 10) ?? date,
    end: event ? (allDay ? shift(event.end, -1) : event.end.slice(0, 10)) : date,
    from: allDay ? '09:00' : event!.start.slice(11, 16),
    to: allDay ? '10:00' : event!.end.slice(11, 16),
  }
}

const eastern = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit',
  hourCycle: 'h23', hour: '2-digit', minute: '2-digit',
})

/** Both possible Eastern offsets are tested. Skip nonexistent and repeated minutes. */
function validMinute(local: string): boolean {
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(local)) return false
  return ['-04:00', '-05:00'].filter(offset => {
    const at = Date.parse(local + offset)
    if (!Number.isFinite(at)) return false
    const parts = Object.fromEntries(eastern.formatToParts(at).map(part => [part.type, part.value]))
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}` === local
  }).length === 1
}

export function draft(form: Form): EventFields | undefined {
  const range = customRange(form.start, form.end)
  const title = form.title.trim(), location = form.location.trim(), notes = form.notes.trim()
  if (!range || !title || [title, location, notes].some(text => text.length > 120)) return
  if (form.allDay) return { title, location, notes, ...range }
  const start = `${form.start}T${form.from}`, end = `${form.end}T${form.to}`
  if (end <= start || !validMinute(start) || !validMinute(end)) return
  return { title, location, notes, start, end }
}

/** Which events a deletion takes, by title and date. */
export function deleteText(event: CalendarEvent, scope: string): string {
  const title = `“${event.title}”`, day = dateLabel(event.start.slice(0, 10))
  if (scope === 'all') return `Deletes the whole ${title} series, past and future.`
  if (scope === 'future') return `Deletes ${title} on ${day} and every later one. Earlier ones stay.`
  return `Deletes ${title} on ${day}${event.recurring ? ' only. The others stay' : ''}.`
}

export function writeBody(page: Page, calendar: CalendarSource, selected: CalendarEvent | undefined,
  fields: EventFields | undefined, confirm = false, scope = 'one'): Record<string, unknown> | undefined {
  if (!page.calendars.includes(calendar) || !calendar.available || (selected && !calendar.events.includes(selected))) return
  const revision = selected ? selected.revision : calendar.revision
  if (!revision) return
  const base = { start: page.start, end: page.end, source: calendar.source, revision }
  if (confirm) return selected?.remove && !fields ? { ...base, op: 'delete', confirm: true, ...(scope !== 'one' && { scope }) } : undefined
  if (!fields) return
  if (selected) return selected.edit ? { ...base, op: 'edit', event: fields } : undefined
  if (!calendar.create || fields.start.slice(0, 10) < page.start || fields.start.slice(0, 10) >= page.end) return
  return { ...base, op: 'create', event: fields }
}
