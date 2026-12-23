/** Bind the calendar sheet once. A reconnect never upgrades a viewer or a stale editor. */
export function calendarSession(epoch: () => number | undefined,
  send: <T>(name: string, epoch: number, body: Record<string, unknown>) => Promise<T>) {
  const opening = epoch()
  let closed = false
  let pending = false
  let ready = false

  function live(): boolean {
    return !closed && opening !== undefined && epoch() === opening
  }

  async function request<T>(body: Record<string, unknown>): Promise<T> {
    if (opening === undefined || !live() || (!ready && (body.op !== 'read' || Object.keys(body).length !== 1))) {
      throw new Error('unavailable')
    }
    if (pending) throw new Error('busy')
    pending = true
    try {
      const result = await send<T>('calendar', opening, body)
      if (!live()) throw new Error('unavailable')
      ready = true
      return result
    } catch (error) {
      if (!ready) closed = true
      throw error
    } finally {
      pending = false
    }
  }

  return { live, request, close: () => { closed = true } }
}

export type CalendarSession = ReturnType<typeof calendarSession>
