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
  /** False on a display that cannot act and after the connection the sheet opened on is gone. */
  ready: boolean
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
  /** Another page of the sheet opens. A question and a note belong to the page they were on. */
  leave(): void
  destroy(): void
}

const NOTES: Readonly<Record<string, string>> = {
  rejected: 'Not accepted',
  unavailable: 'Not available now. Close Health and open it again.',
  conflict: 'Already changed. See the list.',
  busy: 'Another display is busy with this. Try again.',
}
const UNCONFIRMED = 'Not confirmed. See the list.'
const TOO_LATE = 'Too late, the repair has started.'

/** The second tap of an accidental double tap is no answer to a question nobody has read yet. */
const READ_MS = 500

/** A second tap answers for the same check and the same setting only. An attempt since then changes no question. */
const same = (held: HealthIntent, intent: HealthIntent) =>
  JSON.stringify({ ...held, last: null }) === JSON.stringify({ ...intent, last: null })

export function createHealthActions({ epoch, current, request, now = Date.now }: {
  /** The epoch of the sheet, taken once when it opened. */
  epoch: number | undefined
  current: () => number | undefined
  request: (epoch: number, body: HealthIntent | { op: 'read' }) => Promise<unknown>
  now?: () => number
}): HealthActions {
  let state: HealthActionsView = { ready: false, sending: null, repairs: {}, armed: null, note: '', asked: '' }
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

  // The gateway says whether this display may act. Without an answer the sheet only shows readings.
  // One that was only busy is asked once more. Without that the sheet would stay without its buttons.
  if (epoch !== undefined) {
    const read = () => request(epoch, { op: 'read' }).then((reply) => {
      const { actions, repairs } = (reply ?? {}) as { actions?: unknown; repairs?: Record<string, string> }
      set({ ready: current() === epoch && Array.isArray(actions), repairs: repairs ?? {} })
    })
    void read().catch((error) => {
      if (error?.message === 'busy') setTimeout(() => done || void read().catch(() => {}), 2000)
    })
  }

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
        set({ ready: false, armed: null })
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
        set({ sending: null, asked: intent.op === 'recheck' && typeof reply.asked === 'string' ? reply.asked : state.asked })
      } catch (error) {
        tell(NOTES[error instanceof Error ? error.message : ''] ?? UNCONFIRMED)
      }
    },
    leave() {
      disarm()
      set({ armed: null, note: '' })
    },
    destroy() {
      disarm()
      done = true
    },
  }
}
