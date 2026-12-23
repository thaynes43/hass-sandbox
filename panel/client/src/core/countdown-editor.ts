import { civilTime, HOME_ZONE } from './civil.ts'
import { isModel } from './protocol.ts'

export interface CountdownStyle {
  size: number
  titleSize: number
  position: number
  titlePosition: number
  color: string
  shadow: boolean
}

export interface Draft {
  title: string
  subtitle: string
  target: string
  prompt: string
  style: CountdownStyle
}

export interface EditorRow {
  key: string
  draft: Draft
  remaining: string
  expired: boolean
  generating: boolean
  promptTooLong?: boolean
  art: string | null
}

export interface Settings {
  revision: string
  seconds: number
  rows: EditorRow[]
  canAdd: boolean
}

export type Change =
  | { op: 'interval'; seconds: number }
  | { op: 'add'; draft: Draft; generate: boolean }
  | { op: 'edit'; key: string; draft: Draft }
  | { op: 'generate'; key: string; prompt: string }
  | { op: 'delete'; key: string; confirm: true }

export const PROMPT_LIMIT = 4096

export const sliders = [
  ['size', 'Countdown size', 20, 80, 'px'],
  ['titleSize', 'Title size', 10, 40, 'px'],
  ['position', 'Countdown position', 0, 100, '%'],
  ['titlePosition', 'Title position', 0, 100, '%'],
] as const

export function newDraft(): Draft {
  return {
    title: '', subtitle: '', target: '', prompt: '',
    style: { size: 50, titleSize: 24, color: '#ffd24a', position: 70, titlePosition: 8, shadow: true },
  }
}

const homeClock = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric',
})
/** How far the home clock is ahead of UTC at a moment. */
function homeOffset(at: number): number {
  const part = Object.fromEntries(homeClock.formatToParts(at).map(({ type, value }) => [type, +value]))
  return Date.UTC(part.year, part.month - 1, part.day, part.hour, part.minute) - Math.floor(at / 60_000) * 60_000
}

/** The time left until a target that is not saved yet, in the publisher's words. */
export function previewText(target: string, now: number): string {
  const wall = Date.parse(`${target}Z`)
  if (Number.isNaN(wall)) return '15D 5H 23M'
  const left = Math.floor((wall - homeOffset(wall - homeOffset(wall)) - now) / 60_000)
  if (left < 0) return left > -1440 ? 'NOW' : 'EXPIRED'
  return `${Math.floor(left / 1440)}D ${Math.floor(left / 60) % 24}H ${left % 60}M`
}

export function cleanDraft(draft: Draft): Draft {
  return {
    title: draft.title.trim(), subtitle: draft.subtitle.trim(), target: draft.target,
    prompt: draft.prompt, style: { ...draft.style, color: draft.style.color.toLowerCase() },
  }
}

function sameDraft(a: Draft, b: Draft): boolean {
  return a.title === b.title && a.subtitle === b.subtitle && a.target === b.target && a.prompt === b.prompt &&
    a.style.color === b.style.color && a.style.shadow === b.style.shadow &&
    sliders.every(([name]) => a.style[name] === b.style[name])
}

function integer(value: unknown, min: number, max: number): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max
}

function opaque(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{24}$/.test(value)
}

function text(value: unknown, limit: number, multiline = false): value is string {
  return typeof value === 'string' && value.length <= limit &&
    !/[<>\p{Cc}\p{Cs}]|\/\/|\b[a-z_]\w*\.\w+\b/iu.test(multiline ? value.replaceAll('\n', ' ') : value)
}

export function validDraft(value: unknown): value is Draft {
  if (!isModel(value)) return false
  const { title, subtitle, target, prompt, style } = value
  return text(title, 80) && !!title.trim() && text(subtitle, 120) && text(prompt, PROMPT_LIMIT, true) &&
    typeof target === 'string' && /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d$/.test(target) &&
    civilTime(target.slice(0, 10)) !== null &&
    isModel(style) && typeof style.shadow === 'boolean' &&
    typeof style.color === 'string' && /^#[a-f0-9]{6}$/i.test(style.color) &&
    sliders.every(([name, , min, max]) => integer(style[name], min, max))
}

