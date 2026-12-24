import type { Entry } from './view-model.ts'
import { forecastDays } from './weather-view.ts'

/**
 * The daily forecasts the weather readings carry, by civil date as
 * `YYYY-MM-DD`, for the headings of the calendar week. A date no source
 * reported has no lines, so nothing is said for it. Sources are never merged
 * or averaged: each one that reported the date keeps its own line, in the
 * order the readings came. The gateway names the source in it when there are several.
 */
export function weekWeather(weather: readonly Entry[], now: number): Map<string, string[]> {
  const byDate = new Map<string, string[]>()
  for (const entry of weather) for (const { date, said } of forecastDays(entry, now)) byDate.set(date, [...byDate.get(date) ?? [], said])
  return byDate
}
