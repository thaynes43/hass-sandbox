import { wall } from './civil.ts'
import { within, type Keys } from './first-read.ts'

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
  /** Its target as Home's rows have it. */
  day?: string
  time?: string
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
  /** What a person writes, field by field. `length` is the most one request may carry. A text of several lines has `rows`, and the date neither. */
  fields: { key: 'title' | 'subtitle' | 'target' | 'prompt'; label: string; rows?: number; length?: number }[]
  /** The numbers of its style: name, words, least, most and unit. */
  sliders: [key: 'size' | 'titleSize' | 'position' | 'titlePosition', label: string, min: number, max: number, unit: string][]
  /** What a new one starts with. */
  fresh: Draft
  /** What became of a change, once the publisher shows it. */
  said?: string
  /** A change was sent before the link was lost, and nothing shows it. */
  lost?: boolean
}

export type Change =
  | { op: 'interval'; seconds: number }
  | { op: 'add'; draft: Draft; generate: boolean }
  | { op: 'edit'; key: string; draft: Draft }
  | { op: 'generate'; key: string; prompt: string }
  | { op: 'delete'; key: string; confirm: true }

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

export const cleanDraft = (draft: Draft): Draft => ({ ...draft, title: draft.title.trim(), subtitle: draft.subtitle.trim() })

/** What the fields can still lack or exceed. The gateway checks every word, and alone knows a credential or an ID. */
export const validDraft = (draft: Draft, { fields }: Settings) => !!draft.title.trim() && draft.target.length === 16 &&
  fields.every(({ key, length }) => !(draft[key].length > length!))

export const changed = (row: EditorRow, draft: Draft) => JSON.stringify(row.draft) !== JSON.stringify(cleanDraft(draft))

type Request = (name: string, epoch: number, body: Record<string, unknown>) => Promise<unknown>
export type EditorChannel = ReturnType<typeof countdownChannel>

/** The change whose answer has not come, and the rows before it. It outlives its session. */
export interface Unsure { sent?: Change & { rows: string[] } }

/** One for each session of the open sheet. Once that is over nothing more is sent, also not by a next one that has the
 * same number, and no answer comes. */
export function countdownChannel(keys: Keys, request: Request, unsure: Unsure = {}) {
  let pending = false
  const exchange = (body: Record<string, unknown>) => within(keys, request('countdown', keys.over ? NaN : keys.epoch, body)) as Promise<Settings>
  /** The gateway sends the whole editor with every field checked, or refuses. It also says what became of a change
   * whose answer was lost. */
  async function read(): Promise<Settings> {
    const { sent } = unsure
    const model = await exchange({ op: 'read', sent })
    // An older gateway does not send the form.
    if (!model.fields) throw new Error('unavailable')
    // Another change may have gone out while this was on its way.
    if (unsure.sent === sent) unsure.sent = undefined
    return { ...model, lost: !!sent && !model.said }
  }
  /** Accepted means requested. The gateway waits until the publisher shows the change. Never replay a write on timeout. */
  async function submit({ revision, rows }: Settings, change: Change) {
    if (pending) throw new Error('busy')
    pending = true
    unsure.sent = { ...change, rows: rows.map(row => row.key) }
    try {
      const model = await exchange({ ...change, revision })
      if (!model.said) throw new Error('unconfirmed')
      unsure.sent = undefined
      return model
    } catch (error) {
      // A refusal leaves nothing to find out.
      if ((error as Error).message === 'rejected') unsure.sent = undefined
      throw error
    } finally {
      pending = false
    }
  }
  return { read, submit }
}

export const REFUSED = 'Change refused. Check the text and settings.'

/** Every failure of the channel is an Error with one word. */
export function failure({ message: code }: Error): string {
  if (code === 'conflict') return 'Another change arrived. Reload before editing again.'
  if (code === 'busy') return 'A change is in progress. Reload to check it.'
  if (code === 'rejected') return REFUSED
  return 'Change not confirmed. Reload to check before making another change.'
}
