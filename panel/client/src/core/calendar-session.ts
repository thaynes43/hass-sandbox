/**
 * The calendar sheet's way to the gateway. It outlives a break of the connection, so a form stays as it was typed.
 * Each connection answers a read before it may carry a change, and nothing from before the break is sent by itself.
 * As on the Board, a change never waits for a reading that is slow: the sheet may be closed before its turn comes.
 */
export function calendarSession(epoch: () => number | undefined,
  send: <T>(name: string, epoch: number, body: Record<string, unknown>) => Promise<T>) {
  let answered: number | undefined
  let closed = false
  let breaks = 0
  let pending: { read: boolean; ended: Promise<void> } | undefined

  const live = () => !closed && epoch() !== undefined

  async function request<T>(body: Record<string, unknown>): Promise<T> {
    const at = epoch()
    const before = breaks
    if (closed || at === undefined || (body.op !== 'read' && answered !== at)) throw new Error('unavailable')
    if (pending && (body.op === 'read' || !pending.read)) throw new Error('busy')
    let end = () => {}
    const mine = pending = { read: body.op === 'read', ended: new Promise<void>(resolve => end = resolve) }
    try {
      const result = await send<T>('calendar', at, body)
      // A restarted gateway can count from the same number again.
      if (closed || breaks !== before || epoch() !== at) throw new Error('unavailable')
      answered = at
      return result
    } finally {
      if (pending === mine) pending = undefined
      end()
    }
  }

  return {
    live, request,
    /** Ends with the request on its way, for a change only with another change. That can be one from before a break. */
    idle: async (change = false) => change && pending?.read ? undefined : pending?.ended,
    /** The connection broke. Nobody waits for a read any more, whose answer can take 16 seconds. A change may still arrive. */
    lost(): void {
      answered = undefined
      breaks++
      if (pending?.read) pending = undefined
    },
    close: () => { closed = true },
  }
}

export type CalendarSession = ReturnType<typeof calendarSession>
