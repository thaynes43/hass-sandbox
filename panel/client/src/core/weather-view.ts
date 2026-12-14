import { describe, type AttributeValue, type Entry, type Tone } from './view-model.ts'

/**
 * The daily forecast beside a weather reading. Nothing here invents a value:
 * a day the gateway did not send is not shown, and a missing condition,
 * temperature or chance of precipitation stays missing.
 */
export interface ForecastDay {
  /** The civil day in New York, as YYYY-MM-DD. */
  date: string
  /** A Home Assistant condition slug, such as partlycloudy. */
  condition: string
  /** In the same temperature units as the current reading. */
  high: number | null
  low: number | null
  /** Chance of precipitation, 0 to 100. */
  precipitation: number | null
}

/** An entry that may carry a daily forecast. */
export type WeatherEntry = Entry & { forecast?: readonly ForecastDay[] }

/** One forecast day in the words shown for it. */
export interface DayRow {
  date: string
  /** Today, or the short weekday. */
  short: string
  /** Today, Tomorrow, or the full weekday. */
  name: string
  /** The month and day, such as Mar 12. */
  monthDay: string
  condition: string | null
  /** Whole degrees with a degree sign and no scale letter. */
  high: string | null
  low: string | null
  precipitation: string | null
  /** A chance of precipitation is known and above zero. */
  wet: boolean
  /** The whole day as one line of words. */
  summary: string
}

export const MAX_DAYS = 7

/**
 * Rows under the heading in each Home place. The same numbers as LINES in
 * GroupCard.svelte: a test holds the two together.
 */
export const PLACE_ROWS: readonly number[] = [3, 2, 2, 4, 4, 4, 4, 4, 4, 3, 2, 3, 3]
/** Places from here on are in the lane, which is wider than a column of the wide area. */
const LANE_FROM = 9
const DAY_MS = 86_400_000

const CONDITIONS: ReadonlyMap<string, string> = new Map([
  ['clear-night', 'Clear night'],
  ['cloudy', 'Cloudy'],
  ['exceptional', 'Exceptional'],
  ['fog', 'Fog'],
  ['hail', 'Hail'],
  ['lightning', 'Lightning'],
  ['lightning-rainy', 'Lightning and rain'],
  ['partlycloudy', 'Partly cloudy'],
  ['pouring', 'Pouring'],
  ['rainy', 'Rainy'],
  ['snowy', 'Snowy'],
  ['snowy-rainy', 'Snow and rain'],
  ['sunny', 'Sunny'],
  ['windy', 'Windy'],
  ['windy-variant', 'Windy and cloudy'],
])

/** The name of a condition slug, or null when there is no condition to name. */
export function conditionName(slug: unknown): string | null {
  if (typeof slug !== 'string') return null
  const key = slug.trim().toLowerCase()
  if (key === '' || key === 'unknown' || key === 'unavailable' || key === 'none') return null
  const known = CONDITIONS.get(key)
  if (known) return known
  // A slug this list does not know is shown in its own words, never as another condition.
  if (!/^[a-z][a-z0-9 _-]{0,39}$/.test(key)) return null
  const spaced = key.replace(/[ _-]+/g, ' ').trim()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

const zoneDay = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})
const shortDay = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', weekday: 'short' })
const longDay = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', weekday: 'long' })
const monthDay = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' })

/** Today's civil date in New York as YYYY-MM-DD, or null when the clock is not a usable time. */
export function civilToday(now: number): string | null {
  if (!Number.isFinite(now) || Math.abs(now) > 8.64e15) return null
  const parts = zoneDay.formatToParts(now)
  const part = (type: string): string => parts.find((found) => found.type === type)?.value ?? ''
  const text = `${part('year')}-${part('month')}-${part('day')}`
  return civilTime(text) === null ? null : text
}

/** A civil date as a UTC time used only to name and order days, or null when it is not a real date. */
function civilTime(date: unknown): number | null {
  if (typeof date !== 'string') return null
  const match = /^(\d{4})-(\d\d)-(\d\d)$/.exec(date)
  if (!match) return null
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])]
  const time = Date.UTC(year, month - 1, day)
  const back = new Date(time)
  return back.getUTCFullYear() === year && back.getUTCMonth() === month - 1 && back.getUTCDate() === day ? time : null
}

function isoDay(time: number): string {
  return new Date(time).toISOString().slice(0, 10)
}

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function wholeDegrees(value: unknown): string | null {
  const parsed = finite(value)
  // Adding zero turns a rounded negative zero into zero.
  return parsed === null ? null : `${Math.round(parsed) + 0}°`
}

/**
 * The entry's forecast days from today on, earliest first, at most seven. A
 * row that is not a real day, or repeats a date, is left out. The list handed
 * in is not changed.
 */
