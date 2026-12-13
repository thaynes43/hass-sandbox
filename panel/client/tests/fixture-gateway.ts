import { isModel, PROTOCOL_VERSION, SCHEMA_VERSION, type Model } from '../src/core/protocol.ts'
import type { Connect } from '../src/core/session.ts'

/**
 * In-memory stand-in for the gateway, speaking the fixture wire contract. All
 * data is synthetic: one lamp, `{ lamp: { on } }`, changed only by `lamp.set`.
 * It opens no socket and makes no request, so the shell can run with nothing
 * behind it. Frames cross as JSON text on timers, like a real socket would.
 */
export const FIXTURE_VIEWS: readonly string[] = ['home', 'rooms', 'rooms/kitchen']

export interface FixtureGatewayOptions {
  latencyMs?: number
  confirmMs?: number
  heartbeatMs?: number
}

export function createFixtureGateway(options: FixtureGatewayOptions = {}): { connect: Connect } {
  const { latencyMs = 20, confirmMs = 150, heartbeatMs = 4000 } = options
  let lamp = { on: false }
  let epochCounter = 0
  let heartbeatCounter = 0

  const connect: Connect = (handlers) => {
    let closed = false
    let greeted = false
    let epoch = 0
    let seq = 0
    const seenRequests = new Set<string>()
    let heartbeatTimer: ReturnType<typeof setTimeout> | null = null

    const later = (run: () => void, delay: number) =>
      setTimeout(() => {
        if (!closed) run()
      }, delay)
    const emit = (message: Model) => later(() => handlers.onMessage(JSON.stringify(message)), latencyMs)

    function beat(): void {
      heartbeatTimer = later(() => {
        emit({ type: 'heartbeat', id: `fixture-${++heartbeatCounter}`, available: true })
        beat()
      }, heartbeatMs)
    }

    function hangUp(): void {
      later(() => {
        closed = true
        handlers.onClose()
      }, latencyMs)
    }

    function sendSnapshot(requestId: string, viewId: string): void {
      epoch = ++epochCounter
      seq = 0
      emit({
        type: 'snapshot',
        requestId,
        viewId,
        epoch,
        seq: 0,
        available: true,
        model: { lamp: { ...lamp } },
        schemaVersion: SCHEMA_VERSION,
      })
    }

    function onCommand(message: Model): void {
      const { requestId, args } = message
      if (typeof requestId !== 'string' || seenRequests.has(requestId)) return
      seenRequests.add(requestId)
      const on = isModel(args) ? args.on : undefined
      // Stale epochs are refused at dispatch, before anything changes.
      if (message.epoch !== epoch || message.actionId !== 'lamp.set' || typeof on !== 'boolean') {
        emit({ type: 'result', requestId, status: 'rejected' })
        return
      }
      emit({ type: 'result', requestId, status: 'accepted' })
      later(() => {
        lamp = { on }
        emit({ type: 'diff', epoch, seq: ++seq, changes: { lamp: { ...lamp } }, removed: [] })
        emit({ type: 'result', requestId, status: 'confirmed' })
      }, confirmMs)
    }

    later(() => {
      handlers.onOpen()
      beat()
    }, latencyMs)

    return {
      send(text) {
        if (closed) throw new Error('fixture socket is closed')
        let message: unknown
        try {
          message = JSON.parse(text)
        } catch {
          return
        }
        if (!isModel(message)) return
        const { requestId, viewId } = message
        if (message.type === 'hello') {
          const supported =
            message.version === PROTOCOL_VERSION && typeof viewId === 'string' && FIXTURE_VIEWS.includes(viewId)
          if (!supported || typeof requestId !== 'string') {
            hangUp()
            return
          }
          greeted = true
          sendSnapshot(requestId, viewId as string)
        } else if (!greeted) {
          hangUp()
        } else if (message.type === 'view') {
          // A view outside the fixture set is denied: no snapshot is sent.
          if (typeof requestId === 'string' && typeof viewId === 'string' && FIXTURE_VIEWS.includes(viewId)) {
            sendSnapshot(requestId, viewId)
          }
        } else if (message.type === 'command') {
          onCommand(message)
        }
        // Heartbeat echoes and telemetry are accepted and discarded.
      },
      close() {
        closed = true
        if (heartbeatTimer !== null) clearTimeout(heartbeatTimer)
      },
    }
  }

  return { connect }
}
