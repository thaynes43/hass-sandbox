import type { FeedbackReason, PanelSession, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline speaker transport (OP1190): choose one of two speakers, then play or
 * pause the one chosen. Everything here is driven by an injected session and
 * made-up data. It is test code: nothing in `src/` imports it.
 */
export const TRANSPORT_VIEW_ID = 'rooms/kitchen'

export const SPEAKERS = ['kitchen', 'den'] as const
export type Speaker = (typeof SPEAKERS)[number]
export const SPEAKER_LABELS: Readonly<Record<Speaker, string>> = { kitchen: 'Kitchen', den: 'Den' }

const PLAYBACK_LABELS = { playing: 'Playing', paused: 'Paused', idle: 'Idle', buffering: 'Buffering' } as const
export type PlaybackState = keyof typeof PLAYBACK_LABELS

/** The one action a speaker may be sent. Its only argument is `{ playing: boolean }`. */
export const actionOf = (speaker: Speaker): string => `${speaker}.playback`

/** What the control needs from a session. `PanelSession` satisfies it as it is. */
export type TransportSession = Pick<PanelSession, 'state' | 'command'>

/**
 * All of these describe the selected speaker. Only `ready` and `fault` take a press.
 * - `denied`: this display was not given the speaker's action, or the gateway refused the display.
 * - `pending`: a command to this speaker is in flight, acknowledged or not.
 * - `missing`: the model has no valid entry for the speaker, the room is not the view shown, or upstream is down.
 * - `stale`: the session cannot take a command now, so the state shown is only the last one known.
 * - `buffering`: the speaker reports that it is buffering.
 * - `fault`: the last command this control sent to the speaker ended without a confirmation.
 */
export type TransportStatus = 'denied' | 'pending' | 'missing' | 'stale' | 'buffering' | 'fault' | 'ready'

export interface TransportView {
  selected: Speaker
  status: TransportStatus
  /** The state the model reports for the selected speaker. Never the state a command asked for. */
  playback: PlaybackState | null
  value: string
  note: string
  /** What a press would ask for, given the state observed. */
  action: 'Play' | 'Pause'
  /** Why the last command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  canPress: boolean
}

export interface Transport {
  readonly view: Readable<TransportView>
  /** Changes the speaker shown and pressed next. It sends nothing and moves no command in flight. */
  select(speaker: Speaker): boolean
  /** Sends at most one command, to the speaker selected now. True only when the session took it. */
  press(): boolean
  destroy(): void
}

/** What is remembered about one speaker between session states. */
interface Memory {
  /** The speaker's action was pending in the last state seen. */
  inFlight: boolean
  /** The command in flight was sent by this control, asking for this. Null when it sent none. */
  target: boolean | null
  fault: FeedbackReason | null
  /** The last feedback seen, so a later one is known to be new. */
  feedbackId: number | null
}

const IDLE: Memory = { inFlight: false, target: null, fault: null, feedbackId: null }

const FAULT_NOTES: Readonly<Record<FeedbackReason, string>> = {
  rejected: 'Not accepted',
  error: 'Failed',
  timeout: 'No confirmation',
  disconnected: 'Connection lost',
  unavailable: 'Not confirmed',
}

export const BLANK_VIEW: TransportView = {
  selected: 'kitchen',
  status: 'missing',
  playback: null,
  value: 'Unavailable',
  note: '',
  action: 'Play',
  reason: null,
  canPress: false,
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The state the authoritative model reports for a speaker, or null. The optimistic `display` model is never read. */
export function readSpeaker(state: SessionState, speaker: Speaker): PlaybackState | null {
  if (state.viewId !== TRANSPORT_VIEW_ID || state.requestedViewId !== TRANSPORT_VIEW_ID || state.denied) return null
  const model = state.model
  const entry = isRecord(model) && Object.hasOwn(model, speaker) ? model[speaker] : null
  if (!isRecord(entry) || !Object.hasOwn(entry, 'state')) return null
  const value = entry.state
  return typeof value === 'string' && Object.hasOwn(PLAYBACK_LABELS, value) ? (value as PlaybackState) : null
}

/**
 * Folds one session state into a speaker's memory. A command that leaves
 * `pendingActions` ended in that state: with a fault when the state says why,
 * and with nothing otherwise, because only the model says what is playing.
 */
function observe(memory: Memory, state: SessionState, speaker: Speaker): Memory {
  const feedback = state.feedback
  const feedbackId = feedback ? feedback.id : memory.feedbackId
  if (state.pendingActions.includes(actionOf(speaker))) return { ...memory, inFlight: true, fault: null, feedbackId }
  let fault = memory.fault
  if (memory.inFlight && memory.target !== null) {
    const fresh = feedback !== null && feedback.id !== memory.feedbackId
    // The session ends every command at once on a lost link or upstream, and reports only the first.
    const mine = fresh && (feedback.actionId === actionOf(speaker) || feedback.reason === 'disconnected' || feedback.reason === 'unavailable')
    if (mine) fault = feedback.reason
    else if (state.stale || state.epoch === null) fault = 'disconnected'
    else fault = state.available ? null : 'unavailable'
  }
  return { inFlight: false, target: null, fault, feedbackId }
}

/** True only for an exact entry: no wildcard, prefix or other speaker's action grants one. */
export function isGranted(speaker: Speaker, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(actionOf(speaker))
}

function viewOf(state: SessionState, memory: Memory, selected: Speaker, capabilities: readonly string[]): TransportView {
  const playback = readSpeaker(state, selected)
  const base: TransportView = {
    ...BLANK_VIEW,
    selected,
    playback,
    value: playback ? PLAYBACK_LABELS[playback] : 'Unavailable',
    action: playback === 'playing' ? 'Pause' : 'Play',
  }
  if (!isGranted(selected, capabilities) || state.denied) return { ...base, status: 'denied', note: 'Not enabled here' }
  if (state.pendingActions.includes(actionOf(selected))) {
    return { ...base, status: 'pending', note: memory.target === null ? 'Working' : memory.target ? 'Starting' : 'Pausing' }
  }
  if (playback === null || !state.available) return { ...base, playback: null, value: 'Unavailable', action: 'Play' }
  if (state.stale || !state.controlsEnabled || state.phase !== 'live' || state.epoch === null) {
    return { ...base, status: 'stale', note: 'Last known' }
  }
  if (playback === 'buffering') return { ...base, status: 'buffering' }
  if (memory.fault) return { ...base, status: 'fault', note: FAULT_NOTES[memory.fault], reason: memory.fault, canPress: true }
  return { ...base, status: 'ready', canPress: true }
}

/**
 * Binds the control to a session. It listens to every state the session
 * publishes and keeps one memory per speaker, so a command stays with the
 * speaker it was sent to whatever is selected afterwards. It passes no
 * optimistic overlay, and it never sends without a press or sends a press twice.
 */
export function createTransport(session: TransportSession, capabilities: readonly string[]): Transport {
  let selected: Speaker = 'kitchen'
  let latest: SessionState | null = null
  const memory: Record<Speaker, Memory> = { kitchen: IDLE, den: IDLE }
  const store = writable(BLANK_VIEW)

  const publish = () => {
    if (latest) store.set(viewOf(latest, memory[selected], selected, capabilities))
  }
  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    for (const speaker of SPEAKERS) memory[speaker] = observe(memory[speaker], state, speaker)
    publish()
  })

  return {
    view: store,
    select(speaker) {
      if (unsubscribe === null || !SPEAKERS.includes(speaker) || speaker === selected) return false
      selected = speaker
      publish()
      return true
    },
    press() {
      const view = store.get()
      if (unsubscribe === null || !view.canPress || view.playback === null) return false
      const speaker = view.selected
      const playing = view.playback !== 'playing'
      // In flight from here: the session publishes while `command` runs.
      memory[speaker] = { ...memory[speaker], inFlight: true, target: playing, fault: null }
      const requestId = session.command(actionOf(speaker), { playing })
      if (requestId === null) memory[speaker] = { ...memory[speaker], inFlight: false, target: null }
      publish()
      return requestId !== null
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
    },
  }
}
