import type { PanelSession } from '../../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline room power list (OP1299): every light, switch and fan reading of one
 * room view, each a button that asks for the opposite of its known state. It is
 * driven by an injected session and synthetic data. It is test code: nothing in
 * `src/` imports it, and it does no I/O of its own.
 */
export const ROOM_VIEW_IDS: readonly string[] = [
  'shed', 'front-yard', 'back-yard', 'driveway-garage', 'entrance', 'kitchen-dining',
  'living-room', 'study-foyer', 'primary', 'cloffice', 'kids-bedrooms', 'bed-bath-beyond',
].map((room) => `rooms/${room}`)

export type PowerKind = 'light' | 'switch' | 'fan'

/** The only kind and group pairs that make a power reading. */
export const POWER_GROUPS: Readonly<Record<PowerKind, string>> = { light: 'lights', switch: 'switches', fan: 'fans' }

const ITEM_KEY = /^item_[0-9a-f]{24}$/

/** What the list needs from a session. `PanelSession` is what it is given. */
export type PowerSession = Pick<PanelSession, 'state' | 'command'>

/**
 * - `disabled`: this display was not given the action of this reading. Nothing is ever sent.
 * - `unavailable`: the reading has no known on or off state, or upstream is down.
 * - `stale`: the session cannot take a command now, so the reading is only the last one known.
 * - `pending`: a command is in flight, acknowledged or not. No second one is sent.
 * - `fault`: the command this list sent ended without a confirmation.
 * - `confirmed`: the gateway confirmed the command this list sent and the model agrees.
 * - `ready`: a press sends one command.
 */
export type PowerStatus = 'ready' | 'pending' | 'confirmed' | 'fault' | 'disabled' | 'unavailable' | 'stale'

export interface PowerReading {
  /** The opaque model key. It is the only identity the client ever holds. */
  key: string
  kind: PowerKind
  label: string
  /** The authoritative state: on, off, or null when it is anything else. */
  on: boolean | null
}

export interface PowerRow extends PowerReading {
  status: PowerStatus
  value: string
  note: string
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  canPress: boolean
}

export interface PowerView {
  viewId: string
  rows: readonly PowerRow[]
}

type Source = 'pointer' | 'space'

export interface Power {
  readonly view: Readable<PowerView>
  /**
   * Marks the start of a gesture on a row: a pointer or the Space key going down. The press that ends it
   * is dropped when, in between, the row reported another state, left the view, went to another epoch or
   * stopped taking a press, even if all of that came back. Other rows and this row's label do not count.
   */
  hold(key: string, source: Source): void
  cancel(key: string, source: Source): void
  /** Handles one press of a row. True only when the session took a command for it. */
  press(key: string, source?: Source): boolean
  destroy(): void
}

type Outcome =
  | { status: 'confirmed'; target: boolean }
  | { status: 'awaiting'; target: boolean; epoch: number; seq: number }
  | { status: 'fault'; reason: FeedbackReason }

/** What is remembered about one row between session states. */
interface Memory {
  /** The action was pending in the last state seen. */
  inFlight: boolean
  /** The value the command sent here asked for. Null when this list sent none. */
  target: boolean | null
  outcome: Outcome | null
  /** The last feedback seen, so a later one is known to be new. */
  feedbackId: number | null
}

const IDLE: Memory = { inFlight: false, target: null, outcome: null, feedbackId: null }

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

function isPowerKind(value: unknown): value is PowerKind {
  return typeof value === 'string' && Object.hasOwn(POWER_GROUPS, value)
}

/** The one action a reading may send. Holding the key grants nothing: only the allowlist does. */
export function actionIdOf(key: string): string {
  return `${key}.set`
}

/** True only for an exact entry: no wildcard, prefix, kind or other reading's action grants a row. */
export function isGranted(key: string, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(actionIdOf(key))
}

/**
 * Reads the power readings of a room view from the authoritative model, in
 * model order. Nothing is read unless the model belongs to `viewId`, that view
 * is the one requested and it is one of the named rooms: the home view has none.
 * The optimistic `display` model is never read.
 */
export function readPower(state: SessionState, viewId: string): PowerReading[] {
  if (!ROOM_VIEW_IDS.includes(viewId)) return []
  if (state.viewId !== viewId || state.requestedViewId !== viewId || state.denied) return []
  const model = state.model
  if (!isRecord(model)) return []
  const readings: PowerReading[] = []
  for (const key of Object.keys(model)) {
    const entry = model[key]
    if (!ITEM_KEY.test(key) || !isRecord(entry)) continue
    const { kind, group, label, state: value } = entry
    if (!isPowerKind(kind) || group !== POWER_GROUPS[kind]) continue
    if (typeof label !== 'string' || label.trim() === '') continue
    readings.push({ key, kind, label, on: value === 'on' ? true : value === 'off' ? false : null })
  }
  return readings
}

/**
 * Folds one session state into a row's memory. It must see every state the
 * session publishes, in order: an action that leaves `pendingActions` ended in
 * that state, and what else that state says tells how.
 */
