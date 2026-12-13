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
    // A failed upgrade fires error before close and masks HTTP status as 1006.
    // The close event owns retries. Only a confirmed refusal clears held readings.
    socket.addEventListener('close', async ({ code }) => {
      if (code === 1006) {
        try {
          const response = await fetch('/session', {
            method: 'HEAD', cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(1500),
          })
          if (response.status === 401) return handlers.onClose(4401)
        } catch {
          // Network loss leaves identity unknown. Session generations ignore late probes.
        }
      }
      handlers.onClose(code)
    })
    return {
      send: (text) => socket.send(text),
      close: () => socket.close(),
    }
  }
}
