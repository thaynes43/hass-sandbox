import { isModel } from './protocol.ts'
import { CONDITIONS, describe, words, type Entry, type Reading } from './view-model.ts'

type Points = readonly (number | null)[]
/** From this many seconds after the start the device said this word. Null is a time without a usable state. */
export type Run = readonly [at: number, word: string | null]

export interface History {
  /** Epoch seconds, like `changed`: when HA last changed the state. */
  start: number
  changed: number | null
  step: number
  /** Means of equal steps, oldest first. A step without a reading is null. Empty for a device without numbers. */
  values: Points
  /** A thermostat's targets, step by step. */
  aims: readonly Points[]
  /** Empty for a sensor that reports a number. */
  runs: readonly Run[]
}

const POINTS = { 3: 36, 24: 72 } as const
export type Hours = keyof typeof POINTS
export const DAY = 86_400
const unit = ({ kind, attributes: { unit_of_measurement: of } }: Entry) => /^(climate|weather)$/.test(kind) ? '°' : typeof of === 'string' ? of : ''

/** Only a sensor that reports a number has a line to draw. */
export const measured = (entry: Entry) => entry.kind === 'sensor' && unit(entry) !== ''
/** The original room draws a graph for each power reading. */
export const graphed = (entry: Entry) => measured(entry) && /^k?W$/.test(unit(entry))
/** HA keeps no history of these. */
export const followed = ({ kind }: Entry) => !/^(scene|button|calendar|camera|image)$/.test(kind)

export function readHistory(value: unknown, hours: Hours): History | null {
  if (!isModel(value)) return null
  const { start, changed, step, values = [], aims = [], runs = [] } = value
  const points = (list: unknown): list is Points => Array.isArray(list) && list.length === POINTS[hours]
    && list.every(point => point === null || Number.isFinite(point))
  let last = -1
  const ran = (run: unknown): run is Run => Array.isArray(run) && run[0] > last && Number.isFinite(last = run[0]) && (run[1] === null || typeof run[1] === 'string')
  if (!Number.isInteger(start) || !Array.isArray(values) || !Array.isArray(aims) || !Array.isArray(runs)
    || (values.length && (step !== hours * 3600 / POINTS[hours] || !points(values))) || !aims.every(points) || !runs.every(ran)
    || !(values.length || runs.length)) return null
  return { start: start as number, changed: Number.isFinite(changed) ? changed as number : null, step: Number(step), values, aims, runs }
}

export async function loadHistory(key: string, hours: Hours, epoch: number, signal: globalThis.AbortSignal): Promise<History | null> {
  try {
    const reply = await fetch(`./assets/room-history/${key}/${hours}`, {
      headers: { 'X-Panel-Epoch': String(epoch) }, mode: 'same-origin', redirect: 'error', cache: 'no-store', signal,
    })
    return reply.ok ? readHistory(await reply.json(), hours) : null
  } catch {
    return null
  }
}

/** One path in a 300 by 100 box. Each gap starts a new run and a lone reading is a dot. It needs one reading at least. */
export function trace({ values, aims }: Pick<History, 'values' | 'aims'>, fromZero: boolean) {
  const number = (point: number | null) => point !== null
  const seen = values.filter(number)
  const all = [...seen, ...aims.flat().filter(number)]
  const low = Math.min(...all)
  const high = Math.max(...all)
  // A steady reading stays a level line: a tenth of a degree must not fill the graph.
  const span = Math.max(high - low, Math.abs(high) * .03, 1)
  const floor = fromZero && low >= 0 ? 0 : (low + high - span) / 2
  const top = fromZero && low >= 0 ? Math.max(high, 1) : floor + span
  const width = 300 / (values.length - 1)
  const x = (index: number) => +(index * width).toFixed(1)
  const y = (value: number) => +(96 - (value - floor) / (top - floor) * 90).toFixed(1)
  let line = ''
  let area = ''
  for (let from = 0; from < values.length; from++) {
    if (values[from] === null) continue
    let to = from
    while (to + 1 < values.length && values[to + 1] !== null) to++
    const at = (index: number) => [x(index), y(Number(values[index]))]
    let run = `M${at(from)}`
    // Curves meet halfway between readings, so the line never passes a real high or low.
    for (let index = from + 1; index < to; index++) {
      const [px, py] = at(index)
      const [nx, ny] = at(index + 1)
      run += `Q${px},${py} ${+((px + nx) / 2).toFixed(1)},${+((py + ny) / 2).toFixed(1)}`
    }
    run += `L${at(to)}`
    line += run
    if (to > from) area += `${run}V100H${x(from)}Z`
    from = to
  }
  // A target stands until it is changed, so it moves in steps.
  const target = aims.map(aim => aim.map((value, index) => value === null ? ''
    : `${index && aim[index - 1] !== null ? 'V' : `M${x(index)},`}${y(value)}H${x(Math.min(index + 1, values.length - 1))}`).join('')).join('')
  return { line, area, target, low: Math.min(...seen), high: Math.max(...seen) }
}

