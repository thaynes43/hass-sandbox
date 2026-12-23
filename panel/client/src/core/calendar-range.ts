import { DAY_MS, HOME_ZONE, civilTime, isoDate, utcFormat } from './civil.ts'

/** Calendar bounds and all-day events both have an exclusive end on the wire. */
export interface Range { start: string; end: string }
export interface EventFields extends Range { title: string; location: string; notes: string }
export interface CalendarEvent extends EventFields {
  recurring: boolean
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
  timeZone: HOME_ZONE, hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
})

export function shift(date: string, days: number): string {
  const at = civilTime(date)
  return at === null ? '' : isoDate(at + DAY_MS * days)
}

export function monthOf(date: string, offset = 0): Range {
  const [year, month] = date.split('-').map(Number)
  return { start: isoDate(Date.UTC(year, month - 1 + offset, 1)), end: isoDate(Date.UTC(year, month + offset, 1)) }
}

export function customRange(first: string, last: string): Range | undefined {
  const start = civilTime(first)
  const end = civilTime(last)
  if (start === null || end === null || end < start || end - start >= 42 * DAY_MS) return
  return { start: first, end: shift(last, 1) }
}

export function moveRange(range: Range, direction: -1 | 1, monthly: boolean): Range {
  if (monthly) return monthOf(range.start, direction)
  const days = direction * (Date.parse(range.end) - Date.parse(range.start)) / DAY_MS
  return { start: shift(range.start, days), end: shift(range.end, days) }
}

export function dateLabel(date: string): string {
  return fullDay.format(Date.parse(date))
}

export function rangeLabel(range: Range, monthly: boolean): string {
  return monthly ? monthName.format(Date.parse(range.start)) : `${dateLabel(range.start)} – ${dateLabel(shift(range.end, -1))}`
}

/** The gateway already rendered timed starts in the household's zone. */
export function cellTime(event: Range, date: string): string {
  if (event.start.length === 10) return ''
  if (!event.start.startsWith(date)) return 'Cont.'
  const hour = Number(event.start.slice(11, 13))
  const minutes = event.start.slice(14, 16)
  return `${hour % 12 || 12}${minutes === '00' ? '' : ':' + minutes}${hour < 12 ? 'am' : 'pm'}`
}

/** Match CalendarBrowser's row gap, date header and event line heights. */
export function cellFit(height: number, weeks: number) {
  const row = Math.floor((height + 4) / weeks) - 4
  const compact = row < 105
  const lines = Math.floor(compact ? (row - 22) / 18 : (row - 30) / 25)
  return { compact, limit: Math.max(1, Math.min(5, lines)) }
}

export function when(event: EventFields): string {
  if (event.start.length === 10) {
    const last = shift(event.end, -1)
    return (last === event.start ? dateLabel(last) : `${dateLabel(event.start)} – ${dateLabel(last)}`) + ' · All day'
  }
  const from = event.start.slice(0, 10)
  const to = event.end.slice(0, 10)
  const until = from === to ? '' : `${dateLabel(to)} · `
  return `${dateLabel(from)} · ${clock.format(Date.parse(event.start))} – ${until}${clock.format(Date.parse(event.end))}`
}

/** The gateway supplies New York offsets. A timed event ending at midnight
 * does not appear on the new day. Earlier events today remain browsable. */
export function daysOf(page: Page, hidden: readonly string[]) {
  const items = page.calendars.flatMap(calendar =>
    calendar.available && !hidden.includes(calendar.source) ? calendar.events.map(event => ({ calendar, event })) : [],
  ).sort((a, b) => {
    const x = a.event.start, y = b.event.start
    return (x.length === 10 ? 0 : 1) - (y.length === 10 ? 0 : 1) || Date.parse(x) - Date.parse(y)
  })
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

export function writeBody(page: Page, calendar: CalendarSource, selected: CalendarEvent | undefined,
  fields: EventFields | undefined, confirm = false): Record<string, unknown> | undefined {
  if (!page.calendars.includes(calendar) || !calendar.available || (selected && !calendar.events.includes(selected))) return
  const revision = selected ? selected.revision : calendar.revision
  if (!revision) return
  const base = { start: page.start, end: page.end, source: calendar.source, revision }
  if (confirm) return selected?.remove && !fields ? { ...base, op: 'delete', confirm: true } : undefined
  if (!fields) return
  if (selected) return selected.edit ? { ...base, op: 'edit', event: fields } : undefined
  if (!calendar.create || fields.start.slice(0, 10) < page.start || fields.start.slice(0, 10) >= page.end) return
  return { ...base, op: 'create', event: fields }
}
