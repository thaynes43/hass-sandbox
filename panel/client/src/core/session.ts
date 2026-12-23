import {
  HELLO_VIEW_ID,
  PROTOCOL_VERSION,
  isModel,
  parseServerMessage,
  type ClientMessage,
  type CommandMessage,
  type DiffMessage,
  type HeartbeatMessage,
  type Model,
  type ResultMessage,
  type SnapshotMessage,
} from './protocol.ts'
import { writable, type Readable } from './store.ts'
import { ROOMS } from './router.ts'
import { toWireMetrics } from './telemetry.ts'

export interface Socket {
  send(text: string): void
  close(): void
}

export interface SocketHandlers {
  onOpen(): void
  onMessage(text: string): void
  /** `code` is the WebSocket close code, when the transport learned one. */
  onClose(code?: number): void
}

/** Opens one connection attempt. The transport reports back through the handlers. */
export type Connect = (handlers: SocketHandlers) => Socket

export interface Timings {
  /** First retry delay. Doubles per failed attempt up to the cap. */
  backoffBaseMs: number
  /** Upper bound for the delay between attempts, jitter included. */
  backoffCapMs: number
  /**
   * A connect, or a view request, that yields no snapshot in this time is abandoned.
   * It is also how long the client waits for the recovery snapshot after upstream
   * returns before it asks for one itself.
   */
  attemptTimeoutMs: number
  /** No valid inbound frame for this long means liveness is lost. */
  livenessTimeoutMs: number
  /** A command with no terminal result in this time reverts. */
  commandTimeoutMs: number
  /** How long command feedback stays up. */
  feedbackMs: number
}

/**
 * How long a view asked for on a healthy link may take before the display says that it waits.
 * The gateway answers from memory within a frame or two. This is far past that, and far short
 * of a dropped link.
 */
export const GRACE_MS = 1000

export const DEFAULT_TIMINGS: Timings = {
  backoffBaseMs: 250,
  backoffCapMs: 2000,
  attemptTimeoutMs: 5000,
  livenessTimeoutMs: 8000,
  commandTimeoutMs: 3000,
  feedbackMs: 5000,
}

/**
 * Close codes that mean the gateway refused this display rather than the link
 * failing: policy violation (1008) and the application codes for no session
 * (4401) and not allowed (4403).
 */
export const DENIED_CLOSE_CODES: readonly number[] = [1008, 4401, 4403]

export type Phase = 'connecting' | 'syncing' | 'live' | 'offline'
export type FeedbackReason = 'rejected' | 'error' | 'interrupted' | 'timeout' | 'disconnected' | 'unavailable'

export interface Feedback {
  id: number
  actionId: string
  reason: FeedbackReason
}

export interface SessionStats {
  reconnects: number
  lastReconnectMs: number | null
  resyncs: number
  dropped: number
}

export interface ReadOnlySessionState {
  phase: Phase
  /** The view the shell asked for last. */
  requestedViewId: string
  /** The view the model belongs to. It trails `requestedViewId` until its snapshot lands. */
  viewId: string | null
  epoch: number | null
  seq: number
  /** Last authoritative model. Kept while stale so the display is not blanked, and dropped on a refusal. */
  model: Model | null
  /** Upstream availability as last reported by the gateway. */
  available: boolean
  /** Liveness to the gateway is lost, so the model may be out of date. */
  stale: boolean
  /** Another view was just asked for, and no outage came before it, so its answer is not overdue yet. */
  asking?: boolean
  /**
   * The gateway closed the last connection with a refusal code and no snapshot
   * has been accepted since. Retries continue, so it clears by itself.
   */
  denied: boolean
  stats: SessionStats
  /** The card actions this Home may use, such as `timer`. Only a session with grants has them. */
  readonly cards?: readonly string[]
}

export interface SessionState extends ReadOnlySessionState {
  /** Exact actions from this view's accepted snapshot, absent once revoked. */
  readonly grants?: readonly string[]
  /**
   * The model with optimistic values of commands still in flight laid over it.
   * Once a command ends, however it ends, this is the model again.
   */
  display: Model | null
  controlsEnabled: boolean
  pendingActions: readonly string[]
  feedback: Feedback | null
  /** Confirmed scene activation says nothing about subsequent shade movement. */
  activated?: string
}

