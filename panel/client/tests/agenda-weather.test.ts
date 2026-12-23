import assert from 'node:assert/strict'
import test from 'node:test'
import { weekAgenda } from '../src/core/agenda-week.ts'
import { weekWeather } from '../src/core/agenda-weather.ts'
import { readView, type Entry } from '../src/core/view-model.ts'
import type { ForecastDay } from '../src/core/weather-view.ts'

// Every value here is made up for the test: no real place, calendar, reading or forecast.
const NOON = Date.parse('2031-03-10T16:00:00Z') // Monday, noon in New York

function source(key: string, forecast?: unknown, extra: Partial<Omit<Entry, 'forecast'>> = {}): Entry {
  return {
    key,
    label: 'Test outdoors',
    group: 'weather',
    kind: 'weather',
    state: 'partlycloudy',
    attributes: { temperature: 61.4 },
    ...(forecast === undefined ? {} : { forecast }),
    ...extra,
  } as Entry
}

function day(date: string, extra: Partial<ForecastDay> = {}): ForecastDay {
  return { date, condition: 'rainy', high: 64, low: 47, precipitation: 40, ...extra }
}

const event: Entry = {
  key: 'family',
  label: 'Test family',
  group: 'calendar',
  kind: 'calendar',
  state: 'off',
  attributes: { message: 'Test practice', start_time: '2031-03-12T18:00:00-04:00', end_time: '2031-03-12T19:00:00-04:00' },
}

/** The entry as the page's reader admits it. The calendar never sees another one. */
const admitted = (raw: Entry): Entry => readView('home', { [raw.key]: raw }).entries[0]

/** What the view shows in each day heading: the lines found under that day's own date. */
function headings(weather: readonly Entry[], now: number, calendar: readonly Entry[] = []): [string, string[]][] {
  const forecast = weekWeather(weather, now)
  return weekAgenda(calendar, now).days.map(({ iso }) => [iso, forecast.get(iso) ?? []])
}

function shown(weather: readonly Entry[], now: number): Record<string, string[]> {
  return Object.fromEntries(headings(weather, now).filter(([, lines]) => lines.length > 0))
}

test('one source puts its reported values under the matching date and nowhere else', () => {
  const weather = [
    source('w', [
      day('2031-03-10'),
      day('2031-03-12', { condition: 'sunny', high: 70.4, low: null, precipitation: 0 }),
      day('2031-03-13', { condition: '', precipitation: null }),
    ]),
  ]
  assert.deepEqual(headings(weather, NOON), [
    ['2031-03-10', ['Rainy, high 64°, low 47°, 40% chance of precipitation']],
    ['2031-03-11', []],
    ['2031-03-12', ['Sunny, high 70°, 0% chance of precipitation']],
    ['2031-03-13', ['High 64°, low 47°']],
    ['2031-03-14', []],
    ['2031-03-15', []],
    ['2031-03-16', []],
  ])
  // The day and date stay in the heading, and no source is named when there is only one.
  assert.doesNotMatch(JSON.stringify(headings(weather, NOON).map(([, lines]) => lines)), /Today|Mar|Test outdoors/)
})

test('no forecast means no line on any day', () => {
  const none: Entry[][] = [
    [],
    [source('w')],
    [source('w', [])],
    [admitted(source('w', 'sunny'))],
    [admitted(source('w', [null, 'sunny', { condition: 'sunny' }, day('2031-02-30'), day('03/11/2031')]))],
    // A reading that is not a weather entry is not a forecast source.
    [source('s', [day('2031-03-10')], { kind: 'sensor' })],
    // Only days already over.
    [source('w', [day('2031-03-08'), day('2031-03-09')])],
  ]
  for (const weather of none) {
    assert.equal(weekWeather(weather, NOON).size, 0)
    assert.deepEqual(shown(weather, NOON), {})
  }
  // A day the source lists without a value says so, and gains no condition or number.
  const bare = [source('w', [day('2031-03-11', { condition: '', high: null, low: null, precipitation: null })])]
  assert.deepEqual(shown(bare, NOON), { '2031-03-11': ['No forecast values reported'] })
})

test('days outside the seven are never shown and never moved onto another day', () => {
  // Every other day: the source's seven rows run past the agenda week.
  const sparse = ['2031-03-11', '2031-03-13', '2031-03-15', '2031-03-17', '2031-03-19', '2031-03-21', '2031-03-23']
  const weather = [source('w', sparse.map((date, index) => day(date, { high: 50 + index })))]
  assert.deepEqual(shown(weather, NOON), {
    '2031-03-11': ['Rainy, high 50°, low 47°, 40% chance of precipitation'],
    '2031-03-13': ['Rainy, high 51°, low 47°, 40% chance of precipitation'],
    '2031-03-15': ['Rainy, high 52°, low 47°, 40% chance of precipitation'],
  })
  const far = [source('w', [day('2031-03-17'), day('2031-04-10'), day('2032-03-10')])]
  assert.deepEqual(shown(far, NOON), {})
})

