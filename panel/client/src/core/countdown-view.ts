import { localDay } from './agenda.ts'
import { describe, rowArt, type Entry, type Reading } from './view-model.ts'

/**
 * The Family countdown page (OP1166): every countdown the publisher reports,
 * read-only. Nothing here counts down. The remaining time is the publisher's
 * own text, and the target is a civil date and time that is shown as written,
 * never moved to another time zone. A countdown that fails a check is left out
 * and counted, and an entry that is unavailable shows no countdowns at all.
 */
export interface Countdown {
  /** Up to 80 characters. */
  title: string
  /** The publisher's remaining time, or NOW. Up to 40 characters. */
  text: string
  /** `YYYY-MM-DDTHH:MM` as a civil date and time in the home's zone, or an empty string. */
  target: string
  /** The one the Home card shows now. At most one is. */
  active: boolean
  art?: string
}

export type CountdownEntry = Entry & { countdowns?: readonly Countdown[] }

export const MAX_COUNTDOWNS = 32
const MAX_TITLE = 80
const MAX_TEXT = 40
const DAY_MS = 86_400_000
const TARGET = /^(\d{4})-(\d\d)-(\d\d)T([01]\d|2[0-3]):([0-5]\d)$/

// The target's fields are formatted as UTC so the display's zone never shifts them.
const day = { timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric' } as const
const dayFormat = new Intl.DateTimeFormat(undefined, day)
const yearFormat = new Intl.DateTimeFormat(undefined, { ...day, year: 'numeric' })
const timeFormat = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', hour: 'numeric', minute: '2-digit' })

export interface CountdownRow {
  /** Its place among the reported countdowns. */
  index: number
  title: string
  /** The remaining time in the publisher's words. */
  text: string
  /** The publisher says the moment has come. */
  now: boolean
  /** The target in words, or an empty string when none was sent. */
  when: string
  active: boolean
  art?: string
}

export interface CountdownSheet {
  entry: Entry
  /** The entry's own summary: what the page shows when it has no rows. */
  reading: Reading
  /** Every valid countdown in the reported order. Empty when none can be shown. */
  rows: readonly CountdownRow[]
  /** The first row reported as active, or null. */
  active: CountdownRow | null
  /** How many rows there are, in words. */
  count: string
  /** How many reported countdowns were left out, in words, or an empty string. */
  missed: string
}

/**
 * The target in words: Today or Tomorrow by the New York date, else the
 * weekday and date, with the year when it is not this year. Midnight has no
 * time of day. Null when the target is not a real date and time as specified.
 */
export function targetText(target: string, now: number): string | null {
  if (target === '') return ''
  const match = TARGET.exec(target)
  if (match === null) return null
  const [year, month, date, hour, minute] = match.slice(1).map(Number)
  const at = Date.UTC(year, month - 1, date)
  // Date rolls an impossible day such as February 30 forward.
  if (Number.isNaN(at) || new Date(at).toISOString().slice(0, 10) !== target.slice(0, 10)) return null
  const here = new Date(localDay(now) * DAY_MS)
  const ahead = (at - here.getTime()) / DAY_MS
  const words =
    ahead === 0 ? 'Today' : ahead === 1 ? 'Tomorrow' : (year === here.getUTCFullYear() ? dayFormat : yearFormat).format(at)
  return hour + minute === 0 ? words : `${words} · ${timeFormat.format(at + (hour * 60 + minute) * 60_000)}`
}

function readRow(raw: unknown, index: number, now: number): CountdownRow | null {
  if (typeof raw !== 'object' || raw === null) return null
  const { title, text, target, active, art } = raw as Record<string, unknown>
  if (typeof title !== 'string' || typeof text !== 'string' || typeof target !== 'string' || typeof active !== 'boolean') return null
  const name = title.trim()
  const left = text.trim()
  if (name === '' || title.length > MAX_TITLE || left === '' || text.length > MAX_TEXT) return null
  const when = targetText(target, now)
  return when === null ? null : { index, title: name, text: left, now: left.toUpperCase() === 'NOW', when, active, ...rowArt(art) }
}

/** One sheet per entry, in the order given. Only `now` and the entries decide the result. */
export function countdownSheets(entries: readonly Entry[], now: number): CountdownSheet[] {
  return entries.map((entry) => {
    const reading = describe(entry, now)
    const reported: unknown = (entry as CountdownEntry).countdowns
    const rows: CountdownRow[] = []
    let active: CountdownRow | null = null
    let skipped = 0
    // A missing, unavailable or unknown entry has no current countdowns, whatever it still carries.
    if (reading.tone !== 'na' && Array.isArray(reported)) {
      skipped = Math.max(0, reported.length - MAX_COUNTDOWNS)
      const read: unknown[] = reported.slice(0, MAX_COUNTDOWNS)
      for (let index = 0; index < read.length; index += 1) {
        const row = readRow(read[index], index, now)
        if (row === null) {
          skipped += 1
          continue
        }
        // Only one countdown is on the Home card. A second claim is not believed.
        if (active) row.active = false
        else if (row.active) active = row
        rows.push(row)
      }
    }
    return {
      entry,
      reading,
      rows,
      active,
      count: rows.length === 1 ? '1 countdown' : `${rows.length} countdowns`,
      missed: skipped === 0 ? '' : `${skipped} more could not be read`,
    }
  })
}
