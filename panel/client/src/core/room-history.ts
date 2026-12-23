import { isModel } from './protocol.ts'
import type { Entry } from './view-model.ts'

/** Means of equal steps, oldest first. A step without a reading is null. */
export interface History { start: number; step: number; values: readonly (number | null)[] }

const POINTS = { 3: 36, 24: 72 } as const
export type Hours = keyof typeof POINTS
const unit = (entry: Entry) => typeof entry.attributes.unit_of_measurement === 'string' ? entry.attributes.unit_of_measurement : ''

/** Only a sensor that reports a number has a line to draw. */
export const measured = (entry: Entry) => entry.kind === 'sensor' && unit(entry) !== ''
/** The original room draws a graph for each power reading. */
export const graphed = (entry: Entry) => measured(entry) && /^k?W$/.test(unit(entry))

export function readHistory(value: unknown, hours: Hours): History | null {
  if (!isModel(value)) return null
  const { start, step, values } = value
  return Number.isInteger(start) && step === hours * 3600 / POINTS[hours] && Array.isArray(values) && values.length === POINTS[hours]
    && values.every(point => point === null || Number.isFinite(point)) && values.some(point => point !== null)
    ? { start: start as number, step, values } : null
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

/** One path in a 300 by 100 box. Each gap starts a new run and a lone reading is a dot. */
export function trace({ values }: History, fromZero: boolean) {
  const seen = values.filter(point => point !== null)
  const low = Math.min(...seen)
  const high = Math.max(...seen)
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
  return { line, area, low, high }
}

/** Number and unit as the readings beside the graph show them. */
export function amount(value: number, entry: Entry): string {
  const text = value.toLocaleString('en-US', { maximumFractionDigits: Math.abs(value) < 100 ? 1 : 0 })
  return text + (/^[°%]/.test(unit(entry)) ? '' : ' ') + unit(entry)
}
