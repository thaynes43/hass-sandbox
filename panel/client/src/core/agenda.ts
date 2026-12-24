import { DAY_MS, wall } from './civil.ts'
import type { Tone } from './view-model.ts'

/**
 * The calendar's card on Home. The gateway chooses the days and writes every
 * word (`home_card` in `calendar_layout.py`), and sends the card anew when an
 * event begins or ends and when the day does.
 */
export interface HomeAgenda {
  /** Whole days with events. A further one is begun while fewer than four events are listed. */
  days: {
    iso: string
    name: string
    number: number
    today: boolean
    rows: {
      key: string
      /** Its calendar, for the color. */
      label: string
      title: string
      when: string
      /** The start alone, for a card too narrow for the range. */
      short: string
      tone: Tone
      /** Its place among all rows, to hide the ones that do not fit. */
      at: number
    }[]
  }[]
  /** Every event from now on, listed or not. */
  events: number
  /** Calendars without a reading, by name. */
  down: string
  /** The feed itself left events out, so a count is a minimum. */
  partial: boolean
}

/** The household's day, even on a PC configured for another time zone. */
export function localDay(at: number): number {
  return Math.floor(wall(at) / DAY_MS)
}

/** What the card does not show. A calendar without a reading is named on the card itself. */
export function previewCue({ events, partial }: HomeAgenda, visible: number): string {
  const more = events - visible
  return more > 0 ? `${more}${partial ? '+' : ''} more this week` : 'Open'
}
