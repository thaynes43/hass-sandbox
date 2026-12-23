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
  classLines?: string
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
}

/** Every date the lunch sensor holds for the selected schools. The publisher chooses the target day. */
export interface LunchMenus {
  target: string
  schools: readonly LunchSchool[]
}

/** One row of the Schedule card: today or the next rotation, with the publisher's icon tokens. */
export interface GlanceDay {
  date: string
  day: number | null
  note: string
  icons: readonly string[]
}

export interface RotationClass {
  period: string
  name: string
  icon: string
}

export interface ScheduleCycle {
  status: 'normal' | 'partial'
  days: readonly (readonly RotationClass[])[]
}

export interface ForecastDay {
  date: string
  condition: string
  high: number | null
  low: number | null
  precipitation: number | null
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

export interface Countdown {
  title: string
  text: string
  target: string
  active: boolean
  subtitle?: string
  art?: string
}

export interface Entry {
  /** The gateway selects and names room readings. Neither field supplies a value. */
  glanceLabel?: string
  glanceOrder?: number
  /** Position of a direct card in the Connect subpage. */
  roomOrder?: number
  roomSection?: string
  expectUnlocked?: true
  garageCamera?: true
  movieCategories?: readonly string[]
  movieRows?: readonly { category: string; title: string; year: string; runtime: string; art?: string; details?: Record<string, string> }[]
  countdowns?: readonly Countdown[]
  forecast?: readonly ForecastDay[]
  notices?: readonly Notice[]
  /** True while the publisher reports its Home rotation as paused. Read only beside a valid list. */
  notificationPaused?: boolean
  timerSlot?: 1 | 2 | 3
  /** The name of the filter a playing or paused photo frame has on display. Not the one chosen for later. */
  photoFilter?: string
  photoRevision?: string
  yard?: number
  schoolDays?: readonly SchoolDay[]
  lunchMenus?: LunchMenus
  /** Today and the next rotation, in that order. Only on a Schedule sensor that has a reading. */
  scheduleGlance?: readonly GlanceDay[]
  scheduleCycle?: ScheduleCycle
  /** The Board's display: 132 cells in row order. A cell is a character as written, or a to h for a colour. */
  boardFrame?: string
  /** The controller can report its schedule even while there is no current frame. */
  hasBoardStatus?: true
  key: string
  label: string
  group: string
  kind: string
  /** Null while the entity is missing, unavailable or not loaded yet. */
  state: string | null
  attributes: Readonly<Record<string, AttributeValue>>
  /** The sole typed datetime in Home's Health group. Assigned on the view, outside the parse cache. */
  healthHeartbeat?: true
  /** Validated by the on-demand Health view before any result is shown. */
  healthReport?: unknown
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
  target_temp_low: 'Heat target',
  target_temp_high: 'Cool target',
  current_humidity: 'Current humidity',
  humidity: 'Humidity',
  brightness: 'Brightness',
  percentage: 'Speed',
  percentage_step: 'Speed step',
  current_position: 'Position',
  media_title: 'Title',
  media_artist: 'Artist',
  volume_level: 'Volume',
  message: 'Message',
  start_time: 'Starts',
  end_time: 'Ends',
  remaining: 'Remaining',
  finishes_at: 'Finishes',
  last_changed: 'Last changed',
  duration: 'Duration',
  device_class: 'Type',
  hvac_action: 'Activity',
}

const KEY_PATTERN = /^[a-z][a-z0-9_]{0,39}$/
const MAX_TEXT = 512

function isText(value: unknown, max = MAX_TEXT): value is string {
  return typeof value === 'string' && value.length <= max
}

function isRevision(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{24}$/.test(value)
}

/** Keep the publisher's text even when the image revision is absent or malformed. */
export function rowArt(art: unknown) {
  return isRevision(art) ? { art } : {}
}

// A bad optional detail cannot suppress the original Home reading. Copy
// only approved fields, including when a newer gateway adds fields.
function schoolWeek(value: unknown, group: string): SchoolDay[] | undefined {
  if (group !== 'lunch' && group !== 'schedule') return
  if (!Array.isArray(value) || !value.length || value.length > (group === 'lunch' ? 28 : 7)) return
  const rows: SchoolDay[] = []
  for (const row of value) {
    if (!isModel(row)) return
    const { date, title, text, status } = row
    if (typeof date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(date) || calendarInstant(date) === null) return
    if (!isText(title, 80) || !title.trim() || !isText(text)) return
    if (status !== 'normal' && !(group === 'schedule' && status === 'partial') && !(group === 'lunch' && status === 'stale')) return
    const lines = row.menuLines
    const menuLines = group === 'lunch' && isText(lines) && lines.trim() && !NOT_PLAIN.test(lines.replaceAll('\n', ''))
      ? lines : undefined
    const classes = row.classLines
    const classItems = group === 'schedule' && isText(classes, 4096) ? classes.split('\n') : []
    const classLines = classItems.length <= 33 && classItems.every(line => line.trim() && !NOT_PLAIN.test(line))
      ? classItems.join('\n') : undefined
    rows.push({ date, title, text, status, ...(menuLines ? { menuLines } : {}), ...(classLines ? { classLines } : {}) })
  }
  return rows
}

const isDate = (value: unknown): value is string =>
  typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && !value.startsWith('0000') && calendarInstant(value) !== null
const isLine = (value: unknown, max: number): value is string => isText(value, max) && !!value.trim() && !NOT_PLAIN.test(value)

// Any fault drops the whole optional value. The detail then offers the seven-day rows as before.
function lunchMenus(raw: unknown): LunchMenus | undefined {
  if (!isModel(raw) || !isDate(raw.target) || !Array.isArray(raw.schools) || !raw.schools.length || raw.schools.length > 32) return
  const schools: LunchSchool[] = []
  let total = 0
  for (const school of raw.schools) {
    if (!isModel(school)) return
    const { title, status, days } = school
    if (!isLine(title, 80) || schools.some((other) => other.title === title) || !Array.isArray(days)) return
    if (status !== 'normal' && status !== 'stale' && status !== 'unavailable') return
    if ((total += days.length) > 256) return
    const clean: LunchDay[] = []
    for (const day of days) {
      if (!isModel(day) || !isDate(day.date) || (clean.length && day.date <= clean[clean.length - 1].date)) return
      const { date, notice, options, includes } = day
      if (day.unreadable === true) {
        clean.push({ date, unreadable: true })
        continue
      }
      if (notice !== undefined && !isLine(notice, 1024)) return
      for (const list of [options, includes]) {
        if (list !== undefined && (!Array.isArray(list) || list.length > 64 || !list.every((item) => isLine(item, 1024)))) return
      }
      clean.push({ date, ...(notice ? { notice } : {}),
        ...(options ? { options: [...options as string[]] } : {}), ...(includes ? { includes: [...includes as string[]] } : {}) })
    }
    schools.push({ title, status, days: clean })
  }
  return { target: raw.target, schools }
}

// Not plain text: control and layout characters and lone surrogates.
const NOT_PLAIN = /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}\u202a-\u202e\u2066-\u2069]/u

