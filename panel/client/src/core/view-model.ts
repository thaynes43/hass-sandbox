import { isModel, type Model } from './protocol.ts'

/**
 * The gateway's read-only view model. A view's model is flat: each top-level
 * key is an opaque stable ID and each value one entry. Nothing here invents a
 * value: an entry that fails a check is left out and counted, and a state the
 * gateway does not know is shown as unavailable, never as off or clear.
 */
export type AttributeValue = string | number | boolean

export interface Entry {
  key: string
  label: string
  group: string
  kind: string
  /** Null while the entity is missing, unavailable or not loaded yet. */
  state: string | null
  attributes: Readonly<Record<string, AttributeValue>>
}

export const ROOM_GROUPS: readonly (readonly [id: string, label: string])[] = [
  ['lights', 'Lights'],
  ['switches', 'Switches'],
  ['climate', 'Climate'],
  ['sensors', 'Sensors'],
  ['covers', 'Covers'],
  ['media', 'Media'],
  ['doors', 'Doors'],
  ['fans', 'Fans'],
  ['scenes', 'Scenes'],
]

export const HOME_GROUP_IDS: readonly string[] = [
  'weather',
  'music',
  'notifications',
  'garage',
  'locks',
  'cameras',
  'climate',
  'countdown',
  'timers',
  'lunch',
  'schedule',
  'board',
  'calendar',
  'movies',
  'photos',
  'health',
]

const ATTRIBUTE_LABELS: Readonly<Record<string, string>> = {
  unit_of_measurement: 'Unit',
  temperature: 'Temperature',
  current_temperature: 'Current temperature',
  current_humidity: 'Current humidity',
  humidity: 'Humidity',
  brightness: 'Brightness',
  percentage: 'Speed',
  current_position: 'Position',
  media_title: 'Title',
  media_artist: 'Artist',
  volume_level: 'Volume',
  message: 'Message',
  start_time: 'Starts',
  end_time: 'Ends',
  remaining: 'Remaining',
  finishes_at: 'Finishes',
  duration: 'Duration',
  device_class: 'Type',
  hvac_action: 'Activity',
}

const KEY_PATTERN = /^[a-z][a-z0-9_]{0,39}$/
const MAX_TEXT = 512

function isText(value: unknown, max = MAX_TEXT): value is string {
  return typeof value === 'string' && value.length <= max
}

/** One entry, or null when any field is not exactly as the contract says. */
export function parseEntry(key: string, raw: unknown, groups: ReadonlySet<string>): Entry | null {
  if (!KEY_PATTERN.test(key) || !isModel(raw)) return null
  const { label, group, kind, state, attributes } = raw
  if (!isText(label, 120) || label === '' || !isText(group, 40) || !groups.has(group)) return null
  if (!isText(kind, 40) || !(state === null || isText(state)) || !isModel(attributes)) return null
  const clean: Record<string, AttributeValue> = {}
  for (const name of Object.keys(ATTRIBUTE_LABELS)) {
    const value = attributes[name]
    if (isText(value) || typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value))) {
      clean[name] = value
    }
  }
  return { key, label, group, kind, state, attributes: clean }
}

export interface ViewData {
  /** The gateway view these entries belong to, or null before any snapshot. */
  viewId: string | null
  entries: readonly Entry[]
  byGroup: Readonly<Record<string, readonly Entry[]>>
  /** Top-level keys that were not valid entries for this view. */
  skipped: number
}

export const EMPTY_VIEW: ViewData = { viewId: null, entries: [], byGroup: {}, skipped: 0 }

const HOME_SET = new Set(HOME_GROUP_IDS)
const ROOM_SET = new Set(ROOM_GROUPS.map(([id]) => id))

/** Entries already parsed, by the model value they came from. A diff replaces only the keys it names. */
export type EntryCache = WeakMap<object, Entry | null>

/**
 * Reads a view's model into entries in key order, grouped. Home accepts only
 * Home groups and a room only room groups.
 */
export function readView(viewId: string | null, model: Model | null, cache: EntryCache = new WeakMap()): ViewData {
  if (viewId === null || model === null) return { ...EMPTY_VIEW, viewId }
  const groups = viewId === 'home' ? HOME_SET : ROOM_SET
  const entries: Entry[] = []
  const byGroup: Record<string, Entry[]> = {}
  let skipped = 0
  for (const key of Object.keys(model).sort()) {
    const raw = model[key]
    // A value object belongs to one key of one model, so its parse can be kept.
    let entry = isModel(raw) ? cache.get(raw) : undefined
    if (entry === undefined) {
      entry = parseEntry(key, raw, groups)
      if (isModel(raw)) cache.set(raw, entry)
    }
    if (entry === null) {
      skipped += 1
      continue
    }
    entries.push(entry)
    ;(byGroup[entry.group] ??= []).push(entry)
  }
  return { viewId, entries, byGroup, skipped }
}

export type Tone = 'on' | 'idle' | 'na'

