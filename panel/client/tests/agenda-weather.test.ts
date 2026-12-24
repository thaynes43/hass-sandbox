import assert from 'node:assert/strict'
import test from 'node:test'
import { weekAgenda } from '../src/core/agenda-week.ts'
import { weekWeather } from '../src/core/agenda-weather.ts'
import type { Entry, ForecastDay } from '../src/core/view-model.ts'
import { day as worded, weather } from './weather-row.ts'

// Every value here is made up for the test: no real place, calendar, reading or forecast.
const NOON = Date.parse('2031-03-10T16:00:00Z') // Monday, noon in New York

/** A weather entry with the days it was sent. */
const source = (key: string, days: readonly ForecastDay[] = [], extra: Partial<Entry> = {}): Entry => weather(key, { days, ...extra })
/** A day of the made-up forecast that says how warm it gets. */
const day = (date: string, high = 64): ForecastDay => worded(date, { said: `Rainy, high ${high}°` })

const event: Entry = {
  key: 'family',
  label: 'Test family',
  group: 'calendar',
  kind: 'calendar',
  state: 'off',
  attributes: { message: 'Test practice', start_time: '2031-03-12T18:00:00-04:00', end_time: '2031-03-12T19:00:00-04:00' },
}

/** What the view shows in each day heading: the lines found under that day's own date. */
function headings(sources: readonly Entry[], now: number, calendar: readonly Entry[] = []): [string, string[]][] {
  const forecast = weekWeather(sources, now)
  return weekAgenda(calendar, now).days.map(({ iso }) => [iso, forecast.get(iso) ?? []])
}

function shown(sources: readonly Entry[], now: number): Record<string, string[]> {
  return Object.fromEntries(headings(sources, now).filter(([, lines]) => lines.length > 0))
}

test('one source puts its line under the matching date and nowhere else', () => {
  const sources = [source('w', [day('2031-03-10'), day('2031-03-12', 70), day('2031-03-13', 5)])]
  assert.deepEqual(headings(sources, NOON), [
    ['2031-03-10', ['Rainy, high 64°']], ['2031-03-11', []], ['2031-03-12', ['Rainy, high 70°']], ['2031-03-13', ['Rainy, high 5°']],
    ['2031-03-14', []], ['2031-03-15', []], ['2031-03-16', []],
  ])
})

test('no forecast means no line on any day', () => {
  const none: Entry[][] = [
    [],
    [source('w')],
    [source('w', [])],
    // A reading that is not a weather entry is not a forecast source.
    [weather('s', { kind: 'sensor' })],
    // Only days already over.
    [source('w', [day('2031-03-08'), day('2031-03-09')])],
  ]
  for (const sources of none) {
    assert.equal(weekWeather(sources, NOON).size, 0)
    assert.deepEqual(shown(sources, NOON), {})
  }
})

test('days outside the seven are never shown and never moved onto another day', () => {
  // Every other day: the source's seven rows run past the agenda week.
  const sparse = ['2031-03-11', '2031-03-13', '2031-03-15', '2031-03-17', '2031-03-19', '2031-03-21', '2031-03-23']
  assert.deepEqual(shown([source('w', sparse.map((date, index) => day(date, 50 + index)))], NOON), {
    '2031-03-11': ['Rainy, high 50°'],
    '2031-03-13': ['Rainy, high 51°'],
    '2031-03-15': ['Rainy, high 52°'],
  })
  const far = [source('w', [day('2031-03-17'), day('2031-04-10'), day('2032-03-10')])]
  assert.deepEqual(shown(far, NOON), {})
})

