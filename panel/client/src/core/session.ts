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
import type { CommandDesk } from './commands.ts'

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
 * The gateway asks Home Assistant for the view first, which takes a fraction of this when all is
 * well. It is far short of a dropped link.
 */
export const GRACE_MS = 1000
/** Home comes back with the readings it was left with. Older than this they are announced at once, without that second. */
export const HELD_MS = 600_000
/** How long the gateway takes a command that was given on a view after that was left. */
const LEFT_MS = 10_000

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
/** The actions of a garage door or a lock. */
export const ENTRY = /(lock|_door)$/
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
  /** Those of them that may be given once more: a garage door's Stop, if the door does not heed it. */
  again?: readonly string[]
  feedback: Feedback | null
  /** Confirmed scene activation says nothing about subsequent shade movement. */
  activated?: string
}

export interface SessionOptions {
  connect: Connect
  /** The running build, which `hello` names for the gateway's log. */
  build?: string
  initialViewId?: string
  newRequestId?: () => string
  random?: () => number
  now?: () => number
  onReconnect?: (durationMs: number) => void
  timings?: Partial<Timings>
}

type Timer = ReturnType<typeof setTimeout> | null
type CommandSender = (message: CommandMessage) => void
export type SessionUnavailable = 'disconnected' | 'unavailable'

