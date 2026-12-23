import { DAY_MS, civilTime, civilToday, isoDate, longWeekday, monthDay, shortWeekday } from './civil.ts'
import { describe, numeric, temperatureUnit, type Entry, type Tone } from './view-model.ts'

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
  /** An amount in words, such as 0.6 in, from a source that reports no chance. */
  amount?: string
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
  /** Local sprite name for a recognised condition only. */
  icon?: string
  /** Whole temperatures with the source's scale when available. */
  high: string | null
  low: string | null
  /** The day's low and high, when both are known and in order. */
  range?: [number, number]
  precipitation: string | null
  /** The reading now, on today's row only. */
  at?: number | null
  /** The whole day as one line of words. */
  summary: string
}

export const MAX_DAYS = 7

/**
 * Reading rows beneath the heading, shared with the Home card.
 */
export const PLACE_ROWS: readonly number[] = [5, 4, 4, 2, 2, 2, 2, 3, 6, 4, 6, 4]

const CONDITIONS: ReadonlyMap<string, string> = new Map([
  ['clear-night', 'Clear night'],
  ['cloudy', 'Cloudy'],
  ['exceptional', 'Exceptional'],
  ['fog', 'Fog'],
  ['hail', 'Hail'],
  ['lightning', 'Lightning'],
  ['lightning-rainy', 'Lightning and rain'],
  ['partlycloudy', 'Partly cloudy'],
  ['partlycloudy-night', 'Partly cloudy'],
  ['pouring', 'Pouring'],
  ['rainy', 'Rainy'],
  ['snowy', 'Snowy'],
  ['snowy-rainy', 'Snow and rain'],
  ['sunny', 'Sunny'],
  ['windy', 'Windy'],
  ['windy-variant', 'Windy and cloudy'],
])

/** After dark a clear or partly cloudy sky is named and drawn with the moon. */
function skyCode(code: unknown, night?: boolean): unknown {
  return night ? code === 'sunny' ? 'clear-night' : code === 'partlycloudy' ? code + '-night' : code : code
}

/** Only exact HA codes select shapes. Never use an arbitrary state as a sprite name. */
export function weatherIcon(code: unknown, night?: boolean): string | undefined {
  code = skyCode(code, night)
  if (typeof code !== 'string' || !CONDITIONS.has(code)) return
  if (code === 'sunny') return 'weather'
  if (code === 'clear-night') return 'moon'
  if (code === 'exceptional') return 'alert'
  return `weather-${code}`
}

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

/** Today's civil date in New York as YYYY-MM-DD, or null when the clock is not a usable time. */
export { civilToday }

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function wholeDegrees(parsed: number | null, unit: string | null = null): string | null {
  // Adding zero turns a rounded negative zero into zero.
  return parsed === null ? null : `${Math.round(parsed) + 0}${unit === 'K' ? ' K' : unit ?? '°'}`
}

/**
 * The entry's forecast days from today on, earliest first, at most seven. A
 * row that is not a real day, or repeats a date, is left out. The list handed
 * in is not changed.
 */
export function forecastDays(entry: Entry, now: number): DayRow[] {
  const raw: unknown = (entry as WeatherEntry).forecast
  if (!Array.isArray(raw)) return []
  const unit = temperatureUnit(entry.attributes)
  const today = civilToday(now)
  const current = numeric(entry.attributes.temperature)
  const todayTime = civilTime(today)
  const tomorrow = todayTime === null ? null : isoDate(todayTime + DAY_MS)
  const seen = new Map<string, DayRow>()
  for (const item of raw as readonly unknown[]) {
    if (typeof item !== 'object' || item === null) continue
    const source = item as Record<string, unknown>
    const time = civilTime(source.date)
    if (time === null) continue
    const date = source.date as string
    // A day already over is not a forecast.
    if (seen.has(date) || (today !== null && date < today)) continue
    const sky = skyCode(source.condition, date === today && entry.night)
    const condition = conditionName(sky)
    const upper = finite(source.high)
    const lower = finite(source.low)
    const chance = finite(source.precipitation)
    const known = chance !== null && chance >= 0 && chance <= 100
    const rain = known ? `${Math.round(chance)}%` : typeof source.amount === 'string' ? source.amount : null
    const name = date === today ? 'Today' : date === tomorrow ? 'Tomorrow' : longWeekday.format(time)
    const dated = monthDay.format(time)
    // Calendar headings use the original scale-free summary.
    const said = [
      condition,
      upper !== null && `high ${wholeDegrees(upper)}`,
      lower !== null && `low ${wholeDegrees(lower)}`,
      rain && `${rain} ${known ? 'chance of ' : ''}precipitation`,
    ].filter(Boolean)
    seen.set(date, {
      date,
      short: date === today ? 'Today' : shortWeekday.format(time),
      name,
      monthDay: dated,
      condition,
      icon: weatherIcon(sky),
      high: wholeDegrees(upper, unit),
      low: wholeDegrees(lower, unit),
      range: lower !== null && upper !== null && lower <= upper ? [lower, upper] : undefined,
      // A dry day keeps its place empty. Its words still say 0%.
      precipitation: rain === '0%' ? null : rain,
      at: date === today ? current : null,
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

export function weatherReading(entry: Entry, now: number): WeatherReading {
  const reading = describe(entry, now)
  const base = { key: entry.key, label: entry.label, value: reading.value, tone: reading.tone, note: reading.note === true }
  if (reading.tone === 'na') return { ...base, condition: null, detail: '' }
  if (entry.kind !== 'weather') {
    return { ...base, condition: reading.title !== entry.label ? reading.title : null, detail: reading.detail }
  }
  const condition = conditionName(skyCode(entry.state, entry.night))
  const percent = numeric(entry.attributes.humidity)
  const humidity = percent !== null && percent >= 0 && percent <= 100 ? `${Math.round(percent)}% humidity` : ''
  // With no temperature the condition is the reading itself, so it is said once.
  if (numeric(entry.attributes.temperature) === null) {
    return { ...base, value: condition ?? reading.value, condition: null, detail: humidity }
  }
  return { ...base, condition, detail: humidity }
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
    if (days.length > 0) sections.push({ key: entry.key, label: entry.label, unit: temperatureUnit(entry.attributes), days })
  }
  return sections
}

/** One row of a Home card: a forecast day, or another reading of the group. */
export type GlanceCell =
  | { id: string; day: DayRow; entry?: undefined }
  | { id: string; entry: Entry; day?: undefined }

export interface GlancePlan {
  /** The weather entry whose current conditions lead the card, or null. */
  primary: Entry | null
  /** The lead place shows conditions above five forecast rows. */
  hero: boolean
  /** The scale all shown ranges share. */
  min?: number
  max?: number
  /** Rows under the current conditions. */
  cells: GlanceCell[]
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
  const space = hero ? room : Math.max(0, room - (primary ? 1 : 0))
  const days = primary ? forecastDays(primary, now).slice(0, space) : []
  // Scale only against other complete ranges actually shown on this card.
  const bounds = days.flatMap((day) => day.range ?? [])
  const rest = entries.filter((entry) => entry !== primary)
  const others = rest.slice(0, space - days.length)
  const cells: GlanceCell[] = [
    ...days.map((day): GlanceCell => ({ id: `day:${day.date}`, day })),
    ...others.map((entry): GlanceCell => ({ id: `entry:${entry.key}`, entry })),
  ]
  return {
    primary,
    min: Math.min(...bounds),
    max: Math.max(...bounds),
    hero,
    cells,
    hidden: rest.length - others.length,
  }
}
