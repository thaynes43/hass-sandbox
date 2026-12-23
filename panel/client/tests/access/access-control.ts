import type { Model } from '../../src/core/protocol.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline lock and garage door controls (OP1184). Each one needs two separate
 * gestures before anything is sent: an intent that only arms a confirmation,
 * then a confirm on a different button. Everything here is driven by an
 * injected session and synthetic data. It is test code: nothing in `src/`
 * imports it.
 */
export const ACCESS_VIEW_ID = 'rooms/kitchen'

export type AccessKind = 'lock' | 'garage'
export const ACCESS_KINDS: readonly AccessKind[] = ['lock', 'garage']

/** The one action each control may send. The model key of a control is its kind. */
export const ACTION_IDS: Readonly<Record<AccessKind, string>> = {
  lock: 'lock.set',
  garage: 'garage.set',
}

export const DEFAULT_LABELS: Readonly<Record<AccessKind, string>> = {
  lock: 'Door lock',
  garage: 'Garage door',
}

export type LockState = 'locked' | 'unlocked' | 'jammed' | 'locking' | 'unlocking'
export type GarageState = 'closed' | 'open' | 'opening' | 'closing'
export type AccessReading = LockState | GarageState

/** One change a control can ask for, from the resting state it is keyed by. */
export interface AccessMove {
  /** What the intent button says, and what the confirm button repeats. */
  verb: string
  /** What is shown while the command is in flight. */
  doing: string
  args: Readonly<Model>
  /** The state the device passes through on the way. */
  via: AccessReading
  /** The state that shows the change happened. */
  to: AccessReading
}

interface KindRule {
  states: Readonly<Record<string, { value: string; motion: 'settled' | 'moving' | 'fault' }>>
  /** Only a settled state has a move. A moving or faulted device offers nothing. */
  moves: Readonly<Record<string, AccessMove>>
}

const RULES: Readonly<Record<AccessKind, KindRule>> = {
  lock: {
    states: {
      locked: { value: 'Locked', motion: 'settled' },
      unlocked: { value: 'Unlocked', motion: 'settled' },
      locking: { value: 'Locking', motion: 'moving' },
      unlocking: { value: 'Unlocking', motion: 'moving' },
      jammed: { value: 'Jammed', motion: 'fault' },
    },
    moves: {
      locked: { verb: 'Unlock', doing: 'Unlocking', args: { locked: false }, via: 'unlocking', to: 'unlocked' },
      unlocked: { verb: 'Lock', doing: 'Locking', args: { locked: true }, via: 'locking', to: 'locked' },
    },
  },
  garage: {
    states: {
      closed: { value: 'Closed', motion: 'settled' },
      open: { value: 'Open', motion: 'settled' },
      opening: { value: 'Opening', motion: 'moving' },
      closing: { value: 'Closing', motion: 'moving' },
    },
    moves: {
      closed: { verb: 'Open', doing: 'Opening', args: { open: true }, via: 'opening', to: 'open' },
      open: { verb: 'Close', doing: 'Closing', args: { open: false }, via: 'closing', to: 'closed' },
    },
  },
}

export interface AccessTimings {
  /** A confirm sooner than this after the intent is ignored: it is the same tap landing twice. */
  guardMs: number
  /** An armed confirmation that is not used in this time is withdrawn. */
  confirmMs: number
  /** How long to wait, after the gateway confirms the command, for the model to show the change. */
  observeMs: number
}

export const DEFAULT_ACCESS_TIMINGS: Readonly<Record<AccessKind, AccessTimings>> = {
  lock: { guardMs: 600, confirmMs: 8000, observeMs: 10_000 },
  garage: { guardMs: 600, confirmMs: 8000, observeMs: 30_000 },
}

/** What a control needs from a session. `PanelSession` satisfies it as it is. */
export interface AccessSession {
  readonly state: Readable<SessionState>
  command(actionId: string, args: Model, overlay?: Model): string | null
}

/**
 * - `disabled`: this display was not given the action. Nothing is ever armed or sent.
 * - `unavailable`: the room is not the view shown, the model has no valid entry, or upstream is down.
 * - `stale`: the session cannot take a command now, so the reading is only the last one known.
 * - `fault`: the device reports a fault. Nothing is offered.
 * - `moving`: the device is moving. Nothing is offered until it settles.
 * - `armed`: an intent was pressed. Nothing was sent; confirm or cancel.
 * - `pending`: a command is in flight, or the gateway confirmed it and the model has not shown the change yet.
 * - `busy`: the session refused the confirmed command. Nothing was sent and nothing is retried.
 * - `failed`: the command this control sent ended without the change being seen.
 * - `confirmed`: the gateway confirmed the command and the model shows the change.
 * - `ready`: an intent can be pressed.
 */