export interface SessionOptions {
  connect: Connect
  initialViewId?: string
  newRequestId?: () => string
  random?: () => number
  now?: () => number
  onReconnect?: (durationMs: number) => void
  timings?: Partial<Timings>
}

interface PendingCommand {
  requestId: string
  actionId: string
  epoch: number
  status: 'pending' | 'accepted'
  overlay: Model
  timer: ReturnType<typeof setTimeout>
}

type Timer = ReturnType<typeof setTimeout> | null
type CommandSender = (message: CommandMessage) => void
type SessionUnavailable = 'disconnected' | 'unavailable'

function randomRequestId(): string {
  // getRandomValues also works on plain-HTTP LAN origins, unlike randomUUID.
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

/**
 * Owns the display's single gateway connection: the snapshot and epoch rules,
 * guarded reconnect and liveness. It has no DOM or framework dependency so
 * the same code runs in the browser and in tests.
 */
abstract class GatewaySession<State extends ReadOnlySessionState> {
  readonly state: Readable<State>

  readonly #store
  readonly #connect: Connect
  protected readonly timings: Timings
  protected readonly newRequestId: () => string
  readonly #random: () => number
  readonly #now: () => number
  readonly #onReconnect: (durationMs: number) => void

  #started = false
  /** Bumped per attempt. Callbacks from any earlier socket compare unequal and are ignored. */
  #generation = 0
  /** True from the start of an attempt until that connection is dropped. */
  #attempting = false
  #socket: Socket | null = null
  #open = false

  #requestedViewId: string
  /**
   * ID of the latest `hello` or `view` sent on this connection. It stays set
   * after its snapshot lands, because the gateway reuses it for the recovery
   * snapshot it sends under a newer epoch when upstream comes back.
   */
  #latestRequestId: string | null = null
  /** True from a `hello` or `view` until the snapshot answering it is accepted. */
  #awaitingSnapshot = false
  /**
   * Upstream was reported unavailable since the last authoritative snapshot.
   * Controls stay disabled until a newer snapshot replaces the model: a
   * heartbeat saying upstream is back does not make the old epoch usable.
   */
  protected recovering = false
  /** Highest epoch accepted on the current connection. */
  #epochFloor = 0
  #viewId: string | null = null
  protected epoch: number | null = null
  #seq = 0
  #model: Model | null = null
  protected available = false
  protected stale = false
  #denied = false
  #lastInboundAt = 0
  #downSince: number | null
  #failedAttempts = 0

  readonly #stats: SessionStats = { reconnects: 0, lastReconnectMs: null, resyncs: 0, dropped: 0 }

  #retryTimer: Timer = null
  #syncTimer: Timer = null
  /** Runs for GRACE_MS after a view was asked for, or until its answer. */
  #graceTimer: Timer = null
  #recoveryTimer: Timer = null
  #livenessTimer: Timer = null

  protected constructor(
    options: SessionOptions,
    initialState: (state: ReadOnlySessionState) => State,
    attachCommandSender?: (send: CommandSender) => void,
  ) {
    this.#connect = options.connect
    this.timings = { ...DEFAULT_TIMINGS, ...options.timings }
    this.newRequestId = options.newRequestId ?? randomRequestId
    this.#random = options.random ?? Math.random
    this.#now = options.now ?? Date.now
    this.#onReconnect = options.onReconnect ?? (() => {})
    this.#requestedViewId = options.initialViewId ?? HELLO_VIEW_ID
    this.#downSince = null
    this.#store = writable(initialState(this.#connectionState()))
    this.state = this.#store
    attachCommandSender?.((message) => this.#send(message))
  }

  start(): void {
    if (this.#started) return
    this.#started = true
    this.#connectNow()
  }

  stop(): void {
    this.#started = false
    this.#retryTimer = cancel(this.#retryTimer)
    this.#dropConnection()
    this.#retryTimer = cancel(this.#retryTimer)
  }

  /** Requests a view. Navigating to the view that is already current sends nothing. */
  setView(viewId: string): void {
    if (viewId === this.#requestedViewId) return
    this.onAuthorityInvalidated?.()
    this.#requestedViewId = viewId
    if (!this.#open) return this.publish()
    cancel(this.#graceTimer)
    this.#graceTimer = setTimeout(() => {
      this.#graceTimer = null
      this.publish()
    }, GRACE_MS)
    this.#requestView()
  }

  /** Call on link return, page show or wake. Safe to call at any time. */
  wake(): void {
    if (!this.#started) return
    if (!this.#attempting) {
      this.#failedAttempts = 0
      this.#connectNow()
    } else if (this.#open && this.#now() - this.#lastInboundAt >= this.timings.livenessTimeoutMs) {
      // Timers are suspended during sleep, so the watchdog may not have fired yet.
      this.#dropConnection()
      this.#failedAttempts = 0
      this.#connectNow()
    }
  }

  /**
   * Sends one telemetry report. This is the wire boundary: whatever is passed
   * in, only the gateway's allowlisted fields leave (see `toWireMetrics`).
   * Returns false, sending nothing, unless the session is live and at least one
   * field is valid.
   */
  sendTelemetry(metrics: unknown): boolean {
    if (!this.#open || this.currentPhase() !== 'live') return false
    const wire = toWireMetrics(metrics)
    if (wire === null) return false
    this.#send({ type: 'telemetry', metrics: wire })
    return this.#open
  }

  // Connection lifecycle

  #connectNow(): void {
    if (!this.#started || this.#attempting) return
    this.#retryTimer = cancel(this.#retryTimer)
    const generation = ++this.#generation
    this.#attempting = true
    this.#open = false
    if (this.#downSince === null) this.#downSince = this.#now()
    this.#armSyncDeadline()
    this.publish()

    const current = () => generation === this.#generation && this.#attempting
    let socket: Socket
    try {
      socket = this.#connect({
        onOpen: () => current() && this.#handleOpen(),
        onMessage: (text) => current() && this.#handleMessage(text),
        onClose: (code) => current() && this.#dropConnection(code),
      })
    } catch {
      if (current()) this.#dropConnection()
      return
    }
    if (current()) this.#socket = socket
    else closeQuietly(socket)
  }

  #handleOpen(): void {
    if (this.#open) return
    this.#open = true
    this.#epochFloor = 0
    this.recovering = false
    this.#lastInboundAt = this.#now()
    this.#armLiveness()
    const requestId = this.newRequestId()
    this.#latestRequestId = requestId
    this.#awaitingSnapshot = true
    this.#send({ type: 'hello', version: PROTOCOL_VERSION, viewId: HELLO_VIEW_ID, requestId })
    if (this.#open && this.#requestedViewId !== HELLO_VIEW_ID) this.#requestView()
    else this.publish()
  }

  #requestView(): void {
    this.onAuthorityInvalidated?.()
    const requestId = this.newRequestId()
    this.#latestRequestId = requestId
    this.#awaitingSnapshot = true
    // The answer to this request is the authoritative snapshot being waited for.
    this.#recoveryTimer = cancel(this.#recoveryTimer)
    this.#armSyncDeadline()
    this.#send({ type: 'view', viewId: this.#requestedViewId, requestId })
    this.publish()
  }

  #dropConnection(closeCode?: number): void {
    if (!this.#attempting) return
    // Only a close that carries a code says anything about being refused.
    if (closeCode !== undefined) this.#denied = DENIED_CLOSE_CODES.includes(closeCode)
    // A refused display is signed out: what the last identity was shown is not kept for the next viewer.
    if (this.#denied) {
      this.#model = null
      this.#viewId = null
    }
    this.#attempting = false
    this.#open = false
    const socket = this.#socket
    this.#socket = null
    closeQuietly(socket)
    this.#syncTimer = cancel(this.#syncTimer)
    this.#graceTimer = cancel(this.#graceTimer)
    this.#recoveryTimer = cancel(this.#recoveryTimer)
    this.#livenessTimer = cancel(this.#livenessTimer)
    this.#latestRequestId = null
    this.#awaitingSnapshot = false
    this.recovering = false
    this.epoch = null
    this.stale = true
    if (this.#downSince === null) this.#downSince = this.#now()

    this.onUnavailable?.('disconnected')

    this.publish()
    this.#scheduleRetry()
  }

  protected onUnavailable?(reason: SessionUnavailable): void

  /** Control-session hooks; the read-only session retains no capabilities. */
  protected onAuthorityInvalidated?(): void
  protected onSnapshotAccepted?(message: SnapshotMessage): void

  #scheduleRetry(): void {
    if (!this.#started || this.#retryTimer !== null) return
    const { backoffBaseMs, backoffCapMs } = this.timings
    const ceiling = Math.min(backoffCapMs, backoffBaseMs * 2 ** Math.min(this.#failedAttempts, 16))
    this.#failedAttempts += 1
    // Jitter only ever shortens the wait, so the cap holds with jitter included.
    const delay = ceiling * (0.5 + 0.5 * Math.min(1, Math.max(0, this.#random())))
    this.#retryTimer = setTimeout(() => {
      this.#retryTimer = null
      this.#connectNow()
    }, delay)
  }

  #armSyncDeadline(): void {
    this.#syncTimer = cancel(this.#syncTimer)
    this.#syncTimer = setTimeout(() => {
      this.#syncTimer = null
      this.#dropConnection()
    }, this.timings.attemptTimeoutMs)
  }

  /**
   * Upstream is back but the snapshot the gateway sends on recovery has not
   * arrived. Rather than leave controls disabled for good, ask for the view
   * once; that request is then covered by the ordinary sync deadline.
   */
  #armRecoveryDeadline(): void {
    if (this.#recoveryTimer !== null) return
    this.#recoveryTimer = setTimeout(() => {
      this.#recoveryTimer = null
      if (!this.#open || !this.recovering || this.#awaitingSnapshot) return
      this.#stats.resyncs += 1
      this.#requestView()
    }, this.timings.attemptTimeoutMs)
  }

  #armLiveness(): void {
    this.#livenessTimer = cancel(this.#livenessTimer)
    this.#livenessTimer = setTimeout(() => {
      this.#livenessTimer = null
      this.#dropConnection()
    }, this.timings.livenessTimeoutMs)
  }

  #send(message: ClientMessage): void {
    try {
      if (!this.#socket) throw new Error('no socket')
      this.#socket.send(JSON.stringify(message))
    } catch {
      this.#dropConnection()
    }
  }

  // Inbound frames

  #handleMessage(text: string): void {
    if (!this.#open) return
    const message = parseServerMessage(text)
    if (!message) {
      // A malformed snapshot cannot leave capabilities from an older one live.
      this.onAuthorityInvalidated?.()
      this.#drop()
      return
    }
    this.#lastInboundAt = this.#now()
    this.#armLiveness()
    switch (message.type) {
      case 'snapshot':
        this.#onSnapshot(message)
        break
      case 'diff':
        this.#onDiff(message)
        break
      case 'result':
        if (!this.onResult?.(message)) this.#drop()
        break
      case 'heartbeat':
        this.#onHeartbeat(message)
        break
    }
  }

  #onHeartbeat(message: HeartbeatMessage): void {
    this.available = message.available
    if (!message.available) {
      // The epoch in hand is from before the outage. Only a newer snapshot
      // re-enables controls, however many heartbeats report upstream back.
      this.recovering = true
      this.#recoveryTimer = cancel(this.#recoveryTimer)
      this.onUnavailable?.('unavailable')
    } else if (this.recovering && !this.#awaitingSnapshot) {
      this.#armRecoveryDeadline()
    }
    this.#send(message)
    this.publish()
  }

  #onSnapshot(message: SnapshotMessage): void {
    // Rejected, replayed and replacement snapshots all revoke prior authority.
    this.onAuthorityInvalidated?.()
    // One rule covers the first snapshot and every recovery snapshot: it must
    // answer the latest request on this connection, for the view now wanted,
    // under an epoch newer than any accepted here. A snapshot for an earlier
    // request (navigated away), a replay or an older epoch is only dropped: it
    // never replaces the model, and it never triggers a resync or a reconnect.
    if (
      message.requestId !== this.#latestRequestId ||
      message.viewId !== this.#requestedViewId ||
      message.epoch <= this.#epochFloor
    ) {
      this.#drop()
      return
    }
    this.#awaitingSnapshot = false
    this.#syncTimer = cancel(this.#syncTimer)
    this.#graceTimer = cancel(this.#graceTimer)
    this.#recoveryTimer = cancel(this.#recoveryTimer)
    // A snapshot taken while upstream is down is not one to send commands on.
    this.recovering = !message.available
    this.#epochFloor = message.epoch
    this.epoch = message.epoch
    this.#seq = 0
    this.#viewId = message.viewId
    this.#model = message.model
    this.available = message.available
    this.stale = false
    this.#denied = false
    this.onSnapshotAccepted?.(message)
    this.#failedAttempts = 0
    if (this.#downSince !== null) {
      const duration = Math.max(0, this.#now() - this.#downSince)
      this.#downSince = null
      // The first connection of a page load is a load, not a reconnect.
      if (this.#generation > 1) {
        this.#stats.reconnects += 1
        this.#stats.lastReconnectMs = duration
        this.#onReconnect(duration)
      }
    }
    this.publish()
  }

  #onDiff(message: DiffMessage): void {
    if (this.#awaitingSnapshot || this.epoch === null || message.epoch !== this.epoch) {
      this.#drop()
      return
    }
    if (message.seq <= this.#seq) {
      this.#drop()
      return
    }
    if (message.seq !== this.#seq + 1) {
      this.#stats.resyncs += 1
      this.#requestView()
      return
    }
    const next: Model = { ...this.#model, ...message.changes }
    for (const key of message.removed) delete next[key]
    this.#model = next
    this.#seq = message.seq
    this.publish()
  }

  protected onResult?(message: ResultMessage): boolean

  #drop(): void {
    this.#stats.dropped += 1
    this.publish()
  }

  // Derived state

  protected currentPhase(): Phase {
    if (!this.#attempting) return this.#started ? 'offline' : 'connecting'
    if (!this.#open) return 'connecting'
    if (this.#awaitingSnapshot || this.epoch === null) return 'syncing'
    // Upstream is back and the snapshot that replaces the pre-outage one is due.
    return this.recovering && this.available ? 'syncing' : 'live'
  }

  #connectionState(): ReadOnlySessionState {
    return {
      phase: this.currentPhase(),
      requestedViewId: this.#requestedViewId,
      viewId: this.#viewId,
      epoch: this.epoch,
      seq: this.#seq,
      model: this.#model,
      available: this.available,
      stale: this.stale,
      asking: !!this.#graceTimer && !this.recovering,
      denied: this.#denied,
      stats: { ...this.#stats },
    }
  }

  protected abstract snapshotState(state: ReadOnlySessionState): State

  protected publish(): void {
    this.#store.set(this.snapshotState(this.#connectionState()))
  }
}

/** The dashboard can read views and send telemetry over its gateway connection. */
export class ReadOnlyPanelSession extends GatewaySession<ReadOnlySessionState> {
  constructor(options: SessionOptions) {
    super(options, (state) => state)
  }

  protected snapshotState(state: ReadOnlySessionState): ReadOnlySessionState {
    return state
  }
}

/** An explicit grant must also match the projected device and its view. */
export function supportsAction(view: string, kind: unknown, group: unknown, action: string): boolean {
  const home = view === 'home'
  const garage = view === 'rooms/driveway-garage'
  switch (kind) {
    case 'light': case 'fan': return !home && group === kind + 's' && /^(set|level|warmth|color)$/.test(action)
    case 'switch': return !home && group === 'switches' && action === 'set'
    case 'scene': return !home && group === 'scenes' && action === 'activate'
    case 'climate': return group === 'climate' && action === 'temperature'
    case 'media_player': return group === (home ? 'music' : 'media') &&
      (home ? /^(play|pause|volume)$/ : /^(play|pause|volume|next|previous|mute)$/).test(action)
    case 'lock': return (home || garage || view === 'rooms/entrance') &&
      group === (home ? 'locks' : 'doors') && (action === 'lock' || action === 'unlock')
    case 'cover': return group === (home ? 'garage' : 'covers') && (
      ((home || garage) && /^(open|close|stop)_door$/.test(action)) ||
      (!home && /^(shade_(open|close|stop)|position|tilt)$/.test(action)))
    default: return false
  }
}

const MOTIONS: Record<string, RegExp | undefined> = {
  stop_door: /\.(open|close)_door$/, shade_stop: /\.(shade_(open|close)|position|tilt)$/,
}

/** Whether this operation is the Stop for that action: a garage's or a shade's own. */
export function stops(operation: string, id: string): boolean {
  return !!MOTIONS[operation]?.test(id)
}

const SWITCHED = /^{"on":(true|false)}$/
const PERCENT = /^{"percent":(\d\d?|100)}$/
/** The exact arguments each granted command takes, as they go on the wire. Any other takes none. */
const ARGUMENTS: Record<string, RegExp | undefined> = {
  set: SWITCHED, mute: SWITCHED, level: /^{"percent":([1-9]\d?|100)}$/, volume: PERCENT, position: PERCENT, tilt: PERCENT,
  temperature: /^{"step":([1-3]?\d|40)}$/, warmth: /^{"step":(\d\d?|100)}$/,
  color: /^{"hue":([1-6]?\d|7[01]),"saturation":([2-9]\d|100)}$/,
}

/** The connected client can only submit an action from a live snapshot. */
export class ConnectedPanelSession extends GatewaySession<SessionState> {
  readonly #sendCommand: CommandSender
  readonly #pending = new Map<string, PendingCommand>()
  #feedback: Feedback | null = null
  #activated?: string
  #feedbackId = 0
  #feedbackTimer: Timer = null
  #grants: readonly string[] | undefined
  #cards: readonly string[] | undefined
  readonly #kinds = new Map<string, unknown>()

  constructor(options: SessionOptions) {
    // Only the control session receives the private wire sender for commands.
    let sendCommand!: CommandSender
    super(
      options,
      (state) => ({ ...state, display: state.model, controlsEnabled: false, pendingActions: [], feedback: null }),
      (send) => { sendCommand = send },
    )
    this.#sendCommand = sendCommand
  }

  override stop(): void {
    this.#feedbackTimer = cancel(this.#feedbackTimer)
    super.stop()
  }

  sendGranted(actionId: string, args: Model): string | null {
    if (!this.#grants?.includes(actionId)) return null
    const op = actionId.split('.')[1]
    if (!(ARGUMENTS[op] ?? /^{}$/).test(JSON.stringify(args))) return null
    return this.submit(actionId, args, {}, op)
  }

  /**
   * Submits a typed intent. `overlay` holds the top-level model keys to show
   * optimistically while the command is in flight. Returns the request ID, or
   * null when controls are disabled or the action is already pending. A refused
   * command is not queued and nothing is ever replayed.
   */
  protected submit(actionId: string, args: Model, overlay: Model = {}, grantedOperation?: string): string | null {
    if (!this.#controlsEnabled() || this.epoch === null) return null
    for (const entry of this.#pending.values()) {
      if (entry.actionId === actionId) return null
      if (this.#grants && entry.actionId.split('.')[0] === actionId.split('.')[0] &&
          !stops(grantedOperation ?? '', entry.actionId)) return null
    }
    if (this.#feedback?.actionId === actionId || this.#activated === actionId) this.#clearFeedback()
    const requestId = this.newRequestId()
    // One deadline from dispatch. Allow 5s for service acceptance, then
    // 30s/25s/10s/3s for observation and 2s for delivery. ACK never restarts it.
    const expire = () => this.#onCommandDeadline(requestId)
    const timer = !grantedOperation ? setTimeout(expire, this.timings.commandTimeoutMs) :
      grantedOperation === 'stop_door' || stops('stop_door', actionId) ? setTimeout(expire, 37_000) :
      stops('shade_stop', actionId) ? setTimeout(expire, 32_000) :
      grantedOperation === 'lock' || grantedOperation === 'unlock' ? setTimeout(expire, 17_000) : setTimeout(expire, 10_000)
    this.#pending.set(requestId, { requestId, actionId, epoch: this.epoch, status: 'pending', overlay, timer })
    this.#sendCommand({ type: 'command', requestId, epoch: this.epoch, actionId, args })
    this.publish()
    return requestId
  }

  #clearFeedback(): void {
    this.#feedbackTimer = cancel(this.#feedbackTimer)
    this.#feedback = null
    this.#activated = undefined
  }

  dismissFeedback(): void {
    this.#clearFeedback()
    this.publish()
  }

  /**
   * Ends commands whose outcome can no longer be learned, with feedback for the
   * first one. Nothing is re-sent.
   */
  protected override onUnavailable(reason: SessionUnavailable): void {
    let failed: PendingCommand | null = null
    for (const entry of [...this.#pending.values()]) {
      clearTimeout(entry.timer)
      this.#pending.delete(entry.requestId)
      failed ??= entry
    }
    this.onAuthorityInvalidated()
    if (failed) this.#showFeedback(failed.actionId, reason)
  }

  protected override onAuthorityInvalidated(): void {
    // A replaced room/epoch must never inherit pending UI, a late result or
    // a gesture from the previous authority, even for the same target key.
    if (this.#grants) {
      for (const entry of this.#pending.values()) clearTimeout(entry.timer)
      this.#pending.clear()
      this.#clearFeedback()
    }
    this.#grants = this.#cards = undefined
    this.#kinds.clear()
  }

  protected override onSnapshotAccepted(message: SnapshotMessage): void {
    if (!message.available || !message.grants ||
      !(message.viewId === 'home' || ROOMS.some(([slug]) => message.viewId === 'rooms/' + slug))) return
    for (const id of message.grants) {
      const key = id.split('.')[0]
      const entry = message.model[key]
      if (!isModel(entry)) return
      this.#kinds.set(key, entry.kind)
    }
    this.#grants = message.grants
    this.#cards = message.cards
  }

  protected override onResult(message: ResultMessage): boolean {
    const entry = this.#pending.get(message.requestId)
    if (!entry) return false
    switch (message.status) {
      case 'accepted':
        entry.status = 'accepted'
        break
      case 'confirmed':
        // A confirmation says the value was observed at some point after
        // dispatch. It can arrive after the value was changed back elsewhere,
        // and the gateway may have merged both changes into no diff at all. So
        // it only ends the command: the optimistic value goes, and the latest
        // model, which the diffs keep current, is what is shown and tapped next.
        clearTimeout(entry.timer)
        this.#pending.delete(entry.requestId)
        if (this.#grants && entry.actionId.endsWith('.activate')) this.#showFeedback(entry.actionId, 'activated')
        break
      case 'interrupted':
      case 'rejected':
      case 'error': {
        const ended = message.status === 'interrupted'
        const shade = stops('shade_stop', entry.actionId)
        if (ended && !shade && !stops('stop_door', entry.actionId)) return false
        clearTimeout(entry.timer)
        this.#pending.delete(entry.requestId)
        // Home Assistant took the shade's Stop. That is no proof that the shade stands still, so say nothing.
        if (!ended || !shade) this.#showFeedback(entry.actionId, message.status)
        break
      }
    }
    this.publish()
    return true
  }

  #onCommandDeadline(requestId: string): void {
    const entry = this.#pending.get(requestId)
    if (!entry) return
    this.#pending.delete(requestId)
    this.#showFeedback(entry.actionId, 'timeout')
    this.publish()
  }

  #showFeedback(actionId: string, reason: FeedbackReason | 'activated'): void {
    this.#clearFeedback()
    if (reason === 'activated') this.#activated = actionId
    else this.#feedback = { id: ++this.#feedbackId, actionId, reason }
    this.#feedbackTimer = setTimeout(() => this.dismissFeedback(), this.timings.feedbackMs)
  }

  #controlsEnabled(): boolean {
    return this.currentPhase() === 'live' && this.available && !this.stale && !this.recovering
  }

  protected snapshotState(state: ReadOnlySessionState): SessionState {
    if (this.#grants && (
      !this.#controlsEnabled() || state.denied || state.requestedViewId !== state.viewId ||
      this.#grants.some(id => {
        const [key, action] = id.split('.')
        const entry = state.model?.[key]
        return !isModel(entry) || entry.kind !== this.#kinds.get(key) ||
          !supportsAction(state.requestedViewId, entry.kind, entry.group, action)
      })
    )) this.onAuthorityInvalidated()
    let display = state.model
    const pendingActions: string[] = []
    for (const entry of this.#pending.values()) {
      pendingActions.push(entry.actionId)
      if (display && entry.epoch === this.epoch) display = { ...display, ...entry.overlay }
    }
    return {
      ...state,
      display,
      controlsEnabled: this.#controlsEnabled(),
      pendingActions,
      feedback: this.#feedback,
      ...(this.#activated ? { activated: this.#activated } : {}),
      ...(this.#grants === undefined ? {} : { grants: this.#grants }),
      ...(this.#cards ? { cards: this.#cards } : {}),
    }
  }
}

/** The isolated feature harnesses also exercise arbitrary intents and overlays. */
export class PanelSession extends ConnectedPanelSession {
  command(actionId: string, args: Model, overlay?: Model): string | null {
    return this.submit(actionId, args, overlay)
  }
}

function cancel(timer: Timer): null {
  if (timer !== null) clearTimeout(timer)
  return null
}

function closeQuietly(socket: Socket | null): void {
  try {
    socket?.close()
  } catch {
    // A socket that cannot close is already gone.
  }
}
