import { attributeNames, attributeRows } from './attribute-rows.ts'
import { describe, type Entry, type Reading, type Tone } from './view-model.ts'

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
  /** How the current temperature compares with the target, or null when either was not sent or the mode is off. */
  gap: string | null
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

const difference = (from: string, to: string): number => Math.round((parseFloat(from) - parseFloat(to)) * 10) / 10

/** Compares the numbers as shown, so the words always agree with the temperatures beside them. */
function gapText(current: string | null, single: string | null, low: string | null, high: string | null): string | null {
  if (!current) return null
  if (single) {
    const gap = difference(current, single)
    return gap === 0 ? 'At target' : `${Math.abs(gap)}° ${gap > 0 ? 'above' : 'below'} target`
  }
  // A pair out of order is shown as sent but says nothing about the reading.
  if (!low || !high || difference(high, low) < 0) return null
  const under = difference(low, current)
  const over = difference(current, high)
  if (under > 0) return `${under}° below heat target`
  return over > 0 ? `${over}° above cool target` : 'Within target range'
}

function zone(entry: Entry, now: number): Zone {
  // The state in the words every other view uses, read without the attributes.
  const { value, tone } = describe({ ...entry, attributes: {} }, now)
  const live = tone !== 'na' && value !== ''
  const mode = value || NOT_REPORTED
  const status: Row[] = [['Mode', mode], ['Activity', NOT_REPORTED]]
  const rows: Row[] = []
  // One formatted row per attribute, in the same order as their names.
  const named = attributeRows(entry, now)
  const names = attributeNames(entry)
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
  const gap = entry.state === 'off' ? null : gapText(current, single, low, high)
  names.forEach((name, index) => {
    const row = named[index]
    if (large.has(name)) return
    if (name === 'hvac_action') status[1][1] = row[1].trim() || NOT_REPORTED
    else if (name.endsWith('humidity')) status.push(row)
    else rows.push(row)
  })
  return { entry, tone: live ? tone : 'na', live, mode, temps, gap, status, rows }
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

export interface SensorSection {
  title: string
  entries: Entry[]
}

const PRESENCE: ReadonlySet<unknown> = new Set(['occupancy', 'motion', 'presence'])

// Sorted by the reported type or unit, never by a name. A bare percentage could be a battery, so it proves nothing.
function sensorTitle({ kind, attributes: { device_class: type, unit_of_measurement: unit } }: Entry): string {
  if (kind === 'sensor' && (type === 'temperature' || (type === undefined && (unit === '°F' || unit === '°C')))) return 'Temperature'
  if (kind === 'sensor' && type === 'humidity') return 'Humidity'
  return kind === 'binary_sensor' && PRESENCE.has(type) ? 'Occupancy and motion' : 'Other readings'
}

/** The readings beside the thermostats under one heading per type. Each appears once, in the order given. */
export function sensorSections(others: readonly Entry[]): SensorSection[] {
  return ['Temperature', 'Humidity', 'Occupancy and motion', 'Other readings']
    .map((title) => ({ title, entries: others.filter((entry) => sensorTitle(entry) === title) }))
    .filter(({ entries }) => entries.length > 0)
}

/**
 * A sensor's words as every other view has them, with two exceptions: a state with no letter or digit
 * says it was not reported, and a word where a number belongs does not carry the unit.
 */
export function sensorReading(entry: Entry, now: number): Reading {
  const { state, kind, attributes } = entry
  const unitless = kind === 'sensor' && state !== null && !/\d/.test(state)
  const reading = describe(unitless ? { ...entry, attributes: { ...attributes, unit_of_measurement: '' } } : entry, now)
  return state === null || /[\p{L}\p{N}]/u.test(state) ? reading : { ...reading, value: NOT_REPORTED, tone: 'na' }
}

/** Match only the popup keys returned for this sheet. Keep every unplaced reading in its usual section. */
export function groupReadings(comfort: ComfortView, floors: readonly { key: string; members: readonly string[] }[]) {
  const remaining = new Map(comfort.others.map(entry => [entry.key, entry]))
  const grouped = new Map<string, Entry[]>()
  for (const zone of comfort.zones) {
    const floor = floors.find(row => row.key === zone.entry.key)
    if (!floor) continue
    const tiles: Entry[] = []
    for (const key of floor.members) {
      const entry = remaining.get(key)
      if (!entry || (entry.kind !== 'sensor' && entry.kind !== 'binary_sensor')) continue
      tiles.push(entry)
      remaining.delete(key)
    }
    if (tiles.length) grouped.set(zone.entry.key, tiles)
  }
  return { grouped, sections: sensorSections([...remaining.values()]) }
}