export type AccessStatus =
  | 'disabled' | 'unavailable' | 'stale' | 'fault' | 'moving' | 'armed' | 'pending' | 'busy' | 'failed' | 'confirmed' | 'ready'

/** How the last confirmation or command ended. `invalidated`: something changed under an armed confirmation. */
export type AccessOutcome = 'confirmed' | 'failed' | 'cancelled' | 'expired' | 'invalidated'

/** `incomplete`: the gateway confirmed the command and the device then faulted, reversed or went back. */
export type AccessFailure = FeedbackReason | 'incomplete'

export interface AccessView {
  kind: AccessKind
  status: AccessStatus
  /** The authoritative reading. Null whenever there is none to act on. */
  reading: AccessReading | null
  value: string
  note: string
  outcome: AccessOutcome | null
  /** Why the last command failed, while `outcome` is `failed`. */
  reason: AccessFailure | null
  /** What a pending control is waiting for. */
  waiting: 'result' | 'observation' | null
  intentLabel: string
  confirmLabel: string
  canIntent: boolean
  canConfirm: boolean
  canCancel: boolean
}

export interface AccessControl {
  readonly kind: AccessKind
  readonly view: Readable<AccessView>
  /** Arms a confirmation for the opposite of the current reading. Sends nothing. */
  intent(): boolean
  /** Sends the armed command, once. True only when the session took it. */
  confirm(): boolean
  /** Withdraws an armed confirmation. Sends nothing. */
  cancel(): boolean
  destroy(): void
}

export interface AccessGrant {
  /** Action IDs this display may send. Only an exact entry enables a control. */
  capabilities: readonly string[]
  viewId?: string
  timings?: Partial<AccessTimings>
  /** Clock for the guard and expiry. The timers only repaint; this decides. */
  now?: () => number
}

type Stage =
  | { name: 'idle' }
  | { name: 'armed'; move: AccessMove; from: AccessReading; epoch: number; at: number }
  | { name: 'sent' | 'observing'; move: AccessMove; from: AccessReading; epoch: number; moved: boolean }

interface Ending {
  epoch: number | null
  outcome: AccessOutcome
  reason: AccessFailure | null
  /** The reading the ending was shown beside. Once it differs, the ending is old news. */
  seen: AccessReading | null
}

const IDLE: Stage = { name: 'idle' }

const FAILURE_NOTES: Readonly<Record<AccessFailure, string>> = {
  interrupted: 'Interrupted by Stop',
  rejected: 'Not accepted',
  error: 'Failed',
  timeout: 'No confirmation',
  disconnected: 'Connection lost',
  unavailable: 'Not confirmed',
  incomplete: 'Did not complete',
}