test('the week rolls over at New York midnight, across a month and a year', () => {
  const dates = ['2031-12-28', '2031-12-29', '2031-12-30', '2031-12-31', '2032-01-01', '2032-01-02', '2032-01-03', '2032-01-04']
  const sources = [source('w', dates.map((date, index) => day(date, 30 + index)))]
  const high = (now: number) => headings(sources, now).map(([iso, lines]) => [iso, lines[0]?.match(/high \d+°/)?.[0] ?? null])

  // 11:59 PM on December 28 in New York.
  assert.deepEqual(high(Date.parse('2031-12-29T04:59:00Z')), [
    ['2031-12-28', 'high 30°'], ['2031-12-29', 'high 31°'], ['2031-12-30', 'high 32°'], ['2031-12-31', 'high 33°'],
    ['2032-01-01', 'high 34°'], ['2032-01-02', 'high 35°'], ['2032-01-03', 'high 36°'],
  ])
  // Two minutes later it is December 29: the day that is over is gone and every value keeps its own date.
  assert.deepEqual(high(Date.parse('2031-12-29T05:01:00Z')), [
    ['2031-12-29', 'high 31°'], ['2031-12-30', 'high 32°'], ['2031-12-31', 'high 33°'], ['2032-01-01', 'high 34°'],
    ['2032-01-02', 'high 35°'], ['2032-01-03', 'high 36°'], ['2032-01-04', 'high 37°'],
  ])
  // A forecast that was not refreshed runs out. The days past its end get no line.
  assert.deepEqual(high(Date.parse('2032-01-03T17:00:00Z')), [
    ['2032-01-03', 'high 36°'], ['2032-01-04', 'high 37°'], ['2032-01-05', null], ['2032-01-06', null],
    ['2032-01-07', null], ['2032-01-08', null], ['2032-01-09', null],
  ])
})

test('the week keeps its dates when the clocks change', () => {
  // Clocks go forward on March 9, 2031 and back on November 2, 2031 in New York.
  for (const [now, first] of [['2031-03-08T17:00:00Z', '2031-03-08'], ['2031-11-01T16:00:00Z', '2031-11-01']] as const) {
    const start = Date.parse(`${first}T00:00:00Z`)
    const dates = Array.from({ length: 7 }, (_, index) => new Date(start + index * 86_400_000).toISOString().slice(0, 10))
    const sources = [source('w', dates.map((date, index) => day(date, 40 + index)))]
    assert.deepEqual(
      headings(sources, Date.parse(now)).map(([iso, lines]) => [iso, lines[0]?.match(/high \d+°/)?.[0]]),
      dates.map((date, index) => [date, `high ${40 + index}°`]),
    )
  }
})

// The gateway names the source in the line when there are several, and numbers two of the same name.
test('several sources each keep their own line, in the order they came, and are never merged', () => {
  const sources = [source('a', [day('2031-03-10', 1), day('2031-03-11', 2)]), source('none'), source('b', [day('2031-03-10', 3)])]
  assert.deepEqual(shown(sources, NOON), { '2031-03-10': ['Rainy, high 1°', 'Rainy, high 3°'], '2031-03-11': ['Rainy, high 2°'] })
})

test('after dark the line of today names the night sky, and no other line does', () => {
  const dark = { said: 'Clear night, high 64°' }
  const sources = [source('w', [{ ...day('2031-03-10'), dark }, { ...day('2031-03-11'), dark }])]
  assert.deepEqual(shown(sources, NOON), { '2031-03-10': ['Clear night, high 64°'], '2031-03-11': ['Rainy, high 64°'] })
  assert.deepEqual(shown(sources, NOON + 86_400_000), { '2031-03-11': ['Clear night, high 64°'] })
})

test('the calendar week is the same with or without weather, and nothing handed in is changed', () => {
  const forecast = Object.freeze([Object.freeze(day('2031-03-12')), Object.freeze(day('2031-03-10'))])
  const sources = Object.freeze([Object.freeze(source('w', forecast))])
  const before = JSON.stringify(weekAgenda([event], NOON))
  assert.deepEqual(headings(sources, NOON, [event]).filter(([, lines]) => lines.length > 0).map(([iso]) => iso), ['2031-03-10', '2031-03-12'])
  assert.equal(JSON.stringify(weekAgenda([event], NOON)), before)
  assert.deepEqual(forecast.map(({ date }) => date), ['2031-03-12', '2031-03-10'])
  // Asked twice, the answer is the same and the first answer is not added to.
  const first = weekWeather(sources, NOON)
  assert.deepEqual(weekWeather(sources, NOON), first)
  assert.equal(first.get('2031-03-10')?.length, 1)
})

test('with no usable clock every line still sits under its own date', () => {
  const lines = weekWeather([source('w', [day('2031-03-09'), day('2031-03-10')])], Number.NaN)
  assert.deepEqual([...lines.keys()], ['2031-03-09', '2031-03-10'])
  assert.deepEqual(lines.get('2031-03-09'), ['Rainy, high 64°'])
})
