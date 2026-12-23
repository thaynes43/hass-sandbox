import type { PanelSession } from '../../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline kitchen timer actions (OP1206): +1 min, a two-press cancel and stop
 * for each of three independent timers. Everything here is driven by an
 * injected session and made-up data. It is test code: nothing in `src/` imports it.
 */
export const TIMER_VIEW_ID = 'home'
/** A second Cancel press counts only when it lands strictly inside this window. */
export const CONFIRM_MS = 3000

export const SLOTS = [1, 2, 3] as const
export type Slot = (typeof SLOTS)[number]
export const VERBS = ['add', 'cancel', 'stop'] as const
export type Verb = (typeof VERBS)[number]
const VERB_LABELS: Readonly<Record<Verb, string>> = { add: '+1 min', cancel: 'Cancel', stop: 'Stop' }

const STATE_LABELS = { active: 'Running', paused: 'Paused', ringing: 'Done', idle: 'Idle' } as const
export type TimerState = keyof typeof STATE_LABELS
export interface TimerReading {
  state: TimerState
  episode: string
  seconds: number
}

export interface TimerButton {
  /** Also the button's `data-testid`. */
  id: string
  slot: Slot
  verb: Verb
  label: string
  actionId: string
}

/** Every button there is. Nothing else is ever sent, and each sends `{ episode }` only. */
export const BUTTONS: readonly TimerButton[] = SLOTS.flatMap((slot) =>
  VERBS.map((verb) => ({ id: `timer${slot}-${verb}`, slot, verb, label: VERB_LABELS[verb], actionId: `timer${slot}.${verb}` })),
)
export const buttonsOf = (slot: Slot): TimerButton[] => BUTTONS.filter((button) => button.slot === slot)

/** What the controls need from a session. `PanelSession` satisfies it as it is. */
export type TimerSession = Pick<PanelSession, 'state' | 'command'>

/**
 * One per slot. Only `ready`, `armed` and `fault` take a press.
 * - `denied`: this display was given none of the slot's actions, or the gateway refused the display.
 * - `missing`: the model has no valid entry for the slot, or home is not the view shown.
 * - `pending`: a command to the slot is in flight, acknowledged or not. It holds the whole slot.
 * - `stale`: the session cannot take a command now, so what is shown is only the last reading known.
 * - `armed`: Cancel was pressed once and a second press inside the window sends it.
 * - `fault`: the last command these controls sent for this timer ended without a confirmation.
 */
export type TimerStatus = 'denied' | 'missing' | 'pending' | 'stale' | 'armed' | 'fault' | 'ready'

export interface TimerView {
  status: TimerStatus
  /** The timer the model reports. Never what a command asked for. */
  reading: TimerReading | null
  /** Remaining time as the source last gave it. Nothing here counts it down. */
  remaining: string
  label: string
  note: string
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  /** The verb the status is about, while it is `pending` for a press made here, `armed` or `fault`. */
  action: Verb | null
  /** The verbs whose buttons take a press now. */
  enabled: readonly Verb[]
}
export type TimersView = Readonly<Record<Slot, TimerView>>

export interface TimerActions {
  readonly view: Readable<TimersView>
  /** Handles one press of the button with this ID. True only when the session took a command for it. */
  press(id: string): boolean
  destroy(): void
}

/** What is remembered about one slot between session states. */
interface Memory {
  /** The verb these controls sent the command in flight for, and the timer it was sent for. */
  sent: { verb: Verb; episode: string } | null
  /** How the last command sent here failed, and the timer that was about. */
  fault: { reason: FeedbackReason; verb: Verb; episode: string } | null
  /** The first Cancel press: the timer and epoch it was made on, when, and what ends it. */
  armed: { key: string; epoch: number; at: number; timer: ReturnType<typeof setTimeout> } | null
  /** The last feedback seen, so a later one is known to be new. */
  feedbackId: number | null
}

const FAULT_NOTES: Readonly<Record<FeedbackReason, string>> = {
  interrupted: 'Interrupted by Stop',
  rejected: 'Not accepted',
  error: 'Failed',
  timeout: 'No confirmation',
  disconnected: 'Connection lost',
  unavailable: 'Not confirmed',
}

