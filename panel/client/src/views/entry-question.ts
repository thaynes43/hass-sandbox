import { turns } from '../core/device-grants.ts'
import type { Entry } from '../core/view-model.ts'

/** A press that waits for its Confirm: the operation, the reading it was asked on and when it lapses. */
export interface Question { item: Entry; op: string; epoch: number | null; until: number; invoke: () => boolean }

/**
 * Whether the question still stands. It is about one reading, and a newer one takes it back. A door on its way
 * reports every half second, though, and Stop means wherever it is by then: that question stands for as long as
 * the same door still offers Stop. The way back stands for as long as the door moves the way it did when asked.
 * Grants come with a snapshot, so one epoch is one link and one permission.
 */
export function stands(asked: Question, entry: Entry, op: string | undefined, epoch: number | null): boolean {
  return asked.op === op && asked.epoch === epoch && (asked.item === entry || moves(asked, entry, epoch))
}

/**
 * Sends what was asked, and says whether it left. On a door on its way that is `fresh`, the handle on its newest
 * reading: the one from the first tap ended with the next report, or with the command that set the door moving.
 */
export function send(asked: Question, entry: Entry, epoch: number | null, fresh?: () => boolean): boolean {
  return !!(moves(asked, entry, epoch) ? fresh : asked.invoke)?.()
}

/** Whether the question is about a door on its way, wherever it is by then. */
function moves({ item, op, epoch: link }: Question, entry: Entry, epoch: number | null): boolean {
  return item.key === entry.key && link === epoch && (op === 'stop_door' || (turns(entry, op) && entry.state === item.state))
}
