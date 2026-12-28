import type { Model } from './protocol.ts'

// The Board's requests and what their answers mean. The relay answers before the controller acts, so
// every write is followed by readings, and only a reading that shows the change is reported as done.

export type Ask = (body: Model) => Promise<unknown>
export type Setting = number | boolean | string | string[]

/** A setting as the gateway labels and bounds it. `longest` names the setting this one may not pass. */
export interface BoardField { key: string; label: string; min?: number; max?: number; unit?: string; longest?: string }
/** `next` is in seconds. `show` is on its key, if it can be shown now, and `off` is asked before it is turned off. */
export interface BoardAuto { auto: string; name: string; about: string; show: string; off: string; frame?: string | null; rev: string; on: boolean; next: number | null; settings: Record<string, Setting>; fields: BoardField[] }
export interface BoardRead {
  /** `warn` says why a send will not behave as expected. `waits` is there while the frame does not hang on the board yet, and says why.
   * `done` is what can be said of a send that was taken: not every controller tells whether it hangs there. */
  board: { rev: string; source: string; frame: string | null; sleeping: boolean; manual: boolean; warn?: string; waits?: string; done: string }
  library: { message: number; art: number } | null
  creators: string[]
  /** The AI desk by kind, or `off`: the sentence that says why there is none. */
  ai: { picture?: BoardDesk; message?: BoardDesk; off?: string }
  autos: BoardAuto[]
  /** The key for a message that stays after its time, and for one that waits until the present one has had its own. */
  stay: string
  after?: string
  can: (grant: string) => boolean
}
export type AiKind = 'picture' | 'message'
/** `kept` are the saved ideas, and whether AI also uses each one by itself. `when` says what that means: before, and when it comes. `out` is there when no more can be asked for today. */
export interface BoardDesk { asked: (BoardMade & { id: string; busy: boolean })[]; kept: Record<string, boolean>; when?: string[]; out?: string }
/** What AI made: cells to look at, or `why` there are none. After an `over` the same idea ends the same way. `fault` is why another one did not come, beside the one that stays. */
export interface BoardMade { frame?: string; words?: BoardWords; from?: string; why?: string; head?: string; fault?: string; over?: boolean }
/** The ready drawings, the ready words and the ideas for AI. The outlines and small pictures come drawn. */
export interface BoardIdeas {
  pictures: [name: string, frame: string, image: string][]
  words: [name: string, text: string, border: string, path: string][]
  ideas: Record<AiKind, [idea: string, path: string][]>
}
export type BoardKind = 'message' | 'art'
/** `note` is its creator, age and rating in words. */
export interface BoardItem { item: string; name: string; by: string; rating: number; note: string; frame: string | null; words: BoardWords | null; live: BoardLive | null }
/** What a saved item says and the color around it. An item without it opens in the drawing editor. */
export interface BoardWords { text: string; border: string }
type Values = [name: string, value: string][]
/** The live values of a saved message. `note` says what the board does with them. The item's frame shows them as they are now. */
export interface BoardLive { every: number | null; values: Values; note: string }
/** A step of the picker: the keys to choose from, or the text on both sides of the cursor with the reading in it. */
export type BoardPick = { rows: [key: string, name: string, value: string][] } | { rows?: undefined; before: string; after: string; values: Values }
/** `filters` are the choices for the next page, by the name each has in the request. */
export interface BoardPage {
  page: number; pages: number; items: BoardItem[]
  filters: { key: string; label: string; value: string; options: [value: string, text: string][] }[]
}

export const isTime = (value: unknown): value is string => typeof value === 'string' && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)

/**
 * Changes go one at a time, in order: the gateway refuses a second while one is open, here or on another screen. Readings
 * have a line of their own, so what somebody taps never waits for one that is slow or was refused: the popup may be closed
 * before its turn comes. In that line the order holds as well. What began before a change is answered before the first
 * reading after it. Only a reading that was refused is asked again.
 */
export function serial(ask: Ask, tick = second): Ask {
  const lines: Promise<unknown>[] = [Promise.resolve(), Promise.resolve()]
  async function patient(body: Model) {
    for (let tries = 4; ; tries -= 1) {
      try {
        return await ask(body)
      } catch (error) {
        if (!tries || failure(error) !== 'busy' || !/^(?:read|library)/.test(body.op as string)) throw error
        await tick()
      }
    }
  }
  return body => {
    const line = +/^(?:read|library|ideas|saved)/.test(body.op as string)
    const next = lines[line].then(() => patient(body))
    lines[line] = next.catch(() => {})
    return next
  }
}

/** The gateway's reading. It has checked every part. */
export const readBoard = (raw: unknown) => ({
  // Only a gateway from before this page has no word about AI.
  ai: { off: 'AI ideas come with the next update.' }, ...raw as object, can: (grant: string) => (raw as { grants: string[] }).grants.includes(grant),
} as BoardRead)

/** Why these edits cannot be saved, or an empty string. */
export function settingsProblem(fields: readonly BoardField[], settings: Record<string, Setting>) {
  for (const { key, label, min, max } of fields) {
    const value = settings[key]
    if (min !== undefined && max !== undefined && !(Number.isInteger(value) && (value as number) >= min && (value as number) <= max)) {
      return `${label} must be ${min} to ${max}`
    }
    const times = typeof value === 'string' ? [value] : value
    if (Array.isArray(times)) {
      if (!times.length) return 'Keep at least one time'
      if (times.length > 12) return 'Keep to 12 times'
      if (!times.every(isTime) || new Set(times).size !== times.length) return 'Each time must be set and different'
    }
  }
  for (const { key, label, longest } of fields) if (longest && Number(settings[key]) > Number(settings[longest])) return `${label} is over the longest`
  return ''
}

