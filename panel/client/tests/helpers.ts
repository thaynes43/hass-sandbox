import { readFileSync } from 'node:fs'
import type { Connect, Socket, SocketHandlers } from '../src/core/session.ts'
import type { Readable } from '../src/core/store.ts'

/** Every group that the gateway may send to Home, from its own source. */
export const HOME_GROUP_IDS = [.../^HOME_GROUPS = frozenset\(\s*\{([^}]*)\}/m
  .exec(readFileSync(new URL('../../gateway/panel_gateway/connected.py', import.meta.url), 'utf8'))![1].matchAll(/"([a-z]+)"/g)].map(([, id]) => id)

/** A value as it arrives: a field that was not set is not there. */
export const sent = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

/** One fake socket. Frames the client sends are recorded already parsed. */
export class MockSocket implements Socket {
  sent: Record<string, unknown>[] = []
  closed = false
  handlers: SocketHandlers

  constructor(handlers: SocketHandlers) {
    this.handlers = handlers
  }

  send(text: string): void {
    if (this.closed) throw new Error('socket is closed')
    this.sent.push(JSON.parse(text) as Record<string, unknown>)
  }

  close(): void {
    this.closed = true
  }

  open(): void {
    this.handlers.onOpen()
  }

  push(message: unknown): void {
    this.handlers.onMessage(typeof message === 'string' ? message : JSON.stringify(message))
  }

  drop(): void {
    this.closed = true
    this.handlers.onClose()
  }
}

/** Mock transport: every connection attempt is recorded and never touches a network. */
export class MockNet {
  sockets: MockSocket[] = []

  connect: Connect = (handlers) => {
    const socket = new MockSocket(handlers)
    this.sockets.push(socket)
    return socket
  }

  get last(): MockSocket {
    const socket = this.sockets.at(-1)
    if (!socket) throw new Error('no connection attempt yet')
    return socket
  }

  get openCount(): number {
    return this.sockets.filter((socket) => !socket.closed).length
  }
}

export function read<T>(store: Readable<T>): T {
  let value: T | undefined
  store.subscribe((next) => (value = next))()
  return value as T
}

export function snapshot(
  requestId: string,
  viewId: string,
  epoch: number,
  on = false,
  available = true,
): Record<string, unknown> {
  return {
    type: 'snapshot',
    requestId,
    viewId,
    epoch,
    seq: 0,
    available,
    model: { lamp: { on } },
    schemaVersion: 1,
  }
}

/** Lets already-resolved promise chains run; fake timers do not advance microtasks. */
export async function flush(): Promise<void> {
  for (let i = 0; i < 12; i += 1) await Promise.resolve()
}