const BLANK: TimerView = { status: 'missing', reading: null, remaining: '', label: 'Unavailable', note: '', reason: null, action: null, enabled: [] }
export const BLANK_VIEW: TimersView = { 1: BLANK, 2: BLANK, 3: BLANK }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The timer the authoritative model reports for a slot, or null. The optimistic `display` model is never read. */
export function readTimer(state: SessionState, slot: Slot): TimerReading | null {
  if (state.viewId !== TIMER_VIEW_ID || state.requestedViewId !== TIMER_VIEW_ID || state.denied) return null
  const key = `timer${slot}`
  const entry = isRecord(state.model) && Object.hasOwn(state.model, key) ? state.model[key] : null
  if (!isRecord(entry)) return null
  const { state: value, episode, seconds } = entry
  if (typeof value !== 'string' || !Object.hasOwn(STATE_LABELS, value)) return null
  // A timer that can be acted on must say which run of it this is.
  if (typeof episode !== 'string' || !/^[a-zA-Z0-9_-]{1,32}$/.test(episode)) return null
  if (typeof seconds !== 'number' || !Number.isInteger(seconds) || seconds < 0 || seconds > 43_200) return null
  return { state: value as TimerState, episode, seconds }
}

/** True only for an exact entry: no wildcard, prefix or other action grants one. */
export function isGranted(actionId: string, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(actionId)
}

/** `m:ss`, and `h:mm:ss` from an hour up. */
export function formatRemaining(seconds: number): string {
  const total = Math.floor(seconds)
  const pad = (value: number) => String(value).padStart(2, '0')
  const tail = `${pad(Math.floor(total / 60) % 60)}:${pad(total % 60)}`
  return total >= 3600 ? `${Math.floor(total / 3600)}:${tail}` : `${Math.floor(total / 60)}:${pad(total % 60)}`
}

/** Cancel requires the same state and episode. Feedback follows the episode through pauses. */
const keyOf = (reading: TimerReading | null): string => (reading ? JSON.stringify([reading.state, reading.episode]) : '')
const inView = (state: SessionState): boolean => state.requestedViewId === TIMER_VIEW_ID && state.viewId === TIMER_VIEW_ID
const canSend = (state: SessionState): boolean =>
  inView(state) && !state.denied && state.available && !state.stale && state.controlsEnabled && state.phase === 'live' && state.epoch !== null
const isPending = (state: SessionState, slot: Slot): boolean =>
  buttonsOf(slot).some((button) => state.pendingActions.includes(button.actionId))
const offered = (reading: TimerReading): readonly Verb[] =>
  reading.state === 'ringing' ? ['stop'] : reading.state === 'idle' ? [] : reading.seconds > 43_140 ? ['cancel'] : ['add', 'cancel']

function viewOf(state: SessionState, memory: Memory, slot: Slot, capabilities: readonly string[]): TimerView {
  const reading = readTimer(state, slot)
  const base: TimerView = reading ? { ...BLANK, reading, remaining: formatRemaining(reading.seconds), label: STATE_LABELS[reading.state] } : BLANK
  const granted = VERBS.filter((verb) => isGranted(`timer${slot}.${verb}`, capabilities))
  if (granted.length === 0 || state.denied) return { ...base, status: 'denied', note: 'Not enabled here' }
  if (!inView(state)) return BLANK
  if (isPending(state, slot)) {
    const verb = memory.sent?.verb ?? null
    return { ...base, status: 'pending', note: verb ? `${VERB_LABELS[verb]} sent` : 'Working', action: verb }
  }
  if (!reading) return BLANK
  if (!canSend(state)) return { ...base, status: 'stale', note: 'Last known' }
  const enabled = granted.filter((verb) => offered(reading).includes(verb))
  if (memory.armed) return { ...base, status: 'armed', note: 'Tap again to cancel', action: 'cancel', enabled }
  const fault = memory.fault?.episode === reading.episode ? memory.fault : null
  if (fault) return { ...base, status: 'fault', note: FAULT_NOTES[fault.reason], reason: fault.reason, action: fault.verb, enabled }
  return { ...base, status: 'ready', enabled }
}

