import type { Page } from './calendar-range.ts'
import type { KeyRow } from './device-keys.ts'
import { LABELS } from './layout.ts'
import { populatedShelves } from './movie-view.ts'
import { isModel, type Model } from './protocol.ts'

/**
 * The gateway's read-only view model. A view's model is flat: each top-level
 * key is an opaque stable ID and each value one entry. Nothing here invents a
 * value: an entry that fails a check is left out and counted, and a state the
 * gateway does not know is shown as unavailable, never as off or clear.
 */
export type AttributeValue = string | number | boolean

export interface SchoolDay {
  menuLines?: string
  note?: string
  classes?: readonly SchoolClass[]
  date: string
  title: string
  text: string
  status: 'normal' | 'stale' | 'partial'
}

/** One published lunch day. `unreadable` marks a day the gateway refused, so it never looks like a blank. */
export interface LunchDay {
  date: string
  notice?: string
  options?: readonly string[]
  includes?: readonly string[]
  unreadable?: true
}

export interface LunchSchool {
  title: string
  /** `unavailable` is a selected school with no usable report. */
  status: 'normal' | 'stale' | 'unavailable'
  days: readonly LunchDay[]
  /** Not selected: its own tab only, never part of the week or of Home. */
  other?: true
}

/** Every date the lunch sensor holds for its schools. The publisher chooses the target day. */
export interface LunchMenus {
  target: string
  schools: readonly LunchSchool[]
}

/** A row of the Lunch or Schedule card: a school and its menu, or a day and its classes. */
export interface SchoolRow {
  /** A day word such as "Today". True only while the card's `today` is today. */
  when: string
  title: string
  text: string
  day: number | null
  icons: readonly string[]
}

/** The Lunch or Schedule card of Home as the gateway words it. The gateway README has the fields. */
export interface SchoolCard {
  today: string
  when: string
  title: string
  flag: string
  /** Shown instead of rows: a source that is not updating, or a day off with nothing listed after it. */
  note: string
  rows: readonly SchoolRow[]
}

/** One row of the Schedule sheet: today or the next rotation, with the publisher's icon tokens. */
export interface GlanceDay {
  date: string
  day: number | null
  note: string
  icons: readonly string[]
}

export interface SchoolClass {
  /** Its row in the rotation, from 1. */
  period?: string
  name: string
  icon: string
  /** Teacher and room. */
  who?: string
  /** Lunch and Advisory, which the Home card leaves out. */
  quiet?: true
  /** The full name where `name` is short for it. */
  course?: string
  /** On a dated class only. */
  time?: string
}

export interface ScheduleCycle {
  status: 'normal' | 'partial'
  periods: number
  days: readonly (readonly SchoolClass[])[]
}

export interface ForecastDay {
  date: string
  condition: string
  high: number | null
  low: number | null
  precipitation: number | null
  /** An amount in words, such as 0.6 in, from a source that reports no chance. */
  amount?: string
}

export interface NoticeMeta {
  /** The publisher's own rank, 0 to 100. */
  priority?: number
  /** Epoch seconds. Both or neither. */
  createdAt?: number
  expiresAt?: number
}

export interface Notice extends NoticeMeta {
  text: string
  active: boolean
  art?: string
}

/** How the household set a countdown's words on its picture: sizes in pixels of the wall card, positions in percent. */
export interface CountdownStyle {
  size: number
  titleSize: number
  position: number
  /** Without one the title stays at the top. */
  titlePosition?: number
  color: string
  shadow: boolean
}

export interface Countdown {
  title: string
  text: string
  target: string
  active: boolean
  subtitle?: string
  style?: CountdownStyle
  art?: string
}

/** A track's length and the place in it, in seconds: where it stands, or the moment it would have begun. */
export interface Track { of: number; at?: number; from?: number }

export interface HealthResult {
  name: string
  state: 'ok' | 'critical' | 'warning' | 'degraded' | null
  value: string | null
  changed: string | null
}

export interface Repair {
  status: 'idle' | 'pending' | 'in_progress' | 'success' | 'failed'
  /** When a pending repair starts, in epoch seconds. */
  due: number | null
  /** The last attempt. */
  last: string | null
  auto: boolean
  /** In minutes, like the three that bound it. */
  delay: number
  min: number
  max: number
  step: number
  /** The controller's own words: how it goes, why it failed and when it tries again. */
  says?: string | null
  /** What it repairs one by one, as with the fans. Only where something happened. */
  devices?: (Pick<Repair, 'status' | 'says'> & { name: string })[]
}