function scheduleCycle(value: unknown): ScheduleCycle | undefined {
  if (!isModel(value)) return
  const { days, status } = value
  if ((status !== 'normal' && status !== 'partial') || !Array.isArray(days) || days.length !== 6) return
  const columns: RotationClass[][] = []
  for (const day of days) {
    if (!Array.isArray(day) || day.length > 32) return
    const column: RotationClass[] = []
    for (const block of day) {
      if (!isModel(block)) return
      const { name, period, icon } = block
      if (!isText(name, 64) || !name.trim() || NOT_PLAIN.test(name) ||
          !isText(period, 16) || !/^[A-Za-z0-9]+$/.test(period) ||
          !isText(icon, 24) || !/^[a-z]+(-[a-z]+)*$/.test(icon)) return
      column.push({ name, period, icon })
    }
    columns.push(column)
  }
  if (columns.some(day => day.length)) return { status, days: columns }
}

// One or two rows in date order, none of them empty and at least one with a day
// and its icons. Any fault drops the whole list, and the summary text shows as before.
function scheduleGlance(raw: unknown): GlanceDay[] | undefined {
  if (!Array.isArray(raw) || !raw.length || raw.length > 2) return
  const rows: GlanceDay[] = []
  let classes = false
  for (const row of raw) {
    if (!isModel(row)) return
    const { date, day, note, icons } = row
    if (!isText(date, 10) || calendarInstant(date) === null || (rows.length && date <= rows[0].date)) return
    if ((day !== null && !whole(day, 1, 6)) || !isText(note, 80) || NOT_PLAIN.test(note)) return
    // A token is a short lower-case word. Its shape is looked up in the stylesheet, never fetched.
    if (!Array.isArray(icons) || icons.length > 9 || !icons.every((icon) => isText(icon, 24) && /^[a-z]+(-[a-z]+)*$/.test(icon))) return
    if (day === null && !note.trim() && !icons.length) return
    classes ||= day !== null && icons.length > 0
    rows.push({ date, day, note, icons })
  }
  return classes ? rows : undefined
}

const conditions = new Set([
  'clear-night', 'cloudy', 'exceptional', 'fog', 'hail', 'lightning', 'lightning-rainy',
  'partlycloudy', 'pouring', 'rainy', 'snowy', 'snowy-rainy', 'sunny', 'windy', 'windy-variant',
])

/** Weather measurements share the scale supplied by their own source. Never convert or infer it. */
export function temperatureUnit(attributes: Readonly<Record<string, unknown>>): string | null {
  for (const unit of [attributes.temperature_unit, attributes.unit_of_measurement]) {
    if (isText(unit) && /^(?:°[CF]|K)$/.test(unit.trim())) return unit.trim()
  }
  return null
}

function bounded(value: unknown, min: number, max: number): value is number | null {
  return value === null || (typeof value === 'number' && value >= min && value <= max)
}

