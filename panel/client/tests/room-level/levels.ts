import type { PanelSession } from '../../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline room level list (OP1317): every light and fan reading of one room
 * view, each a slider that asks for one absolute level from 0 to 100. It is
 * driven by an injected session and synthetic data. It is test code: nothing in
 * `src/` imports it, and it does no I/O and starts no timer of its own.
 */
export const ROOM_VIEW_IDS: readonly string[] = [
  'shed', 'front-yard', 'back-yard', 'driveway-garage', 'entrance', 'kitchen-dining',
  'living-room', 'study-foyer', 'primary', 'cloffice', 'kids-bedrooms', 'bed-bath-beyond',
].map((room) => `rooms/${room}`)

export type LevelKind = 'light' | 'fan'

/** The only kind and group pairs that make a level reading. */
export const LEVEL_GROUPS: Readonly<Record<LevelKind, string>> = { light: 'lights', fan: 'fans' }

const ITEM_KEY = /^item_[0-9a-f]{24}$/

/** What the list needs from a session. `PanelSession` is what it is given. */
export type LevelSession = Pick<PanelSession, 'state' | 'command'>

/**
 * - `disabled`: this display was not given the level action of this reading. Nothing is ever sent.
 * - `unavailable`: the reading has no known level, or upstream is down.
 * - `stale`: the session cannot take a command now, so the reading is only the last one known.
 * - `pending`: a command is in flight, acknowledged or not. No second one is sent.
 * - `fault`: the command this list sent ended without a confirmation.
 * - `confirmed`: the gateway confirmed the command this list sent and the model reads the level asked for.
 * - `ready`: a release or a key sends one command.
 */
export type LevelStatus = 'ready' | 'pending' | 'confirmed' | 'fault' | 'disabled' | 'unavailable' | 'stale'

export interface LevelReading {
  /** The opaque model key. It is the only identity the client ever holds. */
  key: string
  kind: LevelKind
  label: string
  /** The authoritative level, 0 to 100, or null when it is not known. */
  percent: number | null
}

export interface LevelRow extends LevelReading {
  status: LevelStatus
  value: string
  note: string
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  canSet: boolean
  /** The level under a live drag. It is local only: nothing was sent for it. */
  preview: number | null
  /** The level the command this list sent asked for, while `status` is `pending`. */
  target: number | null
}

export interface LevelsView {
  viewId: string
  rows: readonly LevelRow[]
}

export type LevelStep = 'decrease' | 'increase' | 'min' | 'max'

export interface Levels {
  readonly view: Readable<LevelsView>
  /**
   * Starts a drag on a row at a level. The release that ends it sends nothing when, in between, the row
   * reported another level, left the view, went to another epoch or stopped taking a level, even if all
   * of that came back. Other rows and this row's label do not count. False when the row takes no drag.
   */
  begin(key: string, percent: number): boolean
  /** Moves the local preview of a live drag. Nothing is sent. */
  move(key: string, percent: number): void
  /** Ends a drag without sending. */
  cancel(key: string): void
  /** Ends a drag at a level. True only when the session took a command for it. */
  commit(key: string, percent?: number): boolean
  /** One key press: a step of one, or either end. True only when the session took a command for it. */
  step(key: string, step: LevelStep): boolean
  destroy(): void
}

type Outcome =
  | { status: 'confirmed'; target: number }
  | { status: 'awaiting'; target: number; epoch: number; entry: unknown }
  | { status: 'fault'; reason: FeedbackReason }

/** What is remembered about one row between session states. */
interface Memory {
  /** The action was pending in the last state seen. */
  inFlight: boolean
  /** The level the command sent here asked for. Null when this list sent none. */
  target: number | null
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

function isLevelKind(value: unknown): value is LevelKind {
  return typeof value === 'string' && Object.hasOwn(LEVEL_GROUPS, value)
}

function within(value: unknown, low: number, high: number): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= low && value <= high
}

/** True for a level a command may carry: a whole number from 0 to 100. */
export function isPercent(value: unknown): value is number {
  return within(value, 0, 100)
}

/** The level a light's raw brightness (1 to 255) is shown as. A lit light never shows 0. */
export function percentOfBrightness(brightness: number): number {
  return Math.max(1, Math.round((brightness * 100) / 255))
}

/** The raw brightness a positive level stands for. `percentOfBrightness` of it is that level again. */
export function brightnessOfPercent(percent: number): number {
  return Math.round((percent * 255) / 100)
}

/** The one action a reading may send. Holding the key grants nothing: only the allowlist does. */
export function actionIdOf(key: string): string {
  return `${key}.level`
}

