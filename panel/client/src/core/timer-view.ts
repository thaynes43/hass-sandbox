import { planCard, type CardPlan } from './card.ts'
import { formatClock, instant, span, type AttributeValue, type Entry, type Tone } from './view-model.ts'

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
  /** How long the timer was set for, such as "12 min", or an empty string. */
  total: string
  /** When it is done, or why it is not running. It may be empty. */
  note: string
  /** The part of its time that is over, from 0 to 1. */
  share: number
  tone: Tone
  /** What the indicator alone reports, for the detail board. */
  ringText: string
  /** The entry the row stands for: the indicator while ringing, the timer otherwise. */
  key: string
}

export interface TimerBoard {
  /** Verified slots, lowest number first. */
  slots: TimerSlotView[]
  /** Slots that are not idle, each in its own place: a ring never moves a button under a finger. */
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
/** Rows under the Timers heading, and about how many letters fit on one of them. */
const FALLBACK_ROOM = 6
const FALLBACK_PER_LINE = 36

/** The word for a state that is not one the board knows: never off, idle or silent. */
function unreadWord(state: string | null): string {
  return state === null || state === 'unavailable' ? 'Unavailable' : 'Unknown'
}

/** Seconds in a duration as Home Assistant writes it, or NaN. */
function seconds(value: AttributeValue | undefined): number {
  const [, days = 0, hours, minutes, rest] = /^(?:(\d+) days?, )?(\d+):(\d\d):(\d\d(?:\.\d+)?)$/.exec(String(value)) ?? []
  return ((+days * 24 + +hours) * 60 + +minutes) * 60 + +rest
}

function lengthText(total: number): string {
  if (!(total > 0)) return ''
  if (total < 60) return `${total} sec`
  const minutes = Math.round(total / 60)
  const hours = Math.floor(minutes / 60)
  return [hours && `${hours} h`, minutes % 60 && `${minutes % 60} min`].filter(Boolean).join(' ')
}

function readSlot(slot: TimerSlot, timer: Entry, ring: Entry, now: number): TimerSlotView {
  const { state, attributes: { finishes_at, remaining, duration } } = timer
  const ringText = ring.state === 'on' ? 'Ringing' : ring.state === 'off' ? 'Not ringing' : unreadWord(ring.state)
  const base = { slot, timer, ring, ringText, name: timer.label, key: timer.key, total: '', note: '', share: 0 }
  // A running or paused timer outranks an indicator left on during an extension.
  if (state === 'active' || state === 'paused') {
    const ends = state === 'active' ? instant(finishes_at) : null
    const left = ends === null ? seconds(remaining) : Math.max(0, ends - now) / 1000
    const total = seconds(duration)
    return {
      ...base, status: state, tone: state === 'active' ? 'on' : 'idle', total: lengthText(total),
      value: left >= 0 ? span(left * 1000) : state === 'active' ? 'Active' : 'Paused',
      note: ends !== null ? `done at ${formatClock(ends, now)}` : state === 'paused' && left >= 0 ? state : '',
      share: total > 0 && left >= 0 ? Math.max(0, 1 - left / total) : 0,
    }
  }
  // An idle timer needs the explicit off signal as well.
  if (state === 'idle' && ring.state === 'off') return { ...base, status: state, tone: 'idle', value: 'Idle' }
  if (ring.state === 'on') {
    const name = ring.label.replace(/^Ringing · /, '') || ring.label
    return { ...base, status: 'ringing', name, value: ringText, tone: 'on', key: ring.key }
  }
  // Never infer silence from an unreadable timer or indicator.
  return {
    ...base, status: 'unknown', tone: 'na',
    value: state === 'idle' ? ringText : unreadWord(state),
    note: state === 'idle' ? 'Ringing not reported' : '',
  }
}

/** The board for the Timers group's entries at one moment. The list handed in is not changed. */
export function timerBoard(entries: readonly Entry[], now: number): TimerBoard {
  const slots: TimerSlotView[] = []
  const used = new Set<Entry>()
  for (const slot of SLOTS) {
    const marked = entries.filter((entry) => entry.timerSlot === slot)
    if (marked.length !== 2) continue
    const timer = marked.find((entry) => entry.kind === 'timer')
    const ring = marked.find((entry) => entry.kind === 'input_boolean')
    if (!timer || !ring) continue
    slots.push(readSlot(slot, timer, ring, now))
    used.add(timer).add(ring)
  }
  const rows = slots.filter(({ status }) => status !== 'idle')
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