/** Home groups whose state is a short text written to be read, not a measurement. */
export const NOTE_GROUPS: ReadonlySet<string> = new Set(['lunch', 'schedule', 'countdown', 'notifications'])
const SHAPED_KINDS = new Set(['light', 'fan', 'binary_sensor', 'climate', 'weather', 'cover', 'media_player', 'timer', 'calendar'])

/** True when the entry's state is such a text: it is shown as wrapped lines, in its own words. */
export function isNote(entry: Entry): boolean {
  return NOTE_GROUPS.has(entry.group) && !SHAPED_KINDS.has(entry.kind) && entry.attributes.device_class !== 'timestamp'
}

/** The header clock: local hour and minute on a twelve-hour face, with no AM or PM. */
export function clockFace(time: number): string {
  const at = new Date(time)
  return `${at.getHours() % 12 || 12}:${String(at.getMinutes()).padStart(2, '0')}`
}

export interface Reading {
  /** What the line is about: the entry's label, or the message or title it carries. */
  title: string
  /** The state in a few words. */
  value: string
  /** Supporting text from the attributes, or an empty string. */
  detail: string
  tone: Tone
  /** A shorter value for a one-line row, when the value alone leaves out what matters at a glance. */
  glance?: string
  /** The value is a text to wrap over lines, and the label adds nothing next to it. */
  note?: true
}

const UNAVAILABLE = 'Unavailable'

function words(text: string): string {
  const spaced = text.replaceAll('_', ' ').trim()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

function numeric(value: AttributeValue | undefined): number | null {
  if (typeof value === 'number') return value
  if (typeof value !== 'string' || value.trim() === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

function trim(value: number): string {
  return String(Math.round(value * 10) / 10)
}

function withUnit(value: string, unit: AttributeValue | undefined): string {
  if (typeof unit !== 'string' || unit === '') return value
  return /^[°%]/.test(unit) ? `${value}${unit}` : `${value} ${unit}`
}

function degrees(value: AttributeValue | undefined): string | null {
  const parsed = numeric(value)
  return parsed === null ? null : `${trim(parsed)}°`
}

function percent(value: AttributeValue | undefined, scale = 1): string | null {
  const parsed = numeric(value)
  return parsed === null ? null : `${Math.round(parsed * scale)}%`
}

const timeFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })
const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' })

function instant(value: AttributeValue | undefined): number | null {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/.test(value)) return null
  const parsed = Date.parse(value.replace(' ', 'T'))
  return Number.isNaN(parsed) ? null : parsed
}

/** A local time of day for a timestamp the gateway sent, with the weekday when it is not today. */
export function clockText(value: AttributeValue | undefined, now: number): string | null {
  const at = instant(value)
  if (at === null) return typeof value === 'string' && value !== '' ? value : null
  const sameDay = new Date(at).toDateString() === new Date(now).toDateString()
  return (sameDay ? timeFormat : dayFormat).format(at)
}

