import { civilTime, wall } from './civil.ts'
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
  /** Why it cannot be edited here, in the gateway's words. It can still be deleted. */
  locked?: string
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

/** What one request may carry. The wall's own editor has no limit. */
export const LINE_LIMIT = 255
export const PROMPT_LIMIT = 16_384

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

/** How far the home clock is ahead of UTC at a moment. */
const homeOffset = (at: number) => wall(at) - at

/** The time left until a target that is not saved yet, in the publisher's words. */
export function previewText(target: string, now: number): string {
  const local = Date.parse(`${target}Z`)
  if (Number.isNaN(local)) return '15D 5H 23M'
  const left = Math.floor((local - homeOffset(local - homeOffset(local)) - now) / 60_000)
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

/** What the fields can still lack or exceed. The gateway checks every word, and alone knows a credential or an ID. */
export function validDraft({ title, subtitle, target, prompt }: Draft): boolean {
  return !!title.trim() && title.length <= LINE_LIMIT && subtitle.length <= LINE_LIMIT && prompt.length <= PROMPT_LIMIT &&
    /^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d$/.test(target) && civilTime(target.slice(0, 10)) !== null
}

export function changed(row: EditorRow, draft: Draft): boolean {
  return !sameDraft(row.draft, cleanDraft(draft))
}

/**
 * The row that is being edited, in a later reading: the same words, and nobody has changed them. A gateway that has
 * started again gives every row another key. There it is the only row with those words.
 */
export function followed(row: EditorRow, rows: readonly EditorRow[]): EditorRow | undefined {
  const same = rows.filter(next => !next.locked && !changed(row, next.draft))
  return same.find(next => next.key === row.key) ?? (same.length === 1 && !rows.some(next => next.key === row.key) ? same[0] : undefined)
}

/** Whether a change whose answer got lost was made after all. Words and numbers tell, also in the first reading of a gateway that has started again. */
export function made(before: Settings, after: Settings, change: Change): boolean {
  if (change.op === 'interval') return after.seconds === change.seconds
  if ('draft' in change) {
    const count = (from: Settings) => from.rows.filter(row => sameDraft(row.draft, change.draft)).length
    return count(after) > count(before)
  }
  const old = before.rows.find(row => row.key === change.key)
  return change.op === 'delete' && !!old && after.rows.length < before.rows.length
    && after.rows.filter(row => sameDraft(row.draft, old.draft)).length < before.rows.filter(row => sameDraft(row.draft, old.draft)).length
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
        added[0].locked || !sameDraft(added[0].draft, change.draft)) return
    if (!change.generate) return 'saved'
    return added[0].generating ? 'started' : added[0].art ? 'image' : 'savedOnly'
  }
  const old = before.rows.find(row => row.key === change.key)
  if (!old || old.generating) return
  const row = after.rows.find(row => row.key === change.key)
  if (change.op === 'delete') {
    if (!row && after.rows.length === before.rows.length - 1 &&
        after.rows.every(item => before.rows.some(prior => item.key === prior.key))) return 'saved'
    return
  }
  if (!row || row.locked) return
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
  /** The gateway sends the whole editor with every field checked, or refuses. */
  async function read() {
    return await exchange({ op: 'read' }) as Settings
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