const ENDING_NOTES: Readonly<Record<AccessOutcome, string>> = {
  confirmed: 'Confirmed',
  failed: 'Failed',
  cancelled: 'Cancelled',
  expired: 'Confirmation expired',
  invalidated: 'Confirmation cleared',
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** True only for an exact entry: no wildcard, prefix, room or other action grants a control. */
export function isEnabled(kind: AccessKind, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(ACTION_IDS[kind])
}

/**
 * Reads a control from the authoritative model of the room view. Null when the
 * view is another one or was refused, or the entry is absent or not one of the
 * states the control knows. The optimistic `display` model is never read.
 */
export function readAccess(state: SessionState, kind: AccessKind, viewId = ACCESS_VIEW_ID): AccessReading | null {
  if (state.viewId !== viewId || state.requestedViewId !== viewId || state.denied) return null
  const model = state.model
  if (!isRecord(model) || !Object.hasOwn(model, kind)) return null
  const entry = model[kind]
  if (!isRecord(entry) || !Object.hasOwn(entry, 'state')) return null
  const value = entry.state
  return typeof value === 'string' && Object.hasOwn(RULES[kind].states, value) ? (value as AccessReading) : null
}

/** True when the session would take a command now. */
export function canSend(state: SessionState): boolean {
  return state.phase === 'live' && state.controlsEnabled && state.available && !state.stale && state.epoch !== null
}

/** The view before any session state was seen: nothing is known and nothing can be pressed. */
export function blankView(kind: AccessKind): AccessView {
  return {
    kind,
    status: 'unavailable',
    reading: null,
    value: 'Unavailable',
    note: 'Unavailable',
    outcome: null,
    reason: null,
    waiting: null,
    intentLabel: 'Not available',
    confirmLabel: 'Confirm',
    canIntent: false,
    canConfirm: false,
    canCancel: false,
  }
}

/**
 * Binds one control to a session. It listens to every state the session
 * publishes. `intent` only arms; `confirm` sends `{ locked }` or `{ open }`
 * once, with no optimistic overlay; nothing is ever sent without both, and
 * nothing is sent again.
 */
export function createAccessControl(session: AccessSession, kind: AccessKind, grant: AccessGrant): AccessControl {
  const actionId = ACTION_IDS[kind]
  const rule = RULES[kind]
  const viewId = grant.viewId ?? ACCESS_VIEW_ID
  const timings: AccessTimings = { ...DEFAULT_ACCESS_TIMINGS[kind], ...grant.timings }
  const now = grant.now ?? Date.now
  const enabled = isEnabled(kind, grant.capabilities)

  let stage: Stage = IDLE
  let ending: Ending | null = null
  let refused = false
  let feedbackId: number | null = null
  let latest: SessionState | null = null
  let timers: ReturnType<typeof setTimeout>[] = []
  let destroyed = false
  const store = writable(blankView(kind))

  /** Every change of stage drops the timers of the one before it. */
  const enter = (next: Stage) => {
    for (const timer of timers) clearTimeout(timer)
    timers = []
    stage = next
  }
  /** Runs once, later, unless the stage changes first. */
  const after = (ms: number, run: () => void) => {
    timers.push(setTimeout(run, Math.max(0, ms)))
  }
  const end = (outcome: AccessOutcome, reason: AccessFailure | null, seen: AccessReading | null) => {
    enter(IDLE)
    ending = { outcome, reason, seen, epoch: latest?.epoch ?? null }
  }
  const read = (state: SessionState) => readAccess(state, kind, viewId)

  /** How long ago the confirmation was armed, or null once it is outside its window either way. */
  const armedFor = (at: number): number | null => {
    const elapsed = now() - at
    return elapsed >= 0 && elapsed < timings.confirmMs ? elapsed : null
  }

  /** An armed confirmation holds only while everything it was armed on is still so. */
  const holds = (state: SessionState, from: AccessReading, epoch: number) =>
    enabled && canSend(state) && state.epoch === epoch && read(state) === from && !state.pendingActions.includes(actionId)

  function compute(state: SessionState): AccessView {
    const reading = state.available ? read(state) : null
    const entry = reading === null ? null : rule.states[reading]
    const move = reading !== null && Object.hasOwn(rule.moves, reading) ? rule.moves[reading] : null
    const base: AccessView = {
      ...blankView(kind),
      status: 'ready',
      reading,
      value: entry ? entry.value : 'Unavailable',
      note: '',
      outcome: ending ? ending.outcome : null,
      reason: ending ? ending.reason : null,
      intentLabel: move ? move.verb : 'Not available',
    }
    if (!enabled) return { ...base, status: 'disabled', note: 'Not enabled here' }
    // A command this control sent stays pending until it is confirmed and seen, or fails.
    if (stage.name === 'sent') return { ...base, status: 'pending', waiting: 'result', note: stage.move.doing }
    if (stage.name === 'observing') return { ...base, status: 'pending', waiting: 'observation', note: 'Waiting to confirm' }
    if (state.pendingActions.includes(actionId)) return { ...base, status: 'pending', waiting: 'result', note: 'Working' }
    if (entry === null) return { ...base, status: 'unavailable', note: 'Unavailable' }
    if (!canSend(state)) return { ...base, status: 'stale', note: 'Last known' }
    if (entry.motion === 'fault') return { ...base, status: 'fault', note: 'Needs attention' }
    if (entry.motion === 'moving') return { ...base, status: 'moving', note: 'In motion' }
    if (stage.name === 'armed') {
      const elapsed = armedFor(stage.at)
      const verb = stage.move.verb.toLowerCase()
      return {
        ...base,
        status: 'armed',
        note: `Confirm to ${verb}`,
        confirmLabel: `Confirm ${verb}`,
        canConfirm: elapsed !== null && elapsed >= timings.guardMs,
        canCancel: true,
      }
    }
    if (refused) return { ...base, status: 'busy', note: 'Busy', canIntent: true }
    if (ending?.outcome === 'failed') {
      return { ...base, status: 'failed', note: FAILURE_NOTES[ending.reason ?? 'error'], canIntent: true }
    }
    if (ending?.outcome === 'confirmed') return { ...base, status: 'confirmed', note: ENDING_NOTES.confirmed, canIntent: true }
    return { ...base, status: 'ready', note: ending ? ENDING_NOTES[ending.outcome] : '', canIntent: true }
  }

  const publish = () => {
    if (latest) store.set(compute(latest))
  }

  /** The gateway confirmed the command. It is done only when the model shows the change. */
  function watch(state: SessionState, reading: AccessReading | null): void {
    if (stage.name !== 'observing') return
    if (state.stale || state.epoch !== stage.epoch) end('failed', 'disconnected', reading)
    else if (!state.available || reading === null) end('failed', 'unavailable', reading)
    else if (reading === stage.move.to) end('confirmed', null, reading)
    else if (reading === stage.move.via) stage.moved = true
    // A fault, the opposite motion, or back at the start after moving: it did not happen.
    else if (reading !== stage.from || stage.moved) end('failed', 'incomplete', reading)
  }

  function observe(state: SessionState): void {
    latest = state
    const feedback = state.feedback
    const fresh = feedback !== null && feedback.id !== feedbackId
    if (feedback) feedbackId = feedback.id
    refused = false
    const reading = read(state)

    if (stage.name === 'armed') {
      if (!holds(state, stage.from, stage.epoch)) end('invalidated', null, reading)
    } else if (stage.name === 'sent') {
      if (reading === stage.move.via) stage.moved = true
      if (!state.pendingActions.includes(actionId)) {
        // The command ended in this state. What else the state says tells how.
        if (fresh && feedback.actionId === actionId) end('failed', feedback.reason, reading)
        // The session ends every command at once and reports only the first.
        else if (fresh && (feedback.reason === 'disconnected' || feedback.reason === 'unavailable')) end('failed', feedback.reason, reading)
        else if (state.stale || state.epoch !== stage.epoch) end('failed', 'disconnected', reading)
        else if (!state.available) end('failed', 'unavailable', reading)
        else {
          enter({ ...stage, name: 'observing' })
          after(timings.observeMs, () => {
            if (stage.name !== 'observing') return
            end('failed', 'timeout', latest ? read(latest) : null)
            publish()
          })
        }
      }
    }
    watch(state, reading)

    if (stage.name === 'idle' && ending) {
      // An ending is old news once the reading moves on, and a confirmation also once the link drops.
      if (ending.seen !== reading || (ending.outcome === 'confirmed' && (!canSend(state) || ending.epoch !== state.epoch))) ending = null
    }
  }

  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    observe(state)
    publish()
  })

  return {
    kind,
    view: store,
    intent() {
      if (destroyed || latest === null || stage.name !== 'idle' || !store.get().canIntent) return false
      const reading = read(latest)
      if (reading === null || latest.epoch === null || !Object.hasOwn(rule.moves, reading)) return false
      ending = null
      refused = false
      enter({ name: 'armed', move: rule.moves[reading], from: reading, epoch: latest.epoch, at: now() })
      // The timers only repaint: `confirm` checks the clock itself.
      after(timings.guardMs, publish)
      after(timings.confirmMs, () => {
        if (stage.name !== 'armed') return
        end('expired', null, latest ? read(latest) : null)
        publish()
      })
      publish()
      return true
    },
    confirm() {
      if (destroyed || latest === null || stage.name !== 'armed') return false
      const elapsed = armedFor(stage.at)
      if (elapsed === null) {
        end('expired', null, read(latest))
        publish()
        return false
      }
      // Too soon to be a second gesture. The confirmation stays armed.
      if (elapsed < timings.guardMs) return false
      if (!holds(latest, stage.from, stage.epoch)) {
        end('invalidated', null, read(latest))
        publish()
        return false
      }
      const { move, from, epoch } = stage
      // In flight from here: the session publishes while `command` runs, and a result may land in the same call.
      enter({ name: 'sent', move, from, epoch, moved: false })
      const requestId = session.command(actionId, { ...move.args })
      if (requestId === null) {
        enter(IDLE)
        ending = null
        refused = true
      }
      publish()
      return requestId !== null
    },
    cancel() {
      if (destroyed || latest === null || stage.name !== 'armed') return false
      end('cancelled', null, read(latest))
      publish()
      return true
    },
    destroy() {
      destroyed = true
      enter(IDLE)
      unsubscribe?.()
      unsubscribe = null
    },
  }
}
