import type { Entry } from './view-model.ts'

/**
 * The entry with the rows of its Lunch or Schedule sheet, read when the sheet opens.
 * Home draws the gateway's ready card and does not need them. The gateway leaves out
 * whatever is not whole and safe to show (gateway/tests/test_school_wire.py).
 */
export function readSchool(entry: Entry): Entry {
  const { schoolDays, lunchMenus, scheduleGlance, scheduleCycle } = (entry.school ?? {}) as Partial<Entry>
  return { ...entry, schoolDays, lunchMenus, scheduleGlance, scheduleCycle }
}