/** True only for an exact entry: no wildcard, prefix, kind, power action or other reading's action grants a row. */
export function isGranted(key: string, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(actionIdOf(key))
}

/**
 * The level of one model entry. Off is 0 whatever brightness or speed is retained. On needs a valid
 * positive reading of its own kind. Anything else is not known, and nothing is assumed in its place.
 */
function percentOf(kind: LevelKind, state: unknown, attributes: unknown): number | null {
  if (state === 'off') return 0
  if (state !== 'on' || !isRecord(attributes)) return null
  if (kind === 'light') return within(attributes.brightness, 1, 255) ? percentOfBrightness(attributes.brightness) : null
  return within(attributes.percentage, 1, 100) ? attributes.percentage : null
}

/**
 * Reads the level readings of a room view from the authoritative model, in
 * model order. Nothing is read unless the model belongs to `viewId`, that view
 * is the one requested and it is one of the named rooms: the home view has none.
 * The optimistic `display` model is never read.
 */
export function readLevels(state: SessionState, viewId: string): LevelReading[] {
  if (!ROOM_VIEW_IDS.includes(viewId)) return []
  if (state.viewId !== viewId || state.requestedViewId !== viewId || state.denied) return []
  const model = state.model
  if (!isRecord(model)) return []
  const readings: LevelReading[] = []
  for (const key of Object.keys(model)) {
    const entry = model[key]
    if (!ITEM_KEY.test(key) || !isRecord(entry)) continue
    const { kind, group, label, state: value, attributes } = entry
    if (!isLevelKind(kind) || group !== LEVEL_GROUPS[kind]) continue
    if (typeof label !== 'string' || label.trim() === '') continue
    readings.push({ key, kind, label, percent: percentOf(kind, value, attributes) })
  }
  return readings
}

/**
 * Folds one session state into a row's memory. It must see every state the
 * session publishes, in order: an action that leaves `pendingActions` ended in
 * that state, and what else that state says tells how.
 */
function observe(memory: Memory, state: SessionState, key: string, percent: number | null, shown: boolean): Memory {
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
    } else if (percent === memory.target) {
      outcome = { status: 'confirmed', target: memory.target }
    } else if (percent !== null) {
      // The confirmation can precede the corresponding diff. The requested level is never shown early.
      outcome = { status: 'awaiting', target: memory.target, epoch: state.epoch, entry: state.model?.[key] }
    } else {
      outcome = null
    }
  } else if (memory.inFlight) {
    outcome = null
  }

  if (outcome?.status === 'awaiting') {
    // Diffs replace only the entries they contain. A different row changing
    // cannot establish a fresh starting level for this slider.
    if (state.stale || !state.available || !state.controlsEnabled || state.epoch !== outcome.epoch || percent === null) {
      outcome = null
    } else if (state.model?.[key] !== outcome.entry) {
      outcome = percent === outcome.target ? { status: 'confirmed', target: outcome.target } : null
    }
  }
  if (outcome?.status === 'confirmed') {
    // A confirmation is old news once the link drops or the model says otherwise.
    if (state.stale || percent !== outcome.target) outcome = null
  } else if (outcome && !shown) {
    outcome = null
  }
  return { inFlight: false, target: null, outcome, feedbackId }
}

const textOf = (percent: number | null) => (percent === null ? 'Unavailable' : percent === 0 ? 'Off' : `${percent}%`)

/** What one row shows for one session state. Pure: it sends nothing and keeps nothing. */
function rowOf(reading: LevelReading, state: SessionState, memory: Memory, granted: boolean): LevelRow {
  const base = { ...reading, value: textOf(reading.percent), reason: null, canSet: false, preview: null, target: null }
  if (!granted) return { ...base, status: 'disabled', note: 'Not enabled here' }
  // A command this list sent stays pending until a session state ends it.
  if (state.pendingActions.includes(actionIdOf(reading.key)) || (memory.inFlight && memory.target !== null)) {
    const target = memory.target
    const note = target === null ? 'Working' : target === 0 ? 'Turning off' : `Setting ${target}%`
    return { ...base, status: 'pending', note, target }
  }
  if (reading.percent === null || !state.available) {
    return { ...base, percent: null, value: 'Unavailable', status: 'unavailable', note: 'Unavailable' }
  }
  if (state.stale || !state.controlsEnabled || state.phase !== 'live' || state.epoch === null) {
    return { ...base, status: 'stale', note: 'Last known' }
  }
  if (memory.outcome?.status === 'fault') {
    const reason = memory.outcome.reason
    return { ...base, status: 'fault', note: FAULT_NOTES[reason], reason, canSet: true }
  }
  if (memory.outcome?.status === 'confirmed') return { ...base, status: 'confirmed', note: 'Confirmed', canSet: true }
  return { ...base, status: 'ready', note: '', canSet: true }
}

