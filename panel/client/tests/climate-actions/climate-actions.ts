import type { Model } from '../../src/core/protocol.ts'
import type { PanelSession } from '../../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline thermostat actions (OP1221): four modes and one-degree setpoint
 * steps for each of two independent zones. Everything here is driven by an
 * injected session and made-up data. It is test code: nothing in `src/` imports it.
 */
export const CLIMATE_VIEW_ID = 'home'
/** Whole degrees by default. Half-degree steps require an explicit adapter choice. */
export const MIN_TARGET = 55
export const MAX_TARGET = 85
/** In auto, the high setpoint stays at least this far above the low one. */
export const MIN_GAP = 2
export const STEP = 1
export type Increment = 1 | 0.5

export const ZONES = [1, 2] as const
export type Zone = (typeof ZONES)[number]
/** In the order the reference view lists them. */
export const MODES = ['off', 'heat', 'cool', 'auto'] as const
export type Mode = (typeof MODES)[number]
export const STEPS = ['down', 'up', 'low-down', 'low-up', 'high-down', 'high-up'] as const
export type Step = (typeof STEPS)[number]
export const KINDS = ['mode', 'set'] as const
export type Kind = (typeof KINDS)[number]

export const MODE_LABELS: Readonly<Record<Mode, string>> = { off: 'Off', heat: 'Heat', cool: 'Cool', auto: 'Auto' }
const STEP_LABELS: Readonly<Record<Step, string>> = {
  down: 'Target down', up: 'Target up', 'low-down': 'Low down', 'low-up': 'Low up', 'high-down': 'High down', 'high-up': 'High up',
}

export type ClimateReading =
  | { mode: 'off'; current: number }
  | { mode: 'heat' | 'cool'; current: number; target: number }
  | { mode: 'auto'; current: number; low: number; high: number }

interface ButtonBase {
  /** Also the button's `data-testid`. */
  id: string
  zone: Zone
  label: string
  actionId: string
}
export type ClimateButton = (ButtonBase & { kind: 'mode'; mode: Mode }) | (ButtonBase & { kind: 'set'; step: Step })

/** Every button there is. Nothing else is ever sent. */
export const BUTTONS: readonly ClimateButton[] = ZONES.flatMap((zone): ClimateButton[] => [
  ...MODES.map((mode) => ({ id: `zone${zone}-${mode}`, zone, label: MODE_LABELS[mode], actionId: `zone${zone}.mode`, kind: 'mode' as const, mode })),
  ...STEPS.map((step) => ({ id: `zone${zone}-${step}`, zone, label: STEP_LABELS[step], actionId: `zone${zone}.set`, kind: 'set' as const, step })),
])
export const buttonsOf = (zone: Zone): ClimateButton[] => BUTTONS.filter((button) => button.zone === zone)

/** What the controls need from a session. `PanelSession` satisfies it as it is. */
export type ClimateSession = Pick<PanelSession, 'state' | 'command'>

/**
 * One per zone. Only `ready` and `fault` take a press.
 * - `denied`: this display was given neither of the zone's actions, or the gateway refused the display.
 * - `unavailable`: the model has no valid entry for the zone, or home is not the view shown.
 * - `pending`: a command to the zone is in flight, acknowledged or not. It holds the whole zone.
 * - `stale`: the session cannot take a command now, so what is shown is only the last reading known.
 * - `fault`: the last command these controls sent for this zone ended without a confirmation.
 */
export type ZoneStatus = 'denied' | 'unavailable' | 'pending' | 'stale' | 'fault' | 'ready'

export interface ZoneView {
  status: ZoneStatus
  /** The zone the model reports. Never what a command asked for. */
  reading: ClimateReading | null
  label: string
  note: string
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  /** The ID of the button the status is about, while it is `pending` for a press made here or `fault`. */
  action: string | null
  /** The IDs of the buttons that take a press now. */
  enabled: readonly string[]
}
export type ZonesView = Readonly<Record<Zone, ZoneView>>

