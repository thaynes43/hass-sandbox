import { locate, noticesOf, pinAt, type Notice, type Pin } from './notice-view.ts'
import { describe, type Entry, type Reading } from './view-model.ts'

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