/**
 * Binds the controls to a session. They listen to every state the session
 * publishes and keep one memory per slot, so a press stays with the timer it
 * was made on. They pass no optimistic overlay, and they never send without a
 * press, send a press twice or send anything again. `now` is the clock the
 * cancel window is measured on.
 */
export function createTimerActions(session: TimerSession, capabilities: readonly string[], now: () => number = Date.now): TimerActions {
  let latest: SessionState | null = null
  const idle = (): Memory => ({ sent: null, fault: null, armed: null, feedbackId: null })
  const memory: Record<Slot, Memory> = { 1: idle(), 2: idle(), 3: idle() }
  const store = writable(BLANK_VIEW)

  const publish = () => {
    const state = latest
    if (state) store.set(Object.fromEntries(SLOTS.map((slot) => [slot, viewOf(state, memory[slot], slot, capabilities)])) as TimersView)
  }
  const disarm = (slot: Slot) => {
    const armed = memory[slot].armed
    if (armed) clearTimeout(armed.timer)
    memory[slot].armed = null
  }

  /** Folds one session state into a slot's memory. */
  const observe = (state: SessionState, slot: Slot) => {
    const slotMemory = memory[slot]
    const feedback = state.feedback
    const reading = readTimer(state, slot)
    const key = keyOf(reading)
    const pending = isPending(state, slot)
    // An armed cancel holds only while the timer, epoch and view it was armed on are all still so.
    if (slotMemory.armed && (!canSend(state) || pending || slotMemory.armed.key !== key || slotMemory.armed.epoch !== state.epoch)) disarm(slot)
    if (state.requestedViewId !== TIMER_VIEW_ID) {
      slotMemory.sent = null
      slotMemory.fault = null
    } else if (slotMemory.sent && !pending) {
      // The command sent here left `pendingActions`: it ended in this state, with a fault when the state says why.
      const { verb, episode } = slotMemory.sent
      const fresh = feedback !== null && feedback.id !== slotMemory.feedbackId
      // The session ends every command at once on a lost link or upstream, and reports only the first.
      const mine = fresh && (feedback.actionId === `timer${slot}.${verb}` || feedback.reason === 'disconnected' || feedback.reason === 'unavailable')
      const reason: FeedbackReason | null = mine
        ? feedback.reason
        : state.stale || state.epoch === null ? 'disconnected' : !state.available ? 'unavailable' : null
      slotMemory.fault = reason ? { reason, verb, episode } : null
      slotMemory.sent = null
    }
    // A fault is about one run of one timer. Any other reading of the slot ends it.
    if (slotMemory.fault && reading && reading.episode !== slotMemory.fault.episode) slotMemory.fault = null
    if (feedback) slotMemory.feedbackId = feedback.id
  }

  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    for (const slot of SLOTS) observe(state, slot)
    publish()
  })

  return {
    view: store,
    press(id) {
      const button = BUTTONS.find((candidate) => candidate.id === id)
      const state = latest
      if (unsubscribe === null || !button || !state) return false
      const { slot, verb } = button
      const view = store.get()[slot]
      const reading = view.reading
      if (!reading || !view.enabled.includes(verb) || state.epoch === null) return false
      const slotMemory = memory[slot]
      const key = keyOf(reading)
      const armed = slotMemory.armed
      disarm(slot)
      if (verb === 'cancel') {
        const elapsed = armed && armed.key === key && armed.epoch === state.epoch ? now() - armed.at : -1
        if (!(elapsed >= 0 && elapsed < CONFIRM_MS)) {
          // First press, or one that came too late: it only arms, and the window starts over.
          const timer = setTimeout(() => {
            if (slotMemory.armed?.timer !== timer) return
            slotMemory.armed = null
            publish()
          }, CONFIRM_MS)
          slotMemory.armed = { key, epoch: state.epoch, at: now(), timer }
          publish()
          return false
        }
      }
      // In flight from here: the session publishes while `command` runs.
      slotMemory.sent = { verb, episode: reading.episode }
      slotMemory.fault = null
      const requestId = session.command(button.actionId, { episode: reading.episode })
      if (requestId === null) slotMemory.sent = null
      publish()
      return requestId !== null
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
      for (const slot of SLOTS) disarm(slot)
    },
  }
}
