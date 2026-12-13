import { createServer } from 'node:http'
import { readFileSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'
import { pathToFileURL } from 'node:url'
import { WebSocket, WebSocketServer } from 'ws'

export const fixture = JSON.parse(readFileSync(new URL('../fixtures/lamp.json', import.meta.url)))
const { entityId } = fixture
const haVersion = '2026.12.0'
const host = '127.0.0.1'
const path = '/api/websocket'
const validId = (id) => Number.isSafeInteger(id) && id > 0
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
const hasOnly = (value, keys) => isObject(value) && Object.keys(value).every((key) => keys.includes(key))

export async function startMockHa({ synthetic, token, port = 0 } = {}) {
  if (synthetic !== true || typeof token !== 'string' || !token.trim()) {
    throw new Error('Explicit synthetic mode and an ephemeral synthetic identity are required')
  }
  if (!Number.isInteger(port) || port < 0 || port > 65535) throw new Error('Invalid fixture port')

  const server = createServer((_request, response) => response.writeHead(404).end())
  const ws = new WebSocketServer({ noServer: true, maxPayload: 16 * 1024 })
  const clients = new Map()
  let subscriptions = []
  let deniedSubscriptions = 0
  let serviceCalls = 0
  let sequence = 0
  let lampOn = fixture.model.lamp.on
  let online = true
  let closed = false
  let faultTimer
  let returnFromFault
  let cancelBurst

  function send(socket, frame) {
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(frame))
  }

  function context() {
    return { id: String(++sequence).padStart(26, '0'), parent_id: null, user_id: null }
  }

  let lampContext = context()
  let changedAt = Date.now() / 1000

  function setLamp(on, eventContext = context()) {
    if (on === lampOn) return
    lampOn = on
    lampContext = eventContext
    changedAt = Date.now() / 1000
    for (const [socket, subscriptions] of clients) {
      for (const id of subscriptions) {
        send(socket, {
          id, type: 'event',
          event: { c: { [entityId]: { '+': { s: on ? 'on' : 'off', c: lampContext.id, lc: changedAt } } } },
        })
      }
    }
  }

  server.on('upgrade', (request, socket, head) => {
    if (request.url !== path || request.headers.host !== `${host}:${server.address().port}`) {
      socket.end('HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n')
      return
    }
    if (!online) {
      socket.end('HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n')
      return
    }
    ws.handleUpgrade(request, socket, head, (connection) => ws.emit('connection', connection))
  })

  ws.on('connection', (socket) => {
    const active = new Set()
    let authenticated = false
    let lastId = 0
    socket.on('error', () => socket.terminate())
    socket.on('close', () => clients.delete(socket))
    send(socket, { type: 'auth_required', ha_version: haVersion })
    socket.on('message', (data, binary) => {
      let message
      try {
        if (binary) throw new Error('Text frames only')
        message = JSON.parse(data.toString())
        if (!isObject(message)) throw new Error('Object required')
      } catch {
        socket.close(1007, 'invalid JSON object')
        return
      }
      if (!authenticated) {
        if (message.type !== 'auth' || message.access_token !== token) {
          send(socket, { type: 'auth_invalid', message: 'Synthetic identity required' })
          socket.close(1008)
          return
        }
        authenticated = true
        clients.set(socket, active)
        send(socket, { type: 'auth_ok', ha_version: haVersion })
        return
      }
      if (!online) return
      const { id, type } = message
      if (!validId(id) || id <= lastId) {
        socket.close(1008, 'increasing positive command IDs required')
        return
      }
      lastId = id
      const result = (value = null) => send(socket, { id, type: 'result', success: true, result: value })
      const reject = (code, message) => send(socket, { id, type: 'result', success: false, error: { code, message } })
      switch (type) {
        case 'subscribe_entities': {
          const ids = message.entity_ids
          if (!hasOnly(message, ['id', 'type', 'entity_ids']) ||
              !Array.isArray(ids) || ids.length !== 1 || ids[0] !== entityId) {
            deniedSubscriptions++
            reject('unauthorized', 'Explicit fixture entity scope required')
            return
          }
          subscriptions.push([entityId])
          active.add(id)
          result()
          send(socket, {
            id, type: 'event',
            event: { a: { [entityId]: { s: lampOn ? 'on' : 'off', a: {}, c: lampContext.id, lc: changedAt } } },
          })
          return
        }
        case 'unsubscribe_events':
          if (active.delete(message.subscription)) result()
          else reject('not_found', 'Unknown subscription')
          return
        case 'ping':
          send(socket, { id, type: 'pong' })
          return
        case 'call_service': {
          const { domain, service, target, service_data: data } = message
          if (domain !== 'light' || !['turn_on', 'turn_off'].includes(service) ||
              !hasOnly(target, ['entity_id']) || target.entity_id !== entityId ||
              !hasOnly(message, ['id', 'type', 'domain', 'service', 'target', 'service_data', 'return_response']) ||
              (data !== undefined && !hasOnly(data, [])) ||
              (message.return_response !== undefined && message.return_response !== false)) {
            reject('unauthorized', 'Only fixture lamp commands are allowed')
            return
          }
          serviceCalls++
          const eventContext = context()
          result({ context: eventContext })
          setLamp(service === 'turn_on', eventContext)
          return
        }
        default:
          reject('unknown_command', 'Unsupported fixture command')
      }
    })
  })

  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(port, host, resolve)
  })

  function fault(kind, durationMs) {
    if (closed || !online) throw new Error('Fixture fault already active or server closed')
    if (!Number.isInteger(durationMs) || durationMs < 1 || durationMs > 120_000) {
      throw new Error('Invalid fixture fault duration')
    }
    online = false
    cancelBurst?.abort()
    for (const socket of ws.clients) {
      if (kind === 'drop') socket.terminate()
      else socket.close(1012, 'fixture restart')
    }
    if (kind === 'restart') {
      lampOn = fixture.model.lamp.on
      lampContext = context()
      changedAt = Date.now() / 1000
    }
    return new Promise((resolve) => {
      returnFromFault = resolve
      faultTimer = setTimeout(() => {
        online = true
        returnFromFault = undefined
        resolve(performance.now())
      }, durationMs)
    })
  }

  return {
    url: `ws://${host}:${server.address().port}${path}`,
    audit: () => ({ subscriptions: structuredClone(subscriptions), deniedSubscriptions, serviceCalls }),
    async burst({ durationMs = fixture.burst.durationMs } = {}) {
      if (closed || !online || cancelBurst) throw new Error('Fixture cannot start another burst')
      if (!Number.isInteger(durationMs) || durationMs < 20 || durationMs > fixture.burst.durationMs) {
        throw new Error('Invalid fixture burst duration')
      }
      const cancellation = new AbortController()
      cancelBurst = cancellation
      let changes = 0
      const interval = 1000 / fixture.burst.changesPerSecond
      const start = performance.now()
      try {
        for (let at = interval; at <= durationMs; at += interval) {
          await delay(Math.max(0, start + at - performance.now()), undefined, { signal: cancellation.signal })
          setLamp(!lampOn)
          changes++
        }
      } catch (error) {
        if (error.name !== 'AbortError') throw error
      } finally {
        cancelBurst = undefined
      }
      return changes
    },
    drop: (durationMs = 60_000) => fault('drop', durationMs),
    restart: (durationMs = 1000) => fault('restart', durationMs),
    async close() {
      if (closed) return
      closed = true
      clearTimeout(faultTimer)
      returnFromFault?.(null)
      cancelBurst?.abort()
      for (const socket of ws.clients) socket.terminate()
      await new Promise((resolve) => ws.close(resolve))
      await new Promise((resolve) => server.close(resolve))
    },
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , mode, port, ...extra] = process.argv
  if (mode !== '--synthetic-loopback' || extra.length) {
    throw new Error('Usage: node mock-ha.mjs --synthetic-loopback [port]')
  }
  const mock = await startMockHa({
    synthetic: true,
    token: process.env.PANEL_MOCK_HA_TOKEN,
    port: port === undefined ? 0 : Number(port),
  })
  console.log(mock.url)
  process.once('SIGINT', () => void mock.close())
  process.once('SIGTERM', () => void mock.close())
}