function observe(memory: Memory, state: SessionState, key: string, on: boolean | null, shown: boolean): Memory {
  const actionId = actionIdOf(key)
  const feedback = state.feedback
  const feedbackId = feedback ? feedback.id : memory.feedbackId
  if (state.pendingActions.includes(actionId)) return { ...memory, inFlight: true, outcome: null, feedbackId }

  let outcome = memory.outcome
  if (memory.inFlight && memory.target !== null) {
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
    } else if (on !== null && on !== memory.target) {
      // The confirmation can precede the corresponding diff. The requested value is never shown early.
      outcome = { status: 'awaiting', target: memory.target, epoch: state.epoch, seq: state.seq }
    } else {
      outcome = { status: 'confirmed', target: memory.target }
    }
  } else if (memory.inFlight) {
    outcome = null
  }

  if (outcome?.status === 'awaiting') {
    // Only the immediately following diff on this live epoch can complete the pair.
    if (state.stale || !state.available || !state.controlsEnabled || state.epoch !== outcome.epoch || on === null) {
      outcome = null
    } else if (state.seq !== outcome.seq) {
      outcome = state.seq === outcome.seq + 1 && on === outcome.target ? { status: 'confirmed', target: outcome.target } : null
    }
  }
  if (outcome?.status === 'confirmed') {
    // A confirmation is old news once the link drops or the model says otherwise.
    if (state.stale || on !== outcome.target) outcome = null
  } else if (outcome && !shown) {
    outcome = null
  }
  return { inFlight: false, target: null, outcome, feedbackId }
}

/** What one row shows for one session state. Pure: it sends nothing and keeps nothing. */
function rowOf(reading: PowerReading, state: SessionState, memory: Memory, granted: boolean): PowerRow {
  const value = reading.on === null ? 'Unavailable' : reading.on ? 'On' : 'Off'
  const base = { ...reading, value, reason: null, canPress: false }
  if (!granted) return { ...base, status: 'disabled', note: 'Not enabled here' }
  // A command this list sent stays pending until a session state ends it.
  if (state.pendingActions.includes(actionIdOf(reading.key)) || (memory.inFlight && memory.target !== null)) {
    const note = memory.target === null ? 'Working' : memory.target ? 'Turning on' : 'Turning off'
    return { ...base, status: 'pending', note }
  }
  if (reading.on === null || !state.available) {
    return { ...base, on: null, value: 'Unavailable', status: 'unavailable', note: 'Unavailable' }
  }
  if (state.stale || !state.controlsEnabled || state.phase !== 'live' || state.epoch === null) {
    return { ...base, status: 'stale', note: 'Last known' }
  }
  if (memory.outcome?.status === 'fault') {
    const reason = memory.outcome.reason
    return { ...base, status: 'fault', note: FAULT_NOTES[reason], reason, canPress: true }
  }
  if (memory.outcome?.status === 'confirmed') return { ...base, status: 'confirmed', note: 'Confirmed', canPress: true }
  return { ...base, status: 'ready', note: '', canPress: true }
}

/**
 * Binds the power list of one room view to a session and one grant. It listens
 * to every state the session publishes, sends `{ on }` asking for the opposite
 * of the known state, passes no optimistic overlay, and never sends without a
 * press or sends a press twice.
 */
export function createPower(session: PowerSession, capabilities: readonly string[], viewId: string): Power {
  let latest: SessionState | null = null
  const memory = new Map<string, Memory>()
  const store = writable<PowerView>({ viewId, rows: [] })
  // A standalone click (assistive activation or Enter) never consumes a touch or Space gesture.
  const holds = { pointer: new Map<string, string | null>(), space: new Map<string, string | null>() }
  const rowAt = (key: string) => store.get().rows.find((row) => row.key === key)
  /** The state and epoch a gesture on this row is good for now, or null when the row takes no press. */
  const holdKey = (key: string): string | null => {
    const row = rowAt(key)
    return row?.canPress && latest ? `${latest.epoch}/${row.on}` : null
  }

  const publish = () => {
    const state = latest
    if (!state) return
    const rows = readPower(state, viewId).map((reading) =>
      rowOf(reading, state, memory.get(reading.key) ?? IDLE, isGranted(reading.key, capabilities)),
    )
    store.set({ viewId, rows })
    // Every state passes through here, so a change that is later undone still cancels.
    for (const active of Object.values(holds)) {
      for (const [key, held] of active) if (held !== holdKey(key)) active.set(key, null)
    }
  }

  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    const readings = new Map(readPower(state, viewId).map((reading) => [reading.key, reading]))
    for (const key of new Set([...memory.keys(), ...readings.keys()])) {
      const reading = readings.get(key)
      const next = observe(memory.get(key) ?? IDLE, state, key, reading?.on ?? null, reading !== undefined)
      // A row that is gone and has nothing in flight or to report is forgotten.
      if (!reading && !next.inFlight && !next.outcome) memory.delete(key)
      else memory.set(key, next)
    }
    publish()
  })

  return {
    view: store,
    hold(key, source) {
      if (unsubscribe !== null) holds[source].set(key, holdKey(key))
    },
    cancel(key, source) {
      holds[source].delete(key)
    },
    press(key, source) {
      // A press ends its gesture either way. One with no gesture, such as a scripted click, stands alone.
      const cancelled = source !== undefined && !holds[source].get(key)
      if (source) holds[source].delete(key)
      const row = rowAt(key)
      if (unsubscribe === null || cancelled || !row || !row.canPress || row.on === null) return false
      if (!isGranted(key, capabilities) || latest?.epoch == null) return false
      const target = !row.on
      // In flight from here: the session publishes while `command` runs, and a result may land in the same call.
      memory.set(key, { ...(memory.get(key) ?? IDLE), inFlight: true, target, outcome: null })
      const requestId = session.command(actionIdOf(key), { on: target })
      if (requestId === null) memory.set(key, { ...(memory.get(key) ?? IDLE), inFlight: false, target: null })
      publish()
      return requestId !== null
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
      holds.pointer.clear()
      holds.space.clear()
    },
  }
}
