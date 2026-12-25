import { detail, session } from '../shell/runtime.ts'
import { cardEpoch, homeEpoch, openEpoch, tileEpoch } from './card-epoch.ts'

export { cardEpoch, tileEpoch }

/**
 * For what was pressed on Home: it is sent whatever covers Home next. A room that opens meanwhile
 * gets its turn at the gateway when that has ended (`finish`).
 */
export const pressEpoch = () => homeEpoch() ?? session.leaving
export const finish = <T>(command: Promise<T>) => session.finish(command)

/** Tells of every change after which an epoch can be another one. */
export const link = session.state

/** Viewers can browse dates, without access to the card action route. */
export const calendarEpoch = () => detail.get()?.group === 'calendar' ? openEpoch(true, true) : undefined

export async function calendarRequest<T>(name: string, epoch: number, body: Record<string, unknown>): Promise<T> {
  if (name !== 'calendar' || calendarEpoch() !== epoch) throw new Error('unavailable')
  if (import.meta.env.VITE_PANEL_CONTROLS === '1' && cardEpoch() === epoch) {
    const answer = cardRequest<T>(name, epoch, body)
    // The gateway reads the event before it changes it.
    return body.op === 'read' ? answer : finish(answer)
  }
  if (body.op !== 'read') throw new Error('rejected')
  return post<T>(name, epoch, body, calendarEpoch, './assets/calendar-view')
}

const errors: Record<number, string> = {
  400: 'rejected', 403: 'unavailable', 404: 'unavailable', 409: 'conflict', 413: 'rejected',
  422: 'rejected', 429: 'busy', 503: 'unavailable', 504: 'unconfirmed',
}

export async function cardRequest<T>(name: string, epoch: number, body: Record<string, unknown>, place?: string): Promise<T> {
  return post<T>(name, epoch, body, () => openEpoch(true, false, place))
}

/** The only card actions a Home tile may use outside an open sheet. */
const tileOps = {
  // Dismissing asks first, on the card.
  movie: ['read', 'dismiss'],
  notice: ['show', 'clear', 'pause'],
  // Power stays in the Music sheet, which asks first.
  music: ['read', 'previous', 'play', 'pause', 'next', 'volume', 'mute', 'unmute'],
}

export async function tileRequest<T = unknown>(name: keyof typeof tileOps, epoch: number, body: Record<string, unknown>): Promise<T> {
  if (!tileOps[name].includes(String(body.op))) throw new Error('rejected')
  return post<T>(name, epoch, body, pressEpoch)
}

/** Timer rows keep their own epoch: a queued minute or a cancel outlives an opening sheet. */
export async function timerRequest(epoch: number, body: Record<string, unknown>): Promise<unknown> {
  if (!['read', 'add', 'cancel', 'stop'].includes(String(body.op))) throw new Error('rejected')
  return post('timer', epoch, body, pressEpoch)
}

/** A thermostat acts from Home and from its room. What was set just before its sheet closed is sent all the same. */
export const climateRequest = (epoch: number, body: Record<string, unknown>, place: string) =>
  post('climate', epoch, body, () => homeEpoch(false, place))

async function post<T>(
  name: string, epoch: number, body: Record<string, unknown>, current: () => number | undefined, path = './assets/card-actions',
): Promise<T> {
  if (current() !== epoch) throw new Error('unavailable')
  const sheet = detail.get()
  const response = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Panel-Epoch': String(epoch) },
    mode: 'same-origin', redirect: 'error', cache: 'no-store', body: JSON.stringify({ name, body }),
    signal: globalThis.AbortSignal.timeout(16_000),
  }).catch(() => { throw new Error('unconfirmed') })
  if (!response.ok) throw new Error(errors[response.status] || 'unconfirmed', { cause: response.status })
  const result: T = await response.json()
  if ((current !== pressEpoch && name !== 'climate' && detail.get() !== sheet) || current() !== epoch) throw new Error('unconfirmed')
  return result
}