/** What the controller reports of one check. Its times are the home's wall time, to the second and with no zone. */
export interface HealthReport {
  checked: string | null
  /** Both or neither. */
  passing: number | null
  total: number | null
  clipped: boolean
  results: HealthResult[]
  /** The sign of a dependency. */
  icon?: string
  /** When the longest running fault began, in epoch seconds. */
  since?: number
  muted?: boolean
  until?: string | null
  /** Only where the controller can repair it now. */
  repair?: Repair
  /** The newest changes and notes, and how many there are in all. */
  history?: { time: string; name: string; note?: string; before?: string; after?: string; seconds?: number | null }[]
  alerts?: number
}

/**
 * What a room device offers beyond its tile, whole and bounded as the gateway's `room_details` builds it.
 * A thermostat's are others, also by this name: see `Details` in thermostat.ts.
 */
export interface DeviceDetails {
  warmth?: { min: number; max: number; value?: number }
  /** Empty while the light shows a white. */
  color?: { hue?: number; saturation?: number }
  /** A light that is on or off, and nothing between. */
  plain?: true
  position?: number
  tilt?: number
  muted?: boolean
  /** Its volume goes one step at a time, and has no level. */
  steps?: true
  keys?: KeyRow[]
}

export interface Entry {
  details?: DeviceDetails
  /** The row as the gateway sent it. A room's own files check any other field before they use it. */
  raw?: Model
  /** The gateway selects and names room readings. Neither field supplies a value. */
  glanceLabel?: string
  glanceOrder?: number
  /** Position of a direct card in the Connect subpage. */
  roomOrder?: number
  roomSection?: string
  expectUnlocked?: true
  /** The state of a door or a lock from before the link went. Nobody knows whether it still holds. */
  gone?: true
  /** What this lock was asked to do and has not done yet, or that it failed. The gateway joins it. */
  pending?: 'locking' | 'unlocking' | 'error'
  /** The second way that a garage door may be sent from where it is, as the gateway says. */
  also?: string
  garageCamera?: true
  movieCategories?: readonly string[]
  movieRows?: readonly { category: string; title: string; year: string; runtime: string; art?: string; details?: Record<string, string> }[]
  countdowns?: readonly Countdown[]
  forecast?: readonly ForecastDay[]
  /** The sun is down at the house, so a clear sky has a moon. */
  night?: boolean
  /** When the source last answered, such as Updated 6 AM, once that is too long ago to be current. */
  old?: string
  /** The hours ahead, the wind and pressure, and the credit, checked by the weather sheet that shows them. */
  more?: unknown
  notices?: readonly Notice[]
  /** True while the publisher reports its Home rotation as paused. Read only beside a valid list. */
  notificationPaused?: boolean
  /** The publisher's picture for a time without notices. */
  idleArt?: string
  timerSlot?: 1 | 2 | 3
  /** The name of the filter a playing or paused photo frame has on display. Not the one chosen for later. */
  photoFilter?: string
  photoRevision?: string
  /** The cover of the track on a Home speaker. */
  art?: string
  muted?: true
  /** The photos around the current one, in order, and its place in the album. Only beside a revision. */
  photoRail?: { readonly photos: readonly string[]; readonly place: number; readonly of: number }
  yard?: number
  /** This display may open the last 24 hours of the device. */
  past?: true
  /** The next seven days of all calendars, laid out by the gateway, with the first event. The calendar's sheet draws them. */
  week?: Page
  /** A power reading, whose tile in a room draws its last three hours. */
  power?: true
  schoolDays?: readonly SchoolDay[]
  lunchMenus?: LunchMenus
  /** Today and the next rotation, in that order. Only on a Schedule sensor that has a reading. */
  scheduleGlance?: readonly GlanceDay[]
  schoolCard?: SchoolCard
  scheduleCycle?: ScheduleCycle
  /** How far a player's track is. Never on a stream. */
  track?: Track
  /** When the publisher of a school sheet last wrote, in words. */
  schoolUpdated?: string
  /** The Board's display: 132 cells in row order. A cell is a character as written, or a to h for a colour. */
  boardFrame?: string
  /** What the controller says of itself and its schedule, even while there is no current frame. */
  boardStatus?: Model
  /** The photo fetcher's last and next run, and how many photos the last one brought. */
  lastFetch?: string
  nextFetch?: string
  lastFetchCount?: number
  key: string
  label: string
  group: string
  kind: string
  /** Null while the entity is missing, unavailable or not loaded yet. */
  state: string | null
  attributes: Readonly<Record<string, AttributeValue>>
  /** The sole typed datetime in Home's Health group. Assigned on the view, outside the parse cache. */
  healthHeartbeat?: boolean
  healthReport?: HealthReport
}

