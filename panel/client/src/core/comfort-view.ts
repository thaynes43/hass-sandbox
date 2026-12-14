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
  /** Current and target with a degree sign and no scale, or null when no number was sent. */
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

function zone(entry: Entry, now: number): Zone {
  // The state in the words every other view uses, read without the attributes.
  const { value, tone } = describe({ ...entry, attributes: {} }, now)
  const live = tone !== 'na' && value !== ''
  const mode = value || NOT_REPORTED
  const temps: Zone['temps'] = [['Current', null], ['Target', null]]
  const status: Row[] = [['Mode', mode], ['Activity', NOT_REPORTED]]
  const rows: Row[] = []
  // One formatted row per attribute, in the attributes' own order.
  const named = attributeRows(entry, now)
  Object.keys(entry.attributes).forEach((name, index) => {
    const row = named[index]
    const text = row[1].trim()
    const slot = name === 'current_temperature' ? 0 : name === 'temperature' ? 1 : -1
    // Only a number is set large. Any other text stays a row, in its own words.
    if (slot >= 0 && live && text.endsWith('°')) temps[slot][1] = text
    else if (name === 'hvac_action') status[1][1] = text || NOT_REPORTED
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
