import type { PanelSession } from '../../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import type { Model } from '../../src/core/protocol.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline shade controls (OP1201): three scenes for each of two shade groups,
 * and open and close for two single shades. Everything here is driven by an
 * injected session and made-up data. It is test code: nothing in `src/` imports it.
 */
export const SHADES_VIEW_ID = 'rooms/kitchen'

export const UNITS = ['kitchen', 'dining', 'one', 'two'] as const
export type Unit = (typeof UNITS)[number]
export const UNIT_LABELS: Readonly<Record<Unit, string>> = {
  kitchen: 'Kitchen',
  dining: 'Dining',
  one: 'Dining shade 1',
  two: 'Dining shade 2',
}

const READING_LABELS = { open: 'Open', closed: 'Closed', opening: 'Opening', closing: 'Closing' } as const
export type Reading = keyof typeof READING_LABELS

export interface ShadeButton {
  /** Also the button's `data-testid`. */
  id: string
  unit: Unit
  label: string
  actionId: string
  args: Model
  /** The reading a single shade is asked for. Null for a scene, whose effect no reading proves. */
  target: Reading | null
}

const scene = (unit: Unit, verb: 'tilt' | 'open' | 'close', label: string): ShadeButton => ({
  id: `${unit}-${verb}`,
  unit,
  label,
  actionId: `${unit}.${verb}`,
  args: {},
  target: null,
})
const single = (unit: Unit, open: boolean): ShadeButton => ({
  id: `${unit}-${open ? 'open' : 'close'}`,
  unit,
  label: open ? 'Open' : 'Close',
  actionId: `${unit}.set`,
  args: { open },
  target: open ? 'open' : 'closed',
})

/** Every button there is. Nothing else is ever sent. */
export const BUTTONS: readonly ShadeButton[] = [
  ...(['kitchen', 'dining'] as const).flatMap((unit) => [
    scene(unit, 'tilt', 'Tilt Open'),
    scene(unit, 'open', 'Open'),
    scene(unit, 'close', 'Close'),
  ]),
  ...(['one', 'two'] as const).flatMap((unit) => [single(unit, true), single(unit, false)]),
]

/** What the controls need from a session. `PanelSession` satisfies it as it is. */
export type ShadeSession = Pick<PanelSession, 'state' | 'command'>

/**
 * One per unit. Only `ready`, `fault` and `unconfirmed` take a press.
 * - `denied`: this display was given none of the unit's actions, or the gateway refused the display.
 * - `pending`: a command to the unit is in flight, acknowledged or not.
 * - `missing`: the model has no valid entry for the unit, the room is not the view shown, or upstream is down.
 * - `stale`: the session cannot take a command now, so the reading shown is only the last one known.
 * - `moving`: the unit reports that it is opening or closing.
 * - `fault`: the last command these controls sent to the unit ended without a confirmation.
 * - `unconfirmed`: a scene was acknowledged and the unit's reading has not changed since the press.
 */
export type ShadeStatus = 'denied' | 'pending' | 'missing' | 'stale' | 'moving' | 'fault' | 'unconfirmed' | 'ready'

export interface ShadeView {
  status: ShadeStatus
  /** The reading the model reports for the unit. Never the one a command asked for. */
  reading: Reading | null
  value: string
  note: string
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  /** The button the status is about, while it is `pending`, `fault` or `unconfirmed` for a press made here. */
  action: string | null
  /** The IDs of the buttons that take a press now. */
  enabled: readonly string[]
}
export type ShadesView = Readonly<Record<Unit, ShadeView>>

export interface Shades {
  readonly view: Readable<ShadesView>
  /** Sends at most one command, for the button with this ID. True only when the session took it. */
  press(id: string): boolean
  destroy(): void
}

/** What is remembered about one unit between session states. */
interface Memory {
  /** One of the unit's actions was pending in the last state seen. */
  inFlight: boolean
  /** The button these controls sent the command in flight for. Null when they sent none. */
  sent: ShadeButton | null
  /** The unit's reading when that button was pressed. */
  before: Reading | null
  /** How the last command sent here ended, while that still says something. */
  outcome: FeedbackReason | 'unconfirmed' | null
  /** The button `outcome` is about. */
  last: string | null
  /** The last feedback seen, so a later one is known to be new. */
  feedbackId: number | null
}

const IDLE: Memory = { inFlight: false, sent: null, before: null, outcome: null, last: null, feedbackId: null }

const FAULT_NOTES: Readonly<Record<FeedbackReason, string>> = {
  interrupted: 'Interrupted by Stop',
  rejected: 'Not accepted',
  error: 'Failed',
  timeout: 'No confirmation',
  disconnected: 'Connection lost',
  unavailable: 'Not confirmed',
}

const BLANK: ShadeView = { status: 'missing', reading: null, value: 'Unavailable', note: '', reason: null, action: null, enabled: [] }
export const BLANK_VIEW: ShadesView = { kitchen: BLANK, dining: BLANK, one: BLANK, two: BLANK }

export const buttonsOf = (unit: Unit): ShadeButton[] => BUTTONS.filter((button) => button.unit === unit)

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The reading the authoritative model reports for a unit, or null. The optimistic `display` model is never read. */
export function readShade(state: SessionState, unit: Unit): Reading | null {
  if (state.viewId !== SHADES_VIEW_ID || state.requestedViewId !== SHADES_VIEW_ID || state.denied) return null
  const model = state.model
  const entry = isRecord(model) && Object.hasOwn(model, unit) ? model[unit] : null
  if (!isRecord(entry) || !Object.hasOwn(entry, 'state')) return null
  const value = entry.state
  return typeof value === 'string' && Object.hasOwn(READING_LABELS, value) ? (value as Reading) : null
}