function settings(raw: unknown): Settings {
  if (!isModel(raw) || !opaque(raw.revision) || !integer(raw.seconds, 1, 120) ||
      typeof raw.canAdd !== 'boolean' || !Array.isArray(raw.rows) || raw.rows.length > 100) throw new Error('unavailable')
  const rows: EditorRow[] = []
  const keys = new Set<string>()
  for (const row of raw.rows) {
    if (!isModel(row) || !opaque(row.key) || keys.has(row.key) || !validDraft(row.draft) ||
        (row.promptTooLong !== undefined && (row.promptTooLong !== true || row.draft.prompt !== '')) ||
        typeof row.remaining !== 'string' || !/^(?:NOW|[0-9]{1,7}D [0-9]{1,2}H [0-9]{1,2}M)?$/.test(row.remaining) ||
        row.expired !== (row.remaining === '') || typeof row.generating !== 'boolean' || typeof row.expired !== 'boolean' ||
        !(row.art === null || opaque(row.art))) throw new Error('unavailable')
    keys.add(row.key)
    rows.push({
      promptTooLong: row.promptTooLong === true,
      key: row.key, remaining: row.remaining, draft: cleanDraft(row.draft), generating: row.generating, expired: row.expired, art: row.art,
    })
  }
  return { revision: raw.revision, seconds: raw.seconds, canAdd: raw.canAdd, rows }
}

export function changed(row: EditorRow, draft: Draft): boolean {
  return !sameDraft(row.draft, cleanDraft(draft))
}

export type Observation = 'saved' | 'started' | 'image' | 'savedOnly'

/** An ACK says nothing about AppDaemon. Match a changed, authoritative read.
 * An existing row with the same title as a new one never proves an add. */
export function observed(before: Settings, after: Settings, change: Change): Observation | undefined {
  if (before.revision === after.revision) return
  if (change.op === 'interval') {
    if (before.seconds !== change.seconds && after.seconds === change.seconds) return 'saved'
    return
  }
  if (change.op === 'add') {
    const added = after.rows.filter(row => !before.rows.some(old => row.key === old.key))
    if (added.length !== 1 || after.rows.length !== before.rows.length + 1 ||
        added[0].promptTooLong || !sameDraft(added[0].draft, change.draft)) return
    if (!change.generate) return 'saved'
    return added[0].generating ? 'started' : added[0].art ? 'image' : 'savedOnly'
  }
  const old = before.rows.find(row => row.key === change.key)
  if (!old || old.generating || old.promptTooLong) return
  const row = after.rows.find(row => row.key === change.key)
  if (change.op === 'delete') {
    if (!row && after.rows.length === before.rows.length - 1 &&
        after.rows.every(item => before.rows.some(prior => item.key === prior.key))) return 'saved'
    return
  }
  if (!row || row.promptTooLong) return
  if (change.op === 'edit') {
    if (!sameDraft(old.draft, change.draft) && sameDraft(row.draft, change.draft)) return 'saved'
    return
  }
  if (row.generating) return 'started'
  if (row.art && row.art !== old.art) return 'image'
}

type Request = (name: string, epoch: number, body: Record<string, unknown>) => Promise<unknown>
export type EditorChannel = ReturnType<typeof countdownChannel>

/** Bound once when the detail mounts. Each read, write and response must
 * still belong to that sheet. Closing it invalidates even delayed reads. */
export function countdownChannel(epoch: number | undefined, current: () => number | undefined, request: Request) {
  let pending = false
  function check(): number {
    if (epoch === undefined || current() !== epoch) throw new Error('unavailable')
    return epoch
  }
  async function exchange(body: Record<string, unknown>) {
    const raw = await request('countdown', check(), body)
    check()
    return raw
  }
  async function read() {
    return settings(await exchange({ op: 'read' }))
  }
  async function submit(before: Settings, change: Change, pause: () => Promise<void>) {
    if (pending) throw new Error('busy')
    pending = true
    try {
      const receipt = await exchange({ ...change, revision: before.revision })
      if (!isModel(receipt) || receipt.requested !== true) throw new Error('unconfirmed')
      // Only subsequent reads may repeat. Never replay a write on timeout.
      for (let attempt = 0; attempt < 3; attempt++) {
        if (attempt) await pause()
        const model = await read()
        const result = observed(before, model, change)
        if (result) return { model, result }
      }
      throw new Error('unconfirmed')
    } finally {
      pending = false
    }
  }
  return { read, submit }
}

export function failure(error: unknown): string {
  const code = error instanceof Error && 'code' in error ? error.code : error instanceof Error ? error.message : ''
  if (code === 'conflict') return 'Another change arrived. Reload before editing again.'
  if (code === 'busy') return 'A change is in progress. Reload to check it.'
  if (code === 'rejected') return 'Change refused. Check the text and settings.'
  return 'Change not confirmed. Reload to check before making another change.'
}
