import { isFrame } from './board-text.ts'
import { isModel, type Model } from './protocol.ts'

// The Board's requests and what their answers mean. The relay answers before the controller acts, so
// every write is followed by readings, and only a reading that shows the change is reported as done.

export type Ask = (body: Model) => Promise<unknown>
export type Setting = number | boolean | string[]

export interface BoardAuto { auto: string; name: string; rev: string; on: boolean; next: number; settings: Record<string, Setting> }
export interface BoardArt { token: string; subject: string; frame?: string }
export interface BoardRead {
  board: { rev: string; source: string; frame?: string; sleeping: boolean; manual: boolean }
  library?: { message: number; art: number }
  art?: BoardArt
  autos: BoardAuto[]
  can: (grant: string) => boolean
}
export interface BoardItem { item: string; name: string; rating: number; frame?: string; live: boolean }
export interface BoardPage { category: string; page: number; pages: number; items: BoardItem[] }

const isToken = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{24}$/.test(value)
const isCount = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) >= 0
const frameOf = (value: unknown) => isFrame(value) ? value : undefined

/** Labels and bounds in the order the settings are shown. A setting not listed here is not shown. */
export const SETTINGS: Record<string, { label: string; min?: number; max?: number; unit?: string }> = {
  time_list: { label: 'Show at' },
  ttl_minutes: { label: 'Time on the board', min: 1, max: 1440, unit: 'min' },
  frequency_min_minutes: { label: 'Shortest wait between', min: 1, max: 1440, unit: 'min' },
  frequency_max_minutes: { label: 'Longest wait between', min: 1, max: 1440, unit: 'min' },
  min_stars: { label: 'Lowest rating', min: 0, max: 5, unit: 'stars' },
  update_interval_minutes: { label: 'Update every', min: 1, max: 60, unit: 'min' },
  time_before_event_hours: { label: 'Start before event', min: 1, max: 720, unit: 'hours' },
  reminder_threshold_minutes: { label: 'Remind before event', min: 1, max: 1440, unit: 'min' },
  rotation_floor_minutes: { label: 'Least time per event', min: 1, max: 60, unit: 'min' },
  cooldown_min_minutes: { label: 'Shortest break', min: 1, max: 1440, unit: 'min' },
  cooldown_max_minutes: { label: 'Longest break', min: 1, max: 1440, unit: 'min' },
  should_expire: { label: 'Leave the board when time ends' },
  force_push: { label: 'Interrupt what is showing' },
  force_push_at_reminder: { label: 'Interrupt for reminders' },
}
const PAIRS = [['frequency_min_minutes', 'frequency_max_minutes'], ['cooldown_min_minutes', 'cooldown_max_minutes']]

function settingsOf(raw: unknown) {
  const settings: Record<string, Setting> = {}
  if (!isModel(raw)) return settings
  for (const [key, { min }] of Object.entries(SETTINGS)) {
    const value = raw[key]
    if (key === 'time_list' ? Array.isArray(value) && value.every(isTime) : min === undefined ? typeof value === 'boolean' : isCount(value)) {
      settings[key] = value as Setting
    }
  }
  return settings
}

export const isTime = (value: unknown): value is string => typeof value === 'string' && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)

/**
 * One request at a time, in order: the gateway refuses a second while one is open, here or on
 * another screen. Only a reading that was refused for that is asked again.
 */
export function serial(ask: Ask, tick = second): Ask {
  let last: Promise<unknown> = Promise.resolve()
  async function patient(body: Model) {
    for (let tries = 4; ; tries -= 1) {
      try {
        return await ask(body)
      } catch (error) {
        if (!tries || failure(error) !== 'busy' || body.op !== 'read' && body.op !== 'library') throw error
        await tick()
      }
    }
  }
  return body => {
    const next = last.then(() => patient(body))
    last = next.catch(() => {})
    return next
  }
}

/** The gateway's reading, or undefined when any part the controls rest on is missing. */
export function readBoard(raw: unknown): BoardRead | undefined {
  if (!isModel(raw) || !isModel(raw.board) || !Array.isArray(raw.autos) || !Array.isArray(raw.grants)) return
  const { rev, source, frame, sleeping, manual } = raw.board
  if (!isToken(rev) || typeof source !== 'string' || typeof sleeping !== 'boolean' || typeof manual !== 'boolean') return
  const autos: BoardAuto[] = []
  for (const row of raw.autos) {
    if (!isModel(row) || typeof row.auto !== 'string' || typeof row.name !== 'string' || !isToken(row.rev) || typeof row.on !== 'boolean') return
    autos.push({ auto: row.auto, name: row.name, rev: row.rev, on: row.on, next: isCount(row.next) ? row.next * 1000 : 0, settings: settingsOf(row.settings) })
  }
  const { library, art } = raw
  const grants = new Set(raw.grants)
  const preview = isModel(art) && isToken(art.token) && typeof art.subject === 'string' ? { token: art.token, subject: art.subject, frame: frameOf(art.frame) } : undefined
  if (art !== null && !preview) grants.delete('art')
  return {
    board: { rev, source, frame: frameOf(frame), sleeping, manual },
    library: isModel(library) && isCount(library.message) && isCount(library.art) ? { message: library.message, art: library.art } : undefined,
    art: preview,
    autos,
    can: grant => grants.has(grant),
  }
}

