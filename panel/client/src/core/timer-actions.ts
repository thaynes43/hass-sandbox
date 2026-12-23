import { writable, type Readable } from './store.ts'
import type { TimerSlot, TimerSlotView } from './timer-view.ts'

/**
 * The kitchen timer buttons on Home and the detail board: +1 min, a two-tap cancel and
 * stop. Every press names the run of the timer it was made for, and the gateway
 * judges it again. Nothing here changes what a timer shows: that is always the
 * reported state.
 *
 * No press is lost and none is repeated. Presses wait in line and go out one at a time, in
 * order. One goes out again only after an answer that says nothing was sent: the gateway was
 * busy, or +1 min named a reading that had just changed. An answer that never came is not
 * tried again, and the presses that waited behind it on that timer are dropped with a note.
 */
export type TimerOp = 'add' | 'cancel' | 'stop'
/** A second Cancel tap counts only when it lands strictly inside this window. */
export const CONFIRM_MS = 3000
/** One timer request runs at a time for all displays, and one may take 12 s. */
const TRIES = 7

export interface SlotControls {
  /** The buttons that take a press now. Capture the handle at pointer or key down: it is for the timer seen then. */
  act: Partial<Record<TimerOp, () => void>>
  /** The next Cancel tap is sent. */
  armed: boolean
  /** The oldest press on its way, until the gateway answers. */
  sending: TimerOp | null
  /** Minutes asked for and not confirmed yet. */
  adding: number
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
  /** Takes no more presses. Those already made are still sent. */
  destroy(): void
}
export interface TimerControlsOptions {
  /** The epoch of the sheet, taken once when it opened. Undefined on a display that cannot act. */
  epoch: number | undefined
  /** The epoch now. Buttons from an earlier one send nothing. */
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
const RUNS: readonly string[] = ['active', 'paused']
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

const quiet = (): SlotControls => ({ act: {}, armed: false, sending: null, adding: 0, note: '' })

/** What one slot reports, and the run it belongs to: the same timer until it ends, is renamed or rings anew. */
interface Seen {
  status: string
  name: string
  report: string
  run: object
}
type Reports = Partial<Record<TimerSlot, Seen>>
interface Press {
  slot: TimerSlot
  op: TimerOp
  run: object
  episode: string | null
  tries: number
  settle(confirmed: boolean): void
}

export function createTimerControls({ epoch, current, request, onStop, now = Date.now }: TimerControlsOptions): TimerControls {
  let mode: TimerControlsView['mode'] = epoch === undefined ? 'view' : 'loading'
  let live: Reports = {}
  let grants: Grants | null = null
  /** The report each slot had when `grants` was asked for. A later one is not covered by it. */
  let asked: Reports = {}
  let dirty = false
  /** Changes of a timer that our own +1 min makes, not seen yet. They surprise nobody and need no new reading. */
  const owed: Partial<Record<TimerSlot, number>> = {}
  let notes: Partial<Record<TimerSlot, string>> = {}
  let armed: { slot: TimerSlot; run: object; at: number; timer: ReturnType<typeof setTimeout> } | null = null
  /** Presses not answered yet, in order. The first is the one on its way. */
  let line: readonly Press[] = []
  let running = false
  let done = false

  const store = writable<TimerControlsView>({ mode, slots: { 1: quiet(), 2: quiet(), 3: quiet() } })

  /** The grant for a slot, only while it still speaks of what the slot reports. */
  const grantFor = (slot: TimerSlot): Grant | undefined => {
    const seen = live[slot]
    const grant = grants?.[slot]
    return seen && seen === asked[slot] && seen.status === grant?.state ? grant : undefined
  }
  const opsFor = (slot: TimerSlot): readonly TimerOp[] => {
    const seen = live[slot]
    // A timer that is ending takes nothing more.
    if (done || mode !== 'ready' || !seen || line.some((press) => press.slot === slot && press.op !== 'add')) return []
    // +1 min and Cancel stay while the same timer is read again. The press waits for that reading.
    return grantFor(slot)?.ops ?? (seen.run === asked[slot]?.run ? grants?.[slot].ops.filter((op) => op !== 'stop') : undefined) ?? []
  }
  const publish = () => {
    if (done) return
    store.set({
      mode,
      slots: Object.fromEntries(SLOTS.map((slot) => {
        const run = live[slot]?.run
        const act = Object.fromEntries(opsFor(slot).map((op) => [op, () => {
          if (live[slot]?.run === run) void controls.press(slot, op)
        }]))
        return [slot, {
          act,
          armed: armed?.slot === slot,
          sending: line.find((press) => press.slot === slot)?.op ?? null,
          adding: line.filter((press) => press.slot === slot && press.op === 'add').length,
          note: armed?.slot === slot ? 'Tap again to cancel' : notes[slot] ?? '',
        }]
      })) as unknown as TimerControlsView['slots'],
    })
  }
  /** The note gives way to the timer's own words again. */
  const say = (slot: TimerSlot, note: string) => {
    notes[slot] = note
    setTimeout(() => {
      if (notes[slot] !== note) return
      delete notes[slot]
      publish()
    }, 8000)
  }
  const disarm = () => {
    if (armed) clearTimeout(armed.timer)
    armed = null
  }
  /** Takes presses out of the line. */
  const settle = (presses: readonly Press[], confirmed = false) => {
    line = line.filter((press) => !presses.includes(press))
    for (const press of presses) press.settle(confirmed)
  }
  const viewOnly = () => {
    disarm()
    settle(line)
    mode = 'view'
    grants = null
    publish()
  }
  /** False once the connection the buttons came with is gone. Then only readings show. */
  const fresh = (): boolean => {
    if (mode === 'view' || epoch === undefined) return false
    if (current() === epoch) return true
    viewOnly()
    return false
  }
  const take = (next: Grants, reports: Reports) => {
    grants = next
    asked = reports
    dirty = SLOTS.some((slot) => live[slot] !== asked[slot])
  }
  const rest = () => new Promise<void>((resolve) => setTimeout(resolve, 2000))

  /** Asks what each timer is and may do. A busy gateway is asked again, and so is one that has not answered yet. */
  async function read(at: number): Promise<void> {
    for (let tries = TRIES; fresh(); await rest()) {
      const reports = live
      dirty = false
      let again = mode === 'loading'
      try {
        const next = readGrants(await request(at, { op: 'read' }))
        if (!fresh()) return
        if (next) {
          mode = 'ready'
          return take(next, reports)
        }
      } catch (error) {
        again ||= error instanceof Error && error.message === 'busy'
      }
      if (!again || !--tries) break
    }
    if (!fresh()) return
    if (mode === 'loading') return viewOnly()
    grants = null
    disarm()
    for (const { slot } of line) say(slot, NOTES.unavailable)
    settle(line)
  }

  async function send(press: Press, at: number): Promise<void> {
    const { slot, op, run } = press
    const drop = (note: string) => {
      say(slot, note)
      settle(line.filter((other) => other.slot === slot))
    }
    const grant = grantFor(slot)
    // +1 min is meant for the timer, whatever it says by now. Cancel and Stop are for exactly what was seen.
    if (live[slot]?.run !== run || !grant?.ops.includes(op) || (op !== 'add' && grant.episode !== press.episode)) return drop(NOTES.conflict)
    const reports = live
    if (op === 'add') owed[slot] = (owed[slot] ?? 0) + 1
    try {
      const reply = await request(at, { op, slot, episode: grant.episode })
      const next = isRecord(reply) && reply.confirmed === true ? readGrants(reply) : null
      if (!next || (op === 'stop' && next[slot].state !== 'idle')) throw new Error('unconfirmed')
      take(next, op === 'add' && live[slot]?.run === run ? { ...reports, [slot]: live[slot] } : reports)
      for (const other of line) if (other.slot === slot && other.episode === grant.episode) other.episode = next[slot].episode
      settle([press], true)
    } catch (error) {
      const code = error instanceof Error ? error.message : ''
      dirty = true
      owed[slot] = 0
      // A denied or uncertain Stop is not offered again until a fresh read identifies the ring.
      if (op === 'stop') grants = null
      if ((code === 'busy' || (code === 'conflict' && op === 'add')) && --press.tries) return code === 'busy' ? rest() : undefined
      drop(Object.hasOwn(NOTES, code) ? NOTES[code] : UNCONFIRMED)
    }
  }

  /** One request at a time: a fresh reading when one is due, then the oldest press. */
  async function work(): Promise<void> {
    if (running || epoch === undefined) return
    running = true
    while ((line.length || (dirty && !done)) && fresh()) {
      const [press] = line
      if (dirty || !grantFor(press.slot)) await read(epoch)
      if (line.includes(press) && fresh()) await send(press, epoch)
      publish()
    }
    running = false
  }

  const controls: TimerControls = {
    view: store,
    observe(slots) {
      if (done || epoch === undefined) return
      const next: Reports = {}
      for (const view of slots) {
        const { slot, status, timer } = view
        if (status === 'ringing' && timer.state !== 'idle') continue
        const before = live[slot]
        const report = reported(view)
        // Preserve only continuous reports. Off then on, even with the same
        // duration and name, must wait for the new episode from the gateway.
        if (before?.report === report) next[slot] = before
        else {
          const same = before?.name === timer.label && RUNS.includes(before.status) && RUNS.includes(status)
          next[slot] = { status, report, name: timer.label, run: same ? before.run : {} }
        }
      }
      const changed = SLOTS.filter((slot) => next[slot] !== live[slot])
      if (changed.length === 0) return
      // The card stays on Home for hours: without an answer before, a change of a timer is a reason to ask again.
      if (mode === 'view' && current() === epoch) mode = 'loading'
      const before = live
      live = next
      for (const slot of changed) {
        const ours = next[slot]?.run === before[slot]?.run && owed[slot]
        owed[slot] = ours ? ours - 1 : 0
        if (ours) {
          asked = { ...asked, [slot]: next[slot] }
          continue
        }
        dirty = true
        delete notes[slot]
        if (armed?.slot === slot) disarm()
      }
      if (!fresh()) return
      publish()
      void work()
    },
    async press(slot, op) {
      if (done || !fresh() || !opsFor(slot).includes(op)) return false
      const { run } = live[slot]!
      const held = armed
      disarm()
      notes = {}
      if (op === 'cancel') {
        const elapsed = held?.slot === slot && held.run === run ? now() - held.at : -1
        if (!(elapsed >= 0 && elapsed < CONFIRM_MS)) {
          // First tap, or one that came too late: it only arms, and the window starts over.
          const timer = setTimeout(() => {
            if (armed?.timer !== timer) return
            armed = null
            publish()
          }, 3000) // CONFIRM_MS, spelled out for the scheduling guardrail
          armed = { slot, run, at: now(), timer }
          publish()
          return false
        }
      }
      if (op === 'stop') onStop?.(slot)
      const sent = new Promise<boolean>((resolve) => {
        line = [...line, { slot, op, run, episode: grants?.[slot].episode ?? null, tries: TRIES, settle: resolve }]
      })
      publish()
      void work()
      return sent
    },
    destroy() {
      disarm()
      done = true
    },
  }
  return controls
}
