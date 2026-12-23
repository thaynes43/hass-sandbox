import { writable, type Readable } from './store.ts'
import type { TimerSlot, TimerSlotView } from './timer-view.ts'

/**
 * The kitchen timer buttons on Home and the detail board: +1 min, a two-tap cancel and
 * stop. Every press names the run of the timer it was made for, and the gateway
 * judges it again. Nothing here changes what a timer shows: that is always the
 * reported state. A press is sent once, and never again by itself.
 */
export type TimerOp = 'add' | 'cancel' | 'stop'
/** A second Cancel tap counts only when it lands strictly inside this window. */
export const CONFIRM_MS = 3000
/** One card request runs at a time for all displays, and one may take 12 s. */
const READ_TRIES = 7

export interface SlotControls {
  /** The buttons that take a press now. */
  ops: readonly TimerOp[]
  /** Capture this handle at pointer/key down. Replacing a ring invalidates it. */
  stop?: () => void
  /** The next Cancel tap is sent. */
  armed: boolean
  /** The press on its way, until the gateway answers. */
  sending: TimerOp | null
  note: string
}
export interface TimerControlsView {
  /** `view`: this display cannot act, so no buttons are drawn. */
  mode: 'view' | 'loading' | 'ready'
  slots: Readonly<Record<TimerSlot, SlotControls>>
}
export interface TimerControls {
  readonly view: Readable<TimerControlsView>
  /** Takes the slots as reported now. A change of any of them asks the gateway again. */
  observe(slots: readonly TimerSlotView[]): void
  /** Handles one tap. Resolves to true only when the gateway confirmed the result. */
  press(slot: TimerSlot, op: TimerOp): Promise<boolean>
  destroy(): void
}
export interface TimerControlsOptions {
  /** The epoch of the sheet, taken once when it opened. Undefined on a display that cannot act. */
  epoch: number | undefined
  /** The epoch now. A sheet from an earlier one sends nothing. */
  current: () => number | undefined
  request: (epoch: number, body: Record<string, unknown>) => Promise<unknown>
  onStop?: (slot: TimerSlot) => void
  now?: () => number
}

interface Grant {
  state: string | null
  episode: string | null
  ops: readonly TimerOp[]
}
type Grants = Record<TimerSlot, Grant>

const SLOTS: readonly TimerSlot[] = [1, 2, 3]
const OPS: readonly string[] = ['add', 'cancel', 'stop']
const NOTES: Readonly<Record<string, string>> = {
  rejected: 'Not accepted',
  unavailable: 'Not available',
  conflict: 'Timer changed. Check it and try again.',
  busy: 'Busy. Try again.',
}
const UNCONFIRMED = 'Not confirmed. Check the timer.'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The gateway's answer, or null when any part of it is not as agreed. */
export function readGrants(reply: unknown): Grants | null {
  if (!isRecord(reply) || !Array.isArray(reply.slots) || reply.slots.length !== SLOTS.length) return null
  const grants: Partial<Grants> = {}
  for (const row of reply.slots as unknown[]) {
    if (!isRecord(row)) return null
    const { slot, state, episode, actions } = row
    const at = SLOTS.find((known) => known === slot)
    if (!at || grants[at] || !Array.isArray(actions) || !actions.every((op) => OPS.includes(op as string))) return null
    if (state !== null && typeof state !== 'string') return null
    if (episode !== null && (typeof episode !== 'string' || !/^[0-9a-f]{32}$/.test(episode))) return null
    if (actions.length > 0 && episode === null) return null
    if (actions.some(op => op === 'stop' ? state !== 'ringing' : state !== 'active' && state !== 'paused')) return null
    grants[at] = { state, episode, ops: actions as TimerOp[] }
  }
  return grants as Grants
}

/** What a slot reports, without the parts that only count down. */
function reported({ timer, ring, status }: TimerSlotView): string {
  const { duration, finishes_at, remaining } = timer.attributes
  return JSON.stringify([status, timer.state, ring.state, timer.label, ring.label, duration, finishes_at, remaining])
}

const quiet = (): SlotControls => ({ ops: [], armed: false, sending: null, note: '' })

