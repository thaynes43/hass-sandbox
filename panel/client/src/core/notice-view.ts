import type { Slide } from './carousel.ts'
import { isModel } from './protocol.ts'
import { describe, formatClock, type Entry, type Notice as ReportedNotice } from './view-model.ts'

/**
 * What Home shows of the notifications, and the swipe and key steps shared with other cards.
 * Nothing here keeps history, writes, fetches or schedules. The sheet's own reading is in
 * notice-detail.ts, which only the sheet loads.
 */

export type Notice = Readonly<ReportedNotice>

/** A reader's choice on the Home card: the sensor, the notice, and when the card follows the display again. */
export interface NoticeHold {
  readonly key: string
  readonly id: string
  readonly until: number
}

/** One slide of the Home card: a reported notice, or the publisher's idle picture. */
export interface NoticeSlide extends Slide {
  readonly text: string
  /** The notice itself. The key also names its picture, which can arrive later. */
  readonly id: string
  /** Absent on the idle slide. */
  readonly notice?: Notice
}

export interface NoticeCard {
  readonly entry: Entry
  readonly slides: readonly NoticeSlide[]
  /** The slide to show. */
  readonly at: number
  /** The slide on every display, or -1 when the publisher shows one that is not listed here. */
  readonly activeAt: number
  /** True while a reader's choice is held. */
  readonly held: boolean
  /** True only while the publisher itself reports the shared rotation as paused. */
  readonly paused: boolean
}

const slide = (id: string, text: string, art?: string, notice?: Notice): NoticeSlide =>
  ({ id, key: id + art, text, notice, ...(art && { src: './assets/art/' + art }) })

/** One slide a notice. Two with the same words and time still have a key each. */
export function noticeSlides(notices: readonly Notice[]): NoticeSlide[] {
  const slides: NoticeSlide[] = []
  for (const notice of notices) {
    let id = `${notice.createdAt} ${notice.text}`
    while (slides.some((other) => other.id === id)) id += '+'
    slides.push(slide(id, notice.text, notice.art, notice))
  }
  return slides
}

/**
 * What the Home card turns through. Only a reported notice is ever a slide: a count, a status
 * word or an unlisted place is not, so a publisher on an unlisted notice leaves the card on
 * `last`. With no notice at all the one slide is the idle picture and says so in words.
 * The parser has already checked every notice.
 */
export function noticeCard(entries: readonly Entry[], now: number, hold?: NoticeHold | null, last?: string): NoticeCard | null {
  const away = (item: Entry) => describe(item, now).tone === 'na'
  const listed = entries.filter((item) => item.notices?.length && !away(item))
  const entry = listed.find(({ key }) => key === hold?.key) ?? listed[0] ?? entries[0]
  if (!entry) return null
  const notices = listed.length ? entry.notices! : []
  const slides = noticeSlides(notices)
  if (!slides.length) {
    slides.push(slide('', away(entry) ? 'Notifications unavailable'
      : entry.state === '0 notifications' ? 'No new notifications' : 'Nothing to show right now', entry.idleArt))
  }
  const activeAt = notices.findIndex((notice) => notice.active)
  const chosen = hold?.key === entry.key && now < hold.until ? slides.findIndex(({ id }) => id === hold.id) : -1
  const at = chosen >= 0 ? chosen : activeAt >= 0 ? activeAt : slides.findIndex(({ key }) => key === last)
  return { entry, slides, at: Math.max(at, 0), activeAt, held: chosen >= 0, paused: !!entry.notificationPaused }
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
  if (isModel(event.target)) {
    const { tagName, isContentEditable } = event.target
    if ((typeof tagName === 'string' && /^(?:input|textarea|select)$/i.test(tagName)) || isContentEditable === true) return 0
  }
  return event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
}
