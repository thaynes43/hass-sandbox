import type { Model } from '../../src/core/protocol.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline room controls (OP1178): a light, a switch and a fan that turn on and
 * off, and a scene that is activated. Everything here is driven by an injected
 * session and synthetic data. It is test code: nothing in `src/` imports it.
 */
export const ROOM_VIEW_ID = 'rooms/kitchen'

export type ControlKind = 'lamp' | 'switch' | 'fan' | 'scene'
export const CONTROL_KINDS: readonly ControlKind[] = ['lamp', 'switch', 'fan', 'scene']

/** The one action each control may send. The model key of a control is its kind. */
export const ACTION_IDS: Readonly<Record<ControlKind, string>> = {
  lamp: 'lamp.set',
  switch: 'switch.set',
  fan: 'fan.set',
  scene: 'scene.activate',
}

export const DEFAULT_LABELS: Readonly<Record<ControlKind, string>> = {
  lamp: 'Light',
  switch: 'Switch',
  fan: 'Fan',
  scene: 'Scene',
}

/** What a control needs from a session. `PanelSession` satisfies it as it is. */
export interface ControlSession {
  readonly state: Readable<SessionState>
  command(actionId: string, args: Model, overlay?: Model): string | null
}

/**
 * - `disabled`: this display was not given the action. Nothing is ever sent.
 * - `unavailable`: the room is not the view shown, the model has no valid entry for the control, or upstream is down.
 * - `stale`: the session cannot take a command now, so the reading is only the last one known.
 * - `pending`: a command is in flight, acknowledged or not. No second one is sent.
 * - `busy`: the session refused the press. Nothing was sent and nothing is retried.
 * - `fault`: the command this control sent ended without a confirmation.
 * - `confirmed`: the gateway confirmed the command this control sent.
 * - `ready`: a press sends one command.
 */
export type ControlStatus = 'disabled' | 'unavailable' | 'stale' | 'pending' | 'busy' | 'fault' | 'confirmed' | 'ready'

export interface ControlView {
  kind: ControlKind
  status: ControlStatus
  /** A toggle's authoritative reading. Null for a scene and whenever there is no reading. */
  on: boolean | null
  value: string
  note: string
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  canPress: boolean
}

export interface RoomControl {
  readonly kind: ControlKind
  readonly view: Readable<ControlView>
  /** Sends at most one command. True only when the session took it. */
  press(): boolean
  destroy(): void
}

export interface ControlGrant {
  /** Action IDs this display may send. Only an exact entry enables a control. */
  capabilities: readonly string[]
  viewId?: string
}

type Outcome =
  | { status: 'confirmed'; target: boolean | null }
  | { status: 'awaiting'; target: boolean; epoch: number; seq: number }
  | { status: 'fault'; reason: FeedbackReason }

/** What a control remembers between session states. */
export interface ControlMemory {
  /** The action was pending in the last state seen. */
  inFlight: boolean
  /** The command in flight was sent by this control. */
  sent: boolean
  /** The value that command asked for. Null for a scene. */
  target: boolean | null
  outcome: Outcome | null
  /** The session refused the last press. */
  refused: boolean
  /** The last feedback seen, so a later one is known to be new. */
  feedbackId: number | null
}

export const INITIAL_MEMORY: ControlMemory = {
  inFlight: false,
  sent: false,
  target: null,
  outcome: null,
  refused: false,
  feedbackId: null,
}

