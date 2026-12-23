import { isModel } from './protocol.ts'

/**
 * Pause, resume and dismiss for the notice sheet. The server owns every rule: it compares
 * each request with the publisher's current list and answers only from the publisher's own
 * state. This file keeps the one confirmation on screen honest and words the outcome.
 * It never repeats a request, and it sends nothing the reader did not start.
 */

export type Send = (body: Record<string, unknown>) => Promise<unknown>

/** The notice on every display, as the server names it. The token stands for this notice alone. */
export interface DisplayNotice {
  readonly token: string
  readonly text: string
  readonly createdAt?: number
  readonly dismissible: boolean
}

export interface NoticeState {
  readonly paused: boolean
  readonly notice: DisplayNotice | null
}

/** What the sheet is showing as live: the publisher's own pause flag and the notice on display. */
export interface Live {
  readonly paused: boolean
  readonly text?: string
  readonly createdAt?: number
}

export interface ControlView {
  /** `off` shows nothing to press: no answer yet, or none to be had. */
  readonly phase: 'off' | 'ready' | 'busy' | 'confirm'
  /** The notice awaiting the second tap, only while confirming or sending it. */
  readonly target: DisplayNotice | null
  readonly note: string
}

export const OFF: ControlView = { phase: 'off', target: null, note: '' }

export function parseNoticeState(raw: unknown): NoticeState | null {
  if (!isModel(raw) || typeof raw.paused !== 'boolean') return null
  const { paused, notice } = raw
  if (notice === null) return { paused, notice }
  if (!isModel(notice) || typeof notice.token !== 'string' || !/^[0-9a-f]{32}$/.test(notice.token) ||
      typeof notice.text !== 'string' || notice.text === '' || typeof notice.dismissible !== 'boolean') return null
  const { token, text, dismissible, createdAt } = notice
  return { paused, notice: { token, text, dismissible, ...(typeof createdAt === 'number' && { createdAt }) } }
}

const MOVED = 'The display changed first, so nothing was dismissed.'
const FAULTS: Readonly<Record<string, string>> = {
  conflict: 'The display changed first, so nothing was sent.',
  unconfirmed: 'Not confirmed. Check the notices before you try again.',
  busy: 'Another display is changing this. Try again in a moment.',
}

export function faultText(error: unknown): string {
  const code = error instanceof Error ? error.message : ''
  return Object.hasOwn(FAULTS, code) ? FAULTS[code] : 'Not available right now.'
}

export function sameNotice(notice: DisplayNotice | null, live: Live): boolean {
  return notice !== null && notice.text === live.text && notice.createdAt === live.createdAt
}

export type NoticeControl = ReturnType<typeof noticeControl>

export function noticeControl(send: Send, show: (view: ControlView) => void, dismissed: () => void = () => {}) {
  let view = OFF
  let closed = false
  let wasPaused = false
  // True while rotation is paused only so that this confirmation can be read.
  let held = false

  function set(next: ControlView): void {
    view = next
    if (!closed) show(view)
  }
  const ready = (note = ''): void => set({ phase: 'ready', target: null, note })
  const busy = (target: DisplayNotice | null = null): void => set({ phase: 'busy', target, note: '' })

  async function ask(body: Record<string, unknown>): Promise<NoticeState> {
    const state = parseNoticeState(await send(body))
    // The request was answered but its result cannot be read, so it is not known to have worked.
    if (!state) throw new Error('unconfirmed')
    return state
  }

  /** Undoes the pause this flow made, and says so when it cannot. */
  async function release(note: string): Promise<string> {
    if (!held) return note
    held = false
    try {
      await ask({ op: 'pause', paused: false })
      return note
    } catch {
      return `${note} Rotation may still be paused.`.trim()
    }
  }

  return {
    /** One read. Without an answer the sheet stays as it was: read only. */
    async open(): Promise<void> {
      try {
        await ask({ op: 'read' })
        ready()
      } catch {
        set(OFF)
      }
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

    /** The first tap. Rotation is held so that the notice cannot change under the second one. */
    async arm(seen: Live): Promise<void> {
      if (view.phase !== 'ready') return
      busy()
      try {
        let state = await ask({ op: 'read' })
        if (!state.paused) {
          state = await ask({ op: 'pause', paused: true })
          held = true
        }
        const { notice } = state
        if (closed) await release('')
        else if (!sameNotice(notice, seen)) ready(await release(MOVED))
        else if (!notice?.dismissible) ready(await release('This notice or the pause is about to end. Try again in a moment.'))
        else set({ phase: 'confirm', target: notice, note: '' })
      } catch (error) {
        ready(await release(faultText(error)))
      }
    },

    /** The second tap: the notice named on screen, and no other. */
    async confirm(): Promise<void> {
      const { phase, target } = view
      if (phase !== 'confirm' || !target) return
      busy(target)
      let note = 'Dismissed on every display.'
      try {
        await ask({ op: 'dismiss', notice: target.token })
        if (!closed) dismissed()
      } catch (error) {
        note = faultText(error)
      }
      ready(await release(note))
    },

    async keep(): Promise<void> {
      if (view.phase !== 'confirm') return
      busy()
      ready(await release(''))
    },

    /** Takes back a confirmation once the display shows another notice or starts turning again. */
    async follow(live: Live): Promise<void> {
      // The feed can trail the pause just made, so only a change from paused counts as a resume.
      const resumed = wasPaused && !live.paused
      wasPaused = live.paused
      if (view.phase !== 'confirm' || (!resumed && sameNotice(view.target, live))) return
      if (resumed) held = false
      busy()
      ready(await release(MOVED))
    },

    /** The sheet is gone. An unanswered confirmation counts as Keep. */
    async close(): Promise<void> {
      closed = true
      if (view.phase !== 'confirm') return
      set(OFF)
      await release('')
    },
  }
}
