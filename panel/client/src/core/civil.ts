/**
 * Civil dates (`YYYY-MM-DD`) shared by the school, weather and calendar views.
 * A date is named and ordered at UTC midnight, in UTC, so no offset and no
 * local clock can move it to a neighbouring day.
 */
export const DAY_MS = 86_400_000

/** The household and its schools are in this zone, so "today" is its civil date wherever the display is. */
export const HOME_ZONE = 'America/New_York'

const household = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

/** The household's date and time of day at a moment, whatever zone the display is in: read it with the UTC methods. */
export function wall(at: number): number {
  return Date.parse(household.format(at) + ' UTC')
}

export function utcFormat(options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  return new Intl.DateTimeFormat('en-US', { ...options, timeZone: 'UTC' })
}

/** Labels for a civil date's UTC midnight: Mon, Monday and Jan 5. */
export const shortWeekday = utcFormat({ weekday: 'short' })
export const longWeekday = utcFormat({ weekday: 'long' })
export const monthDay = utcFormat({ month: 'short', day: 'numeric' })

/** The civil date of a UTC time. */
export function isoDate(time: number): string {
  return new Date(time).toISOString().slice(0, 10)
}

/** UTC midnight of a civil date, or null when it is not a real date. */
export function civilTime(date: unknown): number | null {
  if (typeof date !== 'string') return null
  const match = /^(\d{4})-(\d\d)-(\d\d)$/.exec(date)
  if (!match) return null
  const time = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  // Date normalizes impossible days such as February 30. Only accept a date that reads back the same.
  return isoDate(time) === date ? time : null
}

/** Today's civil date in the home zone, or null when the clock is not a usable time. */
export function civilToday(now: number): string | null {
  const at = Math.abs(now) <= 8.64e15 ? wall(now) : NaN
  return Number.isNaN(at) ? null : isoDate(at)
}
