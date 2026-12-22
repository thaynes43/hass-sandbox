import { describe, formatClock, noticeMeta, rowArt, type Entry, type NoticeMeta, type Reading } from './view-model.ts'

/**
 * The notification center's reading of one sensor: the current list of display
 * texts its publisher reports, which one is on the display now, and where the
 * reader is in it. Nothing here keeps history, writes, fetches or schedules:
 * every value is worked out again from the live entry and the reader's place.
 */

/** The most texts one sensor lists, and the longest one text may be. Anything past either is left out. */
export const MAX_NOTICES = 32
export const MAX_NOTICE_CHARS = 512

export interface Notice extends NoticeMeta {
  readonly text: string
  readonly active: boolean
  readonly art?: string
}

/** An entry that may carry the list. The parser owns the field: this file only reads it. */
export type NoticeEntry = Entry & { readonly notices?: readonly Notice[] }

function field(item: unknown, name: string): unknown {
  return typeof item === 'object' && item !== null ? (item as Record<string, unknown>)[name] : undefined
}

/**
 * The entry's list in publisher order, or null when it carries none. The caps
 * are held again here so the view keeps its shape whatever arrives: at most
 * MAX_NOTICES items, each at most MAX_NOTICE_CHARS characters, blank or
 * wrongly shaped ones left out, and only the first active one counted as active.
 */
export function noticesOf(entry: Entry): readonly Notice[] | null {
  const raw: unknown = (entry as NoticeEntry).notices
  if (!Array.isArray(raw)) return null
  const list: Notice[] = []
  let live = false
  for (const item of raw.slice(0, MAX_NOTICES) as unknown[]) {
    const value = field(item, 'text')
    if (typeof value !== 'string') continue
    const whole = value.trim()
    if (whole === '') continue
    const text = whole.length > MAX_NOTICE_CHARS ? Array.from(whole).slice(0, MAX_NOTICE_CHARS).join('').trimEnd() : whole
    const active: boolean = !live && field(item, 'active') === true
    live ||= active
    list.push({ text, active, ...noticeMeta(item as Record<string, unknown>), ...rowArt(field(item, 'art')) })
  }
  return list
}

/** The reader's place while browsing: the text chosen and where it was. Null follows the display. */
export interface Pin {
  readonly text: string
  readonly index: number
  /** Tells apart two notices with the same words, so each keeps its own picture and times. */
  readonly createdAt?: number
}

/** The place for one position of the list, or null when the list has no such position. */
export function pinAt(notices: readonly Notice[], index: number): Pin | null {
  const notice = notices[index]
  if (!notice) return null
  return { text: notice.text, index, ...(notice.createdAt !== undefined && { createdAt: notice.createdAt }) }
}

/**
 * Where a place is in the list as it is now: the same notice wherever it moved,
 * else the nearest position holding the same text, else -1. A list that rotates,
 * grows or reorders keeps the reader on what they were reading.
 */
export function locate(notices: readonly Notice[], pin: Pin): number {
  const exact = nearest(notices, pin, (notice) => notice.createdAt === pin.createdAt)
  return exact >= 0 ? exact : nearest(notices, pin, () => true)
}

function nearest(notices: readonly Notice[], pin: Pin, match: (notice: Notice) => boolean): number {
  let found = -1
  notices.forEach((notice, index) => {
    if (notice.text === pin.text && match(notice) && (found < 0 || Math.abs(index - pin.index) < Math.abs(found - pin.index))) found = index
  })
  return found
}

export type NoticeScale = 'xl' | 'lg' | 'md'

/** A short text is set large. A long or many-lined one drops a size so it stays in view. */
export function noticeScale(text: string): NoticeScale {
  const lines = text.split('\n').length
  if (text.length <= 90 && lines <= 2) return 'xl'
  if (text.length <= 220 && lines <= 5) return 'lg'
  return 'md'
}

/** The publisher ranks 100 urgent, 50 standard, and 25 or 10 for playful and detection notices. */
export function priorityText(priority: number | undefined): string {
  if (priority === undefined) return ''
  return priority >= 100 ? 'Urgent' : priority >= 50 ? 'Standard priority' : 'Low priority'
}

/**
 * When the notice was made and how long it has left, as the deployed card words
 * it. The clock here can trail by most of a minute, so seconds are not claimed.
 */
export function lifetimeText(notice: Notice, now: number): string {
  if (notice.createdAt === undefined || notice.expiresAt === undefined) return ''
  const left = notice.expiresAt * 1000 - now
  const minutes = Math.floor(left / 60_000)
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  const remaining =
    left <= 0 ? 'Expired'
    : minutes < 1 ? 'Under 1m remaining'
    : hours < 1 ? `${minutes}m remaining`
    : `${hours}h${rest ? ` ${rest}m` : ''} remaining`
  return `Created ${formatClock(notice.createdAt * 1000, now)} · ${remaining}`
}

export interface NoticeSheet {
  entry: Entry
  /** The entry's existing summary, as every other view words it. */
  reading: Reading
  /**
   * `list` has texts to browse. `empty` carries a list with nothing in it.
   * `generic` carries no list, or is unavailable: only the summary is shown.
   */
  mode: 'list' | 'empty' | 'generic'
  notices: readonly Notice[]
  /** The position shown, or -1 outside `list`. */
  index: number
  shown: Notice | null
  /** The position on the display now, or -1 when none is. */
  activeIndex: number
  /** True while the view follows the display. False while the reader browses. */
  live: boolean
  /** True when the reader's text is no longer reported and the view went back to the display. */
  lost: boolean
  /** True only while the publisher itself reports the shared rotation as paused. */
  paused: boolean
  /** Summary words that are not already on screen as one of the listed texts, or an empty string. */
  summary: string
  scale: NoticeScale
}

