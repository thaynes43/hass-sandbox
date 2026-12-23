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
  | { op: 'auto'; checker: string; on: boolean; delay: number }

export interface HealthActionsView {
  /** False on a display that cannot act and after the connection the sheet opened on is gone. */
  ready: boolean
  /** The tap on its way, until the gateway answers. */
  sending: HealthIntent | null
  /** What each repair would do, by check, on a display that may repair. */
  repairs: Readonly<Record<string, string>>
  /** The Clear or Repair tap that the next one sends. It lapses after four seconds. */
  armed: HealthIntent | null
  note: string
  /** When the round of checks asked for here began, in the home's wall time. */
  asked: string
}

export interface HealthActions {
  readonly view: Readable<HealthActionsView>
  press(intent: HealthIntent): Promise<void>
  destroy(): void
}

const NOTES: Readonly<Record<string, string>> = {
  rejected: 'Not accepted',
  unavailable: 'Not available now. Close Health and open it again.',
  conflict: 'Already changed. See the list.',
  busy: 'Another display is busy with this. Try again.',
}
const UNCONFIRMED = 'Not confirmed. See the list.'

/** The second tap of an accidental double tap is no answer to a question nobody has read yet. */
const READ_MS = 500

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
  const disarm = () => clearTimeout(timer)

  // The gateway says whether this display may act. Without an answer the sheet only shows readings.
  if (epoch !== undefined) {
    void request(epoch, { op: 'read' }).then((reply) => {
      const { actions, repairs } = (reply ?? {}) as { actions?: unknown; repairs?: Record<string, string> }
      set({ ready: current() === epoch && Array.isArray(actions), repairs: repairs ?? {} })
    }, () => {})
  }

  return {
    view: store,
    async press(intent) {
      if (epoch === undefined || !state.ready || state.sending) return
      const held = state.armed
      const again = held?.op === intent.op && (held.op !== 'repair' || intent.op !== 'repair' || held.checker === intent.checker)
      if (again && now() - armedAt < READ_MS) return
      disarm()
      if (current() !== epoch) return set({ ready: false, armed: null, note: NOTES.unavailable })
      if (intent.op === 'clear' || intent.op === 'repair') {
        if (!again) {
          armedAt = now()
          timer = setTimeout(() => set({ armed: null }), 4000)
          return set({ armed: intent, note: '' })
        }
        // The answer belongs to the state the question was asked in.
        intent = held
      }
      set({ sending: intent, armed: null, note: '' })
      try {
        const reply = await request(epoch, intent) as { confirmed?: unknown; asked?: unknown } | null
        if (reply?.confirmed !== true) throw new Error()
        set({ sending: null, asked: intent.op === 'recheck' && typeof reply.asked === 'string' ? reply.asked : state.asked })
      } catch (error) {
        set({ sending: null, note: NOTES[error instanceof Error ? error.message : ''] ?? UNCONFIRMED })
      }
    },
    destroy() {
      disarm()
      done = true
    },
  }
}