/** The attributes a reading may carry. `attribute-rows.ts` names them for the details. */
export type AttributeName =
  'unit_of_measurement' | 'temperature' | 'current_temperature' | 'target_temp_low' | 'target_temp_high' |
  'current_humidity' | 'humidity' | 'brightness' | 'percentage' | 'percentage_step' | 'current_position' |
  'media_title' | 'media_artist' | 'volume_level' | 'message' | 'start_time' | 'end_time' | 'remaining' |
  'finishes_at' | 'last_changed' | 'duration' | 'device_class' | 'hvac_action'

/** Home Assistant's weather conditions and their names. The gateway sends no other one in a forecast. */
export const CONDITIONS: ReadonlyMap<string, string> = new Map([
  ['clear-night', 'Clear night'],
  ['cloudy', 'Cloudy'],
  ['exceptional', 'Exceptional'],
  ['fog', 'Fog'],
  ['hail', 'Hail'],
  ['lightning', 'Lightning'],
  ['lightning-rainy', 'Lightning and rain'],
  ['partlycloudy', 'Partly cloudy'],
  ['partlycloudy-night', 'Partly cloudy'],
  ['pouring', 'Pouring'],
  ['rainy', 'Rainy'],
  ['snowy', 'Snowy'],
  ['snowy-rainy', 'Snow and rain'],
  ['sunny', 'Sunny'],
  ['windy', 'Windy'],
  ['windy-variant', 'Windy and cloudy'],
])

/** Weather measurements share the scale supplied by their own source. Never convert or infer it. */
export function temperatureUnit({ unit_of_measurement: unit }: Readonly<Record<string, unknown>>): string | null {
  return typeof unit === 'string' && /^(°[CF]|K)$/.test(unit) ? unit : null
}

/** The groups of a room that have no place on Home, and the countdown, which stands in for the timers there. */
const OTHERS = new Set(['countdown', 'lights', 'switches', 'sensors', 'covers', 'media', 'doors', 'fans', 'scenes'])

/** What every row has, by example. */
const ROW = { label: '', group: '', kind: '', attributes: {} }

/** The parts of a row that are drawn without a look of their own, by example: a text, a list of rows with their texts. */
const PARTS: Model = {
  forecast: [{ date: '' }],
  notices: [{ text: '' }],
  countdowns: [{ title: '', text: '', target: '' }],
  schoolCard: { rows: [{ when: '', title: '', text: '', icons: [''] }] },
  boardFrame: '',
  boardStatus: {},
  details: {},
  healthReport: { results: [{ name: '' }] },
}

const like = (value: unknown, part: unknown): boolean => Array.isArray(part)
  ? Array.isArray(value) && value.every((item) => like(item, part[0]))
  : isModel(part) ? isModel(value) && Object.keys(part).every((name) => like(value[name], part[name]))
  : typeof value === 'string'

/**
 * One item of a view under its key. The gateway sends every field under the name it has here,
 * and only when it is whole, bounded and safe to show (its wire tests hold that), so no value is
 * checked a second time. Only the shape is, because a row that cannot be drawn would take its card along.
 * The key is, because it becomes a part of addresses.
 */
export function parseEntry(key: string, raw: unknown): Entry | null {
  if (!/^[a-z][a-z0-9_]{0,39}$/.test(key) || !like(raw, ROW)) return null
  const entry = { ...raw as Model, key, raw } as Entry & Model
  // A reading that Home Assistant itself calls unknown has no state of its own.
  if (entry.unknown) entry.state = 'unknown'
  if (!(LABELS.has(entry.group) || OTHERS.has(entry.group)) || (entry.state !== null && typeof entry.state !== 'string')) return null
  // A part of another shape is left out, and the reading stays.
  for (const name in PARTS) if (name in entry && !like(entry[name], PARTS[name])) delete entry[name]
  try {
    // One that cannot be put into words after all is left out here and costs no other row its place.
    describe(entry, 0)
    populatedShelves([entry])
    return entry
  } catch {
    return null
  }
}

