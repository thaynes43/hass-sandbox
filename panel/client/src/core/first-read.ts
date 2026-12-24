import type { ReadOnlySessionState, SessionState } from './session.ts'
import { quiet } from './opening.ts'
import type { Readable } from './store.ts'

/**
 * What a sheet says in place of keys that wait for their first answer: that it waits, once that takes long
 * (core/opening.ts), that it asks again for a person, that it failed, or that this display does not get them.
 */
export type Waiting = '' | 'again' | 'lost' | 'no'

/** The gateway's answers to a display that may not, and for a card it does not have. */
const NO: readonly unknown[] = [403, 404, 422]

/**
 * Asks until an answer comes. One read that fails must not take a sheet's keys away until the sheet is
 * opened again. Only for reads: a change is never repeated.
 *
 * It asks again after about 2, 4, 8 and 16 seconds, and then every half minute.
 *
 * `read` fails with an Error. Its `cause` is the status of the gateway's answer, if there was one.
 * `back`: the connection has just returned, or something else, so nobody has touched anything and the read can wait a moment.
 * `had`: an earlier session had its answer. A clear no ends the asking, but not then: the sheet still holds what it got,
 * and maybe a draft, so that is said and asked again like any other failure.
 */
export function firstRead(read: () => Promise<unknown>, tell: (waiting: Waiting) => void, back = false, had = false) {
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
    const error = await read().then(() => null, (cause: Error) => cause)
    busy = false
    if (error && (had || !NO.includes(error.cause))) {
      say('lost')
      later(wait)
      wait = Math.min(wait * 2 + 1000, 29_000)
    } else {
      say(error ? 'no' : '')
      done = true
    }
  }
  if (back) {
    quiet()
    later(0)
  } else void ask()

  return {
    /** For a person who does not want to wait. It says at once that it is asking. */
    again(): void {
      if (busy) return
      say('again')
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
  /** The first read was answered, in this session or in one before it. A display that only looks forgets that. */
  had?: boolean
  /** The session has ended, or the sheet is closed. Read it together with the state of the link, which tells of it. */
  over?: true
}

/**
 * An answer, for as long as its session is there. After that nothing comes any more, neither the answer nor a failure,
 * and what waited for it ends there: a session that is over is refused everything. The first read of the next one
 * tells what became of a change.
 */
export async function within<T>(keys: Keys | undefined, answer: Promise<T>): Promise<T> {
  try {
    return await answer
  } finally {
    if (!keys || keys.over) await new Promise(() => {})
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
      let opening = true
      const stop = link.subscribe(state => {
        const last = keys
        const { epoch } = state
        const gone = state.phase !== 'live' || !state.available || state.stale || state.denied || epoch === null
          || state.viewId !== 'home' || state.requestedViewId !== 'home'
        if (!gone) {
          if (!('grants' in state && state.grants?.length && (!card || state.cards?.includes(card)))) keys = undefined
          else if (keys?.epoch !== epoch || keys.over) keys = { epoch, back: !opening, had: keys?.had }
        }
        if (last && (gone || keys !== last)) last.over = true
        if (opening || keys !== last) run(keys)
      })
      opening = false
      return () => {
        if (keys) keys.over = true
        stop()
      }
    },
  }
}
