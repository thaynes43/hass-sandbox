import { detail, session } from '../shell/runtime.ts'
import { cardEpoch, homeEpoch, openEpoch, tileEpoch } from './card-epoch.ts'

export { cardEpoch, tileEpoch }

/**
 * For a press on Home that takes more than one request: each carries its number, and it is sent whatever
 * covers Home next, also when that is a room.
 */
export const give = <T>(command: (given: number) => Promise<T>) => session.give(command)
/** Whether what was pressed on Home in that epoch may still be sent. */
export const stands = (epoch: number | undefined) => epoch !== undefined && (homeEpoch() === epoch || session.keeps(epoch))

/** For what is asked in a sheet: its answer is only for that one, as long as it is open. */
function inSheet(now: () => number | undefined, epoch: number) {
  const sheet = detail.get()
  return () => detail.get() === sheet && now() === epoch
}

/** Tells of every change after which an epoch can be another one. */
export const link = session.state

/** Viewers can browse dates, without access to the card action route. */
export const calendarEpoch = () => detail.get()?.group === 'calendar' ? openEpoch(true, true) : undefined

export async function calendarRequest<T>(name: string, epoch: number, body: Record<string, unknown>): Promise<T> {
  if (name !== 'calendar' || calendarEpoch() !== epoch) throw new Error('unavailable')
  if (import.meta.env.VITE_PANEL_CONTROLS === '1' && cardEpoch() === epoch) return cardRequest<T>(name, epoch, body)
  if (body.op !== 'read') throw new Error('rejected')
  return post<T>(name, epoch, body, inSheet(calendarEpoch, epoch), undefined, './assets/calendar-view')
}

const errors: Record<number, string> = {
  400: 'rejected', 403: 'unavailable', 404: 'unavailable', 409: 'conflict', 413: 'rejected',
  422: 'rejected', 429: 'busy', 503: 'unavailable', 504: 'unconfirmed',
}

export async function cardRequest<T>(name: string, epoch: number, body: Record<string, unknown>, place?: string): Promise<T> {
  return post<T>(name, epoch, body, inSheet(() => openEpoch(true, false, place), epoch))
}

/** The only card actions a Home tile may use outside an open sheet. */
const tileOps = {
  // Dismissing asks first, on the card.
  movie: ['read', 'dismiss'],
  notice: ['show', 'clear', 'pause'],
  // Power stays in the Music sheet, which asks first.
  music: ['read', 'previous', 'play', 'pause', 'next', 'volume', 'mute', 'unmute'],
}

export async function tileRequest<T = unknown>(
  name: keyof typeof tileOps, epoch: number, body: Record<string, unknown>, given?: number,
): Promise<T> {
  if (!tileOps[name].includes(String(body.op))) throw new Error('rejected')
  return post<T>(name, epoch, body, () => stands(epoch), given)
}

/** Timer rows keep their own epoch: a queued minute or a cancel outlives an opening sheet. */
export async function timerRequest(epoch: number, body: Record<string, unknown>, given?: number): Promise<unknown> {
  if (!['read', 'add', 'cancel', 'stop'].includes(String(body.op))) throw new Error('rejected')
  return post('timer', epoch, body, () => stands(epoch), given)
}

/** A thermostat acts from Home and from its room. What was set just before its sheet closed is sent all the same. */
export const climateRequest = (epoch: number, body: Record<string, unknown>, place: string) =>
  post('climate', epoch, body, () => homeEpoch(false, place) === epoch)

async function post<T>(
  name: string, epoch: number, body: Record<string, unknown>, current: () => boolean, given?: number, path = './assets/card-actions',
): Promise<T> {
  if (!current()) throw new Error('unavailable')
  // The gateway may get a command only after it has heard that its view was left.
  if (!given && body.op !== 'read') return session.give(number => post(name, epoch, body, current, number, path))
  const response = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Panel-Epoch': String(epoch), ...(given && { 'X-Panel-Command': String(given) }) },
    mode: 'same-origin', redirect: 'error', cache: 'no-store', body: JSON.stringify({ name, body }),
    signal: globalThis.AbortSignal.timeout(16_000),
  }).catch(() => { throw new Error('unconfirmed') })
  if (!response.ok) throw new Error(errors[response.status] || 'unconfirmed', { cause: response.status })
  const result: T = await response.json()
  if (!current()) throw new Error('unconfirmed')
  return result
}
