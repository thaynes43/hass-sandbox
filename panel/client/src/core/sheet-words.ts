import { calendarInstant, describe, formatClock, join, type AttributeValue, type Entry, type Reading } from './view-model.ts'

/** A calendar's time as a local time of day. A date alone, or a time that is not one, stays as sent. */
export function calendarClockText(value: AttributeValue | undefined, now: number): string | null {
  if (typeof value !== 'string' || value.trim() === '') return null
  const at = calendarInstant(value)
  return at === null || value.length === 10 ? value : formatClock(at, now)
}

/** `describe` for a sheet: it also has the words of a calendar, which Home itself never shows. */
export function sheetReading(entry: Entry, now: number): Reading {
  const reading = describe(entry, now)
  if (entry.kind !== 'calendar' || reading.tone === 'na') return reading
  const { label, state, attributes: a } = entry
  const message = typeof a.message === 'string' ? a.message : ''
  if (message && a.start_time === undefined && state === 'off') {
    return { title: label, value: message, detail: '', tone: 'idle' }
  }
  const start = calendarClockText(a.start_time, now)
  const end = calendarClockText(a.end_time, now)
  return {
    title: message || label,
    value: start ?? (state === 'on' ? 'Now' : 'No start reported'),
    detail: join([state === 'on' && 'Now', end && `until ${end}`, message && label]),
    tone: state === 'on' ? 'on' : 'idle',
  }
}
