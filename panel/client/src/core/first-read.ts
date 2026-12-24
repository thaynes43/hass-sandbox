import type { ReadOnlySessionState, SessionState } from './session.ts'
import type { Readable } from './store.ts'

/**
 * What a sheet says in place of keys that wait for their first answer: nothing yet, that it takes long,
 * that it failed and is asked again, or that this display does not get them.
 */
export type Waiting = '' | 'late' | 'lost' | 'no'

/** The gateway's answers to a display that may not, and for a card it does not have. Asking again changes neither. */
const NO: readonly unknown[] = [403, 404, 422]

/**
 * Asks until an answer comes. One read that fails must not take a sheet's keys away until the sheet is
 * opened again. Only for reads: a change is never repeated.
 *
 * It asks again after about 2, 4, 8 and 16 seconds, and then every half minute.
 *
 * `read` fails with an Error. Its `cause` is the status of the gateway's answer, if there was one.
 * `back`: the connection has just returned, so nobody has touched anything and the read can wait a moment.
 */
export function firstRead(read: () => Promise<unknown>, tell: (waiting: Waiting) => void, back = false) {
  let waiting: Waiting = ''
  let busy = false
  let done = false
  let wait = 1000
  let timer: ReturnType<typeof setTimeout> | undefined
  const say = (next: Waiting) => {
    if (!done && next !== waiting) tell(waiting = next)
  }
  /** After an outage every display comes back in the same moment, so a random second keeps them apart. */
  function later(ms: number): void {
    if (!done) timer = setTimeout(ask, 1000 + ms + Math.random() * 1000)
  }

  async function ask(): Promise<void> {
    if (busy || done) return
    busy = true
    clearTimeout(timer)
    // Once a failure is on the sheet it stays there until an answer comes, so the words do not flicker.
    const late = waiting ? undefined : setTimeout(() => say('late'), 2000)
    const error = await read().then(() => null, (cause: Error) => cause)
    clearTimeout(late)
    busy = false
    if (error && !NO.includes(error.cause)) {
      say('lost')
      later(wait)
      wait = Math.min(wait * 2 + 1000, 29_000)
    } else {
      say(error ? 'no' : '')
      done = true
    }
  }
  if (back) later(0)
  else void ask()

  return {
    /** For a person who does not want to wait. It says at once that it is asking. */
    again(): void {
      if (busy) return
      say('late')
      void ask()
    },
    /** Says nothing more and asks nothing more, also when an answer is still on its way. */
    close(): void {
      done = true
      clearTimeout(timer)
    },
  }
}
export type FirstRead = ReturnType<typeof firstRead>

/** What a sheet's keys act with. Each session gets one of its own, so compare the object and not the number. */
export interface Keys {
  readonly epoch: number
  /** The sheet was open before this session. */
  readonly back: boolean
}

/** Whether the session of these keys is still there. The last keys stand while the connection is away. */
export const holds = (keys: Keys, state: ReadOnlySessionState): boolean =>
  state.epoch === keys.epoch && state.phase === 'live' && state.available && !state.stale

/**
 * An answer, for as long as its session is there: for as long as `session` tells the same. Without one, or in the next
 * one, nothing comes any more, neither the answer nor a failure, and what waited for it ends there. The first read of
 * the next session tells what became of a change.
 */
export async function within<T>(session: () => unknown, answer: Promise<T>): Promise<T> {
  const own = session()
  try {
    return await answer
  } finally {
    if (!own || session() !== own) await new Promise(() => {})
  }
}

/**
 * The session for the keys of an open sheet, or undefined on a display that only looks. Keys do not
 * outlive a session, and a new session brings new ones into the sheet: nothing asked or typed in one is sent
 * in the next. While the connection is away the last ones stand. They send nothing, because their epoch is
 * over. A restarted gateway counts from 1 again, so the same number after a gap is a new session too.
 *
 * It tells only of other keys, not of every message. Svelte takes an object from a store as a new one each time, so
 * a sheet would build its buttons anew with every reading of Home, and a question on them would be gone.
 *
 * A sheet that reads first learns there whether its card is installed. One without a read names the `card`.
 */
export function sheetKeys(link: Readable<ReadOnlySessionState | SessionState>, card?: string): Readable<Keys | undefined> {
  return {
    subscribe(run) {
      let keys: Keys | undefined
      let away = true
      let opening = true
      const stop = link.subscribe(state => {
        const last = keys
        const { epoch } = state
        if (state.phase !== 'live' || !state.available || state.stale || state.denied || epoch === null
          || state.viewId !== 'home' || state.requestedViewId !== 'home') away = true
        else {
          if (!('grants' in state && state.grants?.length && (!card || state.cards?.includes(card)))) keys = undefined
          else if (away || keys?.epoch !== epoch) keys = { epoch, back: !opening }
          away = false
        }
        if (opening || keys !== last) run(keys)
      })
      opening = false
      return stop
    },
  }
}