test('the week rolls over at New York midnight, across a month and a year', () => {
  const dates = ['2031-12-28', '2031-12-29', '2031-12-30', '2031-12-31', '2032-01-01', '2032-01-02', '2032-01-03', '2032-01-04']
  const weather = [source('w', dates.map((date, index) => day(date, { high: 30 + index })))]
  const high = (now: number) => headings(weather, now).map(([iso, lines]) => [iso, lines[0]?.match(/high \d+°/)?.[0] ?? null])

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
    const weather = [source('w', dates.map((date, index) => day(date, { high: 40 + index })))]
    assert.deepEqual(
      headings(weather, Date.parse(now)).map(([iso, lines]) => [iso, lines[0]?.match(/high \d+°/)?.[0]]),
      dates.map((date, index) => [date, `high ${40 + index}°`]),
    )
  }
})

test('several sources each keep their own named line and are never merged', () => {
  const weather = [
    source('a', [day('2031-03-10'), day('2031-03-11', { condition: 'sunny', high: 70 })], { label: 'Test roof' }),
    source('none', undefined, { label: 'Test silent' }),
    source('b', [day('2031-03-10', { condition: 'snowy', high: 31, low: 20, precipitation: 90 })], { label: 'Test airport' }),
  ]
  const forecast = weekWeather(weather, NOON)
  assert.deepEqual(forecast.get('2031-03-10'), [
    'Test roof: Rainy, high 64°, low 47°, 40% chance of precipitation',
    'Test airport: Snowy, high 31°, low 20°, 90% chance of precipitation',
  ])
  // A date only one of them reported still says which one.
  assert.deepEqual(forecast.get('2031-03-11'), ['Test roof: Sunny, high 70°, low 47°, 40% chance of precipitation'])
  // A source with no forecast adds no line, and does not make a lone forecast need a name.
  assert.deepEqual(shown([weather[0], weather[1]], NOON)['2031-03-11'], ['Sunny, high 70°, low 47°, 40% chance of precipitation'])
})

test('sources that share a label are numbered in the order they came', () => {
  const weather = [
    source('a', [day('2031-03-10', { high: 60 })]),
    source('b', [day('2031-03-10', { high: 61 }), day('2031-03-11', { condition: '', high: null, low: null, precipitation: null })]),
    source('c', [day('2031-03-10', { high: 62 })], { label: 'Test airport' }),
  ]
  assert.deepEqual(shown(weather, NOON), {
    '2031-03-10': [
      'Test outdoors (1): Rainy, high 60°, low 47°, 40% chance of precipitation',
      'Test outdoors (2): Rainy, high 61°, low 47°, 40% chance of precipitation',
      'Test airport: Rainy, high 62°, low 47°, 40% chance of precipitation',
    ],
    '2031-03-11': ['Test outdoors (2): no forecast values reported'],
  })
  // Even with the same values, no two lines of a date read the same.
  const twins = [source('a', [day('2031-03-10')]), source('b', [day('2031-03-10')])]
  const lines = weekWeather(twins, NOON).get('2031-03-10') ?? []
  assert.deepEqual(lines.map((line) => line.slice(0, 18)), ['Test outdoors (1):', 'Test outdoors (2):'])
  assert.equal(new Set(lines).size, 2)
  const named = source('c', [day('2031-03-10')], { label: 'Test outdoors (1)' })
  const triple = weekWeather([...twins, named], NOON).get('2031-03-10')
  assert.equal(new Set(triple).size, 3)
})

test('a source with a repeated date or a strange value adds no line at all', () => {
  const good = [day('2031-03-10', { condition: 'sunny' }), day('2031-03-11', { high: -0.4, low: -12.6 })]
  assert.deepEqual(shown([admitted(source('w', good))], NOON), {
    '2031-03-10': ['Sunny, high 64°, low 47°, 40% chance of precipitation'],
    '2031-03-11': ['Rainy, high 0°, low -13°, 40% chance of precipitation'],
  })
  for (const bad of [
    day('2031-03-11', { condition: 'snowy' }),
    day('2031-03-12', { condition: '<b>' }),
    { ...day('2031-03-12'), high: '70' },
    day('2031-03-12', { low: Number.NaN }),
    day('2031-03-12', { precipitation: 140 }),
  ]) assert.deepEqual(shown([admitted(source('w', [...good, bad]))], NOON), {}, JSON.stringify(bad))
})

test('the calendar week is the same with or without weather, and nothing handed in is changed', () => {
  const forecast = Object.freeze([Object.freeze(day('2031-03-12')), Object.freeze(day('2031-03-10'))])
  const weather = Object.freeze([Object.freeze(source('w', forecast))])
  const before = JSON.stringify(weekAgenda([event], NOON))
  assert.deepEqual(headings(weather, NOON, [event]).filter(([, lines]) => lines.length > 0).map(([iso]) => iso), ['2031-03-10', '2031-03-12'])
  assert.equal(JSON.stringify(weekAgenda([event], NOON)), before)
  assert.deepEqual(forecast.map(({ date }) => date), ['2031-03-12', '2031-03-10'])
  // Asked twice, the answer is the same and the first answer is not added to.
  const first = weekWeather(weather, NOON)
  assert.deepEqual(weekWeather(weather, NOON), first)
  assert.equal(first.get('2031-03-10')?.length, 1)
})

test('with no usable clock every line still sits under its own date', () => {
  const lines = weekWeather([source('w', [day('2031-03-09'), day('2031-03-10')])], Number.NaN)
  assert.deepEqual([...lines.keys()], ['2031-03-09', '2031-03-10'])
  assert.deepEqual(lines.get('2031-03-09'), ['Rainy, high 64°, low 47°, 40% chance of precipitation'])
})
