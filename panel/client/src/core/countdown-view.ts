import { localDay } from './agenda.ts'
import type { Slide } from './carousel.ts'
import { civilTime, DAY_MS } from './civil.ts'
import { isModel } from './protocol.ts'
import { describe, MAX_ROTATION, readCountdown, type Countdown, type Entry, type Reading } from './view-model.ts'

/**
 * The Family countdown page (OP1166): every countdown the publisher reports,
 * read-only. Nothing here counts down. The remaining time is the publisher's
 * own text, and the target is a civil date and time that is shown as written,
 * never moved to another time zone. A countdown that fails a check is left out
 * and counted, and an entry that is unavailable shows no countdowns at all.
 */
export type { Countdown }
export type CountdownEntry = Entry & { countdowns?: readonly Countdown[] }
export const MAX_COUNTDOWNS = MAX_ROTATION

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
  /** Every valid countdown in the reported order. Empty when none can be shown. */
  rows: readonly CountdownRow[]
  /** The first row reported as active, or null. */
  active: CountdownRow | null
  /** How many rows there are, in words. */
  count: string
  /** How many reported countdowns were left out, in words, or an empty string. */
  missed: string
}

/**
 * The target in words: Today or Tomorrow by the New York date, else the
 * weekday and date, with the year when it is not this year. Midnight has no
 * time of day. Null when the target is not a real date and time as specified.
 */
export function targetText(target: string, now: number): string | null {
  if (target === '') return ''
  const at = civilTime(target.slice(0, 10))
  const time = target.slice(10)
  if (at === null || !/^T(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)) return null
  const here = new Date(localDay(now) * DAY_MS)
  const ahead = (at - here.getTime()) / DAY_MS
  const words =
    ahead === 0 ? 'Today' : ahead === 1 ? 'Tomorrow' : (new Date(at).getUTCFullYear() === here.getUTCFullYear() ? dayFormat : yearFormat).format(at)
  return time === 'T00:00' ? words : `${words} · ${timeFormat.format(Date.parse(target + 'Z'))}`
}

/** One sheet per entry, in the order given. Only `now` and the entries decide the result. */
export function countdownSheets(entries: readonly Entry[], now: number): CountdownSheet[] {
  return entries.map((entry) => {
    const reading = describe(entry, now)
    // An unavailable entry has no current countdowns, whatever it still carries.
    const reported: unknown[] = reading.tone !== 'na' && Array.isArray(entry.countdowns) ? entry.countdowns : []
    const rows: CountdownRow[] = []
    let active: CountdownRow | null = null
    for (const [index, raw] of reported.slice(0, MAX_COUNTDOWNS).entries()) {
      const item = isModel(raw) && readCountdown(raw)
      if (!item) continue
      const when = targetText(item.target, now)
      if (when === null) continue
      // Only one countdown is on the Home card. Ignore later claims.
      const text = item.text.trim()
      const row: CountdownRow = {
        ...item, index, when, title: item.title.trim(), text, now: text.toUpperCase() === 'NOW', active: !active && item.active,
      }
      if (item.subtitle) row.subtitle = item.subtitle.trim()
      if (row.active) active = row
      rows.push(row)
    }
    const skipped = reported.length - rows.length
    return {
      entry,
      reading,
      rows,
      active,
      count: rows.length === 1 ? '1 countdown' : `${rows.length} countdowns`,
      missed: skipped === 0 ? '' : `${skipped} more could not be read`,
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

/** One countdown on the Home card. */
export interface Scene extends Slide {
  readonly row: CountdownRow
}

/**
 * The Home card's countdowns in the reported order. The key names one by its title, target and
 * picture, so a new reading or a new order keeps the scene on screen, and a new picture replaces it.
 */
export function countdownScenes(entries: readonly Entry[], now: number): Scene[] {
  const scenes: Scene[] = []
  for (const { entry, rows } of countdownSheets(entries, now)) {
    for (const row of rows) {
      const key = JSON.stringify([entry.key, row.title, row.target, row.art])
      if (!scenes.some((scene) => scene.key === key)) scenes.push({ key, row, ...(row.art && { src: `./assets/art/${row.art}` }) })
    }
  }
  return scenes
}

/** The scene of one countdown. Twins with the same title, target and picture share one. */
export function sceneOf(scenes: readonly Scene[], { title, target, art }: CountdownRow): number {
  return Math.max(scenes.findIndex(({ row }) => row.title === title && row.target === target && row.art === art), 0)
}

/** The scene to show: the one a reader turned to while it is listed, else the publisher's, else the first. */
export function sceneAt(scenes: readonly Scene[], held?: string): number {
  const at = scenes.findIndex(({ key }) => key === held)
  return at < 0 ? Math.max(scenes.findIndex(({ row }) => row.active), 0) : at
}
