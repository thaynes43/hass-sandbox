import { turns } from '../core/device-grants.ts'
import type { Entry } from '../core/view-model.ts'

/** A press that waits for its Confirm: the operation, the reading it was asked on and when it lapses. */
export interface Question { item: Entry; op: string; epoch: number | null; until: number; invoke: () => void }

/**
 * Whether the question still stands. It is about one reading, and a newer one takes it back. A door on its way
 * reports every half second, though, and Stop means wherever it is by then: that question stands for as long as
 * the same door still offers Stop. The way back stands for as long as the door moves the way it did when asked.
 * Grants come with a snapshot, so one epoch is one link and one permission.
 */
export function stands(asked: Question, entry: Entry, op: string | undefined, epoch: number | null): boolean {
  return asked.op === op && (asked.item === entry || (asked.item.key === entry.key && asked.epoch === epoch &&
    (op === 'stop_door' || (turns(entry, op) && entry.state === asked.item.state))))
}