const FAULT_NOTES: Readonly<Record<FeedbackReason, string>> = {
  interrupted: 'Interrupted by Stop',
  rejected: 'Not accepted',
  error: 'Failed',
  timeout: 'No confirmation',
  disconnected: 'Connection lost',
  unavailable: 'Not confirmed',
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** True only for an exact entry: no wildcard, prefix, room or other action grants a control. */
export function isEnabled(kind: ControlKind, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(ACTION_IDS[kind])
}

/**
 * Reads a control from the authoritative model of the room view: on or off for
 * a toggle, `'available'` for a scene and null when there is no valid entry.
 * The optimistic `display` model is never read.
 */
export function readControl(state: SessionState, kind: ControlKind, viewId = ROOM_VIEW_ID): boolean | 'available' | null {
  if (state.viewId !== viewId || state.requestedViewId !== viewId || state.denied) return null
  const model = state.model
  if (!isRecord(model) || !Object.hasOwn(model, kind)) return null
  const entry = model[kind]
  if (!isRecord(entry)) return null
  if (kind === 'scene') return Object.hasOwn(entry, 'available') && entry.available === true ? 'available' : null
  return Object.hasOwn(entry, 'on') && typeof entry.on === 'boolean' ? entry.on : null
}

/**
 * Folds one session state into a control's memory. It must see every state the
 * session publishes, in order: an action that leaves `pendingActions` ended in
 * that state, and what else that state says tells how.
 */
export function observe(memory: ControlMemory, state: SessionState, kind: ControlKind, viewId = ROOM_VIEW_ID): ControlMemory {
  const actionId = ACTION_IDS[kind]
  const feedback = state.feedback
  const feedbackId = feedback ? feedback.id : memory.feedbackId
  if (state.pendingActions.includes(actionId)) {
    return { ...memory, inFlight: true, outcome: null, refused: false, feedbackId }
  }

  const reading = readControl(state, kind, viewId)
  let outcome = memory.outcome
  if (memory.inFlight && memory.sent) {
    const fresh = feedback !== null && feedback.id !== memory.feedbackId
    if (fresh && feedback.actionId === actionId) {
      outcome = { status: 'fault', reason: feedback.reason }
    } else if (fresh && (feedback.reason === 'disconnected' || feedback.reason === 'unavailable')) {
      // The session ends every command at once and reports only the first.
      outcome = { status: 'fault', reason: feedback.reason }
    } else if (state.stale || state.epoch === null) {
      outcome = { status: 'fault', reason: 'disconnected' }
    } else if (!state.available) {
      outcome = { status: 'fault', reason: 'unavailable' }
    } else if (memory.target !== null && reading !== memory.target && reading !== null) {
      // The confirmation can precede the corresponding diff. Never overlay the requested value.
      outcome = { status: 'awaiting', target: memory.target, epoch: state.epoch, seq: state.seq }
    } else {
      outcome = { status: 'confirmed', target: memory.target }
    }
  } else if (memory.inFlight) {
    outcome = null
  }

  if (outcome?.status === 'awaiting') {
    // Only the immediately following diff on this live epoch can complete the pair.
    if (state.stale || !state.available || !state.controlsEnabled || state.epoch !== outcome.epoch || reading === null) {
      outcome = null
    } else if (state.seq !== outcome.seq) {
      outcome = state.seq === outcome.seq + 1 && reading === outcome.target
        ? { status: 'confirmed', target: outcome.target } : null
    }
  }
  if (outcome?.status === 'confirmed') {
    // A confirmation is old news once the link drops, the reading goes or the model says otherwise.
    const contradicted = kind !== 'scene' && reading !== outcome.target
    if (state.stale || reading === null || contradicted) outcome = null
  } else if (outcome && reading === null && state.viewId !== viewId) {
    outcome = null
  }
  return { inFlight: false, sent: false, target: null, outcome, refused: false, feedbackId }
}

function valueOf(kind: ControlKind, reading: boolean | 'available' | null): string {
  if (reading === null) return 'Unavailable'
  if (kind === 'scene') return 'Ready'
  return reading ? 'On' : 'Off'
}

function pendingNote(kind: ControlKind, memory: ControlMemory): string {
  if (!memory.sent) return 'Working'
  if (kind === 'scene') return 'Activating'
  return memory.target ? 'Turning on' : 'Turning off'
}

/** What a control shows for one session state. Pure: it sends nothing and keeps nothing. */
export function controlView(
  kind: ControlKind,
  state: SessionState,
  memory: ControlMemory,
  grant: ControlGrant,
): ControlView {
  const reading = readControl(state, kind, grant.viewId)
  const on = typeof reading === 'boolean' ? reading : null
  const base = { kind, on, value: valueOf(kind, reading), reason: null, canPress: false }

  if (!isEnabled(kind, grant.capabilities)) return { ...base, status: 'disabled', note: 'Not enabled here' }
  // A command this control sent stays pending until a session state ends it.
  if (state.pendingActions.includes(ACTION_IDS[kind]) || (memory.inFlight && memory.sent)) {
    return { ...base, status: 'pending', note: pendingNote(kind, memory) }
  }
  if (reading === null || !state.available) {
    return { ...base, on: null, value: 'Unavailable', status: 'unavailable', note: 'Unavailable' }
  }
  if (state.stale || !state.controlsEnabled || state.phase !== 'live' || state.epoch === null) {
    return { ...base, status: 'stale', note: 'Last known' }
  }
  if (memory.refused) return { ...base, status: 'busy', note: 'Busy', canPress: true }
  if (memory.outcome?.status === 'fault') {
    const reason = memory.outcome.reason
    return { ...base, status: 'fault', note: FAULT_NOTES[reason], reason, canPress: true }
  }
  if (memory.outcome?.status === 'confirmed') {
    return { ...base, status: 'confirmed', note: kind === 'scene' ? 'Activated' : 'Confirmed', canPress: true }
  }
  return { ...base, status: 'ready', note: '', canPress: true }
}

/** The view before any session state was seen: nothing is known and nothing can be pressed. */
export function blankView(kind: ControlKind): ControlView {
  return { kind, status: 'unavailable', on: null, value: 'Unavailable', note: 'Unavailable', reason: null, canPress: false }
}

/**
 * Binds one control to a session. It listens to every state the session
 * publishes, sends `{ on }` for a toggle and `{}` for a scene, passes no
 * optimistic overlay, and never sends without a press or sends a press twice.
 */
export function createRoomControl(session: ControlSession, kind: ControlKind, grant: ControlGrant): RoomControl {
  const actionId = ACTION_IDS[kind]
  let memory = INITIAL_MEMORY
  let latest: SessionState | null = null
  const store = writable(blankView(kind))

  const publish = () => {
    if (latest) store.set(controlView(kind, latest, memory, grant))
  }
  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    memory = observe(memory, state, kind, grant.viewId)
    publish()
  })

  return {
    kind,
    view: store,
    press() {
      if (unsubscribe === null || !store.get().canPress) return false
      const on = store.get().on
      if (kind !== 'scene' && on === null) return false
      const target = kind === 'scene' ? null : !on
      // In flight from here: the session publishes while `command` runs, and a result may land in the same call.
      memory = { ...memory, inFlight: true, sent: true, target, outcome: null, refused: false }
      const requestId = session.command(actionId, kind === 'scene' ? {} : { on: target })
      if (requestId === null) {
        memory = { ...memory, inFlight: false, sent: false, target: null, outcome: null, refused: true }
      }
      publish()
      return requestId !== null
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
    },
  }
}
