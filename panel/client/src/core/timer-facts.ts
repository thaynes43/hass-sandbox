import { seconds, type TimerSlotView } from './timer-view.ts'
import { formatClock } from './view-model.ts'

/** What a timer's row says beside its name and time. Home and the sheet load it with their rows. */
export interface TimerFacts {
  /** How long the timer was set for, such as "12 min", or an empty string. */
  total: string
  /** When it is done, or why it is not running. It may be empty. */
  note: string
  /** The part of its time that is over, from 0 to 1. */
  share: number
}

/** A timer nobody named is "Timer 3", as in what people say to it. */
export const timerName = (name: string) => name.replace(/^Kitchen timer (?=\d)/, 'Timer ')

function lengthText(total: number): string {
  if (!(total > 0)) return ''
  if (total < 60) return `${total} sec`
  const minutes = Math.round(total / 60)
  const hours = Math.floor(minutes / 60)
  return [hours && `${hours} h`, minutes % 60 && `${minutes % 60} min`].filter(Boolean).join(' ')
}

export function timerFacts({ timer, status, left, ends }: TimerSlotView, now: number): TimerFacts {
  const set = status === 'active' || status === 'paused'
  const total = set ? seconds(timer.attributes.duration) : NaN
  return {
    total: lengthText(total),
    note: ends !== null ? `done at ${formatClock(ends, now)}`
      : status === 'paused' && left >= 0 ? status
      : status === 'unknown' && timer.state === 'idle' ? 'Ringing not reported' : '',
    share: total > 0 && left >= 0 ? Math.max(0, 1 - left / total) : 0,
  }
}
