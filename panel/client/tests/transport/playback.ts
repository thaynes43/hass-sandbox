import type { PanelSession } from '../../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../../src/core/session.ts'
import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline speaker transport (OP1190): choose one of two speakers, then play or
 * pause the one chosen, and step its volume (OP1225). Everything here is driven by an injected session and
 * made-up data. It is test code: nothing in `src/` imports it.
 */
export const TRANSPORT_VIEW_ID = 'rooms/kitchen'

export const SPEAKERS = ['kitchen', 'den'] as const
export type Speaker = (typeof SPEAKERS)[number]
export const SPEAKER_LABELS: Readonly<Record<Speaker, string>> = { kitchen: 'Kitchen', den: 'Den' }

const PLAYBACK_LABELS = { playing: 'Playing', paused: 'Paused', idle: 'Idle', buffering: 'Buffering' } as const
export type PlaybackState = keyof typeof PLAYBACK_LABELS

/** The playback action of a speaker. Its only argument is `{ playing: boolean }`. */
export const actionOf = (speaker: Speaker): string => `${speaker}.playback`

/** The volume action of a speaker (OP1225), granted apart from playback. It carries the observed level and the requested step. */
export const volumeActionOf = (speaker: Speaker): string => `${speaker}.volume`

/** One step moves the reported level by this much, kept within 0 to 100. */
export const VOLUME_STEP = 5
export type VolumeDirection = 1 | -1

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

/**
 * The volume of the selected speaker. `status` reads as it does for playback, with two additions:
 * `missing` also covers a speaker that reports no valid volume or no valid
 * playback state, and `pending` and `fault` are about volume commands only.
 */
export interface VolumeView {
  status: TransportStatus
  /** The level the model reports, 0 to 100. Never the level a step asked for, and never a stand-in for a missing one. */
  level: number | null
  /** The reported level as text, such as `35%`, or `--` when there is none. */
  value: string
  note: string
  /** Why the last volume command failed, while `status` is `fault`. */
  reason: FeedbackReason | null
  /** The level a step up would ask for. Null when a step up is not taken. */
  up: number | null
  /** The level a step down would ask for. Null when a step down is not taken. */
  down: number | null
}

/** What a gesture was looking at. A step that names it is taken only while it is still what is shown. */
export interface VolumeSeen {
  speaker: Speaker
  level: number
}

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
  /** Null when this display holds no volume action at all, and then no volume control is shown. */
  volume: VolumeView | null
}

export interface Transport {
  readonly view: Readable<TransportView>
  /** Changes the speaker shown and pressed next. It sends nothing and moves no command in flight. */
  select(speaker: Speaker): boolean
  /** Sends at most one command, to the speaker selected now. True only when the session took it. */
  press(): boolean
  /**
   * Sends at most one volume command, `{ from, level }`, to the speaker selected now:
   * the reported level moved one step and kept within 0 to 100. True only when
   * the session took it. Nothing is sent for a level already reported, or when
   * `seen` is given and is no longer the speaker and level shown.
   */
  step(direction: VolumeDirection, seen?: VolumeSeen): boolean
  destroy(): void
}

/** What is remembered about one action of one speaker between session states. */
interface Memory<Target> {
  /** The action was pending in the last state seen. */
  inFlight: boolean
  /** The command in flight was sent by this control, asking for this. Null when it sent none. */
  target: Target | null
  fault: FeedbackReason | null
  /** The last feedback seen, so a later one is known to be new. */
  feedbackId: number | null
}

const IDLE = { inFlight: false, target: null, fault: null, feedbackId: null } as const

