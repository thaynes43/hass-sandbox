import { localDay } from './agenda.ts'
import { DAY_MS } from './civil.ts'
import { sceneKey, type Scene } from './countdown-view.ts'
import { describe, type Countdown, type Entry, type Reading } from './view-model.ts'

/**
 * The Family countdown page (OP1166): every countdown the publisher reports,
 * read-only. Nothing here counts down. The remaining time is the publisher's
 * own text, and the target is a civil date and time that is shown as written,
 * never moved to another time zone. The gateway sends only whole countdowns, one
 * of them active at most, and an entry that is unavailable shows none at all.
 */
export type { Countdown }
export type CountdownEntry = Entry & { countdowns?: readonly Countdown[] }

// The target's fields are formatted as UTC so the display's zone never shifts them.
const day = { timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric' } as const
const dayFormat = new Intl.DateTimeFormat(undefined, day)
const yearFormat = new Intl.DateTimeFormat(undefined, { ...day, year: 'numeric' })
const timeFormat = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', hour: 'numeric', minute: '2-digit' })

export interface CountdownRow extends Countdown {
  /** Its place among the reported countdowns. */
  index: number
  /** The publisher says the moment has come. */
  now: boolean
  /** The target in words, or an empty string when none was sent. */
  when: string
}

export interface CountdownSheet {
  entry: Entry
  /** The entry's own summary: what the page shows when it has no rows. */
  reading: Reading
  /** Every countdown in the reported order. */
  rows: readonly CountdownRow[]
  /** The first row reported as active, or null. */
  active: CountdownRow | null
  /** How many rows there are, in words. */
  count: string
}

/**
 * The target in words: Today or Tomorrow by the New York date, else the
 * weekday and date, with the year when it is not this year. Midnight has no
 * time of day. Empty when there is no target.
 */
export function targetText(target: string, now: number): string {
  if (!target) return ''
  const at = Date.parse(target.slice(0, 10))
  const here = new Date(localDay(now) * DAY_MS)
  const ahead = (at - here.getTime()) / DAY_MS
  const words =
    ahead === 0 ? 'Today' : ahead === 1 ? 'Tomorrow' : (new Date(at).getUTCFullYear() === here.getUTCFullYear() ? dayFormat : yearFormat).format(at)
  return target.endsWith('T00:00') ? words : `${words} · ${timeFormat.format(Date.parse(target + 'Z'))}`
}

/** One sheet per entry, in the order given. Only `now` and the entries decide the result. */
export function countdownSheets(entries: readonly Entry[], now: number): CountdownSheet[] {
  return entries.map((entry) => {
    const reading = describe(entry, now)
    // An unavailable entry has no current countdowns, whatever it still carries.
    const rows = (reading.tone !== 'na' && entry.countdowns || []).map((item, index): CountdownRow => ({
      ...item, index, subtitle: item.subtitle?.trim(), when: targetText(item.target, now), now: item.text.toUpperCase() === 'NOW',
    }))
    return {
      entry,
      reading,
      rows,
      active: rows.find((row) => row.active) ?? null,
      count: rows.length === 1 ? '1 countdown' : `${rows.length} countdowns`,
    }
  })
}

/**
 * The countdown a reader chose, and where it was. The publisher's IDs stay in
 * the gateway, so the title and target name it. It lives in the view only.
 */
export interface CountdownPin {
  readonly title: string
  readonly target: string
  readonly index: number
}

export interface CountdownFace {
  sheet: CountdownSheet
  /** The chosen countdown while it is listed, else the active one, or null. */
  shown: CountdownRow | null
  /** Its place in the sheet's rows, or -1. */
  at: number
  /** True while the publisher decides what shows. */
  live: boolean
}

/** What one sheet shows. A choice survives rotation, new readings and a reordered list, but not removal. */
export function countdownFace(sheet: CountdownSheet, pin: CountdownPin | null = null): CountdownFace {
  const { rows } = sheet
  let held = -1
  if (pin) {
    rows.forEach((row, at) => {
      // Twins share a title and a target: the nearest one is taken.
      if (row.title === pin.title && row.target === pin.target &&
        (held < 0 || Math.abs(row.index - pin.index) < Math.abs(rows[held].index - pin.index))) held = at
    })
  }
  const at = held < 0 ? rows.findIndex((row) => row.active) : held
  return { sheet, shown: rows[at] ?? null, at, live: held < 0 }
}

/** True when a step would show another countdown. */
export function countdownTurns({ sheet, shown }: CountdownFace): boolean {
  return sheet.rows.length > (shown ? 1 : 0)
}

/** The choice of one row. The active one is not held: the view follows the publisher again. */
export function countdownPin(row: CountdownRow): CountdownPin | null {
  return row.active ? null : { title: row.title, target: row.target, index: row.index }
}

/** The choice one step on or back. The last countdown is followed by the first. */
export function countdownStep({ sheet: { rows }, at }: CountdownFace, step: number): CountdownPin | null {
  const from = at < 0 && step < 0 ? 0 : at
  const row = rows[(from + step + rows.length) % rows.length]
  return row ? countdownPin(row) : null
}

/** The scene of one countdown. Twins with the same title, target and picture share one. */
export function sceneOf(scenes: readonly Scene[], row: Countdown): number {
  return Math.max(scenes.findIndex(({ key }) => key === sceneKey(row)), 0)
}