function dailyForecast(raw: unknown): ForecastDay[] | undefined {
  if (!Array.isArray(raw) || !raw.length || raw.length > 7) return
  const days: ForecastDay[] = []
  let previous = ''
  for (const row of raw) {
    if (!isModel(row)) return
    const { date, condition, high, low, precipitation } = row
    if (!isText(date, 10) || calendarInstant(date) === null || date <= previous) return
    if (condition !== null && (!isText(condition, 24) || !conditions.has(condition))) return
    if (!bounded(high, -1000, 1000) || !bounded(low, -1000, 1000) || !bounded(precipitation, 0, 100)) return
    days.push({ date, condition: condition ?? '', high, low, precipitation })
    previous = date
  }
  return days
}

const whole = (value: unknown, min: number, max: number): value is number =>
  Number.isInteger(value) && (value as number) >= min && (value as number) <= max

/** Only well-formed metadata. A bad value is left out and never costs the notice its text. */
export function noticeMeta(row: Record<string, unknown>): NoticeMeta {
  const { priority, createdAt, expiresAt } = row
  return {
    ...(whole(priority, 0, 100) && { priority }),
    ...(whole(createdAt, 1, 4_102_444_800) && whole(expiresAt, createdAt, 4_102_444_800) && { createdAt, expiresAt }),
  }
}

export const MAX_ROTATION = 32

/** A faulty feed keeps its summary. Never admit part of a list or two active rows. */
function rotation<T extends { active: boolean }>(raw: unknown, read: (row: Model) => T | undefined): T[] | undefined {
  if (!Array.isArray(raw) || !raw.length || raw.length > MAX_ROTATION) return
  const rows: T[] = []
  let current = false
  for (const item of raw) {
    if (!isModel(item)) return
    const row = read(item)
    if (!row || (row.active && current)) return
    current ||= row.active
    rows.push(row)
  }
  return rows
}

function readNotice(row: Model): Notice | undefined {
  const { text, active } = row
  if (isText(text) && text.trim() && typeof active === 'boolean') {
    return { text, active, ...noticeMeta(row), ...rowArt(row.art) }
  }
}

/** Copy only approved countdown fields. The optional subtitle and art may fail independently. */
export function readCountdown(row: Model): Countdown | undefined {
  const { title, text, target, active, subtitle } = row
  if (!isText(title, 80) || !title.trim() || !isText(text, 40) || !text.trim() || typeof active !== 'boolean') return
  if (!isText(target, 16) || (target && (target.length !== 16 || calendarInstant(target) === null))) return
  return { title, text, target, active, ...(isText(subtitle, 120) && subtitle.trim() && { subtitle }), ...rowArt(row.art) }
}

// Not a name to read: control and layout characters, slashes, markup, and dotted words such as hosts and entity IDs.
const NOT_A_NAME = /[\p{Cc}\p{Cs}\p{Zl}\p{Zp}\u202a-\u202e\u2066-\u2069<>/\\]|&#?\w+;|\b[a-z_]\w*\.\w+\b|\b\w+_\w+\b/iu