function span(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = String(total % 60).padStart(2, '0')
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, '0')}:${seconds}` : `${minutes}:${seconds}`
}

/** Words for a binary sensor by device class: [on, off]. */
const BINARY: Readonly<Record<string, readonly [string, string]>> = {
  door: ['Open', 'Closed'],
  garage_door: ['Open', 'Closed'],
  window: ['Open', 'Closed'],
  opening: ['Open', 'Closed'],
  lock: ['Unlocked', 'Locked'],
  motion: ['Motion', 'Clear'],
  occupancy: ['Occupied', 'Clear'],
  presence: ['Home', 'Away'],
  moisture: ['Wet', 'Dry'],
  smoke: ['Smoke', 'Clear'],
  gas: ['Gas', 'Clear'],
  problem: ['Problem', 'OK'],
  battery: ['Low', 'Normal'],
  connectivity: ['Connected', 'Disconnected'],
  running: ['Running', 'Not running'],
}

const QUIET = new Set(['off', 'idle', 'closed', 'locked', 'standby', 'paused', 'clear', 'not_home'])

function join(parts: (string | null | false | undefined)[]): string {
  return parts.filter(Boolean).join(' · ')
}

/** True when the entry is a running timer whose end the gateway sent, so its reading changes every second. */
export function isCountingDown(entry: Entry): boolean {
  return entry.kind === 'timer' && entry.state === 'active' && instant(entry.attributes.finishes_at) !== null
}

/**
 * Turns one entry into the words shown for it. Only the entry's own state and
 * attributes are used, plus the local clock for times.
 */
export function describe(entry: Entry, now: number): Reading {
  const { label, kind, state, attributes: a } = entry
  const message = typeof a.message === 'string' && a.message !== '' ? a.message : null
  if (state === null || state === 'unavailable' || state === 'unknown') {
    return { title: label, value: state === 'unknown' ? 'Unknown' : UNAVAILABLE, detail: '', tone: 'na' }
  }
  const tone: Tone = QUIET.has(state) ? 'idle' : 'on'
  const plain = words(state)
  if (isNote(entry)) {
    // The text is shown as written. A blank one says so instead of leaving a gap.
    const status = state.trim()
    const text = entry.group === 'notifications' && message && /^(on|active|ok|ready|)$/i.test(status)
      ? message
      : status
    const number = numeric(text)
    return {
      title: label,
      value: text === '' ? 'Nothing reported' : number !== null ? withUnit(trim(number), a.unit_of_measurement) : text,
      detail: message !== null && message !== text ? message : '',
      tone: 'idle',
      note: true,
    }
  }
  switch (kind) {
    case 'light':
      return { title: label, value: plain, detail: state === 'on' ? (percent(a.brightness, 100 / 255) ?? '') : '', tone }
    case 'fan':
      return { title: label, value: plain, detail: state === 'on' ? (percent(a.percentage) ?? '') : '', tone }
    case 'binary_sensor': {
      const pair = BINARY[String(a.device_class)] ?? ['On', 'Off']
      const value = state === 'on' ? pair[0] : state === 'off' ? pair[1] : plain
      return { title: label, value, detail: '', tone }
    }
    case 'climate': {
      const target = degrees(a.temperature)
      const action = typeof a.hvac_action === 'string' ? words(a.hvac_action) : plain
      const humidity = percent(a.current_humidity ?? a.humidity)
      const current = degrees(a.current_temperature)
      return {
        title: label,
        value: current ?? plain,
        // Current and target together, or the mode when there is no target to show.
        ...(current && (target || state === 'off') ? { glance: state === 'off' ? `${current} · Off` : `${current} → ${target}` } : {}),
        detail: join([target ? `${action} to ${target}` : action, humidity && `${humidity} humidity`]),
        tone: state === 'off' ? 'idle' : 'on',
      }
    }
    case 'weather': {
      const temperature = numeric(a.temperature)
      const humidity = percent(a.humidity)
      return {
        title: label,
        value: temperature === null ? plain : withUnit(trim(temperature), a.unit_of_measurement ?? '°'),
        detail: join([temperature !== null && plain, humidity && `${humidity} humidity`]),
        tone: 'idle',
      }
    }
    case 'cover':
      return { title: label, value: plain, detail: percent(a.current_position) ?? '', tone }
    case 'media_player': {
      const title = typeof a.media_title === 'string' && a.media_title !== '' ? a.media_title : null
      const volume = percent(a.volume_level, 100)
      return {
        title: title ?? label,
        value: plain,
        detail: join([typeof a.media_artist === 'string' && a.media_artist, title && label, volume && `Volume ${volume}`]),
        tone: state === 'playing' ? 'on' : 'idle',
      }
    }
    case 'timer': {
      const ends = instant(a.finishes_at)
      const left = typeof a.remaining === 'string' ? a.remaining : null
      const value = state === 'active' ? (ends !== null ? span(ends - now) : (left ?? plain)) : plain
      return {
        title: label,
        value,
        detail: join([
          state === 'active' && ends !== null && `Ends ${clockText(a.finishes_at, now)}`,
          state === 'paused' && left && `${left} left`,
          typeof a.duration === 'string' && `of ${a.duration}`,
        ]),
        tone: state === 'active' ? 'on' : 'idle',
      }
    }
    case 'calendar': {
      const start = clockText(a.start_time, now)
      const end = clockText(a.end_time, now)
      return {
        title: message ?? label,
        value: start ?? (state === 'on' ? 'Now' : 'Nothing soon'),
        detail: join([state === 'on' && 'Now', end && `until ${end}`, message && label]),
        tone: state === 'on' ? 'on' : 'idle',
      }
    }
    default: {
      const parsed = a.device_class === 'timestamp' ? null : numeric(state)
      const value =
        a.device_class === 'timestamp'
          ? (clockText(state, now) ?? plain)
          : parsed !== null
            ? withUnit(trim(parsed), a.unit_of_measurement)
            : withUnit(plain, a.unit_of_measurement)
      return { title: label, value, detail: message ?? '', tone: parsed !== null ? 'idle' : tone }
    }
  }
}

/** Every attribute the gateway sent for the entry, named and formatted for reading. */
export function attributeRows(entry: Entry, now: number): [name: string, value: string][] {
  const rows: [string, string][] = []
  for (const [name, value] of Object.entries(entry.attributes)) {
    let text: string | null
    if (typeof value === 'boolean') text = value ? 'Yes' : 'No'
    else if (name === 'brightness') text = percent(value, 100 / 255)
    else if (name === 'volume_level') text = percent(value, 100)
    else if (name === 'percentage' || name === 'current_position' || name.endsWith('humidity')) text = percent(value)
    else if (name.endsWith('temperature')) text = degrees(value)
    else if (name === 'start_time' || name === 'end_time' || name === 'finishes_at') text = clockText(value, now)
    else if (name === 'device_class' || name === 'hvac_action') text = words(String(value))
    else text = typeof value === 'number' ? trim(value) : value
    rows.push([ATTRIBUTE_LABELS[name] ?? words(name), text ?? String(value)])
  }
  return rows
}
