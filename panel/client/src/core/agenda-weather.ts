import type { Entry } from './view-model.ts'
import { forecastSections } from './weather-view.ts'

/**
 * The daily forecasts the weather readings carry, by civil date as
 * `YYYY-MM-DD`, for the headings of the calendar week. A date no source
 * reported has no lines, so nothing is said for it. Sources are never merged
 * or averaged: each one that reported the date keeps its own line, in the
 * order the readings came. Two sources with the same label are numbered in
 * that order, so no two lines of a date read the same. With one source the
 * line is its values alone.
 */
export function weekWeather(weather: readonly Entry[], now: number): Map<string, string[]> {
  const sections = forecastSections(weather, now)
  const byDate = new Map<string, string[]>()
  const used = new Set(sections.map(({ label }) => label))
  for (const section of sections) {
    const same = sections.filter(({ label }) => label === section.label)
    let label = section.label
    if (same.length > 1) {
      let n = 1
      while (used.has(`${label} (${n})`)) n++
      label += ` (${n})`
      used.add(label)
    }
    const source = sections.length < 2 ? '' : `${label}: `
    for (const { date, summary } of section.days) {
      // The summary opens with the day and date, which the agenda heading already says.
      const said = summary.slice(summary.indexOf(': ') + 2)
      const lines = byDate.get(date) ?? []
      lines.push(source ? source + said : said.charAt(0).toUpperCase() + said.slice(1))
      byDate.set(date, lines)
    }
  }
  return byDate
}
