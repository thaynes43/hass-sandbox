import { attributeRows, describe, type Entry, type Tone } from './view-model.ts'

/**
 * The climate detail, read only. A thermostat is an entry whose kind is
 * climate, never one picked by its key, label, group or position. Every word
 * comes from that entry's own state and attributes. A value that was not sent
 * is said to be not reported: it is never shown as off, idle or a number.
 */
export type Row = [name: string, value: string]

export interface Zone {
  entry: Entry
  tone: Tone
  /** False when the state is missing, unavailable, unknown or blank. No temperature is set large then. */
  live: boolean
  /** The reported mode, which is the entry's state. What the equipment is doing is the Activity row. */
  mode: string
  /**
   * Current and target with a degree sign and no scale, or null when no number was sent. With no single
   * target, a heat and cool pair is one Target range, and half a pair is two named targets.
   */
  temps: [name: string, value: string | null][]
  /** Mode and activity, each under its own name, then any humidity that was sent. */
  status: Row[]
  /** Every other attribute sent, so nothing the generic detail lists is lost. */
  rows: Row[]
}

export interface ComfortView {
  zones: Zone[]
  /** Entries that are not thermostats, in the order given. They keep their generic reading. */
  others: Entry[]
}

export const NOT_REPORTED = 'Not reported'

const NUMBER = /^-?\d+(?:\.\d+)?°$/

function zone(entry: Entry, now: number): Zone {
  // The state in the words every other view uses, read without the attributes.
  const { value, tone } = describe({ ...entry, attributes: {} }, now)
  const live = tone !== 'na' && value !== ''
  const mode = value || NOT_REPORTED
  const status: Row[] = [['Mode', mode], ['Activity', NOT_REPORTED]]
  const rows: Row[] = []
  // One formatted row per attribute, in the attributes' own order.
  const named = attributeRows(entry, now)
  const names = Object.keys(entry.attributes)
  // Only a number is set large. Any other text stays a row, in its own words.
  const large = new Set<string>()
  const number = (name: string): string | null => {
    const text = live ? named[names.indexOf(name)]?.[1].trim() : undefined
    if (text === undefined || !NUMBER.test(text)) return null
    large.add(name)
    return text
  }
  const current = number('current_temperature')
  const single = number('temperature')
  // A single target is shown as before and a pair sent beside it stays as rows.
  const low = single ? null : number('target_temp_low')
  const high = single ? null : number('target_temp_high')
  const temps: Zone['temps'] = [['Current', current]]
  if (low && high) temps.push(['Target', `${low} – ${high}`])
  else if (low || high) temps.push(['Heat target', low], ['Cool target', high])
  else temps.push(['Target', single])
  names.forEach((name, index) => {
    const row = named[index]
    if (large.has(name)) return
    if (name === 'hvac_action') status[1][1] = row[1].trim() || NOT_REPORTED
    else if (name.endsWith('humidity')) status.push(row)
    else rows.push(row)
  })
  return { entry, tone: live ? tone : 'na', live, mode, temps, status, rows }
}

/** Splits a group's entries into thermostats and the rest. Each entry appears once and the list is not changed. */
export function comfortView(entries: readonly Entry[], now: number): ComfortView {
  const zones: Zone[] = []
  const others: Entry[] = []
  for (const entry of entries) {
    if (entry.kind === 'climate') zones.push(zone(entry, now))
    else others.push(entry)
  }
  return { zones, others }
}
