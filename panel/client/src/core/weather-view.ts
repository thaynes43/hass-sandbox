import { civilTime, civilToday, shortWeekday } from './civil.ts'
import { CONDITIONS, describe, numeric, temperatureUnit, type Entry, type ForecastDay, type Tone } from './view-model.ts'

export type { ForecastDay }

/** One forecast day in the words shown for it. */
export interface DayRow {
  date: string
  /** Today, or the short weekday. */
  short: string
  condition: string | null
  /** Local sprite name for a recognised condition only. */
  icon?: string
  /** Whole temperatures with the source's scale when available. */
  high: string | null
  low: string | null
  /** The day's low and high, when both are known and in order. */
  range?: [number, number]
  precipitation: string | null
  /** The source says 0%. The place stays empty, and only the calendar's words say it. */
  dry: boolean
  /** The reading now, on today's row only. An old reading is not now. */
  at?: number | null
}

/**
 * Reading rows beneath the heading, shared with the Home card.
 */
export const PLACE_ROWS: readonly number[] = [5, 4, 4, 2, 2, 2, 2, 3, 6, 4, 6, 4]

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

function wholeDegrees(parsed: number | null, unit: string | null = null): string | null {
  // Adding zero turns a rounded negative zero into zero.
  return parsed === null ? null : `${Math.round(parsed) + 0}${unit === 'K' ? ' K' : unit ?? '°'}`
}

/**
 * The entry's forecast days from today on. `readView` admits only a whole list of
 * at most seven real days in order, so nothing is checked or sorted again here. A
 * missing condition, temperature or chance of rain stays missing.
 */
export function forecastDays(entry: Entry, now: number): DayRow[] {
  const unit = temperatureUnit(entry.attributes)
  const today = civilToday(now) ?? ''
  const current = numeric(entry.attributes.temperature)
  return (entry.forecast ?? []).filter(({ date }) => date >= today).map(({ date, condition, high, low, precipitation, amount }): DayRow => {
    const first = date === today
    const sky = skyCode(condition, first && entry.night)
    const rain = precipitation === null ? amount ?? null : `${Math.round(precipitation)}%`
    return {
      date,
      short: first ? 'Today' : shortWeekday.format(civilTime(date) ?? 0),
      condition: conditionName(sky),
      icon: weatherIcon(sky),
      high: wholeDegrees(high, unit),
      low: wholeDegrees(low, unit),
      range: low !== null && high !== null && low <= high ? [low, high] : undefined,
      precipitation: rain === '0%' ? null : rain,
      dry: rain === '0%',
      at: first && !entry.old ? current : null,
    }
  })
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

/** One row of a Home card: a forecast day, or another reading of the group. */
export type GlanceCell =
  | { id: string; day: DayRow; entry?: undefined }
  | { id: string; entry: Entry; day?: undefined }

export interface GlancePlan {
  /** The weather entry whose current conditions lead the card, or null. */
  primary: Entry | null
  /** A place with five rows or more shows the current conditions large, above a day on every row. */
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
  const room = Math.max(0, PLACE_ROWS[place] ?? 3)
  const hero = room > 4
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