type Source = 'pointer' | 'space'
export interface ClimateActions {
  readonly view: Readable<ZonesView>
  /**
   * Marks the start of a gesture on the button with this ID: a pointer or key going down. The press that
   * ends it is dropped when, in between, the zone reported another mode or setpoint or the button stopped
   * taking a press, even if all of that came back. The measured temperature and the other zone do not count.
   */
  hold(id: string, source: Source): void
  cancel(id: string, source: Source): void
  /** Handles one press of the button with this ID. True only when the session took a command for it. */
  press(id: string, source?: Source): boolean
  destroy(): void
}

/** What is remembered about one zone between session states. */
interface Memory {
  /** The button these controls sent the command in flight for. */
  sent: string | null
  /** How the last command sent here failed, for which button, and the mode and setpoints reported when it did. */
  fault: { reason: FeedbackReason; id: string; key: string } | null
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

const BLANK: ZoneView = { status: 'unavailable', reading: null, label: 'Unavailable', note: '', reason: null, action: null, enabled: [] }
export const BLANK_VIEW: ZonesView = { 1: BLANK, 2: BLANK }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

const isSetpoint = (value: unknown, increment: Increment): value is number =>
  typeof value === 'number' && (increment === 1 || increment === 0.5) && Number.isInteger(value / increment) && value >= MIN_TARGET && value <= MAX_TARGET
const isRange = (low: unknown, high: unknown, increment: Increment): boolean => isSetpoint(low, increment) && isSetpoint(high, increment) && high - low >= MIN_GAP

/**
 * The zone the authoritative model reports, or null. The optimistic `display`
 * model is never read. An entry is taken only in the exact shape of its mode:
 * a setpoint the mode does not have makes the entry invalid, as does one that
 * is missing, off-step, out of range or closer than the gap.
 */
export function readZone(state: SessionState, zone: Zone, increment: Increment = STEP): ClimateReading | null {
  if (state.viewId !== CLIMATE_VIEW_ID || state.requestedViewId !== CLIMATE_VIEW_ID || state.denied) return null
  const key = `zone${zone}`
  const entry = isRecord(state.model) && Object.hasOwn(state.model, key) ? state.model[key] : null
  if (!isRecord(entry)) return null
  const { mode, current } = entry
  if (typeof current !== 'number' || !Number.isFinite(current) || current < -40 || current > 140) return null
  const keys = Object.keys(entry)
  if (!keys.includes('mode') || !keys.includes('current')) return null
  if (mode === 'off') return keys.length === 2 ? { mode, current } : null
  if (mode === 'heat' || mode === 'cool') {
    const { target } = entry
    return keys.length === 3 && keys.includes('target') && isSetpoint(target, increment) ? { mode, current, target } : null
  }
  if (mode === 'auto' && keys.length === 4 && keys.includes('low') && keys.includes('high')) {
    const { low, high } = entry
    return isRange(low, high, increment) ? { mode, current, low: low as number, high: high as number } : null
  }
  return null
}

/** True only for an exact entry: no wildcard, prefix or other action grants one. */
export function isGranted(actionId: string, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(actionId)
}

/**
 * The args one press of this button asks for on this reading, or null when it
 * asks for nothing: the mode already reported, a step the mode does not have,
 * or a step past a limit or inside the gap. A mode press carries `{ mode }`
 * only, and a step `{ target }` or `{ low, high }` only.
 */
export function requestOf(button: ClimateButton, reading: ClimateReading, increment: Increment = STEP): Model | null {
  if (button.kind === 'mode') return button.mode === reading.mode ? null : { mode: button.mode }
  const delta = button.step.endsWith('up') ? increment : -increment
  const side = button.step.startsWith('low') ? 'low' : button.step.startsWith('high') ? 'high' : 'target'
  if (reading.mode === 'heat' || reading.mode === 'cool') {
    const target = reading.target + delta
    return side === 'target' && isSetpoint(target, increment) ? { target } : null
  }
  if (reading.mode === 'auto' && side !== 'target') {
    const low = reading.low + (side === 'low' ? delta : 0)
    const high = reading.high + (side === 'high' ? delta : 0)
    return isRange(low, high, increment) ? { low, high } : null
  }
  return null
}

/** A whole degree as it is, anything else to one decimal. */
export function formatDegrees(value: number): string {
  return `${Number(value.toFixed(1))}°`
}

/** The mode and setpoints of a reading. The measured temperature is not part of it. */
const keyOf = (reading: ClimateReading | null): string =>
  reading ? JSON.stringify([reading.mode, 'target' in reading ? reading.target : null, 'low' in reading ? [reading.low, reading.high] : null]) : ''
const inView = (state: SessionState): boolean => state.requestedViewId === CLIMATE_VIEW_ID && state.viewId === CLIMATE_VIEW_ID
const canSend = (state: SessionState): boolean =>
  inView(state) && !state.denied && state.available && !state.stale && state.controlsEnabled && state.phase === 'live' && state.epoch !== null
const isPending = (state: SessionState, zone: Zone): boolean =>
  KINDS.some((kind) => state.pendingActions.includes(`zone${zone}.${kind}`))
const labelOf = (id: string | null): string => BUTTONS.find((button) => button.id === id)?.label ?? ''

function viewOf(state: SessionState, memory: Memory, zone: Zone, capabilities: readonly string[], increment: Increment): ZoneView {
  const reading = readZone(state, zone, increment)
  const base: ZoneView = reading ? { ...BLANK, reading, label: MODE_LABELS[reading.mode] } : BLANK
  const granted = KINDS.filter((kind) => isGranted(`zone${zone}.${kind}`, capabilities))
  if (granted.length === 0 || state.denied) return { ...base, status: 'denied', note: 'Not enabled here' }
  if (!inView(state)) return BLANK
  if (isPending(state, zone)) {
    return { ...base, status: 'pending', note: memory.sent ? `${labelOf(memory.sent)} sent` : 'Working', action: memory.sent }
  }
  if (!reading) return BLANK
  if (!canSend(state)) return { ...base, status: 'stale', note: 'Last known' }
  const enabled = buttonsOf(zone)
    .filter((button) => granted.includes(button.kind) && requestOf(button, reading, increment) !== null)
    .map((button) => button.id)
  const fault = memory.fault
  if (fault) return { ...base, status: 'fault', note: FAULT_NOTES[fault.reason], reason: fault.reason, action: fault.id, enabled }
  return { ...base, status: 'ready', enabled }
}

/**
 * Binds the controls to a session. They listen to every state the session
 * publishes and keep one memory per zone, so a press stays with the zone it
 * was made on. They pass no optimistic overlay, and they never send without a
 * press, send a press twice or send anything again. Each request is worked
 * out from the reading the model holds at the press, not from an earlier one.
 */
export function createClimateActions(session: ClimateSession, capabilities: readonly string[], increment: Increment = STEP): ClimateActions {
  let latest: SessionState | null = null
  const idle = (): Memory => ({ sent: null, fault: null, feedbackId: null })
  const memory: Record<Zone, Memory> = { 1: idle(), 2: idle() }
  const store = writable(BLANK_VIEW)
  // A standalone click (assistive activation or Enter) never consumes a touch or Space gesture.
  const holds = { pointer: new Map<string, string | null>(), space: new Map<string, string | null>() }
  const zoneOf = (id: string): Zone | undefined => BUTTONS.find((button) => button.id === id)?.zone
  /** The mode and setpoints a gesture on this button is good for now, or null when the button takes no press. */
  const holdKey = (id: string, zone: Zone): string | null => {
    const view = store.get()[zone]
    return view.enabled.includes(id) ? latest?.epoch + keyOf(view.reading) : null
  }

  const publish = () => {
    const state = latest
    if (!state) return
    store.set(Object.fromEntries(ZONES.map((zone) => [zone, viewOf(state, memory[zone], zone, capabilities, increment)])) as ZonesView)
    // Every state passes through here, so a change that is later undone still cancels.
    for (const active of Object.values(holds)) {
      for (const [id, key] of active) {
        const zone = zoneOf(id)
        if (zone && key !== holdKey(id, zone)) active.set(id, null)
      }
    }
  }

  /** Folds one session state into a zone's memory. */
  const observe = (state: SessionState, zone: Zone) => {
    const zoneMemory = memory[zone]
    const feedback = state.feedback
    const reading = readZone(state, zone, increment)
    // Only the action sent here can resolve this press. Another consumer may hold the zone.
    const actionId = BUTTONS.find((button) => button.id === zoneMemory.sent)?.actionId
    // A fault is about the mode and setpoints it happened on. Any other reading of the zone ends it.
    if (zoneMemory.fault && reading && keyOf(reading) !== zoneMemory.fault.key) zoneMemory.fault = null
    if (state.requestedViewId !== CLIMATE_VIEW_ID) {
      zoneMemory.sent = null
      zoneMemory.fault = null
    } else if (zoneMemory.sent && actionId && !state.pendingActions.includes(actionId)) {
      // The command sent here left `pendingActions`: it ended in this state, with a fault when the state says why.
      const id = zoneMemory.sent
      const fresh = feedback !== null && feedback.id !== zoneMemory.feedbackId
      // The session ends every command at once on a lost link or upstream, and reports only the first.
      const mine = fresh && (feedback.actionId === actionId || feedback.reason === 'disconnected' || feedback.reason === 'unavailable')
      const reason: FeedbackReason | null = mine
        ? feedback.reason
        : state.stale || state.epoch === null ? 'disconnected' : !state.available ? 'unavailable' : null
      zoneMemory.fault = reason ? { reason, id, key: keyOf(reading) } : null
      zoneMemory.sent = null
    }
    if (feedback) zoneMemory.feedbackId = feedback.id
  }

  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    for (const zone of ZONES) observe(state, zone)
    publish()
  })

  return {
    view: store,
    hold(id, source) {
      const zone = zoneOf(id)
      if (unsubscribe !== null && zone) holds[source].set(id, holdKey(id, zone))
    },
    cancel(id, source) {
      holds[source].delete(id)
    },
    press(id, source) {
      const button = BUTTONS.find((candidate) => candidate.id === id)
      const state = latest
      // A press ends its gesture either way. One with no gesture, such as a scripted click, stands alone.
      const cancelled = source && !holds[source].get(id)
      if (source) holds[source].delete(id)
      if (unsubscribe === null || !button || !state || cancelled) return false
      const view = store.get()[button.zone]
      const reading = view.reading
      if (!reading || !view.enabled.includes(button.id) || state.epoch === null) return false
      const args = requestOf(button, reading, increment)
      if (args === null) return false
      const zoneMemory = memory[button.zone]
      // In flight from here: the session publishes while `command` runs.
      zoneMemory.sent = button.id
      zoneMemory.fault = null
      const requestId = session.command(button.actionId, args)
      if (requestId === null) zoneMemory.sent = null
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

/** The setpoints a zone can show, each with the steps that move it. Only those of the reported mode are shown. */
export const SETPOINTS = [
  { side: 'target', label: 'Target', down: 'down', up: 'up' },
  { side: 'low', label: 'Low', down: 'low-down', up: 'low-up' },
  { side: 'high', label: 'High', down: 'high-down', up: 'high-up' },
] as const
export type Side = (typeof SETPOINTS)[number]['side']

/** The setpoint a reading reports on this side, or null when its mode has none there. */
export function setpointOf(reading: ClimateReading | null, side: Side): number | null {
  if (!reading || reading.mode === 'off') return null
  if (reading.mode === 'auto') return side === 'low' ? reading.low : side === 'high' ? reading.high : null
  return side === 'target' ? reading.target : null
}
