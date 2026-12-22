import { planCard, type CardPlan } from './card.ts'
import { describe, type Entry, type Tone } from './view-model.ts'

/**
 * The kitchen timer board, read from the Timers group. A slot is one timer
 * and the indicator that says it is ringing. The view marks both entries of a
 * verified pair with the same slot number. Nothing here reads a key or a
 * label to find a pair, and a slot that is not exactly one timer and one
 * indicator is not shown as a slot: its entries stay in the list of others.
 */
export type TimerSlot = 1 | 2 | 3

/** An entry as the view marks it: both halves of a verified pair carry the slot number. */
export type SlottedEntry = Entry & { timerSlot?: TimerSlot }

export type TimerStatus = 'ringing' | 'active' | 'paused' | 'idle' | 'unknown'

export interface TimerSlotView {
  slot: TimerSlot
  timer: Entry
  ring: Entry
  status: TimerStatus
  /** The name from the label of the entry the status was read from. */
  name: string
  /** The time left, or the status in a word. */
  value: string
  /** Supporting text, or an empty string. */
  note: string
  tone: Tone
  /** What the indicator alone reports, for the detail board. */
  ringText: string
  /** The entry the row stands for: the indicator while ringing, the timer otherwise. */
  key: string
}

export interface TimerBoard {
  /** Verified slots, lowest number first. */
  slots: TimerSlotView[]
  /** Slots that are not idle, most urgent first: at most three. */
  rows: TimerSlotView[]
  /** Entries of the group that belong to no verified slot, in the order they came in. */
  others: Entry[]
  /** No timer or indicator of the group is outside a verified slot. */
  whole: boolean
  /**
   * All three slots are verified, each timer says idle and each indicator says
   * off, and nothing else in the group is a timer or an indicator. Only then is
   * it known that no timer is running, and only then may the countdown take the card.
   */
  quiet: boolean
}

/** What the Timers card shows in place of the plain rows. */
export interface TimerCard {
  board: TimerBoard
  /** The countdown's rows while it stands in for the quiet board, or null. */
  stand: CardPlan | null
}

const SLOTS: readonly TimerSlot[] = [1, 2, 3]
const URGENCY: Readonly<Record<TimerStatus, number>> = { ringing: 0, active: 1, paused: 2, unknown: 3, idle: 4 }
/** Rows under the Timers heading, and about how many letters fit on one of them. */
const FALLBACK_ROOM = 6
const FALLBACK_PER_LINE = 36

function slotOf(entry: Entry): TimerSlot | undefined {
  const slot = (entry as SlottedEntry).timerSlot
  return SLOTS.find((known) => known === slot)
}

/** The word for a state that is not one the board knows: never off, idle or silent. */
function unreadWord(state: string | null): string {
  return state === null || state === 'unavailable' ? 'Unavailable' : 'Unknown'
}

function readSlot(slot: TimerSlot, timer: Entry, ring: Entry, now: number): TimerSlotView {
  const reading = describe(timer, now)
  const base = { slot, timer, ring }
  const ringText = ring.state === 'on' ? 'Ringing' : ring.state === 'off' ? 'Not ringing' : unreadWord(ring.state)
  // As on the kitchen card, a running or paused timer outranks an indicator left on, for
  // example while an extension is applied. Otherwise a ringing indicator comes first.
  if (ring.state === 'on' && timer.state !== 'active' && timer.state !== 'paused') {
    const name = ring.label.replace(/^Ringing · /, '') || ring.label
    return { ...base, status: 'ringing', name, value: 'Ringing', note: '', tone: 'on', ringText, key: ring.key }
  }
  const rest = { name: timer.label, ringText, key: timer.key }
  if (timer.state === 'active') {
    return { ...base, ...rest, status: 'active', value: reading.value, note: reading.detail, tone: 'on' }
  }
  if (timer.state === 'paused') {
    const left = timer.attributes.remaining
    const known = typeof left === 'string' && left !== ''
    const total = timer.attributes.duration
    return {
      ...base,
      ...rest,
      status: 'paused',
      value: known ? left : 'Paused',
      note: !known ? '' : typeof total === 'string' && total !== '' ? `Paused · of ${total}` : 'Paused',
      tone: 'idle',
    }
  }
  // Idle is said only when the timer says idle and the indicator says off.
  if (timer.state === 'idle' && ring.state === 'off') {
    return { ...base, ...rest, status: 'idle', value: 'Idle', note: reading.detail, tone: 'idle' }
  }
  // A state that cannot be read, or is not one named here, is never shown as idle or silent.
  const idle = timer.state === 'idle'
  return {
    ...base,
    ...rest,
    status: 'unknown',
    value: idle ? ringText : unreadWord(timer.state),
    note: idle ? 'Ringing not reported' : '',
    tone: 'na',
  }
}

/** The board for the Timers group's entries at one moment. The list handed in is not changed. */
export function timerBoard(entries: readonly Entry[], now: number): TimerBoard {
  const slots: TimerSlotView[] = []
  const used = new Set<Entry>()
  for (const slot of SLOTS) {
    const marked = entries.filter((entry) => slotOf(entry) === slot)
    const timers = marked.filter((entry) => entry.kind === 'timer')
    const rings = marked.filter((entry) => entry.kind === 'input_boolean')
    // Anything but one timer and one indicator is not a pair, so none of it is paired here.
    if (marked.length !== 2 || timers.length !== 1 || rings.length !== 1) continue
    slots.push(readSlot(slot, timers[0], rings[0], now))
    used.add(timers[0]).add(rings[0])
  }
  const rows = slots
    .filter(({ status }) => status !== 'idle')
    .sort((a, b) => URGENCY[a.status] - URGENCY[b.status] || a.slot - b.slot)
  const others = entries.filter((entry) => !used.has(entry))
  const whole = others.every((entry) => entry.kind !== 'timer' && entry.kind !== 'input_boolean')
  // One or two slots can show what is running, but cannot say that nothing is.
  return { slots, rows, others, whole, quiet: whole && slots.length === SLOTS.length && rows.length === 0 }
}

/** True when the group has at least one verified slot, so the board can stand in for the plain card. */
export function hasTimerSlots(entries: readonly Entry[]): boolean {
  return timerBoard(entries, 0).slots.length > 0
}

/** How the countdown's entries fill the Timers card while every timer is quiet. */
export function countdownFallback(countdown: readonly Entry[]): CardPlan {
  return planCard(countdown, FALLBACK_ROOM, FALLBACK_PER_LINE)
}

/** The publisher reports idle when it has no visible countdown. Status words do not replace timers. */
export function countdownReady(countdown: readonly Entry[]): boolean {
  return countdown.some(({ state }) => state !== null && !['', 'idle', 'unavailable', 'unknown', 'error', 'failed', 'stale'].includes(state.trim().toLowerCase()))
}

/**
 * The Timers card at one moment, or null when the plain card must list the
 * entries: no verified slot, or a timer or indicator outside one. The countdown
 * stands in only for a quiet board, and only when it has something to read.
 */
export function timerCard(entries: readonly Entry[], countdown: readonly Entry[], now: number): TimerCard | null {
  const board = timerBoard(entries, now)
  if (!board.whole || board.slots.length === 0) return null
  return { board, stand: board.quiet && countdownReady(countdown) ? countdownFallback(countdown) : null }
}

/** An unmatched timer or ringing indicator must stay visible in the ordinary card. */
export function useTimerBoard(entries: readonly Entry[]): boolean {
  return timerCard(entries, [], 0) !== null
}
