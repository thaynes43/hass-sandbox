import { isModel } from './protocol.ts'
import type { Entry } from './view-model.ts'

/** What a thermostat offers and reports. The words and the scale come finished from the gateway's `climate_facts`. */
export type End = 'temperature' | 'low' | 'high'
export type Degrees = Partial<Record<End, number>>
export type Choice = 'mode' | 'preset' | 'fan'
export interface Scale { min: number; max: number; step: number }
export interface Keys { op: Choice; name: string; now: string | null; all: [value: string, label: string][] }
interface Details { keys: Keys[]; target?: Scale & { one: boolean; two: boolean }; rows: [name: string, value: string][] }

export function offers(entry: Entry): Details {
  const { keys = [], target, rows = [] } = (isModel(entry.raw?.details) ? entry.raw.details : {}) as Partial<Details>
  return { keys: keys.map(group => group.op === 'mode' ? { ...group, now: entry.state } : group), target, rows }
}

/** The target it reports: one number in Heat and Cool, two where it does both, else none. */
export function reported({ state, attributes: a }: Entry): Degrees {
  const { temperature, target_temp_low: low, target_temp_high: high } = a
  if (state === 'heat' || state === 'cool') return typeof temperature === 'number' ? { temperature } : {}
  return (state === 'heat_cool' || state === 'auto') && typeof low === 'number' && typeof high === 'number' && low < high ? { low, high } : {}
}

/** The scale of the target it has now, where it can be set. */
export function scale(entry: Entry): Scale | undefined {
  const { target } = offers(entry)
  return target?.['temperature' in reported(entry) ? 'one' : 'two'] ? target : undefined
}

/** Heat and cool stay this far apart, as the gateway asks. */
const GAP = 2
/** The nearest value that this end can take beside the other one. */
export function fit({ min, max, step }: Scale, { low, high }: Degrees, end: End, value: number): number {
  if (end === 'low') max = Math.min(max, high! - GAP)
  if (end === 'high') min = Math.max(min, low! + GAP)
  // An end between two marks of the grid stops the other at the last mark that is far enough.
  return Math.max(Math.ceil(min / step) * step, Math.min(Math.floor(max / step) * step, Math.round(value / step) * step))
}
/** Where one key press leads. A value between two marks, such as 67.2, goes to the next mark on that side. */
export function step(limits: Scale, target: Degrees, end: End, by: 1 | -1): number | undefined {
  const from = target[end]!
  const marks = from / limits.step
  const to = fit(limits, target, end, (by > 0 ? Math.floor(marks) + 1 : Math.ceil(marks) - 1) * limits.step)
  return (to - from) * by > 0 ? to : undefined
}
