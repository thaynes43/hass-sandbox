import { readFileSync } from 'node:fs'
import type { Entry, ForecastDay, Sky } from '../src/core/view-model.ts'

// Home's weather as the gateway sends it. weather-row.json holds what it got from the source, the words it makes of
// that and the drawing of each condition; gateway/tests/test_weather_sky.py holds the file against the gateway.
export const GATEWAY = JSON.parse(readFileSync(new URL('weather-row.json', import.meta.url), 'utf8')) as {
  row: { said: Entry['said']; sky: Sky }; icons: Record<string, string>
}
const [FIRST] = GATEWAY.row.sky.days

/** A day of that forecast, or the first one under another date, with other words where a test names them. */
export function day(date: string, extra: Partial<ForecastDay> = {}): ForecastDay {
  return { ...GATEWAY.row.sky.days.find((one) => one.date === date) ?? FIRST, dark: undefined, date, ...extra }
}

/** That weather, with no day unless the test gives some. */
export function weather(key: string, { days = [], ...extra }: Partial<Entry> & { days?: readonly ForecastDay[] } = {}): Entry {
  return {
    key, label: 'Test outdoors', group: 'weather', kind: 'weather', state: 'partlycloudy', attributes: { temperature: 61.4, humidity: 48 },
    ...((extra.kind ?? 'weather') === 'weather' && { said: GATEWAY.row.said, sky: { ...GATEWAY.row.sky, days } }), ...extra,
  }
}
