import { arrowStep, type Notice } from './notice-view.ts'
import { isModel } from './protocol.ts'
import { describe, MAX_ROTATION, noticeMeta, rowArt, type Entry, type Reading } from './view-model.ts'

/** The most texts one sensor lists, and the longest one text may be. Anything past either is left out. */
export const MAX_NOTICES = MAX_ROTATION
export const MAX_NOTICE_CHARS = 512

/** An entry that may carry the list. The parser owns the field: this file only reads it. */
export type NoticeEntry = Entry & { readonly notices?: readonly Notice[] }

/**
 * The entry's list in publisher order, or null when it carries none. The caps
 * are held again here so the view keeps its shape whatever arrives: at most
 * MAX_NOTICES items, each at most MAX_NOTICE_CHARS characters, blank or
 * wrongly shaped ones left out, and only the first active one counted as active.
 */
export function noticesOf(entry: Entry): readonly Notice[] | null {
  const raw: unknown = entry.notices
  if (!Array.isArray(raw)) return null
  const list: Notice[] = []
  let live = false
  for (const item of raw.slice(0, MAX_NOTICES) as unknown[]) {
    if (!isModel(item) || typeof item.text !== 'string') continue
    const whole = item.text.trim()
    if (whole === '') continue
    const text = whole.length > MAX_NOTICE_CHARS ? Array.from(whole).slice(0, MAX_NOTICE_CHARS).join('').trimEnd() : whole
    const active: boolean = !live && item.active === true
    live ||= active
    list.push({ text, active, ...noticeMeta(item), ...rowArt(item.art) })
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
  if (!listed?.length) {
    // The publisher omits the list when it reports zero notices.
    const empty = listed || (entry.kind === 'sensor' && entry.state === '0 notifications')
    return {
      entry, reading, mode: empty ? 'empty' : 'generic', notices: [], index: -1, shown: null,
      activeIndex: -1, live: true, lost: false, paused: false, summary: '', scale: 'md',
    }
  }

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
    entry, reading, notices: listed,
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

/** The publisher ranks 100 urgent, 50 standard, and 25 or 10 for playful and detection notices. */
export function priorityText(priority: number | undefined): string {
  if (priority === undefined) return ''
  return priority >= 100 ? 'Urgent' : priority >= 50 ? 'Standard priority' : 'Low priority'
}

/** Keep the text shown while the display moves on. This is the reader's place only: the publisher is not paused. */
export function holdPin(sheet: NoticeSheet): Pin | null {
  return stepPin(sheet, 0)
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

/** The step a key asks for anywhere on a sheet. Never while a field is being edited. */
export function keyStep(event: KeyPress): -1 | 0 | 1 {
  if (isModel(event.target)) {
    const { tagName, isContentEditable } = event.target
    if ((typeof tagName === 'string' && /^(?:input|textarea|select)$/i.test(tagName)) || isContentEditable === true) return 0
  }
  return arrowStep(event as Partial<globalThis.KeyboardEvent>)
}