/** A drag: the level and epoch it is good for, or null once it was cancelled, and where the finger is. */
interface Drag {
  good: string | null
  preview: number
}

/**
 * Binds the level list of one room view to a session and one grant. It listens
 * to every state the session publishes, sends `{ percent }` with the absolute
 * level asked for, passes no optimistic overlay, and never sends without a
 * release or a key, for no change, or twice.
 */
export function createLevels(session: LevelSession, capabilities: readonly string[], viewId: string): Levels {
  let latest: SessionState | null = null
  const memory = new Map<string, Memory>()
  const store = writable<LevelsView>({ viewId, rows: [] })
  const drags = new Map<string, Drag>()
  const rowAt = (key: string) => store.get().rows.find((row) => row.key === key)
  /** The level and epoch a drag on this row is good for now, or null when the row takes no level. */
  const goodFor = (row: LevelRow | undefined): string | null =>
    row?.canSet && latest ? `${latest.epoch}/${row.percent}` : null

  const publish = () => {
    const state = latest
    if (!state) return
    const rows = readLevels(state, viewId).map((reading) =>
      rowOf(reading, state, memory.get(reading.key) ?? IDLE, isGranted(reading.key, capabilities)),
    )
    // Every state passes through here, so a change that is later undone still cancels.
    for (const [key, drag] of drags) {
      if (drag.good !== goodFor(rows.find((row) => row.key === key))) drag.good = null
    }
    store.set({
      viewId,
      rows: rows.map((row) => {
        const drag = drags.get(row.key)
        if (!drag?.good) return row
        const note = drag.preview === row.percent ? '' : drag.preview === 0 ? 'Release to turn off' : `Release to set ${drag.preview}%`
        return { ...row, preview: drag.preview, note }
      }),
    })
  }

  /** Sends one absolute level for a row that can take it. Never for the level it already reads. */
  const send = (key: string, percent: number): boolean => {
    const row = rowAt(key)
    if (unsubscribe === null || !row || !row.canSet || row.percent === null || !isPercent(percent)) return false
    if (!isGranted(key, capabilities) || latest?.epoch == null || percent === row.percent) return false
    // In flight from here: the session publishes while `command` runs, and a result may land in the same call.
    memory.set(key, { ...(memory.get(key) ?? IDLE), inFlight: true, target: percent, outcome: null })
    const requestId = session.command(actionIdOf(key), { percent })
    if (requestId === null) memory.set(key, { ...(memory.get(key) ?? IDLE), inFlight: false, target: null })
    publish()
    return requestId !== null
  }

  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    const readings = new Map(readLevels(state, viewId).map((reading) => [reading.key, reading]))
    for (const key of new Set([...memory.keys(), ...readings.keys()])) {
      const reading = readings.get(key)
      const next = observe(memory.get(key) ?? IDLE, state, key, reading?.percent ?? null, reading !== undefined)
      // A row that is gone and has nothing in flight or to report is forgotten.
      if (!reading && !next.inFlight && !next.outcome) memory.delete(key)
      else memory.set(key, next)
    }
    publish()
  })

  return {
    view: store,
    begin(key, percent) {
      if (unsubscribe === null) return false
      drags.delete(key)
      const good = isPercent(percent) ? goodFor(rowAt(key)) : null
      if (good === null) return false
      drags.set(key, { good, preview: percent })
      publish()
      return true
    },
    move(key, percent) {
      const drag = drags.get(key)
      if (!drag?.good || !isPercent(percent) || drag.preview === percent) return
      drag.preview = percent
      publish()
    },
    cancel(key) {
      if (drags.delete(key)) publish()
    },
    commit(key, percent) {
      // A release ends its drag either way. One with no live drag sends nothing.
      const drag = drags.get(key)
      drags.delete(key)
      const target = percent === undefined ? drag?.preview : percent
      const sent = drag?.good && isPercent(target) ? send(key, target) : false
      if (drag && !sent) publish()
      return sent
    },
    step(key, step) {
      // A key stands alone, and never competes with a finger on the same row.
      const row = rowAt(key)
      if (drags.has(key) || !row || row.percent === null) return false
      // A confirmed request can still be ahead of the displayed reading.
      // An absolute drag or endpoint remains unambiguous during that interval.
      if ((step === 'increase' || step === 'decrease') && memory.get(key)?.outcome?.status === 'awaiting') return false
      const target = step === 'min' ? 0 : step === 'max' ? 100 : row.percent + (step === 'increase' ? 1 : -1)
      return send(key, Math.min(100, Math.max(0, target)))
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
      drags.clear()
    },
  }
}
