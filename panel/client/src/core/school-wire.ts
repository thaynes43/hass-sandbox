import { isModel } from './protocol.ts'
import {
  calendarInstant, isLine, isText, NOT_PLAIN, whole, type Entry, type GlanceDay, type LunchDay, type LunchMenus, type LunchSchool, type SchoolDay,
} from './view-model.ts'

/**
 * The rows behind the Lunch and Schedule cards, checked when a sheet opens.
 * Home only draws the gateway's ready card, so it does not carry these checks.
 */

const isDate = (value: unknown): value is string =>
  typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && !value.startsWith('0000') && calendarInstant(value) !== null

// A bad optional detail cannot suppress the original Home reading. Copy
// only approved fields, including when a newer gateway adds fields.
function schoolWeek(value: unknown, group: string): SchoolDay[] | undefined {
  if (!Array.isArray(value) || !value.length || value.length > (group === 'lunch' ? 28 : 7)) return
  const rows: SchoolDay[] = []
  for (const row of value) {
    if (!isModel(row)) return
    const { date, title, text, status } = row
    if (typeof date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(date) || calendarInstant(date) === null) return
    if (!isText(title, 80) || !title.trim() || !isText(text)) return
    if (status !== 'normal' && !(group === 'schedule' && status === 'partial') && !(group === 'lunch' && status === 'stale')) return
    const lines = row.menuLines
    const menuLines = group === 'lunch' && isText(lines) && lines.trim() && !NOT_PLAIN.test(lines.replaceAll('\n', ''))
      ? lines : undefined
    const classes = row.classLines
    const classItems = group === 'schedule' && isText(classes, 4096) ? classes.split('\n') : []
    const classLines = classItems.length <= 33 && classItems.every(line => line.trim() && !NOT_PLAIN.test(line))
      ? classItems.join('\n') : undefined
    rows.push({ date, title, text, status, ...(menuLines ? { menuLines } : {}), ...(classLines ? { classLines } : {}) })
  }
  return rows
}

// Any fault drops the whole optional value. The detail then offers the seven-day rows as before.
function lunchMenus(raw: unknown): LunchMenus | undefined {
  if (!isModel(raw) || !isDate(raw.target) || !Array.isArray(raw.schools) || !raw.schools.length || raw.schools.length > 32) return
  const schools: LunchSchool[] = []
  let total = 0
  for (const school of raw.schools) {
    if (!isModel(school)) return
    const { title, status, days } = school
    if (!isLine(title, 80) || schools.some((other) => other.title === title) || !Array.isArray(days)) return
    if (status !== 'normal' && status !== 'stale' && status !== 'unavailable') return
    if ((total += days.length) > 256) return
    const clean: LunchDay[] = []
    for (const day of days) {
      if (!isModel(day) || !isDate(day.date) || (clean.length && day.date <= clean[clean.length - 1].date)) return
      const { date, notice, options, includes } = day
      if (day.unreadable === true) {
        clean.push({ date, unreadable: true })
        continue
      }
      if (notice !== undefined && !isLine(notice, 1024)) return
      for (const list of [options, includes]) {
        if (list !== undefined && (!Array.isArray(list) || list.length > 64 || !list.every((item) => isLine(item, 1024)))) return
      }
      clean.push({ date, ...(notice ? { notice } : {}),
        ...(options ? { options: [...options as string[]] } : {}), ...(includes ? { includes: [...includes as string[]] } : {}) })
    }
    schools.push({ title, status, days: clean })
  }
  return { target: raw.target, schools }
}

// One or two rows in date order, none of them empty. A day off may be the only
// one. Any fault drops the whole list, and the summary text shows as before.
function scheduleGlance(raw: unknown): GlanceDay[] | undefined {
  if (!Array.isArray(raw) || !raw.length || raw.length > 2) return
  const rows: GlanceDay[] = []
  for (const row of raw) {
    if (!isModel(row)) return
    const { date, day, note, icons } = row
    if (!isText(date, 10) || calendarInstant(date) === null || (rows.length && date <= rows[0].date)) return
    if ((day !== null && !whole(day, 1, 6)) || !isText(note, 80) || NOT_PLAIN.test(note)) return
    // A token is a short lower-case word. Its shape is looked up in the stylesheet, never fetched.
    if (!Array.isArray(icons) || icons.length > 9 || !icons.every((icon) => isText(icon, 24) && /^[a-z]+(-[a-z]+)*$/.test(icon))) return
    if (day === null && !note.trim() && !icons.length) return
    rows.push({ date, day, note, icons })
  }
  return rows
}

/** The entry with every part of its detail that is exactly as the contract says. */
export function readSchool(entry: Entry): Entry {
  const { group, state, school } = entry
  if (!school) return entry
  const read: Entry = { ...entry }
  const days = schoolWeek(school.schoolDays, group)
  if (days) read.schoolDays = days
  const menus = group === 'lunch' && lunchMenus(school.lunchMenus)
  if (menus) read.lunchMenus = menus
  if (group === 'schedule' && !/^un(available|known)$/.test(state ?? '')) {
    if (isModel(school.scheduleCycle)) read.scheduleCycle = school.scheduleCycle
    const glance = scheduleGlance(school.scheduleGlance)
    if (glance) read.scheduleGlance = glance
  }
  return read
}
