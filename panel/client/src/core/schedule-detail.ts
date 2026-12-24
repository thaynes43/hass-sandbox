import { civilTime, civilToday, longWeekday, utcFormat } from './civil.ts'
import { shiftDate } from './school-view.ts'
import type { Entry, SchoolClass } from './view-model.ts'

const nextDate = utcFormat({ weekday: 'short', month: 'short', day: 'numeric' })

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
    ? next === shiftDate(today, 1) ? 'Tomorrow'
      // From a week on, a weekday alone would name the wrong one.
      : next < (shiftDate(today, 7) ?? '') ? longWeekday.format(civilTime(next) ?? 0) : nextDate.format(civilTime(next) ?? 0)
    : ''

  const legend = new Map<string, SchoolClass>()
  const columns = cycle.days.map((classes, index) => {
    const day = index + 1
    for (const item of classes) {
      const key = item.icon + item.name
      if (!legend.get(key)?.course) legend.set(key, item)
    }
    return { day, tag: day === current ? 'Today' : next && day === dated.get(next) ? nextLabel : '', classes }
  })
  return { columns, legend: [...legend.values()], partial: cycle.status === 'partial' }
}