/** One entry, or null when any field is not exactly as the contract says. */
export function parseEntry(key: string, raw: unknown, groups: ReadonlySet<string>, room = false): Entry | null {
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
  if (group === 'calendar' && kind === 'calendar' && attributes.recurring === true) clean.recurring = true
  if (group === 'weather' && kind === 'weather') {
    const unit = temperatureUnit(attributes)
    delete clean.unit_of_measurement
    if (unit) clean.temperature_unit = unit
    // The generic facts list otherwise repeats malformed measurements as raw text.
    const humidity = numeric(clean.humidity)
    if (humidity === null || humidity < 0 || humidity > 100) delete clean.humidity
    if (numeric(clean.temperature) === null) delete clean.temperature
  }
  // Only a garage cover in a state of its own keeps a last change, and only as one exact UTC second.
  // A real date reads back as it was written, so text a date parser would repair is dropped.
  // Match the gateway range of 2000 through 2099.
  const changed = clean.last_changed
  if (
    group !== 'garage' ||
    kind !== 'cover' ||
    !/^(open(ing)?|clos(ed|ing))$/.test(state ?? '') ||
    typeof changed !== 'string' ||
    !changed.startsWith('20') ||
    new Date(changed).toJSON() !== changed.replace('Z', '.000Z')
  ) {
    delete clean.last_changed
  }
  const entry: Entry = { key, label, group, kind, state, attributes: clean }
  if (!room && group === 'health' && (kind === 'checker' || kind === 'dependency') && isModel(raw.healthReport)) {
    entry.healthReport = raw.healthReport
  }
  const { roomOrder, roomSection } = raw
  if (room && whole(roomOrder, 1, 128) &&
      typeof roomSection === 'string' && /^[A-Za-z0-9 &,'()-]{0,48}$/.test(roomSection)) {
    entry.roomSection = roomSection
    entry.roomOrder = roomOrder
  }
  const { glanceLabel, glanceOrder } = raw
  if (room && isText(glanceLabel, 26) && /^[A-Za-z0-9][A-Za-z0-9 ()-]*$/.test(glanceLabel) &&
      whole(glanceOrder, 1, 12)) {
    entry.glanceLabel = glanceLabel
    entry.glanceOrder = glanceOrder
  }
  if (!room && group === 'cameras' && kind === 'camera' && raw.garageCamera === true) entry.garageCamera = true
  if (group === 'locks' && kind === 'lock' && raw.expectUnlocked === true) entry.expectUnlocked = true
  if (group === 'lights' && kind === 'light' && whole(raw.yard, 1, 19)) entry.yard = raw.yard
  if (state === null && raw.unknown === true && (entry.glanceLabel || kind === 'media_player' || (kind === 'scene' && group === 'scenes') || ['climate', 'garage', 'locks'].includes(group))) {
    const device = clean.device_class
    const contact = kind === 'binary_sensor' && ACCESS_SENSORS.has(device)
    return { ...entry, state: 'unknown', attributes: contact ? { device_class: device } : {} }
  }
  const days = kind === 'sensor' ? schoolWeek(raw.schoolDays, group) : undefined
  if (days) entry.schoolDays = days
  if (kind === 'sensor' && group === 'lunch') {
    const menus = lunchMenus(raw.lunchMenus)
    if (menus) entry.lunchMenus = menus
  }
  if (group === 'schedule' && kind === 'sensor' && !/^un(available|known)$/.test(state ?? '')) {
    const cycle = scheduleCycle(raw.scheduleCycle)
    if (cycle) entry.scheduleCycle = cycle
    const glance = state === null ? undefined : scheduleGlance(raw.scheduleGlance)
    if (glance) entry.scheduleGlance = glance
  }
  if (group === 'weather' && kind === 'weather' && state !== null) {
    const forecast = dailyForecast(raw.forecast)
    if (forecast) entry.forecast = forecast
  }
  if (group === 'movies' && kind === 'sensor' && (state === 'ok' || state === 'partial')) {
    const rows = raw.movieRows
    if (Array.isArray(rows) && rows.length <= 80) {
      const reported = raw.movieCategories
      if (Array.isArray(reported) && reported.length <= 4) {
        entry.movieCategories = reported.filter((x: unknown) => isText(x, 12))
      }
      entry.movieRows = rows.flatMap((row: unknown) => {
        if (!isModel(row)) return []
        const { category, title, year, runtime } = row
        if (!isText(category) || !['in_theaters', 'plex_movies', 'plex_shows', 'coming_soon'].includes(category)) return []
        if (!isText(title, 80) || !title.trim() || !isText(year, 4) || (year && !/^[1-9][0-9]{3}$/.test(year))) return []
        if (!isText(runtime, 4) || (runtime && (!/^[1-9][0-9]*$/.test(runtime) || Number(runtime) > 1440))) return []
        const facts = isModel(row.details) ? Object.entries(row.details).filter((fact): fact is [string, string] =>
          /^[a-z]{4,13}$/.test(fact[0]) && isText(fact[1], 160) && !!fact[1].trim()) : []
        return [{ category, title, year, runtime, ...rowArt(row.art), ...(facts.length && { details: Object.fromEntries(facts) }) }]
      })
    }
  }
  if (group === 'countdown' && kind === 'sensor' && state !== null) {
    const countdowns = rotation(raw.countdowns, readCountdown)
    if (countdowns) entry.countdowns = countdowns
  }
  if (group === 'notifications' && kind === 'sensor' && state !== null) {
    const notices = rotation(raw.notices, readNotice)
    if (notices) {
      entry.notices = notices
      if (raw.notificationPaused === true) entry.notificationPaused = true
    }
  }
  // Only the publisher's normalized run times and count, never its settings.
  if (group === 'photos' && kind === 'sensor' && ['idle', 'fetching', 'error'].includes(state ?? '')) {
    for (const [field, name] of [['lastFetch', 'Last fetch'], ['nextFetch', 'Next fetch']]) {
      const stamp = raw[field]
      if (!isText(stamp, 20) || new Date(stamp).toJSON() !== stamp.replace('Z', '.000Z')) continue
      clean[name] = stamp
      if (field === 'lastFetch' && whole(raw.lastFetchCount, 0, 100000)) {
        clean['Photos fetched'] = raw.lastFetchCount
      }
    }
  }
  if (group === 'photos' && kind === 'sensor' && (state === 'playing' || state === 'paused')) {
    // A bad or missing name leaves the reading as it was. The name is kept as sent.
    const revision = raw.photoRevision
    if (isRevision(revision)) entry.photoRevision = revision
    const name = raw.photoFilter
    if (isText(name, 80) && /[\p{L}\p{N}\p{P}\p{S}]/u.test(name) && !NOT_A_NAME.test(name)) entry.photoFilter = name
  }
  if (group === 'board' && kind === 'sensor' && state === 'ok') {
    // Exactly 132 cells from the Board's own alphabet. The detail validates status separately.
    const frame = raw.boardFrame
    if (typeof frame === 'string' && /^[ A-Z0-9!@#$()+&=;:'"%,./?a-h-]{132}$/.test(frame)) entry.boardFrame = frame
    if (isModel(raw.boardStatus)) entry.hasBoardStatus = true
  }
  if (group === 'timers' && (kind === 'timer' || kind === 'input_boolean')) {
    const slot = raw.timerSlot
    if (slot === 1 || slot === 2 || slot === 3) entry.timerSlot = slot
  }
  return entry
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

const HOME_SET = new Set(HOME_GROUP_IDS)
const ROOM_SET = new Set(ROOM_GROUPS.map(([id]) => id))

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

function orderCalendar(entries: readonly Entry[]): Entry[] {
  // An active source without a start is still happening now. Within each
  // tier sort by start, retaining key order for ties and missing times.
  return entries.map((entry) => {
    const known = entry.kind === 'calendar' && (entry.state === 'on' || entry.state === 'off')
    const start = known ? calendarInstant(entry.attributes.start_time) : null
    const tier = known && entry.state === 'on' ? 0 : start !== null ? 1 : 2
    return { entry, tier, at: start ?? Number.MAX_SAFE_INTEGER }
  }).sort((a, b) => a.tier - b.tier || a.at - b.at).map(({ entry }) => entry)
}

/**
 * Reads a view's model into entries in key order. The calendar group puts
 * current and dated readings first. A sole Health datetime is the heartbeat.
 * Home accepts only Home groups and a room only room groups.
 */
export function readView(viewId: string | null, model: Model | null, cache: EntryCache = new WeakMap()): ViewData {
  if (viewId === null || model === null) return { ...EMPTY_VIEW, viewId }
  const groups = viewId === 'home' ? HOME_SET : ROOM_SET
  const room = viewId.startsWith('rooms/')
  const entries: Entry[] = []
  const byGroup: Record<string, Entry[]> = {}
  let skipped = 0
  let ringingSlots: number[] | undefined
  for (const key of Object.keys(model).sort()) {
    const raw = model[key]
    if (room && key === 'ringingSlots' && Array.isArray(raw) && raw.length <= 3 &&
        raw.every(slot => slot === 1 || slot === 2 || slot === 3) && new Set(raw).size === raw.length) {
      ringingSlots = raw
      continue
    }
    // A value object belongs to one key of one model, so its parse can be kept.
    let entry = isModel(raw) ? cache.get(raw) : undefined
    if (entry === undefined) {
      entry = parseEntry(key, raw, groups, room)
      if (isModel(raw)) cache.set(raw, entry)
    }
    if (entry === null) {
      skipped += 1
      continue
    }
    entries.push(entry)
    ;(byGroup[entry.group] ??= []).push(entry)
  }
  if (byGroup.calendar) byGroup.calendar = orderCalendar(byGroup.calendar)
  const health = byGroup.health
  if (health) {
    const dates = health.filter(({ kind }) => kind === 'input_datetime')
    if (dates.length === 1) {
      const date = dates[0]
      const heartbeat: Entry = { ...date, healthHeartbeat: true }
      health[health.indexOf(date)] = heartbeat
      entries[entries.indexOf(date)] = heartbeat
    }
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

function words(text: string): string {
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

function withUnit(value: string, unit: AttributeValue | undefined): string {
  if (typeof unit !== 'string' || unit === '') return value
  return /^[°%]/.test(unit) ? `${value}${unit}` : `${value} ${unit}`
}

function degrees(value: AttributeValue | undefined, unit = '°'): string | null {
  const parsed = numeric(value)
  return parsed === null ? null : withUnit(trim(parsed), unit)
}

/** An illuminated bulb must never be presented as off due to rounding. */
export function brightnessPercent(raw: number): number {
  return raw > 0 ? Math.max(1, Math.round(raw * 100 / 255)) : 0
}

function brightnessText(raw: AttributeValue | undefined): string | null {
  const parsed = numeric(raw)
  return parsed === null || parsed < 0 || parsed > 255 ? null : `${brightnessPercent(parsed)}%`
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

function calendarClockText(value: AttributeValue | undefined, now: number): string | null {
  if (typeof value !== 'string' || value.trim() === '') return null
  const at = calendarInstant(value)
  return at === null || value.length === 10 ? value : formatClock(at, now)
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

function heartbeatAge(state: string, now: number): number | 'stale' | null {
  if (state.length !== 19 || !HEARTBEAT_DATE_TIME.test(state)) return null
  // Like the legacy card, read HA's wall time in the display's local time zone.
  const at = new Date(state.replace(' ', 'T'))
  const age = now - at.getTime()
  if (!Number.isFinite(age) || age < -HEARTBEAT_SKEW_MS) return null
  // Date may roll impossible dates or local times forward. Accept only the reported fields.
  const reported = state.split(/[- :]/).map(Number)
  const local = [at.getFullYear(), at.getMonth() + 1, at.getDate(), at.getHours(), at.getMinutes(), at.getSeconds()]
  if (!local.every((part, index) => part === reported[index])) return null

  // Date chooses the earlier instant when a wall time repeats. Check whether
  // the following offset also maps to this time, including half-hour changes.
  const nextDay = new Date(at.getTime() + 86_400_000)
  const shift = nextDay.getTimezoneOffset() - at.getTimezoneOffset()
  if (shift > 0) {
    const later = new Date(at.getTime() + shift * 60_000)
    const laterAge = now - later.getTime()
    if (later.getTimezoneOffset() === nextDay.getTimezoneOffset() && laterAge >= -HEARTBEAT_SKEW_MS) {
      // Both times are plausible. Only call it stale when both are overdue.
      return laterAge > HEARTBEAT_STALE_MS ? 'stale' : null
    }
  }
  return age
}

/** Don't keep a green checker board after the source or its heartbeat goes away.
 * Preserve the heartbeat itself and independent Health sensors.
 */
export function healthReadings(entries: readonly Entry[], now: number, offline: boolean): readonly Entry[] {
  if (!entries.some(({ kind }) => kind === 'appdaemon' || kind === 'checker' || kind === 'dependency')) return entries
  const beat = entries.find((entry) => entry.healthHeartbeat)
  return !offline && beat && describe(beat, now).tone === 'idle'
    ? entries
    : entries.map((row) => ['checker', 'dependency', 'appdaemon'].includes(row.kind) ? { ...row, state: null, healthReport: undefined } : row)
}

function describeHeartbeat(label: string, state: string, now: number): Reading {
  const age = heartbeatAge(state, now)
  if (age === null) return { title: label, value: 'Unknown', detail: '', tone: 'na' }
  if (age === 'stale') return { title: label, value: 'Stale', detail: `Last reported ${state}`, tone: 'on' }
  // Independent clocks may differ slightly. Avoid inventing an exact elapsed time.
  if (age < 0) return { title: label, value: 'Within 5s', detail: `Last reported ${state}`, tone: 'idle' }
  const seconds = Math.floor(age / 1000)
  const elapsed =
    seconds < 60
      ? `${seconds}s`
      : seconds < 3600
        ? `${Math.floor(seconds / 60)}m`
        : seconds < 86_400
          ? `${Math.floor(seconds / 3600)}h`
          : `${Math.floor(seconds / 86_400)}d`
  const stale = age > HEARTBEAT_STALE_MS
  return {
    title: label,
    value: stale ? `Stale · ${elapsed}` : `${elapsed} ago`,
    detail: `Last reported ${state}`,
    tone: stale ? 'on' : 'idle',
  }
}

export type AccessStatus = 'jammed' | 'unlocked' | 'open' | 'moving' | 'unavailable' | 'unknown' | 'locked' | 'closed'

type AccessStates = ReadonlyMap<string, AccessStatus>
const stateTable = (states: Record<string, AccessStatus>): AccessStates => new Map(Object.entries(states))
const LOCK_STATES = stateTable({ locked: 'locked', unlocked: 'unlocked', jammed: 'jammed', open: 'open', locking: 'moving', unlocking: 'moving', opening: 'moving' })
const COVER_STATES = stateTable({ open: 'open', closed: 'closed', opening: 'moving', closing: 'moving' })
const OPENING_STATES = stateTable({ on: 'open', off: 'closed' })
const LATCH_STATES = stateTable({ on: 'unlocked', off: 'locked' })
const ACCESS_ENTITIES: ReadonlyMap<unknown, readonly [string, AccessStates]> = new Map([
  ['lock', ['Lock', LOCK_STATES]],
  ['cover', ['Cover', COVER_STATES]],
])
const ACCESS_SENSORS: ReadonlyMap<unknown, readonly [string, AccessStates]> = new Map([
  ['door', ['Door sensor', OPENING_STATES]],
  ['garage_door', ['Garage door sensor', OPENING_STATES]],
  ['window', ['Window sensor', OPENING_STATES]],
  ['opening', ['Opening sensor', OPENING_STATES]],
  ['lock', ['Lock sensor', LATCH_STATES]],
])

/** The state comes from exact values for this kind and device class. */
export function accessState({ kind, state, attributes }: Entry): { label: string; status: AccessStatus } | null {
  const type = kind === 'binary_sensor' ? ACCESS_SENSORS.get(attributes.device_class) : ACCESS_ENTITIES.get(kind)
  if (!type) return null
  return {
    label: kind === 'cover' && attributes.device_class === 'garage' ? 'Garage door' : type[0],
    status: state === null || state === 'unavailable' ? 'unavailable' : (type[1].get(state) ?? 'unknown'),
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
  const access = accessState(entry)
  const unknown = state === 'unknown' || access?.status === 'unknown'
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
      value: kind === 'binary_sensor' ? words(status) : plain,
      detail: kind === 'cover' ? (percent(a.current_position) ?? '') : kind === 'lock' ? (message ?? '') : '',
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
    case 'calendar': {
      if (message && a.start_time === undefined && state === 'off') {
        return { title: label, value: message, detail: '', tone: 'idle' }
      }
      const start = calendarClockText(a.start_time, now)
      const end = calendarClockText(a.end_time, now)
      return {
        title: message ?? label,
        value: start ?? (state === 'on' ? 'Now' : 'No start reported'),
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

type Gauge = 'illuminance' | 'temperature' | 'humidity' | 'carbon_dioxide' | 'volatile_organic_compounds_parts' | 'volatile_organic_compounds'

/** A selected reading or an aggregate in the room header. */
export interface GlanceItem {
  id: Gauge | 'lights' | 'covers' | 'media' | `fact-${string}`
  text: string
  tone: Tone
}

const GLANCE_TEXT = 32
const GLANCE_UNIT = 12
/** Media states that say outright the player is not playing. Any other state but playing is unknown. */
const NOT_PLAYING = new Set(['off', 'idle', 'paused', 'standby', 'on', 'buffering'])

/** Text on one line and no longer than the header can carry, ending in an ellipsis when cut. */
function brief(value: AttributeValue | undefined, max = GLANCE_TEXT): string {
  if (typeof value !== 'string') return ''
  const text = value.replace(/[\p{Cc}\s]+/gu, ' ').trim()
  const chars = Array.from(text)
  return chars.length > max ? `${chars.slice(0, max - 1).join('').trimEnd()}…` : text
}

type Span = readonly [unit: string, low: number, high: number]
const NO_SPAN: Span = ['', 0, Infinity]
/**
 * The sensor device classes the header sums up, in order, each with its word
 * and the units it is read in with the span a reading must fall in. A class
 * with no units listed is read in any unit, from zero up.
 */
const GAUGES: readonly (readonly [id: Gauge, word: string, spans?: readonly Span[]])[] = [
  ['illuminance', 'Illuminance'],
  ['temperature', 'Temp', [['°F', -76, 212], ['°C', -60, 100]]],
  ['humidity', 'Humidity', [['%', 0, 100]]],
  ['carbon_dioxide', 'CO₂', [['ppm', 0, 1_000_000]]],
  ['volatile_organic_compounds_parts', 'VOC', [['ppb', 0, 1_000_000_000], ['ppm', 0, 1_000_000]]],
  ['volatile_organic_compounds', 'VOC', [['µg/m³', 0, Infinity], ['mg/m³', 0, Infinity], ['ppb', 0, 1_000_000_000]]],
]

function unknownPart(count: number): string | false {
  return count > 0 && `${count} unknown`
}

function range(values: readonly number[]): string {
  const low = trim(Math.min(...values))
  const high = trim(Math.max(...values))
  return low === high ? low : `${low}–${high}`
}

function measurement(state: string | null, span?: Span): number | null {
  const value = numeric(state ?? undefined)
  return value !== null && span && (value < span[1] || value > span[2]) ? null : value
}

/** Use the bank's words for states. A named meter still needs a real reading.
 * A unitless reading keeps its number without guessing a scale from its label. */
function roomFact(entry: Entry): GlanceItem {
  const { kind, state, attributes } = entry
  let { value, tone } = describe(entry, 0)
  if (tone !== 'na' && kind === 'sensor') {
    const gauge = GAUGES.find(([id]) => id === attributes.device_class)
    const unit = brief(attributes.unit_of_measurement)
    const span = gauge?.[2] ? gauge[2].find(([name]) => name === unit) : gauge && NO_SPAN
    if ((gauge || unit) && measurement(state, span) === null) {
      value = 'Unknown'
      tone = 'na'
    }
  }
  return { id: `fact-${entry.key}`, text: `${entry.glanceLabel ?? brief(entry.label, 26)} ${brief(value) || 'Unknown'}`, tone }
}

/** Keep whole facts in gateway order. The shell carries the stale warning. */
export function roomGlance(entries: readonly Entry[]): GlanceItem[] {
  const selected = entries.filter(e => e.glanceOrder && e.glanceLabel)
  if (selected.length) {
    selected.sort((a, b) => Number(a.glanceOrder) - Number(b.glanceOrder))
    return selected.slice(0, 12).map(roomFact)
  }

  // Keep the names of individual covers beside a lock or garage door, even
  // when a missing reading strips a cover's device class.
  const nameCovers = entries.some(e =>
    (e.kind === 'lock' && e.group === 'doors') || (e.kind === 'cover' && e.attributes.device_class === 'garage')
  )
  const items = entries.filter(e =>
    (e.kind === 'lock' && e.group === 'doors') ||
    (e.kind === 'binary_sensor' && accessState(e)) ||
    (e.kind === 'cover' && nameCovers)
  ).map(roomFact)
  const plural = (count: number, noun: string): string => (count === 1 ? noun : `${noun}s`)

  const lights = entries.filter((entry) => entry.kind === 'light')
  if (lights.length > 0) {
    const on = lights.filter((entry) => entry.state === 'on').length
    const unknown = lights.length - on - lights.filter((entry) => entry.state === 'off').length
    const noun = plural(lights.length, 'light')
    items.push({
      id: 'lights',
      text: unknown === lights.length ? `${unknown} ${noun} unknown` : [`${on} of ${lights.length} ${noun} on`, unknownPart(unknown)].filter(Boolean).join(', '),
      tone: on > 0 ? 'on' : unknown > 0 ? 'na' : 'idle',
    })
  }

  for (const [id, word, spans] of GAUGES) {
    const values: number[] = []
    const units = new Set<string>()
    let unknown = 0
    for (const { kind, state, attributes } of entries) {
      if (kind !== 'sensor' || attributes.device_class !== id) continue
      const unit = typeof attributes.unit_of_measurement === 'string' ? attributes.unit_of_measurement.trim() : ''
      const span = spans ? spans.find((known) => known[0] === unit) : NO_SPAN
      if (!span) continue
      const value = measurement(state, span)
      if (value === null) {
        unknown++
        continue
      }
      units.add(unit)
      values.push(value)
    }
    if (values.length + unknown === 0) continue
    // Readings in different units are counted, not put on one scale.
    const reading = values.length === 0 ? 'unknown' : units.size > 1 ? `${values.length} readings` : withUnit(range(values), brief([...units][0], GLANCE_UNIT))
    items.push({
      id,
      text: [`${word} ${reading}`, values.length > 0 && unknownPart(unknown)].filter(Boolean).join(', '),
      tone: values.length === 0 ? 'na' : 'idle',
    })
  }

  const covers = nameCovers ? [] : entries.filter((entry) => entry.kind === 'cover')
  if (covers.length > 0) {
    const open = covers.filter((entry) => entry.state === 'open')
    const moving = covers.filter((entry) => entry.state === 'opening' || entry.state === 'closing').length
    const unknown = covers.length - open.length - moving - covers.filter((entry) => entry.state === 'closed').length
    const noun = plural(covers.length, 'cover')
    // A position is given only when every open cover sent one between 0 and 100.
    const positions = open.map((entry) => numeric(entry.attributes.current_position)).filter((at): at is number => at !== null && at >= 0 && at <= 100)
    const at = open.length > 0 && positions.length === open.length ? ` at ${range(positions.map(Math.round))}%` : ''
    items.push({
      id: 'covers',
      text:
        unknown === covers.length
          ? `${unknown} ${noun} unknown`
          : [`${open.length} of ${covers.length} ${noun} open${at}`, moving > 0 && `${moving} moving`, unknownPart(unknown)].filter(Boolean).join(', '),
      tone: open.length + moving > 0 ? 'on' : unknown > 0 ? 'na' : 'idle',
    })
  }

  const players = entries.filter((entry) => entry.kind === 'media_player')
  const playing = players.filter((entry) => entry.state === 'playing')
  const silent = players.filter((entry) => entry.state !== null && NOT_PLAYING.has(entry.state)).length
  const unheard = players.length - playing.length - silent
  // A room where every player says it is not playing has no media part: the header makes no claim of silence.
  if (playing.length > 0 || unheard > 0) {
    const title = playing.length === 1 ? brief(playing[0].attributes.media_title) : ''
    const label = playing.length === 1 ? brief(playing[0].label) : ''
    const what =
      playing.length === 0
        ? null
        : playing.length > 1
          ? `${playing.length} playing`
          : title !== ''
            ? `Playing ${title}`
            : label !== ''
              ? `Playing on ${label}`
              : 'Playing'
    items.push({
      id: 'media',
      text: what === null ? `Media ${unheard} unknown` : [what, unknownPart(unheard)].filter(Boolean).join(', '),
      tone: playing.length > 0 ? 'on' : 'na',
    })
  }
  return compact(items)
}

function compact(items: GlanceItem[]): GlanceItem[] {
  let remaining = 180
  for (const [index, item] of items.entries()) {
    if (item.text.length > remaining) return items.slice(0, index)
    remaining -= item.text.length + 3
  }
  return items
}

/** Every attribute the gateway sent for the entry, named and formatted for reading. */
export function attributeRows(entry: Entry, now: number): [name: string, value: string][] {
  const rows: [string, string][] = []
  for (const [name, value] of Object.entries(entry.attributes)) {
    if (entry.kind === 'weather') {
      if (name === 'temperature_unit' || name === 'unit_of_measurement') continue
      if (name === 'temperature') {
        const temperature = degrees(value, temperatureUnit(entry.attributes) ?? '°')
        if (temperature !== null) rows.push([ATTRIBUTE_LABELS[name], temperature])
        continue
      }
    }
    let text: string | null
    if (typeof value === 'boolean') text = value ? 'Yes' : 'No'
    else if (name === 'brightness') text = brightnessText(value)
    else if (name === 'volume_level') text = percent(value, 100)
    else if (name === 'percentage' || name === 'current_position' || name.endsWith('humidity')) text = percent(value)
    else if (name.endsWith('temperature') || name === 'target_temp_low' || name === 'target_temp_high') text = degrees(value)
    else if (name === 'start_time' || name === 'end_time') {
      text = entry.kind === 'calendar' ? calendarClockText(value, now) : clockText(value, now)
    } else if (name === 'finishes_at' || name === 'last_changed' || name.endsWith(' fetch')) text = clockText(value, now)
    else if (name === 'device_class' || name === 'hvac_action') text = words(String(value))
    else text = typeof value === 'number' ? trim(value) : value
    rows.push([ATTRIBUTE_LABELS[name] ?? words(name), text ?? String(value)])
  }
  return rows
}
