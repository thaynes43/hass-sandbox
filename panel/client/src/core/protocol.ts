/**
 * Panel fixture wire contract (OP1024, OP1025, OP1027): JSON, camelCase, one
 * WebSocket at `/ws`. The exact client behavior is described in ../../README.md.
 */
export const PROTOCOL_VERSION = 1
export const SCHEMA_VERSION = 1
export const HELLO_VIEW_ID = 'home'

export type Model = Record<string, unknown>
export type ResultStatus = 'accepted' | 'confirmed' | 'rejected' | 'error' | 'interrupted'

export interface HelloMessage {
  type: 'hello'
  version: 1
  viewId: string
  requestId: string
  /** The running build, for the gateway's log. */
  build?: string
}
export interface ViewMessage {
  type: 'view'
  viewId: string
  requestId: string
  /** The commands of cards that have not ended on the view that is left. */
  given?: readonly number[]
}
export interface CommandMessage {
  type: 'command'
  requestId: string
  epoch: number
  actionId: string
  args: Model
  /** Doors and locks only: how many ms ago the display read the gateway's last heartbeat or snapshot. */
  heard?: number
}
export interface HeartbeatMessage {
  type: 'heartbeat'
  id: string
  available: boolean
}
/**
 * The gateway's telemetry allowlist with each field's inclusive maximum (the
 * minimum is 0). It mirrors `TELEMETRY_FIELDS` in the gateway's `protocol.py`:
 * the gateway drops a whole report that holds any other key or an out-of-range
 * value.
 */
export const TELEMETRY_WIRE_LIMITS = {
  tapMs: 60_000,
  longTaskMs: 60_000,
  longTaskCount: 10_000,
  heapBytes: 8_589_934_592,
  reconnectCount: 10_000,
  reconnectMs: 600_000,
} as const

export type TelemetryWireField = keyof typeof TELEMETRY_WIRE_LIMITS
export type TelemetryWireMetrics = Partial<Record<TelemetryWireField, number>>

export interface TelemetryMessage {
  type: 'telemetry'
  metrics: TelemetryWireMetrics
}
export type ClientMessage = HelloMessage | ViewMessage | CommandMessage | HeartbeatMessage | TelemetryMessage

export interface SnapshotMessage {
  type: 'snapshot'
  requestId: string
  viewId: string
  epoch: number
  seq: 0
  available: boolean
  model: Model
  schemaVersion: 1
  /** Optional, view-scoped capabilities. Invalid lists are discarded in full. */
  readonly grants?: readonly string[]
  /** The card actions this display may use on Home. The gateway checks each request again. */
  readonly cards?: readonly string[]
  /** This gateway takes `heard` in a command. */
  readonly heard?: true
  /** This gateway takes `given` in a `view`, and finishes those commands. */
  readonly given?: true
}
export interface DiffMessage {
  type: 'diff'
  epoch: number
  seq: number
  changes: Model
  removed: string[]
}
export interface ResultMessage {
  type: 'result'
  requestId: string
  status: ResultStatus
}
export type ServerMessage = SnapshotMessage | DiffMessage | ResultMessage | HeartbeatMessage

const MAX_ID_LENGTH = 128
const RESULT_STATUSES: readonly string[] = ['accepted', 'confirmed', 'rejected', 'error', 'interrupted']
const NAMED_ACTION = /^item_[0-9a-f]{24}\.[a-z][a-z_]{0,31}$/
// The gateway's tests compare this with every command it can grant. The gateway describes each `key_` itself.
const KNOWN_ACTION = /\.(level|set|warmth|color|shade_(open|close|stop)|(open|close|stop)_door|position|tilt|activate|temperature|play|pause|volume|(un)?lock|key_[a-z_]+)$/

/**
 * The actions this client can send. A newer gateway may name one that this client does not know:
 * that one is left out and the rest stay. A malformed, repeated or overlong list grants nothing.
 */
function snapshotGrants(value: unknown): readonly string[] | undefined {
  // Far above any room: the largest has 24 items, with at most thirteen intents each.
  if (!Array.isArray(value) || value.length > 768 || new Set(value).size < value.length ||
      !value.every(id => typeof id === 'string' && NAMED_ACTION.test(id))) return
  const grants: string[] = value.filter(id => KNOWN_ACTION.test(id))
  return grants.length ? Object.freeze(grants) : undefined
}

export function isModel(value: unknown): value is Model {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isId(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= MAX_ID_LENGTH
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

/**
 * Parses one inbound frame. Anything that is not exactly a known, well-typed
 * server message returns null and is dropped by the session. Unknown extra
 * fields are discarded rather than passed on.
 */
export function parseServerMessage(text: string): ServerMessage | null {
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch {
    return null
  }
  if (!isModel(raw)) return null

  switch (raw.type) {
    case 'snapshot':
      if (
        isId(raw.requestId) &&
        isId(raw.viewId) &&
        isPositiveInteger(raw.epoch) &&
        raw.seq === 0 &&
        typeof raw.available === 'boolean' &&
        isModel(raw.model) &&
        raw.schemaVersion === SCHEMA_VERSION
      ) {
        const grants = snapshotGrants(raw.grants)
        const { cards } = raw
        return {
          type: 'snapshot',
          requestId: raw.requestId,
          viewId: raw.viewId,
          epoch: raw.epoch,
          seq: 0,
          available: raw.available,
          model: raw.model,
          schemaVersion: SCHEMA_VERSION,
          ...(grants === undefined ? {} : { grants }),
          ...(raw.heard === true ? { heard: true } : {}),
          ...(raw.given === true ? { given: true } : {}),
          ...(Array.isArray(cards) && cards.length < 33 && cards.every(name => typeof name === 'string' && /^[a-z]{1,16}$/.test(name)) ? { cards } : {}),
        }
      }
      return null
    case 'diff':
      if (
        isPositiveInteger(raw.epoch) &&
        isPositiveInteger(raw.seq) &&
        isModel(raw.changes) &&
        Array.isArray(raw.removed) &&
        raw.removed.every((key) => typeof key === 'string')
      ) {
        return {
          type: 'diff',
          epoch: raw.epoch,
          seq: raw.seq,
          changes: raw.changes,
          removed: raw.removed as string[],
        }
      }
      return null
    case 'result':
      if (isId(raw.requestId) && typeof raw.status === 'string' && RESULT_STATUSES.includes(raw.status)) {
        return { type: 'result', requestId: raw.requestId, status: raw.status as ResultStatus }
      }
      return null
    case 'heartbeat':
      if (isId(raw.id) && typeof raw.available === 'boolean') {
        return { type: 'heartbeat', id: raw.id, available: raw.available }
      }
      return null
    default:
      return null
  }
}
