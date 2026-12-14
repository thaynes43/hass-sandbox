import type { Model, ResultStatus } from '../../src/core/protocol.ts'
import type { Connect, SocketHandlers } from '../../src/core/session.ts'
import { ACTION_IDS, ROOM_VIEW_ID } from './room-control.ts'

/** Made-up room model: one of each control. A missing key means that control is unavailable. */
export const SYNTHETIC_MODEL: Model = {
  lamp: { on: false },
  switch: { on: false },
  fan: { on: false },
  scene: { available: true },
}

/** Every action enabled. A display with fewer rights passes a shorter list. */
export const ALL_CAPABILITIES: readonly string[] = Object.values(ACTION_IDS)

export interface SyntheticCommand {
  requestId: string
  epoch: number
  actionId: string
  args: Model
}

/**
 * An in-memory stand-in for the gateway, for mounting the controls with a real
 * `PanelSession` and no network: pass `gateway.connect` as the session's
 * `connect`. It answers `hello` and `view` with snapshots and each command with
 * the results scripted for its action, in order. An action with no script gets
 * no answer, so it times out. Every reply is sent on a later microtask, as a
 * socket would. It reaches nothing outside this object.
 */
export class SyntheticGateway {
  model: Model
  /** Results to send per action ID, in order, for example `['accepted', 'confirmed']`. */
  script: Record<string, readonly ResultStatus[]>
  /** Every command frame received, oldest first. */
  commands: SyntheticCommand[] = []
  available = true
  connections = 0

  private handlers: SocketHandlers | null = null
  private epoch = 0
  private seq = 0
  private viewId = ''

  constructor(model: Model = SYNTHETIC_MODEL, script: Record<string, readonly ResultStatus[]> = {}) {
    this.model = structuredClone(model)
    this.script = script
  }

  connect: Connect = (handlers) => {
    this.handlers = handlers
    this.connections += 1
    this.later(() => handlers.onOpen(), handlers)
    return {
      send: (text) => this.receive(JSON.parse(text) as Record<string, unknown>, handlers),
      close: () => {
        if (this.handlers === handlers) this.handlers = null
      },
    }
  }

  /** Sends one result for the latest unanswered command of an action. A confirmed set is applied to the model first. */
  result(actionId: string, status: ResultStatus): boolean {
    const command = this.commands.findLast((entry) => entry.actionId === actionId && !this.answered.has(entry.requestId))
    if (!command || !this.handlers) return false
    if (status !== 'accepted') this.answered.add(command.requestId)
    const key = Object.entries(ACTION_IDS).find(([, id]) => id === actionId)?.[0]
    if (status === 'confirmed' && key && key !== 'scene' && typeof command.args.on === 'boolean') {
      this.change({ [key]: { on: command.args.on } })
    }
    this.push({ type: 'result', requestId: command.requestId, status })
    return true
  }

  /** Changes the model as a device would and sends the diff. */
  change(changes: Model, removed: string[] = []): void {
    this.model = { ...this.model, ...structuredClone(changes) }
    for (const key of removed) delete this.model[key]
    if (this.viewId !== ROOM_VIEW_ID) return
    this.seq += 1
    this.push({ type: 'diff', epoch: this.epoch, seq: this.seq, changes, removed })
  }

  /** Reports upstream down or back, as a gateway heartbeat does. */
  heartbeat(available: boolean): void {
    this.available = available
    this.push({ type: 'heartbeat', id: `hb${this.epoch}-${this.seq}-${available ? 'up' : 'down'}`, available })
  }

  /** Closes the connection from the gateway side. */
  drop(code?: number): void {
    const handlers = this.handlers
    this.handlers = null
    handlers?.onClose(code)
  }

  private readonly answered = new Set<string>()

  private receive(frame: Record<string, unknown>, handlers: SocketHandlers): void {
    if (frame.type === 'hello' || frame.type === 'view') {
      const viewId = String(frame.viewId)
      const requestId = String(frame.requestId)
      this.later(() => {
        this.epoch += 1
        this.seq = 0
        this.viewId = viewId
        const model = viewId === ROOM_VIEW_ID ? structuredClone(this.model) : {}
        this.push({ type: 'snapshot', requestId, viewId, epoch: this.epoch, seq: 0, available: this.available, model, schemaVersion: 1 })
      }, handlers)
    } else if (frame.type === 'command') {
      const command = frame as unknown as SyntheticCommand
      this.commands.push(command)
      for (const status of this.script[command.actionId] ?? []) {
        this.later(() => this.result(command.actionId, status), handlers)
      }
    }
  }

  private later(run: () => void, handlers: SocketHandlers): void {
    void Promise.resolve().then(() => {
      if (this.handlers === handlers) run()
    })
  }

  private push(message: Record<string, unknown>): void {
    this.handlers?.onMessage(JSON.stringify(message))
  }
}
