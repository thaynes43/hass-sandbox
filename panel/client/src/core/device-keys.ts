import type { DeviceControls } from './device-controls.ts'
import { isModel } from './protocol.ts'
import type { Entry } from './view-model.ts'

/** `more` is what few keys need: their arguments, a drawing, whether it is on, that it cannot be pressed, a second line, what the tile says meanwhile, and what to say when nothing came of it. */
export type Key = [value: string, label: string, more?: { with?: Record<string, number | boolean>; draw?: string; on?: boolean; off?: boolean; says?: string; tell?: string; miss?: string }]
/** With `op` the row is one choice, and `now` is where the device is. Without it each key is a command of its own. `fold` keeps a long row behind its name. */
export interface KeyRow { op?: string; name?: string; now?: string | null; tile?: boolean; fold?: boolean; all: Key[] }

const last = new Map<string, KeyRow[]>()
/** The rows of keys as the gateway words them. A device that does not answer keeps its last ones, so no key moves. */
export function keyRows({ key, raw, state }: Entry): KeyRow[] {
  const keys = isModel(raw?.details) && raw.details.keys
  if (Array.isArray(keys)) last.set(key, keys)
  else if (state && state !== 'unavailable') last.delete(key)
  return last.get(key) ?? []
}
/** Its tile has a second row for these. */
export const tall = (entry: Entry) => keyRows(entry).some(row => row.tile)

/**
 * What this display may press of them now. The gateway says what can be pressed, and refuses what is no longer
 * so. `picked` is the choice that was pressed last in each row that is one.
 */
export function deviceKeys(controls: DeviceControls | undefined, entry: Entry, picked: Record<string, string> = {}) {
  const asked: Record<string, string> = {}
  let note = ''
  const rows = keyRows(entry).flatMap(row => {
    const all = row.all.flatMap(([value, label, more]): Key[] => {
      const a = controls?.handle(entry, row.op ?? value, isModel(entry.raw?.details) && !more?.off)
      if (!a) return []
      if (a.pending) asked[row.op ?? value] = row.op ? picked[row.op] : value
      note ||= a.note
      return [[value, label, { ...more, off: !a.enabled }]]
    })
    return all.length ? [{ ...row, all }] : []
  })
  return {
    rows, asked, note,
    press({ op, now }: KeyRow, value: string, more: Key[2]) {
      if (!op || value !== now) controls?.handle(entry, op ?? value, true)?.submit(more?.with ?? {})
    },
  }
}