const same = (a: Setting, b: Setting) => Array.isArray(a) && Array.isArray(b) ? a.toSorted().join() === b.toSorted().join() : a === b

export function settingsChanges(auto: BoardAuto, draft: Record<string, Setting>) {
  return Object.fromEntries(Object.entries(draft).filter(([key, value]) => key in auto.settings && !same(value, auto.settings[key])))
}

// Whether a later reading shows the change. None of these accepts the relay's own answer.
export type Seen = (read: BoardRead) => boolean
/** The board does not take what the controller has chosen. While it sleeps nothing is wrong with that. */
export const stuck = ({ board }: BoardRead) => !!board.waits && !board.sleeping
/** After another message by hand only a new revision is proof: a live one gets new cells and stays the same message. */
export const showsSent = ({ board: before }: BoardRead, frame?: string): Seen =>
  ({ board }) => board.manual && !!board.frame && (frame === undefined || board.frame === frame)
    && (!before.manual || board.rev !== before.rev && board.sleeping === before.sleeping)
export const showsAuto = (before: BoardRead, auto: string): Seen =>
  ({ board }) => board.source === auto && (before.board.source !== auto || board.frame !== before.board.frame)
/** A saved idea and whether it also runs by itself. The app does not look at capitals either. */
export const keptIdea = ({ ai }: BoardRead, kind: AiKind, idea: string) =>
  Object.entries(ai[kind]?.kept ?? {}).find(([text]) => text.toLowerCase() === idea.toLowerCase())
export const isSet = (auto: string, settings: Record<string, Setting>, on?: boolean): Seen => ({ autos }) => {
  const now = autos.find(row => row.auto === auto)
  return !!now && (on === undefined || now.on === on) && Object.entries(settings).every(([key, value]) => key in now.settings && same(value, now.settings[key]))
}

/** Whether the library has exactly this item. A write there is done when it has, or no longer has. `more` is what the write said of live values. */
export const inLibrary = (ask: Ask, { name, by, rating }: Pick<BoardItem, 'name' | 'by' | 'rating'>, category: BoardKind, frame: string | null = null, there = true, more?: Model) =>
  () => ask({ op: 'saved', name, creator: by, rating, category, frame, ...more }).then(answer => (answer as { saved: boolean }).saved === there, () => false)

/** Seconds before each reading that follows a write. */
export const QUICK = [1, 1, 2, 3, 4]
/** The same for AI. What was left of an earlier answer is there at once. The app gives up after 70 seconds and the controller after 80. */
export const SLOW = [1, 1, ...Array<number>(28).fill(3)]
const second = () => new Promise<void>(resolve => setTimeout(resolve, 1000))

/** What the board itself answered. Without words there was nothing to say but that it is done. */
export interface Answer { said: string; no?: boolean }
export interface Outcome { done: boolean; read?: BoardRead; code?: string; said?: string }

/**
 * Send one write once, then read until the change shows or the waits run out. A lost answer
 * is never sent again: the readings that follow say whether it happened. The program that keeps the board answers
 * when it has done it, or why not.
 */
export async function settle(ask: Ask, body: Model, seen: (read: BoardRead) => boolean | Promise<boolean>, waits: number[], alive: () => boolean,
  tick = second): Promise<Outcome> {
  let code: string | undefined
  try {
    const { said, no } = await ask(body) as Partial<Answer>
    if (said !== undefined) return { done: !no, said, read: await reading(ask) }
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

/**
 * What became of request `id` to AI. Its state is in every reading, so this only reads, and whoever comes back goes on
 * with it. A request that never appears was lost on its way.
 */
export async function answered(ask: Ask, kind: AiKind, id: string, look: (read: BoardRead) => void, alive: () => boolean,
  tick = second): Promise<BoardMade> {
  for (let at = 0; at < SLOW.length; at += 1) {
    for (let left = SLOW[at]; left > 0 && alive(); left -= 1) await tick()
    if (!alive()) break
    const read = await reading(ask)
    if (read) {
      look(read)
      const made = read.ai[kind]?.asked.find(row => row.id === id)
      if (made ? !made.busy : at > 4) return made ?? LOST
    // While the link is away nobody knows, and what is finished meanwhile is there when it is back.
    } else if (at > 9) at -= 1
  }
  return LOST
}
const LOST = { why: 'AI did not answer. Try again.' }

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
  ['conflict keep', 'There is no room for another idea.'],
  ['conflict', 'This changed since you opened it. Check it and try again.'],
  ['busy', 'Busy. Try again.'],
  ['rejected', 'The board did not accept that.'],
  ['unavailable make', 'AI is not there right now. Try again later.'],
  ['unavailable live', 'The board or a live value is not reporting. Try again later, or take the value out.'],
  // It is certain that it never went out.
  ['unavailable', 'Not sent. Try again.'],
])
export const explain = (code = '', op?: unknown, live?: unknown) => PLAIN.get(code + ' ' + op) ?? PLAIN.get(code + (live ? ' live' : '')) ?? PLAIN.get(code) ?? 'No change seen yet. Check the board before trying again.'

/** Why something could not be read. Nothing was changed, so there is nothing to check on the board. */
export const unread = (error: unknown) => /^un/.test(failure(error)) ? 'The board controller is unavailable.' : explain(failure(error))