export interface ViewData {
  /** The gateway view these entries belong to, or null before any snapshot. */
  viewId: string | null
  entries: readonly Entry[]
  byGroup: Readonly<Record<string, readonly Entry[]>>
  /** Optional room-only alarm signal. Never a room reading or a control grant. */
  ringingSlots?: readonly number[]
  /** Top-level keys that were not valid entries for this view. */
  skipped: number
}

export const EMPTY_VIEW: ViewData = { viewId: null, entries: [], byGroup: {}, skipped: 0 }

/** Entries already parsed, by the model value they came from. A diff replaces only the keys it names. */
export type EntryCache = WeakMap<object, Entry | null>

// Date and optional clock with seconds, fraction and offset as sent by the gateway.
const CALENDAR_DATE_TIME = /^(\d{4}-\d{2}-\d{2})(?:[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?)?$/

export function calendarInstant(value: AttributeValue | undefined): number | null {
  if (typeof value !== 'string') return null
  const match = CALENDAR_DATE_TIME.exec(value)
  if (match === null || match[0] !== value) return null
  const day = match[1]
  // Date can normalize impossible days such as February 30. Check the day before applying an offset.
  const civilDate = new Date(day)
  if (Number.isNaN(civilDate.getTime()) || civilDate.toISOString().slice(0, 10) !== day) return null
  // Date alone parses as UTC. Add a floating midnight to keep an all-day start on its local date.
  const at = Date.parse(value === day ? `${day}T00:00:00` : value.replace(' ', 'T'))
  return Number.isNaN(at) ? null : at
}

/**
 * Reads a view's model into entries in key order. A sole Health datetime is the heartbeat.
 */
export function readView(viewId: string | null, model: Model | null, cache: EntryCache = new WeakMap(), gone?: true): ViewData {
  if (viewId === null || model === null) return { ...EMPTY_VIEW, viewId }
  const entries: Entry[] = []
  const byGroup: Record<string, Entry[]> = {}
  let skipped = 0
  let ringingSlots: number[] | undefined
  for (const key of Object.keys(model).sort()) {
    const raw = model[key]
    if (key === 'ringingSlots') {
      if (Array.isArray(raw)) ringingSlots = raw
      continue
    }
    // A value object belongs to one key of one model, so its parse can be kept.
    let entry = isModel(raw) ? cache.get(raw) : undefined
    if (entry === undefined) {
      entry = parseEntry(key, raw)
      if (isModel(raw)) cache.set(raw, entry)
    }
    if (entry === null) {
      skipped += 1
      continue
    }
    if (gone && accessState(entry)) entry = { ...entry, gone }
    entries.push(entry)
    ;(byGroup[entry.group] ??= []).push(entry)
  }
  const dates = byGroup.health?.filter(({ kind }) => kind === 'input_datetime') ?? []
  if (dates.length === 1) {
    // A copy: the entry itself is kept for the next view, which may hold a second date.
    const heartbeat = { ...dates[0], healthHeartbeat: true }
    for (const list of [entries, byGroup.health]) list[list.indexOf(dates[0])] = heartbeat
  }
  return { viewId, entries, byGroup, skipped, ...(ringingSlots && { ringingSlots }) }
}

export type Tone = 'on' | 'idle' | 'na'

/** Home groups whose state is a short text written to be read, not a measurement. */
export const NOTE_GROUPS: ReadonlySet<string> = new Set(['lunch', 'schedule', 'countdown', 'notifications'])
const SHAPED_KINDS = new Set(['light', 'fan', 'binary_sensor', 'climate', 'weather', 'cover', 'lock', 'media_player', 'timer', 'calendar'])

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

export function words(text: string): string {
  const spaced = text.replaceAll('_', ' ').trim()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

export function numeric(value: AttributeValue | undefined): number | null {
  // Number also accepts hexadecimal, binary and octal literals, which are not measurements.
  const parsed = typeof value === 'number' ? value : typeof value === 'string' && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim()) ? Number(value) : NaN
  return Number.isFinite(parsed) ? parsed : null
}

export function trim(value: number): string {
  return String(Number.isFinite(value * 10) ? Math.round(value * 10) / 10 : value)
}

export function withUnit(value: string, unit: AttributeValue | undefined): string {
  if (typeof unit !== 'string' || unit === '') return value
  return /^[°%]/.test(unit) ? `${value}${unit}` : `${value} ${unit}`
}

export function degrees(value: AttributeValue | undefined, unit = '°'): string | null {
  const parsed = numeric(value)
  return parsed === null ? null : withUnit(trim(parsed), unit)
}

/** An illuminated bulb must never be presented as off due to rounding. */
export function brightnessPercent(raw: number): number {
  return raw > 0 ? Math.max(1, Math.round(raw * 100 / 255)) : 0
}

export function brightnessText(raw: AttributeValue | undefined): string | null {
  const parsed = numeric(raw)
  return parsed === null || parsed < 0 || parsed > 255 ? null : `${brightnessPercent(parsed)}%`
}

export function percent(value: AttributeValue | undefined, scale = 1): string | null {
  const parsed = numeric(value)
  return parsed === null ? null : `${Math.round(parsed * scale)}%`
}

const timeFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })
const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' })

