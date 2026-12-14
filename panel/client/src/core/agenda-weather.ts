import type { Entry } from './view-model.ts'
import { forecastSections } from './weather-view.ts'

/** One weather source's reported forecast for one civil day. */
export interface DayWeather {
  /** The weather entry the day came from. */
  key: string
  /** The reported values in words. With more than one source, the source's label comes first. */
  text: string
}

/**
 * The daily forecasts the weather readings carry, by civil date as
 * `YYYY-MM-DD`, for the headings of the calendar week. A date no source
 * reported has no lines, so nothing is said for it. Sources are never merged
 * or averaged: each one that reported the date keeps its own line, in the
 * order the readings came. Two sources with the same label are numbered in
 * that order.
 */
export function weekWeather(weather: readonly Entry[], now: number): Map<string, DayWeather[]> {
  const sections = forecastSections(weather, now)
  const byDate = new Map<string, DayWeather[]>()
  for (const section of sections) {
    const same = sections.filter(({ label }) => label === section.label)
    const source =
      sections.length < 2 ? '' : `${section.label}${same.length < 2 ? '' : ` (${same.indexOf(section) + 1})`}: `
    for (const { date, summary } of section.days) {
      // The summary opens with the day and date, which the agenda heading already says.
      const said = summary.slice(summary.indexOf(': ') + 2)
      const lines = byDate.get(date) ?? []
      lines.push({ key: section.key, text: source ? source + said : said.charAt(0).toUpperCase() + said.slice(1) })
      byDate.set(date, lines)
    }
  }
  return byDate
}