/**
 * One sensor's sheet. With no place it follows the active text, or the first
 * one when none is active. With a place it stays on that text through rotation
 * and returns to the display only when the text is no longer listed.
 */
export function noticeSheet(entry: Entry, now: number, pin: Pin | null = null): NoticeSheet {
  const reading = describe(entry, now)
  const listed = reading.tone === 'na' ? null : noticesOf(entry)
  const base = { entry, reading, notices: listed ?? [], index: -1, shown: null, activeIndex: -1, live: true, lost: false, paused: false, summary: '', scale: 'md' as const }
  // The publisher's own count for an empty feed. Its list is not sent when nothing is in it.
  if (!listed) return { ...base, mode: entry.kind === 'sensor' && entry.state === '0 notifications' ? 'empty' : 'generic' }
  if (listed.length === 0) return { ...base, mode: 'empty' }

  const activeIndex = listed.findIndex((notice) => notice.active)
  const held = pin ? locate(listed, pin) : -1
  const index = held >= 0 ? held : Math.max(activeIndex, 0)
  const shown = listed[index]
  const texts = new Set(listed.map((notice) => notice.text))
  const summary = [reading.value, reading.detail]
    .map((part) => part.trim())
    .filter((part, at, parts) => part !== '' && !texts.has(part) && parts.indexOf(part) === at)
    .join(' · ')
  return {
    ...base,
    mode: 'list',
    index,
    shown,
    activeIndex,
    live: held < 0,
    lost: pin !== null && held < 0,
    paused: entry.notificationPaused === true,
    summary,
    scale: noticeScale(shown.text),
  }
}

/** The place one step before or after the one shown, around the ends as the deployed card turns, or null with nowhere to go. */
export function stepPin(sheet: NoticeSheet, delta: number): Pin | null {
  const count = sheet.notices.length
  return sheet.mode === 'list' && count > 1 ? pinAt(sheet.notices, (((sheet.index + delta) % count) + count) % count) : null
}

/** Keep the text shown while the display moves on. This is the reader's place only: the publisher is not paused. */
export function holdPin(sheet: NoticeSheet): Pin | null {
  return sheet.mode === 'list' && sheet.notices.length > 1 ? pinAt(sheet.notices, sheet.index) : null
}

/** The reader's place on the Home card: the sensor it is in and the text chosen there. */
export interface NoticeHold {
  readonly key: string
  readonly pin: Pin
}

/**
 * Prefer a still-listed choice even when the publisher turns to a hidden row.
 * Otherwise follow the first sensor with a visible active text, or fall back
 * to the card's usual readings when there is none.
 */
export function noticeGlance(entries: readonly Entry[], now: number, hold: NoticeHold | null = null): NoticeSheet | null {
  let first: NoticeSheet | null = null
  for (const entry of entries) {
    const sheet = noticeSheet(entry, now, hold?.key === entry.key ? hold.pin : null)
    if (!sheet.live) return sheet
    if (sheet.activeIndex >= 0) {
      if (!hold) return sheet
      first ??= sheet
    }
  }
  return first
}

/** Reject a swipe spanning a publisher change even if the new row has the same words. */
export function noticeMark(sheet: NoticeSheet | null): string | undefined {
  return sheet?.shown ? JSON.stringify([sheet.entry.key, sheet.index, sheet.shown.text, sheet.shown.createdAt]) : undefined
}

/**
 * The place after one step on the Home card. A step onto the text on the
 * display, or from a place that is no longer listed, goes back to following
 * it: null. A list of one has nowhere to step and changes nothing.
 */
export function noticeTurn(sheet: NoticeSheet, hold: NoticeHold | null, delta: number): NoticeHold | null {
  const pin = stepPin(sheet, delta)
  if (!pin) return sheet.live ? null : hold
  return pin.index === sheet.activeIndex ? null : { key: sheet.entry.key, pin }
}

/**
 * How the Home card sets one text in `room` 30 px rows, one of them given up
 * when a `marked` line sits under it. A notice too long for its lines at
 * `perLine` letters each drops to the 22 px type and gains the lines that buys.
 */
export function glanceFit(text: string, room: number, perLine: number, marked: boolean): { lines: number; dense: boolean } {
  const lines = Math.max(1, Math.floor(room) - (marked ? 1 : 0))
  const dense = text.length > lines * perLine
  return { lines: dense ? Math.floor((lines * 30) / 22) : lines, dense }
}

/** A finger must travel this far sideways, and at least twice as far as it moved up or down. */
export const SWIPE_MIN_PX = 64

/**
 * What a finished touch means: 1 for the next text (a swipe left), -1 for the
 * previous one (a swipe right), 0 for a tap, a short drag or a mostly vertical
 * move, which is left to scroll the text.
 */
export function swipeStep(dx: number, dy: number): -1 | 0 | 1 {
  if (!Number.isFinite(dx) || !Number.isFinite(dy)) return 0
  if (Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) < 2 * Math.abs(dy)) return 0
  return dx < 0 ? 1 : -1
}

export interface KeyPress {
  key: string
  defaultPrevented?: boolean
  altKey?: boolean
  ctrlKey?: boolean
  metaKey?: boolean
  shiftKey?: boolean
  target?: unknown
}

/** The step a key asks for: the plain left and right arrows only, and never while a field is being edited. */
export function keyStep(event: KeyPress): -1 | 0 | 1 {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return 0
  const tag = field(event.target, 'tagName')
  if ((typeof tag === 'string' && /^(?:input|textarea|select)$/i.test(tag)) || field(event.target, 'isContentEditable') === true) return 0
  return event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
}