/** True only for an exact entry: no wildcard, prefix or other action grants one. */
export function isGranted(actionId: string, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(actionId)
}

const isPending = (state: SessionState, unit: Unit): boolean =>
  buttonsOf(unit).some((button) => state.pendingActions.includes(button.actionId))

/**
 * Folds one session state into a unit's memory. A command that leaves
 * `pendingActions` ended in that state: with a fault when the state says why,
 * and otherwise with nothing learned, because only the model says where a
 * shade is. A scene that ended so, over a reading that never moved, is kept as
 * `unconfirmed` until the reading changes.
 */
function observe(memory: Memory, state: SessionState, unit: Unit): Memory {
  const feedback = state.feedback
  const feedbackId = feedback ? feedback.id : memory.feedbackId
  if (state.requestedViewId !== SHADES_VIEW_ID) return { ...IDLE, feedbackId }
  if (isPending(state, unit)) return { ...memory, inFlight: true, outcome: null, feedbackId }
  const reading = readShade(state, unit)
  let { outcome, last } = memory
  if (outcome && reading !== memory.before && (reading !== null || state.controlsEnabled)) outcome = null
  const sent = memory.inFlight ? memory.sent : null
  if (sent) {
    const fresh = feedback !== null && feedback.id !== memory.feedbackId
    // The session ends every command at once on a lost link or upstream, and reports only the first.
    const mine = fresh && (feedback.actionId === sent.actionId || feedback.reason === 'disconnected' || feedback.reason === 'unavailable')
    if (mine) outcome = feedback.reason
    else if (state.stale || state.epoch === null) outcome = 'disconnected'
    else if (!state.available) outcome = 'unavailable'
    else outcome = sent.target === null && reading === memory.before ? 'unconfirmed' : null
    last = sent.id
  }
  return { inFlight: false, sent: null, before: sent ? reading ?? memory.before : memory.before, outcome, last, feedbackId }
}

function viewOf(state: SessionState, memory: Memory, unit: Unit, capabilities: readonly string[]): ShadeView {
  const reading = readShade(state, unit)
  const base: ShadeView = { ...BLANK, reading, value: reading ? READING_LABELS[reading] : 'Unavailable' }
  const granted = buttonsOf(unit).filter((button) => isGranted(button.actionId, capabilities))
  if (granted.length === 0 || state.denied) return { ...base, status: 'denied', note: 'Not enabled here' }
  if (state.requestedViewId !== SHADES_VIEW_ID || state.viewId !== SHADES_VIEW_ID) return BLANK
  if (isPending(state, unit)) {
    return { ...base, status: 'pending', note: memory.sent ? `${memory.sent.label} sent` : 'Working', action: memory.sent?.id ?? null }
  }
  if (reading === null || !state.available) return BLANK
  if (state.stale || !state.controlsEnabled || state.phase !== 'live' || state.epoch === null) {
    return { ...base, status: 'stale', note: 'Last known' }
  }
  if (reading === 'opening' || reading === 'closing') return { ...base, status: 'moving' }
  // A single shade already where a button would send it has nothing to ask for.
  const enabled = granted.filter((button) => button.target !== reading).map((button) => button.id)
  const action = memory.last
  if (memory.outcome === 'unconfirmed') return { ...base, status: 'unconfirmed', note: 'Sent, not confirmed', action, enabled }
  if (memory.outcome) return { ...base, status: 'fault', note: FAULT_NOTES[memory.outcome], reason: memory.outcome, action, enabled }
  return { ...base, status: 'ready', enabled }
}

/**
 * Binds the controls to a session. They listen to every state the session
 * publishes and keep one memory per unit, so a command stays with the unit it
 * was sent to. They pass no optimistic overlay, and they never send without a
 * press, send a press twice or send anything again.
 */
export function createShades(session: ShadeSession, capabilities: readonly string[]): Shades {
  let latest: SessionState | null = null
  const memory: Record<Unit, Memory> = { kitchen: IDLE, dining: IDLE, one: IDLE, two: IDLE }
  const store = writable(BLANK_VIEW)

  const publish = () => {
    const state = latest
    if (state) store.set(Object.fromEntries(UNITS.map((unit) => [unit, viewOf(state, memory[unit], unit, capabilities)])) as ShadesView)
  }
  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    for (const unit of UNITS) memory[unit] = observe(memory[unit], state, unit)
    publish()
  })

  return {
    view: store,
    press(id) {
      const button = BUTTONS.find((candidate) => candidate.id === id)
      if (unsubscribe === null || !button) return false
      const { unit } = button
      const view = store.get()[unit]
      if (!view.enabled.includes(id)) return false
      // In flight from here: the session publishes while `command` runs.
      memory[unit] = { ...memory[unit], inFlight: true, sent: button, before: view.reading, outcome: null, last: null }
      const requestId = session.command(button.actionId, { ...button.args })
      if (requestId === null) memory[unit] = { ...memory[unit], inFlight: false, sent: null }
      publish()
      return requestId !== null
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
    },
  }
}