const FAULT_NOTES: Readonly<Record<FeedbackReason, string>> = {
  interrupted: 'Interrupted by Stop',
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
  volume: null,
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The state the authoritative model reports for a speaker, or null. The optimistic `display` model is never read. */
export function readSpeaker(state: SessionState, speaker: Speaker): PlaybackState | null {
  const entry = entryOf(state, speaker)
  if (entry === null || !Object.hasOwn(entry, 'state')) return null
  const value = entry.state
  return typeof value === 'string' && Object.hasOwn(PLAYBACK_LABELS, value) ? (value as PlaybackState) : null
}

/** The level the authoritative model reports for a speaker: an integer from 0 to 100, or null. Nothing else is read as a level. */
export function readVolume(state: SessionState, speaker: Speaker): number | null {
  const entry = entryOf(state, speaker)
  if (entry === null || Object.keys(entry).length !== 2 || !Object.hasOwn(entry, 'volume')) return null
  const value = entry.volume
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= 100 ? value : null
}

function entryOf(state: SessionState, speaker: Speaker): Record<string, unknown> | null {
  if (state.viewId !== TRANSPORT_VIEW_ID || state.requestedViewId !== TRANSPORT_VIEW_ID || state.denied) return null
  const model = state.model
  const entry = isRecord(model) && Object.hasOwn(model, speaker) ? model[speaker] : null
  return isRecord(entry) ? entry : null
}

/**
 * Folds one session state into the memory of one action. A command that leaves
 * `pendingActions` ended in that state: with a fault when the state says why,
 * and with nothing otherwise, because only the model says what is playing and how loud.
 */
function observe<Target>(memory: Memory<Target>, state: SessionState, actionId: string): Memory<Target> {
  const feedback = state.feedback
  const feedbackId = feedback ? feedback.id : memory.feedbackId
  if (state.pendingActions.includes(actionId)) return { ...memory, inFlight: true, fault: null, feedbackId }
  let fault = memory.fault
  if (memory.inFlight && memory.target !== null) {
    const fresh = feedback !== null && feedback.id !== memory.feedbackId
    // The session ends every command at once on a lost link or upstream, and reports only the first.
    const mine = fresh && (feedback.actionId === actionId || feedback.reason === 'disconnected' || feedback.reason === 'unavailable')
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

/** The same exact match for the volume action. A playback grant is not a volume grant, nor the reverse. */
export function isVolumeGranted(speaker: Speaker, capabilities: readonly string[]): boolean {
  return Array.isArray(capabilities) && capabilities.includes(volumeActionOf(speaker))
}

function sessionIsStale(state: SessionState): boolean {
  return state.stale || !state.controlsEnabled || state.phase !== 'live' || state.epoch === null
}

function volumeOf(state: SessionState, memory: Memory<VolumeDirection>, selected: Speaker, capabilities: readonly string[]): VolumeView | null {
  if (!SPEAKERS.some((speaker) => isVolumeGranted(speaker, capabilities))) return null
  const playback = readSpeaker(state, selected)
  const level = readVolume(state, selected)
  const base: VolumeView = { status: 'missing', level, value: level === null ? '--' : `${level}%`, note: '', reason: null, up: null, down: null }
  if (!isVolumeGranted(selected, capabilities) || state.denied) return { ...base, status: 'denied', note: 'Not enabled here' }
  if (state.pendingActions.includes(volumeActionOf(selected))) {
    return { ...base, status: 'pending', note: memory.target === null ? 'Working' : memory.target > 0 ? 'Raising' : 'Lowering' }
  }
  if (playback === null || level === null || !state.available) return { ...base, level: null, value: '--' }
  if (sessionIsStale(state)) return { ...base, status: 'stale', note: 'Last known' }
  if (playback === 'buffering') return { ...base, status: 'buffering' }
  // A step that would ask for the level already reported is not offered.
  const up = level < 100 ? Math.min(100, level + VOLUME_STEP) : null
  const down = level > 0 ? Math.max(0, level - VOLUME_STEP) : null
  if (memory.fault) return { ...base, status: 'fault', note: FAULT_NOTES[memory.fault], reason: memory.fault, up, down }
  return { ...base, status: 'ready', up, down }
}

function viewOf(
  state: SessionState,
  memory: Memory<boolean>,
  level: Memory<VolumeDirection>,
  selected: Speaker,
  capabilities: readonly string[],
): TransportView {
  const playback = readSpeaker(state, selected)
  const base: TransportView = {
    ...BLANK_VIEW,
    selected,
    playback,
    value: playback ? PLAYBACK_LABELS[playback] : 'Unavailable',
    action: playback === 'playing' ? 'Pause' : 'Play',
    volume: volumeOf(state, level, selected, capabilities),
  }
  if (!isGranted(selected, capabilities) || state.denied) return { ...base, status: 'denied', note: 'Not enabled here' }
  if (state.pendingActions.includes(actionOf(selected))) {
    return { ...base, status: 'pending', note: memory.target === null ? 'Working' : memory.target ? 'Starting' : 'Pausing' }
  }
  if (playback === null || !state.available) return { ...base, playback: null, value: 'Unavailable', action: 'Play' }
  if (sessionIsStale(state)) return { ...base, status: 'stale', note: 'Last known' }
  if (playback === 'buffering') return { ...base, status: 'buffering' }
  if (memory.fault) return { ...base, status: 'fault', note: FAULT_NOTES[memory.fault], reason: memory.fault, canPress: true }
  return { ...base, status: 'ready', canPress: true }
}

/**
 * Binds the control to a session. It listens to every state the session
 * publishes and keeps one memory per speaker and action, so a command stays with the
 * speaker it was sent to whatever is selected afterwards. It passes no
 * optimistic overlay, and it never sends without a press or sends a press twice.
 */
export function createTransport(session: TransportSession, capabilities: readonly string[]): Transport {
  let selected: Speaker = 'kitchen'
  let latest: SessionState | null = null
  const memory: Record<Speaker, Memory<boolean>> = { kitchen: IDLE, den: IDLE }
  const levels: Record<Speaker, Memory<VolumeDirection>> = { kitchen: IDLE, den: IDLE }
  const store = writable(BLANK_VIEW)

  const publish = () => {
    if (latest) store.set(viewOf(latest, memory[selected], levels[selected], selected, capabilities))
  }
  let unsubscribe: (() => void) | null = session.state.subscribe((state) => {
    latest = state
    for (const speaker of SPEAKERS) {
      memory[speaker] = observe(memory[speaker], state, actionOf(speaker))
      levels[speaker] = observe(levels[speaker], state, volumeActionOf(speaker))
    }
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
    step(direction, seen) {
      const view = store.get()
      const volume = view.volume
      if (unsubscribe === null || volume === null || (direction !== 1 && direction !== -1)) return false
      const level = direction === 1 ? volume.up : volume.down
      if (level === null || volume.level === null) return false
      const speaker = view.selected
      if (seen !== undefined && (seen.speaker !== speaker || seen.level !== volume.level)) return false
      levels[speaker] = { ...levels[speaker], inFlight: true, target: direction, fault: null }
      const requestId = session.command(volumeActionOf(speaker), { from: volume.level, level })
      if (requestId === null) levels[speaker] = { ...levels[speaker], inFlight: false, target: null }
      publish()
      return requestId !== null
    },
    destroy() {
      unsubscribe?.()
      unsubscribe = null
    },
  }
}
