import type { Connect } from './session.ts'

/** How long the gateway may take to answer `/session`. */
export const ASK_MS = 1500

/**
 * Same-origin WebSocket at `/ws`. The browser derives the address from the page, so no
 * origin, host or credential is ever compiled in. The display's identity comes
 * from its session at the gateway, not from anything the client sends.
 *
 * Chromium holds each new WebSocket of a page back for up to five seconds once
 * enough of them have failed in the last minutes, long after the link is back.
 * A plain request has no such penalty. So while something says no, each attempt
 * asks `/session` first and opens a socket only on a yes.
 *
 * On a link that is silent instead, a request is the slower way back: Chromium
 * keeps its unanswered connection and gives it to the next request, although
 * that connection is tried again only every so many seconds. A socket always
 * gets a new one. So a request without an answer is followed by a socket.
 */
export function createWsConnect(): Connect {
  /** Whether the next attempt starts with a socket: nothing has said no since the last one. */
  let direct = true

  /** The status of the answer, or 0 without one. */
  const ask = async (): Promise<number> => {
    const signal = AbortSignal.timeout(ASK_MS)
    direct = false
    // Network loss leaves identity unknown. Session generations ignore late answers.
    const status = await fetch('/session', { method: 'HEAD', cache: 'no-store', redirect: 'error', signal })
      .then((response) => response.status, () => 0)
    // Exactly the gateway's own yes. An error or a page from a proxy in front of it is not one.
    direct = status === 204 || signal.aborted
    return status
  }

  return (handlers) => {
    let socket: WebSocket | undefined
    let closed = false
    const open = () => {
      socket = new WebSocket('/ws')
      socket.addEventListener('open', () => handlers.onOpen())
      socket.addEventListener('message', (event) => {
        if (typeof event.data === 'string') handlers.onMessage(event.data)
      })
      // A failed upgrade fires error before close and masks HTTP status as 1006.
      // The close event owns retries. Only a confirmed refusal clears held readings.
      socket.addEventListener('close', async ({ code }) => {
        if (!closed) handlers.onClose(code === 1006 && await ask() === 401 ? 4401 : code)
      })
    }
    if (direct) open()
    else void ask().then((status) => {
      if (closed) return
      if (status === 204) open()
      else handlers.onClose(status === 401 ? 4401 : 1006)
    })
    return {
      send: (text) => socket!.send(text),
      close: () => {
        closed = true
        socket?.close()
      },
    }
  }
}
