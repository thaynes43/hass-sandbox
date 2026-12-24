import { isModel } from './protocol.ts'
import type { Entry } from './view-model.ts'

/** One hour ahead, already named in house time by the gateway. */
export interface Hour {
  at: number
  hour: string
  condition?: string | null
  temperature: number
  precipitation?: string
}

/** What the sheet adds to an entry: at most a day of hours that are not over, the wind and pressure, and the credit. */
export function weatherMore({ more }: Entry, now: number): { hours: Hour[]; air: string; source: string } {
  const { hours, air = '', source = '' } = (more ?? {}) as { hours?: Hour[]; air?: string; source?: string }
  return { air, source, hours: Array.isArray(hours) ? hours.filter((hour) => isModel(hour) && hour.at > now - 3_600_000) : [] }
}
