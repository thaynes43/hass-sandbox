import { climateGlance } from './climate-glance.ts'
import { describe, words, type Entry, type Reading, type Tone } from './view-model.ts'

/**
 * The climate detail, read only. A thermostat is an entry whose kind is
 * climate, never one picked by its key, label, group or position. The gateway
 * finishes its lines from that entry's own state and attributes (`climate_reading`).
 * A value that was not sent is said to be not reported: it is never shown as
 * off, idle or a number.
 */
export type Row = [name: string, value: string]

/** The lines of one thermostat, as the gateway sends them. */
export interface Sheet {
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

export interface Zone extends Sheet { entry: Entry }

export interface ComfortView {
  zones: Zone[]
  /** Entries that are not thermostats, in the order given. They keep their generic reading. */
  others: Entry[]
}

export const NOT_REPORTED = 'Not reported'

/** A gateway from before these lines, as after a rollback: the mode, the activity and the temperatures. */
function plain(entry: Entry): Sheet {
  const { mode, tone, current, target } = climateGlance(entry)
  const activity = words(`${entry.attributes.hvac_action ?? NOT_REPORTED}`)
  return { tone, live: tone !== 'na', mode, temps: [['Current', current && current + '°'], ['Target', target]], gap: null, status: [['Mode', mode], ['Activity', activity]], rows: [] }
}

/** Splits a group's entries into thermostats and the rest. Each entry appears once and the list is not changed. */
export const comfortView = (entries: readonly Entry[]): ComfortView => ({
  zones: entries.filter(({ kind }) => kind === 'climate').map((entry) => ({ entry, ...entry.details?.sheet ?? plain(entry) })),
  others: entries.filter(({ kind }) => kind !== 'climate'),
})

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

/** The gateway names the sensors on the floor of each thermostat. Every other reading keeps its usual section. */
export function groupReadings(comfort: ComfortView) {
  const remaining = new Map(comfort.others.map(entry => [entry.key, entry]))
  const grouped = new Map<string, Entry[]>()
  for (const zone of comfort.zones) {
    const tiles: Entry[] = []
    const { members } = zone.entry.raw ?? {}
    for (const key of Array.isArray(members) ? members : []) {
      const entry = remaining.get(key)
      if (!entry) continue
      tiles.push(entry)
      remaining.delete(key)
    }
    if (tiles.length) grouped.set(zone.entry.key, tiles)
  }
  return { grouped, sections: sensorSections([...remaining.values()]) }
}