export function readPage(raw: unknown): BoardPage | undefined {
  if (!isModel(raw) || typeof raw.category !== 'string' || !isCount(raw.page) || !isCount(raw.pages) || !Array.isArray(raw.items)) return
  const items: BoardItem[] = []
  for (const row of raw.items) {
    if (!isModel(row) || !isToken(row.item) || typeof row.name !== 'string' || !isCount(row.rating)) return
    items.push({ item: row.item, name: row.name, rating: row.rating, frame: frameOf(row.frame), live: row.live === true })
  }
  return { category: raw.category, page: raw.page, pages: raw.pages, items }
}

/** Why these edits cannot be saved, or an empty string. */
export function settingsProblem(settings: Record<string, Setting>) {
  for (const [key, value] of Object.entries(settings)) {
    const { label, min, max } = SETTINGS[key] ?? {}
    if (min !== undefined && max !== undefined && !(Number.isInteger(value) && (value as number) >= min && (value as number) <= max)) {
      return `${label} must be ${min} to ${max}`
    }
    if (key === 'time_list' && Array.isArray(value)) {
      if (!value.length) return 'Keep at least one time'
      if (value.length > 12) return 'Keep to 12 times'
      if (!value.every(isTime) || new Set(value).size !== value.length) return 'Each time must be set and different'
    }
  }
  for (const [low, high] of PAIRS) if (Number(settings[low]) > Number(settings[high])) return `${SETTINGS[low].label} is over the longest`
  return ''
}

const same = (a: Setting, b: Setting) => Array.isArray(a) && Array.isArray(b) ? a.toSorted().join() === b.toSorted().join() : a === b

export function settingsChanges(auto: BoardAuto, draft: Record<string, Setting>) {
  return Object.fromEntries(Object.entries(draft).filter(([key, value]) => key in auto.settings && !same(value, auto.settings[key])))
}

// Whether a later reading shows the change. None of these accepts the relay's own answer.
type Seen = (read: BoardRead) => boolean
/** The feed has no frame IDs. An unchanged manual frame cannot prove a repeat send. */
export const showsSent = (before: BoardRead, frame?: string): Seen =>
  ({ board }) => board.manual && board.frame !== undefined && (frame === undefined || board.frame === frame)
    && (!before.board.manual || board.frame !== before.board.frame)
export const showsAuto = (before: BoardRead, auto: string): Seen =>
  ({ board }) => board.source === auto && (before.board.source !== auto || board.frame !== before.board.frame)
export const hasArt = (before: BoardRead): Seen => ({ art }) => !!art && art.token !== before.art?.token
export const artCleared: Seen = read => read.can('art') && !read.art
export const isSet = (auto: string, settings: Record<string, Setting>, on?: boolean): Seen => ({ autos }) => {
  const now = autos.find(row => row.auto === auto)
  return !!now && (on === undefined || now.on === on) && Object.entries(settings).every(([key, value]) => key in now.settings && same(value, now.settings[key]))
}

/** Seconds before each reading that follows a write. */
export const QUICK = [1, 1, 2, 3, 4]
export const SLOW = [2, ...Array<number>(28).fill(3)]
const second = () => new Promise<void>(resolve => setTimeout(resolve, 1000))

export interface Outcome { done: boolean; read?: BoardRead; code?: string }

/**
 * Send one write once, then read until the change shows or the waits run out. A lost answer
 * is never sent again: the readings that follow say whether it happened.
 */
export async function settle(ask: Ask, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, waits: number[], alive: () => boolean,
  tick = second): Promise<Outcome> {
  let code: string | undefined
  try {
    await ask(body)
  } catch (error) {
    code = failure(error)
    // Refused before it was sent: one fresh reading so the screen can be corrected.
    if (code !== 'unconfirmed') return { done: false, code, read: alive() ? await reading(ask) : undefined }
  }
  let read: BoardRead | undefined
  for (const wait of waits) {
    for (let left = wait; left > 0 && alive(); left -= 1) await tick()
    if (!alive()) break
    read = await reading(ask) ?? read
    if (read && await seen(read)) return { done: true, read }
  }
  return { done: false, code: 'unconfirmed', read }
}

export async function reading(ask: Ask) {
  try {
    return readBoard(await ask({ op: 'read' }))
  } catch { /* The last reading stays on screen. */ }
}

const REFUSED = new Set(['rejected', 'unavailable', 'conflict', 'busy'])
/** Anything but a plain refusal may have reached the board. */
export function failure(error: unknown) {
  const { code, message } = (error ?? {}) as { code?: unknown; message?: unknown }
  return [code, message].find((value): value is string => typeof value === 'string' && REFUSED.has(value)) ?? 'unconfirmed'
}

const PLAIN = new Map([
  // A new item names no earlier reading, so its only conflict is with what is already saved.
  ['conflict save', 'That name or design is already in the library.'],
  ['conflict edit', 'That name is taken, or the item changed.'],
  ['conflict', 'This changed since you opened it. Check it and try again.'],
  ['busy', 'The board is handling another request. Try again.'],
  ['rejected', 'The board did not accept that.'],
  ['unavailable', 'The board controller is unavailable.'],
])
export const explain = (code = '', op?: unknown) => PLAIN.get(code + ' ' + op) ?? PLAIN.get(code) ?? 'No change seen yet. Check the board before trying again.'
