import { stepPin, type NoticeSheet, type Pin } from './notice-view.ts'

/** The publisher ranks 100 urgent, 50 standard, and 25 or 10 for playful and detection notices. */
export function priorityText(priority: number | undefined): string {
  if (priority === undefined) return ''
  return priority >= 100 ? 'Urgent' : priority >= 50 ? 'Standard priority' : 'Low priority'
}

/** Keep the text shown while the display moves on. This is the reader's place only: the publisher is not paused. */
export function holdPin(sheet: NoticeSheet): Pin | null {
  return stepPin(sheet, 0)
}
