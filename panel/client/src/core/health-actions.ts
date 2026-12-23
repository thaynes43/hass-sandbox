import { writable, type Readable } from './store.ts'

/**
 * The buttons of the Health sheet: check again, mute or unmute a check's paging and
 * clear the alert history. Each is sent once and never again by itself. What the
 * board shows is always the controller's own report, never the answer to a tap.
 */
export type HealthIntent =
  | { op: 'recheck' | 'clear' }
  | { op: 'mute'; checker: string; days: 0 | 1 | 7 }
  | { op: 'unmute'; checker: string }

export interface HealthActionsView {
  /** False on a display that cannot act and after the connection the sheet opened on is gone. */
  ready: boolean
  /** The tap on its way, until the gateway answers. */
  sending: HealthIntent | null
  /** The next Clear tap is sent. It lapses after four seconds. */
  armed: boolean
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

export function createHealthActions({ epoch, current, request }: {
  /** The epoch of the sheet, taken once when it opened. */
  epoch: number | undefined
  current: () => number | undefined
  request: (epoch: number, body: HealthIntent | { op: 'read' }) => Promise<unknown>
}): HealthActions {
  let state: HealthActionsView = { ready: false, sending: null, armed: false, note: '', asked: '' }
  let timer: ReturnType<typeof setTimeout> | undefined
  let done = false
  const store = writable(state)
  const set = (next: Partial<HealthActionsView>) => {
    if (!done) store.set(state = { ...state, ...next })
  }
  const disarm = () => clearTimeout(timer)

  // The gateway says whether this display may act. Without an answer the sheet only shows readings.
  if (epoch !== undefined) {
    void request(epoch, { op: 'read' }).then(
      (reply) => set({ ready: current() === epoch && Array.isArray((reply as { actions?: unknown } | null)?.actions) }), () => {})
  }

  return {
    view: store,
    async press(intent) {
      if (epoch === undefined || !state.ready || state.sending) return
      disarm()
      if (current() !== epoch) return set({ ready: false, armed: false, note: NOTES.unavailable })
      if (intent.op === 'clear' && !state.armed) {
        timer = setTimeout(() => set({ armed: false }), 4000)
        return set({ armed: true, note: '' })
      }
      set({ sending: intent, armed: false, note: '' })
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