export function createTimerControls({ epoch, current, request, onStop, now = Date.now }: TimerControlsOptions): TimerControls {
  let mode: TimerControlsView['mode'] = epoch === undefined ? 'view' : 'loading'
  let live: Partial<Record<TimerSlot, { status: string; report: string }>> = {}
  let grants: Grants | null = null
  /** The report each slot had when `grants` was asked for. A later one is not covered by it. */
  let asked: typeof live = {}
  let notes: Partial<Record<TimerSlot, string>> = {}
  let armed: { slot: TimerSlot; episode: string; at: number; timer: ReturnType<typeof setTimeout> } | null = null
  let sending: { slot: TimerSlot; op: TimerOp } | null = null
  let reading: Promise<void> | null = null
  let again = false
  let retry: ReturnType<typeof setTimeout> | null = null
  let done = false

  const store = writable<TimerControlsView>({ mode, slots: { 1: quiet(), 2: quiet(), 3: quiet() } })

  /** The grant for a slot, only while it still speaks of what the slot reports. */
  const grantFor = (slot: TimerSlot): Grant | null => {
    const grant = grants?.[slot]
    const seen = live[slot]
    return mode === 'ready' && grant && seen && seen === asked[slot] && seen.status === grant.state ? grant : null
  }
  const stopFor = (slot: TimerSlot) => {
    const grant = grantFor(slot)
    if (sending || !grant?.ops.includes('stop')) return
    const seen = live[slot]
    return () => {
      if (live[slot] === seen && grantFor(slot)?.episode === grant.episode) void controls.press(slot, 'stop')
    }
  }
  const publish = () => {
    if (done) return
    store.set({
      mode,
      slots: Object.fromEntries(SLOTS.map((slot) => [slot, {
        ops: sending ? [] : grantFor(slot)?.ops ?? [],
        stop: stopFor(slot),
        armed: armed?.slot === slot,
        sending: sending?.slot === slot ? sending.op : null,
        note: armed?.slot === slot ? 'Tap again to cancel' : notes[slot] ?? '',
      }])) as unknown as TimerControlsView['slots'],
    })
  }
  const disarm = () => {
    if (armed) clearTimeout(armed.timer)
    armed = null
  }
  const viewOnly = () => {
    disarm()
    mode = 'view'
    grants = null
    publish()
  }
  /** False once the connection the sheet opened on is gone. The sheet then only shows readings. */
  const fresh = (): boolean => {
    if (done || mode === 'view' || epoch === undefined) return false
    if (current() === epoch) return true
    viewOnly()
    return false
  }
  const take = (next: Grants, reports: typeof asked) => {
    grants = next
    asked = reports
    if (armed && grantFor(armed.slot)?.episode !== armed.episode) disarm()
  }

  const read = async (tries: number): Promise<void> => {
    if (!fresh() || epoch === undefined) return
    const at = live
    let next: Grants | null = null
    let busy = false
    try {
      next = readGrants(await request(epoch, { op: 'read' }))
    } catch (error) {
      busy = error instanceof Error && error.message === 'busy'
    }
    if (!fresh()) return
    if (next) {
      mode = 'ready'
      take(next, at)
    } else if (busy && tries > 1) {
      // Only a reading is asked for again. A press never is.
      retry = setTimeout(() => {
        retry = null
        refresh(tries - 1)
      }, 2000)
    } else if (mode === 'loading') {
      viewOnly()
    } else {
      grants = null
      disarm()
    }
    publish()
  }
  function refresh(tries = READ_TRIES): void {
    if (reading || sending) {
      again = true
      return
    }
    again = false
    if (retry) clearTimeout(retry)
    retry = null
    reading = read(tries).finally(() => {
      reading = null
      if (again && !sending) refresh()
    })
  }

  const controls: TimerControls = {
    view: store,
    observe(slots) {
      if (done || mode === 'view') return
      const next: typeof live = {}
      for (const view of slots) {
        if (view.status === 'ringing' && view.timer.state !== 'idle') continue
        const previous = live[view.slot]
        const report = reported(view)
        // Preserve only continuous reports. Off then on, even with the same
        // duration and name, must wait for the new episode from the gateway.
        next[view.slot] = previous?.report === report ? previous : { status: view.status, report }
      }
      const changed = SLOTS.filter((slot) => next[slot] !== live[slot])
      if (changed.length === 0) return
      live = next
      for (const slot of changed) {
        delete notes[slot]
        if (armed?.slot === slot) disarm()
      }
      if (!fresh()) return
      publish()
      refresh()
    },
    async press(slot, op) {
      if (!fresh() || epoch === undefined || sending) return false
      const grant = grantFor(slot)
      if (!grant || grant.episode === null || !grant.ops.includes(op)) return false
      const { episode } = grant
      const held = armed
      disarm()
      notes = {}
      if (op === 'cancel') {
        const elapsed = held?.slot === slot && held.episode === episode ? now() - held.at : -1
        if (!(elapsed >= 0 && elapsed < CONFIRM_MS)) {
          // First tap, or one that came too late: it only arms, and the window starts over.
          const timer = setTimeout(() => {
            if (armed?.timer !== timer) return
            armed = null
            publish()
          }, 3000) // CONFIRM_MS, spelled out for the scheduling guardrail
          armed = { slot, episode, at: now(), timer }
          publish()
          return false
        }
      }
      sending = { slot, op }
      publish()
      let confirmed = false
      try {
        // The gateway takes one request at a time. What the reading says decides whether this press still holds.
        while (reading) await reading
        if (!fresh()) return false
        const latest = grantFor(slot)
        if (latest?.episode !== episode || !latest.ops.includes(op)) throw new Error('conflict')
        const at = live
        if (op === 'stop') onStop?.(slot)
        const reply = await request(epoch, { op, slot, episode })
        const next = isRecord(reply) && reply.confirmed === true ? readGrants(reply) : null
        if (!next || (op === 'stop' && next[slot].state !== 'idle')) throw new Error('unconfirmed')
        confirmed = true
        if (fresh()) take(next, at)
      } catch (error) {
        // A denied or uncertain Stop cannot be offered again until a fresh
        // read identifies the ring. Never retry the write.
        if (op === 'stop') grants = null
        const code = error instanceof Error ? error.message : ''
        notes[slot] = Object.hasOwn(NOTES, code) ? NOTES[code] : UNCONFIRMED
      } finally {
        sending = null
        if (fresh()) {
          publish()
          if (!confirmed || again) refresh()
        } else publish()
      }
      return confirmed
    },
    destroy() {
      disarm()
      if (retry) clearTimeout(retry)
      retry = null
      done = true
    },
  }
  return controls
}
