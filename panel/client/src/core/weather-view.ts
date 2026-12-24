import { DAY_MS, civilToday, isoDate } from './civil.ts'
import { describe, type Entry, type ForecastDay } from './view-model.ts'

/**
 * Reading rows beneath the heading, shared with the Home card.
 */
export const PLACE_ROWS: readonly number[] = [5, 4, 4, 2, 2, 2, 2, 3, 6, 4, 6, 4]

/** The entry's forecast from today on, each day named as it reads today. The gateway sends its words. */
export function forecastDays({ sky }: Entry, now: number): ForecastDay[] {
  const today = civilToday(now) ?? ''
  const tomorrow = isoDate((Date.parse(today) || 0) + DAY_MS)
  return (sky?.days ?? []).filter(({ date }) => date >= today).map((day) =>
    day.date === today ? { ...day, ...day.dark, short: 'Today', name: 'Today', at: sky!.at }
      : day.date === tomorrow ? { ...day, name: 'Tomorrow' } : day)
}

/** One entry's current reading, with the condition beside a temperature, or a title that differs from the label. */
export function weatherReading(entry: Entry, now: number) {
  const reading = describe(entry, now)
  return { ...reading, condition: reading.title === entry.label ? undefined : reading.title, ...entry.sky }
}

/** One row of a Home card: a forecast day, or another reading of the group. */
export type GlanceCell =
  | { id: string; day: ForecastDay; entry?: undefined }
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
