/**
 * The calendar sheet's way to the gateway. It outlives a break of the connection, so a form stays as it was typed.
 * Each connection answers a read before it may carry a change, and nothing from before the break is sent by itself.
 */
export function calendarSession(epoch: () => number | undefined,
  send: <T>(name: string, epoch: number, body: Record<string, unknown>) => Promise<T>) {
  let answered: number | undefined
  let closed = false
  let pending = false

  const live = () => !closed && epoch() !== undefined

  async function request<T>(body: Record<string, unknown>): Promise<T> {
    const at = epoch()
    if (closed || at === undefined || (body.op !== 'read' && answered !== at)) throw new Error('unavailable')
    if (pending) throw new Error('busy')
    pending = true
    try {
      const result = await send<T>('calendar', at, body)
      if (closed || epoch() !== at) throw new Error('unavailable')
      answered = at
      return result
    } finally {
      pending = false
    }
  }

  return {
    live, request,
    /** The connection broke. A restarted gateway can count from the same number again. */
    lost: () => { answered = undefined },
    close: () => { closed = true },
  }
}

export type CalendarSession = ReturnType<typeof calendarSession>
