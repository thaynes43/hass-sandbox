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

/** What the sheet adds to an entry: at most a day of hours that are not over, the wind and the credit. */
export function weatherMore({ more }: Entry, now: number): { hours: Hour[]; wind: string; source: string } {
  const { hours, wind, source } = isModel(more) ? more : {}
  return {
    wind: isText(wind, 24) ? wind : '',
    source: isText(source, 40) ? source : '',
    hours: (Array.isArray(hours) ? hours.slice(0, 24) : []).filter((hour: unknown): hour is Hour =>
      isModel(hour) && Number(hour.at) > now - 3_600_000 && isText(hour.hour, 5)
      && Number.isFinite(hour.temperature) && isText(hour.precipitation ?? '', 12)),
  }
}