export function instant(value: AttributeValue | undefined): number | null {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/.test(value)) return null
  const parsed = Date.parse(value.replace(' ', 'T'))
  return Number.isNaN(parsed) ? null : parsed
}

export function formatClock(at: number, now: number): string {
  const sameDay = new Date(at).toDateString() === new Date(now).toDateString()
  return (sameDay ? timeFormat : dayFormat).format(at)
}

/** A local time of day for a timestamp the gateway sent, with the weekday when it is not today. */
export function clockText(value: AttributeValue | undefined, now: number): string | null {
  const at = instant(value)
  if (at === null) return typeof value === 'string' && value !== '' ? value : null
  return formatClock(at, now)
}

export function span(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = String(total % 60).padStart(2, '0')
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, '0')}:${seconds}` : `${minutes}:${seconds}`
}

const HEARTBEAT_STALE_MS = 180_000
const HEARTBEAT_SKEW_MS = 5000
const HEARTBEAT_DATE_TIME = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/

/** How old AppDaemon's last report is. Its state is HA's wall time, read in the display's own time zone. */
function heartbeatAge(state: string, now: number): number | 'stale' | null {
  if (!HEARTBEAT_DATE_TIME.test(state)) return null
  const iso = state.replace(' ', 'T')
  const at = Date.parse(iso)
  const plausible = (time: number) => now - time >= -HEARTBEAT_SKEW_MS
  // Date rolls an impossible date or time forward. Accept only one that reads back as reported.
  const reads = (time: number) => new Date(time - new Date(time).getTimezoneOffset() * 60_000).toISOString().slice(0, 19) === iso
  if (!plausible(at) || !reads(at)) return null
  // Date chooses the earlier instant when a wall time repeats. When the later one is plausible too, the age
  // is not known: only call it stale when both are overdue. One zone turns back by half an hour.
  for (const shift of [1_800_000, 3_600_000]) {
    if (reads(at + shift) && plausible(at + shift)) return now - at - shift > HEARTBEAT_STALE_MS ? 'stale' : null
  }
  return now - at
}

/** AppDaemon's overall status, one of its checks or something they depend on. */
export const isCheck = ({ kind }: Entry) => kind === 'appdaemon' || kind === 'checker' || kind === 'dependency'

/** Don't keep a green checker board after the source or its heartbeat goes away.
 * Preserve the heartbeat itself and independent Health sensors.
 */
export function healthReadings(entries: readonly Entry[], now: number, offline: boolean): readonly Entry[] {
  if (!entries.some(isCheck)) return entries
  const beat = entries.find((entry) => entry.healthHeartbeat)
  return !offline && beat && describe(beat, now).tone === 'idle'
    ? entries
    : entries.map((row) => isCheck(row) ? { ...row, state: null, healthReport: undefined } : row)
}

/** The state on a half-width Health card. Nothing is well until every check says so, AppDaemon's own status too. */
export function healthFact(entries: readonly Entry[]): string {
  const off = entries.filter((row) => isCheck(row) && row.state !== 'ok')
  const bad = off.filter((row) => row.state && row.kind !== 'appdaemon').length
  return bad ? `${bad} failing` : off[0] ? 'Unknown' : 'All OK'
}

/** What a Health card says of the rows it cannot show whole: how many of them fail, or else how many are unknown,
 * so nothing looks well because its row fell away. */
export function hiddenCue(states: readonly string[]): string {
  const bad = states.filter((state) => state !== 'ok' && state !== 'unknown').length
  const unknown = states.filter((state) => state === 'unknown').length
  return bad ? `+${bad} failing` : unknown ? `+${unknown} unknown` : ''
}

/** The largest whole unit of a time, as the original health card counts: 40s, 12m, 3h or 2d. */
export function elapsed(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000))
  for (const [size, unit] of [[86_400, 'd'], [3600, 'h'], [60, 'm']] as const) {
    if (seconds >= size) return Math.floor(seconds / size) + unit
  }
  return `${seconds}s`
}

/** How long the oldest failing result has failed. The gateway sends its epoch second with a failing check only. */
export function failingFor({ healthReport }: Entry, now: number): string {
  return healthReport?.since ? elapsed(now - healthReport.since * 1000) : ''
}

function describeHeartbeat(label: string, state: string, now: number): Reading {
  const age = heartbeatAge(state, now)
  if (age === null) return { title: label, value: 'Unknown', detail: '', tone: 'na' }
  const detail = `Last reported ${clockText(state, now)}`
  if (age === 'stale') return { title: label, value: 'Stale', detail, tone: 'on' }
  // Independent clocks may differ slightly. Avoid inventing an exact elapsed time.
  if (age < 0) return { title: label, value: 'Within 5s', detail, tone: 'idle' }
  const stale = age > HEARTBEAT_STALE_MS
  return {
    title: label,
    value: stale ? `Stale · ${elapsed(age)}` : `${elapsed(age)} ago`,
    detail,
    tone: stale ? 'on' : 'idle',
  }
}

export type AccessStatus = 'jammed' | 'failed' | 'unlocked' | 'open' | 'moving' | 'unavailable' | 'unknown' | 'locked' | 'closed'

// What each kind is called, and the states it can report. Any other state is not known.
const ENTITIES: ReadonlyMap<unknown, readonly [label: string, states: readonly string[]]> = new Map([
  ['lock', ['Lock', ['locked', 'unlocked', 'jammed', 'open', 'locking', 'unlocking', 'opening']]],
  ['cover', ['Cover', ['open', 'closed', 'opening', 'closing']]],
])
// The same for a sensor by its device class, with what its on and its off say.
const CONTACTS: ReadonlyMap<unknown, readonly [label: string, on: AccessStatus, off: AccessStatus]> = new Map([
  ['door', ['Door sensor', 'open', 'closed']],
  ['garage_door', ['Garage door sensor', 'open', 'closed']],
  ['window', ['Window sensor', 'open', 'closed']],
  ['opening', ['Opening sensor', 'open', 'closed']],
  ['lock', ['Lock sensor', 'unlocked', 'locked']],
])

/** The state comes from exact values for this kind and device class. */
export function accessState({ kind, state, attributes, pending }: Entry): { label: string; status: AccessStatus } | null {
  const contact = kind === 'binary_sensor' ? CONTACTS.get(attributes.device_class) : undefined
  const entity = ENTITIES.get(kind)
  if (!contact && !entity) return null
  return {
    label: kind === 'cover' && attributes.device_class === 'garage' ? 'Garage door' : (contact ?? entity)![0],
    status: state === null || state === 'unavailable' ? 'unavailable'
      : pending ? (pending === 'error' ? 'failed' : 'moving')
      : contact ? (state === 'on' ? contact[1] : state === 'off' ? contact[2] : 'unknown')
      : !entity![1].includes(state) ? 'unknown' : /ing$/.test(state) ? 'moving' : state as AccessStatus,
  }
}

/** Words for other binary sensors by device class: [on, off]. */
const BINARY: Readonly<Record<string, readonly [string, string]>> = {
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

export function join(parts: (string | null | false | undefined)[]): string {
  return parts.filter(Boolean).join(' · ')
}

/** True when the entry is a running timer whose end the gateway sent, so its reading changes every second. */
export function isCountingDown(entry: Entry): boolean {
  return entry.kind === 'timer' && entry.state === 'active' && instant(entry.attributes.finishes_at) !== null
}

export function boardSleep({ sleeping, wake }: Model = {}): string {
  return sleeping ? 'Sleeping' + (wake ? ' until ' + wake : '') : ''
}

/** Why the Board's flaps are blank, or nothing while they show a frame. */
export function boardNote(entry?: Entry): string {
  if (entry?.boardFrame?.trim()) return ''
  return boardSleep(entry?.boardStatus) || (entry?.boardFrame ? '' : entry?.boardStatus ? 'No frame available' : 'Vestaboard is not reporting')
}

/**
 * Turns one entry into the words shown for it. Only the entry's own state and
 * attributes are used, plus the local clock for times. A calendar has its words
 * in `sheet-words.ts`: Home lists its events and never the calendar itself.
 */
export function describe(entry: Entry, now: number): Reading {
  const { label, kind, state, attributes: a } = entry
  const message = typeof a.message === 'string' && a.message !== '' ? a.message : null
  const access = accessState(entry)
  const unknown = state === 'unknown' || access?.status === 'unknown'
  const note = entry.schoolCard?.note
  if (note) return { title: label, value: note, detail: '', tone: 'na', note: true }
  if (state === null || state === 'unavailable' || unknown) {
    return { title: label, value: unknown ? 'Unknown' : UNAVAILABLE, detail: '', tone: 'na' }
  }
  if (entry.healthHeartbeat) return describeHeartbeat(label, state, now)
  const tone: Tone = QUIET.has(state) ? 'idle' : 'on'
  const plain = words(state)
  if (access) {
    const { status } = access
    return {
      title: label,
      value: (entry.gone ? 'Last known: ' : '') + words(kind === 'binary_sensor' ? status : entry.pending ?? state),
      detail: kind === 'cover' ? (percent(a.current_position) ?? '') : kind !== 'lock' ? ''
        : entry.pending ? `Still ${state}` : (message ?? ''),
      tone: status === 'locked' || status === 'closed' ? 'idle' : 'on',
    }
  }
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
  if (kind === 'scene' && entry.group === 'scenes') {
    return { title: label, value: state, detail: 'Last activated', tone: 'idle' }
  }
  switch (kind) {
    case 'light':
      return { title: label, value: plain, detail: state === 'on' ? (brightnessText(a.brightness) ?? '') : '', tone }
    case 'fan':
      return { title: label, value: plain, detail: state === 'on' ? (percent(a.percentage) ?? '') : '', tone }
    case 'binary_sensor': {
      const device = String(a.device_class)
      const pair = Object.hasOwn(BINARY, device) ? BINARY[device] : ['On', 'Off']
      const value = state === 'on' ? pair[0] : state === 'off' ? pair[1] : plain
      return { title: label, value, detail: '', tone }
    }
    case 'climate': {
      // An automatic mode reports a low and a high target in place of the single one.
      // The pair is shown only when both are real numbers in order.
      const low = numeric(a.target_temp_low) ?? NaN
      const high = numeric(a.target_temp_high) ?? NaN
      const paired = (state === 'heat_cool' || state === 'auto') && low >= -76 && low <= high && high <= 212
      const single = degrees(a.temperature)
      const range = !single && paired ? `${trim(low)}°–${trim(high)}°` : null
      const target = single ?? range
      const action = typeof a.hvac_action === 'string' ? words(a.hvac_action) : plain
      const humidity = percent(a.current_humidity ?? a.humidity)
      const current = degrees(a.current_temperature)
      return {
        title: label,
        value: current ?? plain,
        // A reported range stands on its own when the current reading is missing.
        ...(current && (target || state === 'off') ? { glance: state === 'off' ? `${current} · Off` : `${current} → ${target}` } : range ? { glance: range } : {}),
        detail: join([target ? `${action} to ${target}` : action, humidity && `${humidity} humidity`]),
        tone: state === 'off' ? 'idle' : 'on',
      }
    }
    case 'weather': {
      const temperature = degrees(a.temperature, temperatureUnit(a) ?? '°')
      const humidity = percent(a.humidity)
      return {
        title: label,
        value: temperature ?? plain,
        detail: join([temperature !== null && plain, humidity && `${humidity} humidity`]),
        tone: 'idle',
      }
    }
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
    default: {
      // An image or a button reports the moment it changed, without saying that it is one.
      const moment = a.device_class === 'timestamp' || /^\d{4}-\d\d-\d\dT\d/.test(state)
      const parsed = moment ? null : numeric(state)
      const value =
        moment
          ? (clockText(state, now) ?? plain)
          : parsed !== null
            ? withUnit(trim(parsed), a.unit_of_measurement)
            : withUnit(plain, a.unit_of_measurement)
      // The filter on display names the row, and the state stays the value. The words do not say it was chosen here.
      const filter = entry.photoFilter
      return {
        title: filter ?? label,
        value,
        detail: filter ? join(['Filter on display', message]) : (message ?? ''),
        tone: parsed !== null ? 'idle' : tone,
      }
    }
  }
}
