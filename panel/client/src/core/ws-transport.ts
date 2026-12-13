import type { Connect } from './session.ts'

/**
 * Same-origin WebSocket at `/ws`. The address is derived from the page, so no
 * origin, host or credential is ever compiled in. The display's identity comes
 * from its session at the gateway, not from anything the client sends.
 */
export function createWsConnect(path = '/ws'): Connect {
  return (handlers) => {
    const url = new URL(path, window.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    url.hash = ''
    const socket = new WebSocket(url)
    socket.addEventListener('open', () => handlers.onOpen())
    socket.addEventListener('message', (event) => {
      if (typeof event.data === 'string') handlers.onMessage(event.data)
    })
    socket.addEventListener('close', (event) => handlers.onClose(event.code))
    socket.addEventListener('error', () => handlers.onClose())
    return {
      send: (text) => socket.send(text),
      close: () => socket.close(),
    }
  }
}
