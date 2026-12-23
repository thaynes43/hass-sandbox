import { isModel } from './protocol.ts'
import { isText, type Entry } from './view-model.ts'

/** One hour ahead, already named in house time by the gateway. */
export interface Hour {
  at: number
  hour: string
  condition?: unknown
  temperature: number
  precipitation?: string
}

/** What the sheet adds to an entry: at most a day of hours that are not over, the wind and pressure, and the credit. */
export function weatherMore({ more }: Entry, now: number): { hours: Hour[]; air: string; source: string } {
  const { hours, air, source } = isModel(more) ? more : {}
  return {
    air: isText(air, 60) ? air : '',
    source: isText(source, 40) ? source : '',
    hours: (Array.isArray(hours) ? hours.slice(0, 24) : []).filter((hour: unknown): hour is Hour =>
      isModel(hour) && Number(hour.at) > now - 3_600_000 && isText(hour.hour, 9)
      && Number.isFinite(hour.temperature) && isText(hour.precipitation ?? '', 12)),
  }
}
