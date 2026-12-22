import { civilTime, civilToday, longWeekday } from './civil.ts'
import { shiftDate } from './school-view.ts'
import type { Entry, RotationClass } from './view-model.ts'

/** The rotation is independent of date-specific substitutions, closures and bell times. */
export function rotationMatrix(entry: Entry, now: number) {
  const cycle = entry.scheduleCycle
  if (!cycle) return null

  const today = civilToday(now)
  const dated = new Map<string, number>()
  for (const row of entry.schoolDays ?? []) {
    const day = /^Day ([1-6])$/.exec(row.title)
    if (day) dated.set(row.date, Number(day[1]))
  }
  // The publisher's next date can lie beyond the seven-day board.
  for (const row of entry.scheduleGlance ?? []) {
    if (row.day !== null) dated.set(row.date, row.day)
  }
  const current = today && dated.get(today)
  const limit = today && shiftDate(today, 14)
  const next = today && limit && [...dated.keys()].sort().find(date => date > today && date <= limit)
  const nextLabel = next && today
    ? next === shiftDate(today, 1) ? 'Tomorrow' : longWeekday.format(civilTime(next) ?? 0)
    : ''

  const periods: string[] = []
  const legend = new Map<string, RotationClass>()
  const columns = cycle.days.map((blocks, index) => {
    const day = index + 1
    const tag = day === current ? 'Today' : next && day === dated.get(next) ? nextLabel : ''
    const cells = new Map<string, RotationClass[]>()
    // A new period goes after its last known predecessor, even if another day skips it.
    let anchor = -1
    for (const block of blocks) {
      const { period, icon, name } = block
      const at = periods.indexOf(period)
      if (at < 0) periods.splice(++anchor, 0, period)
      else anchor = at
      cells.set(period, [...(cells.get(period) ?? []), block])
      legend.set(`${icon}|${name}`, block)
    }
    return { day, tag, cells }
  })
  return { columns, periods, legend: [...legend.values()], partial: cycle.status === 'partial' }
}

/** Keep the optional note and any unstructured text intact. Split only the gateway's prefixes. */
export function classLine(line: string) {
  const prefix = /^(?:Period [A-Za-z0-9]{1,16} · )?(?:\d{1,2}:\d{2}(?: AM)?–\d{1,2}:\d{2} [AP]M · )?/.exec(line)?.[0] ?? ''
  return { prefix, name: line.slice(prefix.length) }
}
