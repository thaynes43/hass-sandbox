import { DAY_MS, civilTime, civilToday, isoDate, longWeekday, monthDay } from './civil.ts'
import { type Entry } from './view-model.ts'
import { forecastDays, type DayRow } from './weather-view.ts'

/** A forecast day with the longer words only the weather and calendar sheets have room for. */
export interface NamedDay extends DayRow {
  /** Today, Tomorrow, or the full weekday. */
  name: string
  /** The month and day, such as Mar 12. */
  monthDay: string
  /** The day's values as one line of words, with no scale. */
  said: string
}

export interface ForecastSection {
  key: string
  label: string
  days: NamedDay[]
}

function named(day: DayRow, tomorrow: string): NamedDay {
  const time = civilTime(day.date) ?? 0
  const rain = day.dry ? '0%' : day.precipitation
  const said = [
    day.condition,
    day.high && `high ${parseInt(day.high)}°`,
    day.low && `low ${parseInt(day.low)}°`,
    rain && `${rain} ${rain.endsWith('%') ? 'chance of ' : ''}precipitation`,
  ].filter(Boolean).join(', ')
  return {
    ...day,
    name: day.short === 'Today' ? 'Today' : day.date === tomorrow ? 'Tomorrow' : longWeekday.format(time),
    monthDay: monthDay.format(time),
    said: said || 'no forecast values reported',
  }
}

/** Each weather entry that has forecast days to show, in the order the entries came. */
export function forecastSections(entries: readonly Entry[], now: number): ForecastSection[] {
  const tomorrow = isoDate((civilTime(civilToday(now)) ?? 0) + DAY_MS)
  return entries.filter((entry) => entry.kind === 'weather')
    .map(({ key, label }, i, weather) => ({ key, label, days: forecastDays(weather[i], now).map((day) => named(day, tomorrow)) }))
    .filter(({ days }) => days.length)
}
