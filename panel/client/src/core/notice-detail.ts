import { stepPin, type Notice, type NoticeSheet, type Pin } from './notice-view.ts'
import { formatClock } from './view-model.ts'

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

/** Keep the text shown while the display moves on. This is the reader's place only: the publisher is not paused. */
export function holdPin(sheet: NoticeSheet): Pin | null {
  return stepPin(sheet, 0)
}