/** False for a device that was out of reach all the time. */
export const drawable = ({ values }: History) => values.some(point => point !== null)

/** What a device said at some time, in the words and tone of its tile now. */
export function said(entry: Entry, word: string | null, now: number): Pick<Reading, 'value' | 'tone'> {
  // These two show a temperature on the tile. Their history is what they did.
  const own = entry.kind === 'weather' ? CONDITIONS.get(word ?? '') : null
  if (word !== null && (own || entry.kind === 'climate')) return { value: own ?? words(word), tone: /^(off|idle)$/.test(word) ? 'idle' : 'on' }
  const { value, tone } = describe({ ...entry, state: word, pending: undefined }, now)
  // A machine that has finished is at rest, whatever it calls that.
  return { value, tone: tone === 'on' && /^(power_off|end|ready|done|complete|initial)$/i.test(word ?? '') ? 'idle' : tone }
}

const count = (value: number, name: string) => `${value} ${name}${value === 1 ? '' : 's'}`

/** How long ago, as the original says it. */
export function ago(at: number, now: number): string {
  const minutes = Math.floor((now - at) / 60_000)
  if (minutes < 1) return 'just now'
  return (minutes < 60 ? count(minutes, 'minute') : minutes < 1440 ? count(Math.floor(minutes / 60), 'hour') : count(Math.floor(minutes / 1440), 'day')) + ' ago'
}

/** How long a state stood. */
export function lasted(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s`
  const minutes = Math.floor(seconds / 60)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`
}

/** The hours 12 and 6 on the wall clock between two moments, in percent of the way. */
export function hourMarks(start: number, end: number): { place: number; text: string }[] {
  const marks: { place: number; text: string }[] = []
  const at = new Date(start)
  at.setMinutes(0, 0, 0)
  while (at.setHours(at.getHours() + 1) < end) {
    const place = (at.getTime() - start) / (end - start) * 100
    // At the very edge the words would leave the picture.
    if (at.getHours() % 6 === 0 && place > 3 && place < 97) marks.push({ place, text: at.toLocaleTimeString('en-US', { hour: 'numeric' }) })
  }
  return marks
}

export interface Stretch { from: number; until: number; word: string | null }

/** Each run with its end. The last one is still going on. */
export const stretches = (runs: readonly Run[], end: number): Stretch[] =>
  runs.map(([from, word], index) => ({ from, until: Math.max(from, runs[index + 1]?.[0] ?? end), word }))

/**
 * How each word is drawn: `idle` for a rest, `na` for no state, `warm` and `cool` for a thermostat, and
 * for everything else a shade of its own, in the order they came.
 */
export function looks(entry: Entry, parts: readonly Stretch[], now: number): Map<string | null, { value: string; look: string; rest: boolean }> {
  let shade = 0
  return new Map([...new Set(parts.map(({ word }) => word))].map(word => {
    const { value, tone } = said(entry, word, now)
    const look = tone !== 'on' ? tone : /^(pre)?heating$/.test(word ?? '') ? 'warm' : word === 'cooling' ? 'cool' : `s${shade++ % 5}`
    return [word, { value, look, rest: tone !== 'on' }]
  }))
}

/** Such as "Motion 147 times, 31 min in all". Only where one word says it: a washer has many. */
export function summary(parts: readonly Stretch[], of: ReturnType<typeof looks>): string {
  const busy = parts.filter(({ word }) => !of.get(word)?.rest)
  if (!busy.length || busy.some(({ word }) => word !== busy[0].word) || busy.length === parts.length) return ''
  return `${of.get(busy[0].word)?.value} ${count(busy.length, 'time')}, ${lasted(busy.reduce((sum, { from, until }) => sum + until - from, 0))} in all`
}

/** Number and unit as the readings beside the graph show them. */
export function amount(value: number, entry: Entry): string {
  const text = value.toLocaleString('en-US', { maximumFractionDigits: Math.abs(value) < 100 ? 1 : 0 })
  return text + (/^[°%]/.test(unit(entry)) ? '' : ' ') + unit(entry)
}