/** What the command code gets from its session. */
export interface CommandHost {
  readonly timings: Timings
  readonly newRequestId: () => string
  readonly send: CommandSender
  readonly publish: () => void
  /** The epoch a command goes out in, or null while none may. */
  readonly epoch: () => number | null
  readonly grants: () => readonly string[] | undefined
}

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
  #build: string | undefined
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
  /** When the last heartbeat or snapshot was read, on the clock that nobody sets. */
  #heardAt = 0
  #tells = false
  /** This gateway finishes what was given before its view is left. An older one refuses to be told. */
  #finishes = false
  #downSince: number | null
  #failedAttempts = 0

  readonly #stats: SessionStats = { reconnects: 0, lastReconnectMs: null, resyncs: 0, dropped: 0 }

  #retryTimer: Timer = null
  #syncTimer: Timer = null
  /** Runs for GRACE_MS after a view was asked for, or until its answer. */
  #graceTimer: Timer = null
  /** When Home was last left live. */
  #homeAt = -Infinity
  #recoveryTimer: Timer = null
  #livenessTimer: Timer = null
  /** Commands of cards that have not ended, by number, and the epochs that were left with some. */
  readonly #given = new Set<number>()
  readonly #left = new Map<number, number>()
  #count = 0

  protected constructor(
    options: SessionOptions,
    initialState: (state: ReadOnlySessionState) => State,
    attachCommandSender?: (send: CommandSender) => void,
  ) {
    this.#connect = options.connect
    this.#build = options.build
    this.timings = { ...DEFAULT_TIMINGS, ...options.timings }
    this.newRequestId = options.newRequestId ?? randomRequestId
    this.#random = options.random ?? Math.random
    this.#now = options.now ?? Date.now
    this.#onReconnect = options.onReconnect ?? (() => {})
    this.#requestedViewId = options.initialViewId ?? HELLO_VIEW_ID
    this.#downSince = null
    this.#store = writable(initialState(this.connectionState()))
    this.state = this.#store
    // The gateway knows when it sent that frame, so it can tell whether a door or lock command was held up on its way.
    attachCommandSender?.((message) => this.#send(this.#tells && ENTRY.test(message.actionId) ?
      { ...message, heard: Math.round(performance.now() - this.#heardAt) } : message))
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
    if (this.#viewId === 'home' && this.currentPhase() === 'live') this.#homeAt = this.#now()
    this.onAuthorityInvalidated?.()
    this.#requestedViewId = viewId
    if (!this.#open) return this.publish()
    this.#graceTimer = cancel(this.#graceTimer)
    if (viewId !== 'home' || this.#now() - this.#homeAt <= HELD_MS) this.#graceTimer = setTimeout(() => {
      this.#graceTimer = null
      this.publish()
    }, GRACE_MS)
    this.#requestView()
  }

  /**
   * Runs a command of a card. Its number goes with each request that it needs. It keeps its epoch when the display
   * leaves the view that it was given on: the gateway is told of it then, and lets it end.
   */
  async give<T>(command: (given: number) => Promise<T>): Promise<T> {
    const given = ++this.#count
    this.#given.add(given)
    try {
      return await command(given)
    } finally {
      this.#given.delete(given)
    }
  }

  /** Whether the gateway may still take what was given in that epoch, though its view was left. It alone knows which. */
  keeps(epoch: number): boolean {
    return this.#now() - (this.#left.get(epoch) ?? -Infinity) < LEFT_MS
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
    this.#send({ type: 'hello', version: PROTOCOL_VERSION, viewId: HELLO_VIEW_ID, requestId, build: this.#build })
    if (this.#open && this.#requestedViewId !== HELLO_VIEW_ID) this.#requestView()
    else this.publish()
  }

  #requestView(): void {
    this.onAuthorityInvalidated?.()
    // The gateway takes at most 32.
    const given = this.#finishes ? [...this.#given].slice(0, 32) : []
    this.#given.clear()
    if (given.length) this.#left.set(this.epoch!, this.#now())
    const requestId = this.newRequestId()
    this.#latestRequestId = requestId
    this.#awaitingSnapshot = true
    // The answer to this request is the authoritative snapshot being waited for.
    this.#recoveryTimer = cancel(this.#recoveryTimer)
    this.#armSyncDeadline()
    this.#send({ type: 'view', viewId: this.#requestedViewId, requestId, ...(given.length && { given }) })
    this.publish()
  }

  #dropConnection(closeCode?: number): void {
    if (!this.#attempting) return
    // Only a close that carries a code says anything about being refused.
    if (closeCode !== undefined) this.#denied = DENIED_CLOSE_CODES.includes(closeCode)
    // After a rollback the gateway may be older than this page, and refuse a `hello` with a field it does not know.
    if (closeCode === 4400) this.#build = undefined
    // A refused display is signed out: what the last identity was shown is not kept for the next viewer.
    if (this.#denied) {
      this.#model = null
      this.#viewId = null
    }
    this.#attempting = false
    this.#open = false
    this.#given.clear()
    this.#left.clear()
    this.#finishes = false // The next gateway can be an older one.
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
    // Jitter only ever shortens the wait, so the cap holds with jitter included. After about a minute the wait
    // is always full: displays that dropped together are spread out by then, and a long outage is asked about less.
    const delay = ceiling * (this.#failedAttempts > 40 ? 1 : (1 + this.#random()) / 2)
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
    this.#heardAt = performance.now()
    this.available = message.available
    if (!message.available) {
      // The epoch in hand is from before the outage. Only a newer snapshot
      // re-enables controls, however many heartbeats report upstream back.
      this.recovering = true
      this.#recoveryTimer = cancel(this.#recoveryTimer)
      this.#left.clear()
      this.onUnavailable?.('unavailable')
    } else if (this.recovering && !this.#awaitingSnapshot) {
      this.#armRecoveryDeadline()
    }
    this.#send(message)
    this.publish()
  }

  #onSnapshot(message: SnapshotMessage): void {
    this.#heardAt = performance.now()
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
    this.#tells = !!message.heard
    this.#finishes = !!message.given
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

  protected connectionState(): ReadOnlySessionState {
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
    this.#store.set(this.snapshotState(this.connectionState()))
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

/**
 * The session of a display that may act. It keeps the grants of the snapshot on screen and
 * withdraws them. Sending a command and following it to its end load with the first controls
 * (commands.ts), so Home does not carry them.
 */
export class HomePanelSession extends GatewaySession<SessionState> {
  readonly #sendCommand: CommandSender
  /** The snapshot that granted what is granted now. */
  #granted?: SnapshotMessage
  #desk?: CommandDesk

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

  /** Adds the command code once. Nothing could be sent before, so there is nothing to catch up on. */
  equip(make: (host: CommandHost) => CommandDesk): CommandDesk {
    if (!this.#desk) {
      this.#desk = make({
        timings: this.timings,
        newRequestId: this.newRequestId,
        send: this.#sendCommand,
        publish: () => this.publish(),
        epoch: () => this.#controlsEnabled() ? this.epoch : null,
        grants: () => this.#granted?.grants,
      })
      // A grant that the command code does not accept goes before it can be used. The display
      // hears of it a moment later, because this can run while a view reads its state.
      if (this.#granted && !this.#desk.accepts(this.#granted, this.connectionState())) {
        this.onAuthorityInvalidated()
        queueMicrotask(() => this.publish())
      }
    }
    return this.#desk
  }

  override stop(): void {
    super.stop()
    this.#desk?.stop()
  }

  /**
   * Ends commands whose outcome can no longer be learned, with feedback for the
   * first one. Nothing is re-sent.
   */
  protected override onUnavailable(reason: SessionUnavailable): void {
    const failed = this.#desk?.end()
    this.onAuthorityInvalidated()
    if (failed) this.#desk?.tell(failed, reason)
  }

  protected override onAuthorityInvalidated(): void {
    // A replaced room/epoch must never inherit pending UI, a late result or
    // a gesture from the previous authority, even for the same target key.
    if (this.#granted) {
      this.#desk?.end()
      this.#desk?.clear()
    }
    this.#granted = undefined
  }

  protected override onSnapshotAccepted(message: SnapshotMessage): void {
    if (message.available && message.grants?.every((id) => isModel(message.model[id.split('.')[0]])) &&
      (message.viewId === 'home' || ROOMS.some(([slug]) => message.viewId === 'rooms/' + slug))) {
      this.#granted = message
      this.#desk?.back()
    }
  }

  protected override onResult(message: ResultMessage): boolean {
    return !!this.#desk?.onResult(message)
  }

  #controlsEnabled(): boolean {
    return this.currentPhase() === 'live' && this.available && !this.stale && !this.recovering
  }

  protected snapshotState(state: ReadOnlySessionState): SessionState {
    const controlsEnabled = this.#controlsEnabled()
    if (this.#granted && (!controlsEnabled || state.denied || state.requestedViewId !== state.viewId ||
      this.#desk?.accepts(this.#granted, state) === false)) this.onAuthorityInvalidated()
    return {
      ...state,
      display: state.model,
      controlsEnabled,
      pendingActions: [],
      feedback: null,
      ...(this.#granted && { grants: this.#granted.grants }),
      ...(this.#granted?.cards && { cards: this.#granted.cards }),
      ...this.#desk?.report(state),
    }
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
