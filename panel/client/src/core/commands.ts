import { isModel, type Model, type ResultMessage, type SnapshotMessage } from './protocol.ts'
import {
  ENTRY, HomePanelSession, type CommandHost, type Feedback, type FeedbackReason, type ReadOnlySessionState, type SessionOptions, type SessionState,
} from './session.ts'

interface PendingCommand {
  requestId: string
  actionId: string
  epoch: number
  status: 'pending' | 'accepted'
  overlay: Model
  timer: ReturnType<typeof setTimeout>
  /** The Stop of a garage door that HA took 3 s ago. If the door still moves, another one may go out. */
  again?: boolean
}

/** An explicit grant must also match the projected device and its view. */
// `key_…` are the keys that the gateway describes in `details.keys`: never on Home, and never on a lock or a door.
export function supportsAction(view: string, kind: unknown, group: unknown, action: string): boolean {
  const home = view === 'home'
  const garage = view === 'rooms/driveway-garage'
  switch (kind) {
    case 'light': case 'fan': return !home && group === kind + 's' && /^(set|level|warmth|color|key_.*)$/.test(action)
    case 'switch': return !home && group === 'switches' && action === 'set'
    case 'scene': return !home && group === 'scenes' && action === 'activate'
    case 'climate': return group === 'climate' && action === 'temperature'
    case 'media_player': return group === (home ? 'music' : 'media') && (home ? /^(play|pause|volume)$/ : /^(play|pause|volume|key_.*)$/).test(action)
    case 'lock': return (home || garage || view === 'rooms/entrance') &&
      group === (home ? 'locks' : 'doors') && (action === 'lock' || action === 'unlock')
    case 'cover': return group === (home ? 'garage' : 'covers') && (
      ((home || garage) && /^(open|close|stop)_door$/.test(action)) ||
      (!home && /^(shade_(open|close|stop)|position|tilt|key_.*)$/.test(action)))
    default: return false
  }
}

const MOTIONS: Record<string, RegExp | undefined> = {
  open_door: /\.close_door$/, close_door: /\.open_door$/, stop_door: /\.(open|close)_door$/,
  shade_stop: /\.(shade_(open|close)|position|(key_)?tilt.*)$/,
}

/** Whether this operation ends that action: a garage's or a shade's own Stop, or the way back of a garage door. */
export function stops(operation: string, id: string): boolean {
  return !!MOTIONS[operation]?.test(id)
}

const SWITCHED = /^{"on":(true|false)}$/
const PERCENT = /^{"percent":(\d\d?|100)}$/
/** The exact arguments each granted command takes, as they go on the wire. Any other takes none. */
const ARGUMENTS: Record<string, RegExp | undefined> = {
  set: SWITCHED, level: /^{"percent":([1-9]\d?|100)}$/, volume: PERCENT, position: PERCENT, tilt: PERCENT,
  temperature: /^{"step":([1-3]?\d|40)}$/, warmth: /^{"step":(\d\d?|100)}$/,
  color: /^{"hue":([1-6]?\d|7[01]),"saturation":([1-9]?\d|100)}$/,
}

/**
 * Sends the commands of one session and follows each to its end. The session owns the
 * grants, and tells this when they or the connection go. It can only submit an action from
 * a live snapshot.
 */
export class CommandDesk {
  readonly #host: CommandHost
  readonly #pending = new Map<string, PendingCommand>()
  /** Commands that nobody waits for any more. The gateway still says how each of them ended. */
  readonly #past = new Set<string>()
  #feedback: Feedback | null = null
  #activated?: string
  #feedbackId = 0
  #feedbackTimer?: ReturnType<typeof setTimeout>

  constructor(host: CommandHost) {
    this.#host = host
  }

