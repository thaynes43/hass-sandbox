import type { Notice } from './notice-view.ts'

const FAULTS: Readonly<Record<string, string>> = {
  conflict: 'The display changed first, so nothing was sent.',
  unconfirmed: 'Not confirmed. Check the notices before you try again.',
  busy: 'Another display is changing this. Try again in a moment.',
}

export function faultText(error: unknown): string {
  const code = error instanceof Error ? error.message : ''
  return Object.hasOwn(FAULTS, code) ? FAULTS[code] : 'Not available right now.'
}

/**
 * What Home's Notifications card does on every display. A control display loads this with the
 * first tap that needs it. Requests go one at a time, in order. The server checks each against
 * the publisher's current list and permissions, and nothing here repeats one.
 */
export function noticeTile(request: (body: Record<string, unknown>) => Promise<unknown>) {
  let queue: Promise<unknown> = Promise.resolve()
  let wanted: Notice | undefined

  function send(body: Record<string, unknown>, still = () => true): Promise<unknown> {
    const sent = queue.then(() => still() && request(body))
    queue = sent.catch(() => {})
    return sent
  }
  const name = ({ text, createdAt }: Notice) => ({ text, createdAt: createdAt ?? null })

  return {
    /** Pauses every display on this notice. Of several quick turns only the last is sent. */
    async show(notice: Notice): Promise<void> {
      wanted = notice
      // This display keeps its own place, so a turn that is not shared needs no message.
      await send({ op: 'show', ...name(notice) }, () => wanted === notice).catch(() => {})
    },
    async play(): Promise<void> {
      wanted = undefined
      await send({ op: 'pause', paused: false }).catch(() => {})
    },
    /** Dismisses this notice, and no other, on every display. Answers what went wrong, or nothing. */
    clear(notice: Notice): Promise<string> {
      wanted = undefined
      return send({ op: 'clear', ...name(notice) }).then(() => '', faultText)
    },
  }
}
