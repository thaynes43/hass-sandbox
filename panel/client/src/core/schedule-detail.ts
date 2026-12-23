import { civilTime, civilToday, longWeekday, utcFormat } from './civil.ts'
import { shiftDate } from './school-view.ts'
import { isModel } from './protocol.ts'
import { isLine, type Entry, type RotationClass, type ScheduleCycle } from './view-model.ts'

// Match PowerSchool period_sort_key. Stable sorting keeps ties and unknown
// codes in first-seen order, even when different days skip different periods.
function periodRank(period: string): number {
  const token = period.toUpperCase()
  if (token === 'ADV') return -1
  if (/^\d*PA$/.test(token)) return 6
  const block = /^\d*B(\d+)$/.exec(token)
  if (!block) return Number.MAX_SAFE_INTEGER
  const number = Number(block[1])
  return number <= 5 ? number : number + 1
}

/** Six day columns, or nothing when any part is not exactly as the contract says. */
function readCycle(value: unknown): ScheduleCycle | undefined {
  if (!isModel(value)) return
  const { days, status } = value
  if ((status !== 'normal' && status !== 'partial') || !Array.isArray(days) || days.length !== 6) return
  const columns: RotationClass[][] = []
  for (const day of days) {
    if (!Array.isArray(day) || day.length > 32) return
    const column: RotationClass[] = []
    for (const block of day) {
      if (!isModel(block)) return
      const { name, period, icon } = block
      if (!isLine(name, 64) || typeof period !== 'string' || !/^[A-Za-z0-9]{1,16}$/.test(period) ||
          typeof icon !== 'string' || icon.length > 24 || !/^[a-z]+(-[a-z]+)*$/.test(icon)) return
      column.push({ name, period, icon })
    }
    columns.push(column)
  }
  if (columns.some(day => day.length)) return { status, days: columns }
}

const nextDate = utcFormat({ weekday: 'short', month: 'short', day: 'numeric' })

/** The rotation is independent of date-specific substitutions, closures and bell times. */
export function rotationMatrix(entry: Entry, now: number) {
  const cycle = readCycle(entry.scheduleCycle)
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

  const codes = new Set<string>()
  const legend = new Map<string, RotationClass>()
  const columns = cycle.days.map((blocks, index) => {
    const day = index + 1
    const tag = day === current ? 'Today' : next && day === dated.get(next) ? nextLabel : ''
    const cells = new Map<string, RotationClass[]>()
    for (const block of blocks) {
      const { period, icon, name } = block
      codes.add(period)
      cells.set(period, [...(cells.get(period) ?? []), block])
      legend.set(`${icon}|${name}`, block)
    }
    return { day, tag, cells }
  })
  const periods = [...codes].sort((a, b) => periodRank(a) - periodRank(b))
  return { columns, periods, legend: [...legend.values()], partial: cycle.status === 'partial' }
}

/** Keep the optional note and any unstructured text intact. Split only the gateway's prefixes. */
export function classLine(line: string) {
  const prefix = /^(?:Period [A-Za-z0-9]{1,16} · )?(?:\d{1,2}:\d{2}(?: AM)?–\d{1,2}:\d{2} [AP]M · )?/.exec(line)?.[0] ?? ''
  return { prefix, name: line.slice(prefix.length) }
}
