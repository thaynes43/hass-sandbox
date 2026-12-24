import { firstRead, type FirstRead, type Waiting } from './first-read.ts'
import { writable, type Readable } from './store.ts'

/**
 * The buttons of the Health sheet: check again, mute or unmute a check's paging and
 * clear the alert history. Each is sent once and never again by itself. What the
 * board shows is always the controller's own report, never the answer to a tap.
 */
export type HealthIntent =
  | { op: 'recheck' | 'clear' }
  | { op: 'mute'; checker: string; days: 0 | 1 | 7 }
  | { op: 'unmute' | 'cancel'; checker: string }
  /** `last` is the attempt the screen shows, so the gateway can refuse a copy of this tap. */
  | { op: 'repair'; checker: string; last: string | null }
  /** `asked`: it can start a repair at the next check, so it needs a second tap. */
  | { op: 'auto'; checker: string; on: boolean; delay: number; asked: boolean }

export interface HealthActionsView {
  /** False on a display that cannot act, and until the gateway has said so for the connection there is. */
  ready: boolean
  /** Why it is not ready yet. */
  waiting: Waiting
  /** The tap on its way, until the gateway answers. */
  sending: HealthIntent | null
  /** What each repair would do, by check, on a display that may repair. */
  repairs: Readonly<Record<string, string>>
  /** The tap that the same one again sends. It lapses after four seconds, or after twelve where there is more to read. */
  armed: HealthIntent | null
  /** What came of the last tap, if not what was asked. It goes after eight seconds. */
  note: string
  /** When the round of checks asked for here began, in the home's wall time. */
  asked: string
}

export interface HealthActions {
  readonly view: Readable<HealthActionsView>
  press(intent: HealthIntent): Promise<void>
  /** Asks the gateway once more whether this display may act. */
  again(): void
  /** Another page of the sheet opens. A question and a note belong to the page they were on. */
  leave(): void
  destroy(): void
}

const NOTES: Readonly<Record<string, string>> = {
  rejected: 'Not accepted',
  unavailable: 'Not available now. Try again in a moment.',
  conflict: 'Already changed. See the list.',
  busy: 'An earlier request is still open. Try again in a minute.',
}
const UNCONFIRMED = 'Not confirmed. See the list.'
const TOO_LATE = 'Too late, the repair has started.'
/** A Cancel puts a repair off. Without this the next countdown looks as if the tap did nothing. */
const PUT_OFF = 'Cancelled. The next failed check starts a new countdown.'

/** The second tap of an accidental double tap is no answer to a question nobody has read yet. */
const READ_MS = 500

/** A second tap answers for the same check and the same setting only. An attempt since then changes no question. */
const same = (held: HealthIntent, intent: HealthIntent) =>
  JSON.stringify({ ...held, last: null }) === JSON.stringify({ ...intent, last: null })

export function createHealthActions({ link, current, request, now = Date.now }: {
  /** Tells of every change of the connection. */
  link: Readable<unknown>
  /** The epoch of the connection, as long as this display may act on it. */
  current: () => number | undefined
  request: (epoch: number, body: HealthIntent | { op: 'read' }) => Promise<unknown>
  now?: () => number
}): HealthActions {
  let state: HealthActionsView = { ready: false, waiting: '', sending: null, repairs: {}, armed: null, note: '', asked: '' }
  let epoch: number | undefined
  let first: FirstRead | undefined
  let opening = true
  let armedAt = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  let done = false
  const store = writable(state)
  const set = (next: Partial<HealthActionsView>) => {
    if (!done) store.set(state = { ...state, ...next })
  }
  // A question and a note are never there together, so one timer ends either.
  const disarm = () => clearTimeout(timer)
  const tell = (note: string) => {
    set({ sending: null, note })
    timer = setTimeout(() => set({ note: '' }), 8000)
  }

  // The gateway says whether this display may act. Until it has, the sheet only shows readings.
  // The readings are live, so a new connection needs no new sheet, only the gateway's word for it. A tap
  // from before is never sent on it.
  const read = (at: number) => request(at, { op: 'read' }).then((reply) => {
    const { actions, repairs } = (reply ?? {}) as { actions?: unknown; repairs?: Record<string, string> }
    if (epoch === at) set({ ready: current() === at && Array.isArray(actions), repairs: repairs ?? {} })
  })
  const stop = link.subscribe(() => {
    const at = current()
    if (at === undefined || at === epoch) return
    epoch = at
    if (state.armed) disarm()
    first?.close()
    set({ ready: false, waiting: '', repairs: {}, armed: null })
    first = firstRead(() => read(at), (waiting) => set({ waiting }), !opening)
  })
  opening = false

  return {
    view: store,
    async press(intent) {
      if (epoch === undefined || !state.ready || state.sending) return
      const held = state.armed
      const asks = intent.op === 'clear' || intent.op === 'repair' || (intent.op === 'auto' && intent.asked)
      const again = asks && held !== null && same(held, intent)
      if (again && now() - armedAt < READ_MS) return
      disarm()
      if (current() !== epoch) {
        set({ armed: null })
        return tell(NOTES.unavailable)
      }
      if (asks) {
        if (!again) {
          armedAt = now()
          const lapse = () => set({ armed: null })
          timer = intent.op === 'auto' ? setTimeout(lapse, 12_000) : setTimeout(lapse, 4000)
          return set({ armed: intent, note: '' })
        }
        // The answer belongs to the state the question was asked in.
        intent = held
      }
      set({ sending: intent, armed: null, note: '' })
      try {
        const reply = await request(epoch, intent) as { confirmed?: unknown; asked?: unknown; started?: unknown } | null
        if (reply?.started === true) return tell(TOO_LATE)
        if (reply?.confirmed !== true) throw new Error()
        if (intent.op === 'cancel') return tell(PUT_OFF)
        set({ sending: null, asked: intent.op === 'recheck' && typeof reply.asked === 'string' ? reply.asked : state.asked })
      } catch (error) {
        tell(NOTES[error instanceof Error ? error.message : ''] ?? UNCONFIRMED)
      }
    },
    again: () => first?.again(),
    leave() {
      disarm()
      set({ armed: null, note: '' })
    },
    destroy() {
      stop()
      first?.close()
      disarm()
      done = true
    },
  }
}