export function forecastDays(entry: Entry, now: number): DayRow[] {
  const raw: unknown = (entry as WeatherEntry).forecast
  if (!Array.isArray(raw)) return []
  const today = civilToday(now)
  const todayTime = civilTime(today)
  const tomorrow = todayTime === null ? null : isoDay(todayTime + DAY_MS)
  const seen = new Map<string, DayRow>()
  for (const item of raw as readonly unknown[]) {
    if (typeof item !== 'object' || item === null) continue
    const source = item as Record<string, unknown>
    const time = civilTime(source.date)
    if (time === null) continue
    const date = source.date as string
    // A day already over is not a forecast.
    if (seen.has(date) || (today !== null && date < today)) continue
    const condition = conditionName(source.condition)
    const high = wholeDegrees(source.high)
    const low = wholeDegrees(source.low)
    const chance = finite(source.precipitation)
    const known = chance !== null && chance >= 0 && chance <= 100 ? Math.round(chance) : null
    const precipitation = known === null ? null : `${known}%`
    const name = date === today ? 'Today' : date === tomorrow ? 'Tomorrow' : longDay.format(time)
    const dated = monthDay.format(time)
    const said = [
      condition,
      high && `high ${high}`,
      low && `low ${low}`,
      precipitation && `${precipitation} chance of precipitation`,
    ].filter(Boolean)
    seen.set(date, {
      date,
      short: date === today ? 'Today' : shortDay.format(time),
      name,
      monthDay: dated,
      condition,
      high,
      low,
      precipitation,
      wet: known !== null && known > 0,
      summary: `${name}, ${dated}: ${said.length > 0 ? said.join(', ') : 'no forecast values reported'}`,
    })
  }
  return [...seen.values()].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0)).slice(0, MAX_DAYS)
}

/** One entry's current reading, with the condition named for a weather entry. */
export interface WeatherReading {
  key: string
  label: string
  /** The temperature when one was sent, or else the state in words. */
  value: string
  /** The condition beside a temperature, or a title that differs from the label. */
  condition: string | null
  detail: string
  tone: Tone
  /** The value is a text to wrap over lines. */
  note: boolean
}

function hasNumber(value: AttributeValue | undefined): boolean {
  if (typeof value === 'number') return true
  return typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))
}

export function weatherReading(entry: Entry, now: number): WeatherReading {
  const reading = describe(entry, now)
  const base = { key: entry.key, label: entry.label, value: reading.value, tone: reading.tone, note: reading.note === true }
  if (reading.tone === 'na') return { ...base, condition: null, detail: '' }
  if (entry.kind !== 'weather') {
    return { ...base, condition: reading.title !== entry.label ? reading.title : null, detail: reading.detail }
  }
  const condition = conditionName(entry.state)
  const humidity = hasNumber(entry.attributes.humidity) ? `${Math.round(Number(entry.attributes.humidity))}% humidity` : ''
  // With no temperature the condition is the reading itself, so it is said once.
  if (!hasNumber(entry.attributes.temperature)) {
    return { ...base, value: condition ?? reading.value, condition: null, detail: humidity }
  }
  return { ...base, condition, detail: humidity }
}

/** The scale the entry itself names for its temperatures, or null. It is never guessed. */
function temperatureUnit(entry: Entry): string | null {
  for (const name of ['temperature_unit', 'unit_of_measurement']) {
    const unit = entry.attributes[name]
    if (typeof unit === 'string' && /^(?:°[CF]|K)$/.test(unit.trim())) return unit.trim()
  }
  return null
}

export interface ForecastSection {
  key: string
  label: string
  unit: string | null
  days: DayRow[]
}

/** Each weather entry that has forecast days to show, in the order the entries came. */
export function forecastSections(entries: readonly Entry[], now: number): ForecastSection[] {
  const sections: ForecastSection[] = []
  for (const entry of entries) {
    if (entry.kind !== 'weather') continue
    const days = forecastDays(entry, now)
    if (days.length > 0) sections.push({ key: entry.key, label: entry.label, unit: temperatureUnit(entry), days })
  }
  return sections
}

/** One row of a Home card: a forecast day, or another reading of the group. */
export type GlanceCell = { id: string; day: DayRow; entry?: undefined } | { id: string; entry: Entry; day?: undefined }

export interface GlancePlan {
  /** The weather entry whose current conditions lead the card, or null. */
  primary: Entry | null
  /** The large place: current conditions set large above two columns of rows. */
  hero: boolean
  /** The rows are wide enough to always show a known chance of precipitation. */
  roomy: boolean
  /** Rows under the current conditions: one column, or two in the large place. */
  columns: GlanceCell[][]
  /** Entries that did not fit and are behind the card. */
  hidden: number
}

/**
 * How a weather card spends its place. Current conditions take the first row,
 * forecast days the rows after it, and any rows still spare go to the group's
 * other readings. A small place fits today; a roomier one fits more days.
 */
export function planGlance(entries: readonly Entry[], place: number, now: number): GlancePlan {
  const weather = entries.filter((entry) => entry.kind === 'weather')
  const primary = weather.find((entry) => forecastDays(entry, now).length > 0) ?? weather[0] ?? null
  const hero = place === 0
  const room = Math.max(0, PLACE_ROWS[place] ?? 3)
  const space = hero ? room * 2 : Math.max(0, room - (primary ? 1 : 0))
  const days = primary ? forecastDays(primary, now).slice(0, space) : []
  const rest = entries.filter((entry) => entry !== primary)
  const others = rest.slice(0, space - days.length)
  const cells: GlanceCell[] = [
    ...days.map((day): GlanceCell => ({ id: `day:${day.date}`, day })),
    ...others.map((entry): GlanceCell => ({ id: `entry:${entry.key}`, entry })),
  ]
  const columns = hero ? [cells.slice(0, room), cells.slice(room)] : [cells]
  return {
    primary,
    hero,
    roomy: place >= LANE_FROM,
    columns: columns.filter((column) => column.length > 0),
    hidden: rest.length - others.length,
  }
}