  sendGranted(actionId: string, args: Model): string | null {
    if (!this.#host.grants()?.includes(actionId)) return null
    const op = actionId.split('.')[1]
    // The arguments of a described key came from the gateway, which takes them for that key alone.
    if (!/^key_/.test(op) && !(ARGUMENTS[op] ?? /^{}$/).test(JSON.stringify(args))) return null
    return this.submit(actionId, args, {}, op)
  }

  /**
   * Submits a typed intent. `overlay` holds the top-level model keys to show
   * optimistically while the command is in flight. Returns the request ID, or
   * null when controls are disabled or the action is already pending. A refused
   * command is not queued and nothing is ever replayed.
   */
  submit(actionId: string, args: Model, overlay: Model = {}, grantedOperation?: string): string | null {
    const epoch = this.#host.epoch()
    if (epoch === null) return null
    const grants = this.#host.grants()
    const [item] = actionId.split('.')
    let before: PendingCommand | undefined
    for (const entry of this.#pending.values()) {
      if (entry.actionId === actionId && entry.again) {
        before = entry
        continue
      }
      if (entry.actionId === actionId) return null
      if (grants && entry.actionId.split('.')[0] === item &&
          !stops(grantedOperation ?? '', entry.actionId)) return null
    }
    // The new Stop takes the place of the one before it, here as at the gateway.
    if (before) {
      clearTimeout(before.timer)
      this.#pending.delete(before.requestId)
      this.#past.add(before.requestId)
    }
    // What became of the last command to a device is no word on the new one.
    if ([this.#feedback?.actionId, this.#activated].some(id => id?.split('.')[0] === item)) this.clear()
    const requestId = this.#host.newRequestId()
    // One deadline from dispatch. Allow 5s for service acceptance, then
    // 30s/25s/10s/3s for observation and 2s for delivery. ACK never restarts it.
    const expire = () => this.#onCommandDeadline(requestId)
    const timer = !grantedOperation ? setTimeout(expire, this.#host.timings.commandTimeoutMs) :
      grantedOperation === 'stop_door' || stops('stop_door', actionId) ? setTimeout(expire, 37_000) :
      stops('shade_stop', actionId) ? setTimeout(expire, 32_000) :
      grantedOperation === 'lock' || grantedOperation === 'unlock' ? setTimeout(expire, 17_000) : setTimeout(expire, 10_000)
    this.#pending.set(requestId, { requestId, actionId, epoch, status: 'pending', overlay, timer })
    this.#host.send({ type: 'command', requestId, epoch, actionId, args })
    this.#host.publish()
    return requestId
  }

  dismissFeedback(): void {
    this.clear()
    this.#host.publish()
  }

  // The rest is for the session.

  stop(): void {
    clearTimeout(this.#feedbackTimer)
  }

  /** Forgets every command. Returns the action of the oldest. */
  end(): string | undefined {
    const [first] = this.#pending.values()
    for (const { requestId, timer } of this.#pending.values()) {
      clearTimeout(timer)
      this.#past.add(requestId)
    }
    this.#pending.clear()
    return first?.actionId
  }

  clear(): void {
    this.stop()
    this.#feedback = null
    this.#activated = undefined
  }

  /** Whether each grant still names the kind of device it was given for, and an action that its view may use. */
  accepts({ grants = [], model }: SnapshotMessage, state: ReadOnlySessionState): boolean {
    return grants.every((id) => {
      const [key, action] = id.split('.')
      const entry = state.model?.[key]
      const given = model[key]
      return isModel(entry) && isModel(given) && entry.kind === given.kind &&
        supportsAction(state.requestedViewId, entry.kind, entry.group, action)
    })
  }

  onResult(message: ResultMessage): boolean {
    const entry = this.#pending.get(message.requestId)
    if (!entry) return message.status === 'accepted' ? this.#past.has(message.requestId) : this.#past.delete(message.requestId)
    switch (message.status) {
      case 'accepted':
        entry.status = 'accepted'
        if (/\.stop_door$/.test(entry.actionId)) setTimeout(() => {
          if (!this.#pending.has(entry.requestId)) return
          entry.again = true
          this.#host.publish()
        }, 3000)
        break
      case 'confirmed':
        // A confirmation says the value was observed at some point after
        // dispatch. It can arrive after the value was changed back elsewhere,
        // and the gateway may have merged both changes into no diff at all. So
        // it only ends the command: the optimistic value goes, and the latest
        // model, which the diffs keep current, is what is shown and tapped next.
        clearTimeout(entry.timer)
        this.#pending.delete(entry.requestId)
        if (this.#host.grants() && entry.actionId.endsWith('.activate')) this.tell(entry.actionId, 'activated')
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
        // Nor of a door that this panel itself has sent back: what it was asked last has the word.
        const back = [...this.#pending.values()].some(({ actionId }) =>
          actionId.split('.')[0] === entry.actionId.split('.')[0] && stops('stop_door', actionId))
        if (!ended || !(shade || back)) this.tell(entry.actionId, message.status)
        break
      }
    }
    this.#host.publish()
    return true
  }

  #onCommandDeadline(requestId: string): void {
    const entry = this.#pending.get(requestId)
    if (!entry) return
    this.#pending.delete(requestId)
    this.tell(entry.actionId, 'timeout')
    this.#host.publish()
  }

  /** Shows how a command ended, for a while. */
  tell(actionId: string, reason: FeedbackReason | 'activated'): void {
    this.clear()
    if (reason === 'activated') this.#activated = actionId
    else this.#feedback = { id: ++this.#feedbackId, actionId, reason }
    // Without a link nobody can read it on the row of a door or a lock. Its time begins when that row is back.
    if (ENTRY.test(actionId) && (reason === 'disconnected' || reason === 'unavailable')) this.#feedbackTimer = setTimeout(() => this.dismissFeedback(), 60_000)
    else this.#fade()
  }

  /** The link is back, and the rows with it. */
  back(): void {
    if (!this.#feedback || !ENTRY.test(this.#feedback.actionId)) return
    this.stop()
    this.#fade()
  }

  #fade(): void {
    this.#feedbackTimer = setTimeout(() => this.dismissFeedback(), this.#host.timings.feedbackMs)
  }

  /** What the session's state says of the commands. */
  report({ model, epoch }: ReadOnlySessionState): Pick<SessionState, 'display' | 'pendingActions' | 'again' | 'feedback' | 'activated'> {
    let display = model
    const pendingActions: string[] = []
    const again: string[] = []
    for (const entry of this.#pending.values()) {
      pendingActions.push(entry.actionId)
      if (entry.again) again.push(entry.actionId)
      if (display && entry.epoch === epoch) display = { ...display, ...entry.overlay }
    }
    return { display, pendingActions, ...(again.length && { again }), feedback: this.#feedback, ...(this.#activated && { activated: this.#activated }) }
  }
}

/** A session with its commands from the start, as the feature harnesses and the tests use it. */
export class ConnectedPanelSession extends HomePanelSession {
  readonly #desk: CommandDesk
  readonly sendGranted: CommandDesk['sendGranted']

  constructor(options: SessionOptions) {
    super(options)
    this.#desk = this.equip((host) => new CommandDesk(host))
    this.sendGranted = this.#desk.sendGranted.bind(this.#desk)
  }

  dismissFeedback(): void {
    this.#desk.dismissFeedback()
  }

  protected submit(actionId: string, args: Model, overlay?: Model): string | null {
    return this.#desk.submit(actionId, args, overlay)
  }
}

/** The isolated feature harnesses also exercise arbitrary intents and overlays. */
export class PanelSession extends ConnectedPanelSession {
  command(actionId: string, args: Model, overlay?: Model): string | null {
    return this.submit(actionId, args, overlay)
  }
}
