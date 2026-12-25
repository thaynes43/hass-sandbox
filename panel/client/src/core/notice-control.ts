import { faultText } from './notice-tile.ts'
import type { Notice } from './notice-view.ts'

/**
 * Pause, resume and dismiss for the notice sheet. The server owns every rule: it compares
 * each request with the publisher's current list and answers only from the publisher's own
 * state. This file keeps the one confirmation on screen honest and words the outcome.
 * It never repeats a request, and it sends nothing the reader did not start.
 *
 * The question itself sends nothing. So however the sheet is closed under it, no display is
 * left standing. The answer names the notice as Home's card does (`clear`), and the server
 * pauses, dismisses and lets the rotation go again in that one request.
 */

export type Send = (body: Record<string, unknown>) => Promise<unknown>

export interface ControlView {
  /** `off` shows nothing to press: no answer yet, or none to be had. */
  readonly phase: 'off' | 'ready' | 'busy' | 'confirm'
  /** The notice awaiting the second tap, only while confirming or sending it. */
  readonly target: Notice | null
  readonly note: string
}

export const OFF: ControlView = { phase: 'off', target: null, note: '' }

const same = (a: Notice, b: Notice) => a.text === b.text && a.createdAt === b.createdAt

export type NoticeControl = ReturnType<typeof noticeControl>

export function noticeControl(send: Send, show: (view: ControlView) => void, gone: () => void = () => {}) {
  let view = OFF
  let closed = false

  function set(next: ControlView): void {
    view = next
    if (!closed) show(view)
  }
  const ready = (note = ''): void => set({ phase: 'ready', target: null, note })
  const busy = (target: Notice | null = null): void => set({ phase: 'busy', target, note: '' })

  async function ask(body: Record<string, unknown>): Promise<void> {
    const state = await send(body) as { paused?: unknown } | null
    // The request was answered but its result cannot be read, so it is not known to have worked.
    if (typeof state?.paused !== 'boolean') throw new Error('unconfirmed')
  }

  return {
    /** One read. It fails without an answer, and the sheet stays as it was: read only. */
    async open(): Promise<void> {
      await ask({ op: 'read' })
      ready()
    },

    async setPaused(paused: boolean): Promise<void> {
      if (view.phase !== 'ready') return
      busy()
      try {
        await ask({ op: 'pause', paused })
        ready()
      } catch (error) {
        ready(faultText(error))
      }
    },

    /** The first tap asks about the notice that was on the displays then. */
    arm(notice: Notice): void {
      if (view.phase === 'ready') set({ phase: 'confirm', target: notice, note: '' })
    },

    /** The second tap: the notice named on screen, and no other. */
    async confirm(): Promise<void> {
      const { phase, target } = view
      if (phase !== 'confirm' || !target) return
      busy(target)
      let note = 'Dismissed on every display.'
      try {
        await ask({ op: 'clear', text: target.text, createdAt: target.createdAt ?? null })
        if (!closed) gone()
      } catch (error) {
        note = (error as Error).message === 'conflict' ? 'Nothing was dismissed. The display changed first, or this notice is about to end.'
          : faultText(error)
      }
      ready(note)
    },

    keep(): void {
      if (view.phase === 'confirm') ready()
    },

    /** Takes back a question about a notice that is gone, and says so in this one place. Turning to another one takes nothing back. */
    follow(notices: readonly Notice[]): void {
      const { phase, target } = view
      if (phase !== 'confirm' || notices.some(notice => same(notice, target!))) return
      gone()
      ready('This notice is no longer there, so nothing was dismissed.')
    },

    close(): void { closed = true },
  }
}
