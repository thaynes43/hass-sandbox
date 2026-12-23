// Admission is checked again by the gateway for each request. Do not give an
// old sheet the epoch of a replacement session, even on the same display.
import { session, route, detail, themeOpen, arrange } from '../shell/runtime.ts'

function homeEpoch(viewer = false): number | undefined {
  if ((!viewer && import.meta.env.VITE_PANEL_CONTROLS !== '1') || route.get().kind !== 'home' || document.hidden) return
  let epoch: number | undefined
  const unsubscribe = session.state.subscribe(state => {
    if ((viewer || ('grants' in state && Array.isArray(state.grants) && state.grants.length))
      && state.viewId === 'home' && state.requestedViewId === 'home' && state.phase === 'live'
      && state.available && !state.denied && !state.stale && state.epoch !== null) epoch = state.epoch
  })
  unsubscribe()
  return epoch
}

/** A sheet's epoch, or that of Home with nothing over it. */
const openEpoch = (sheet: boolean, viewer = false) =>
  !!detail.get() === sheet && !themeOpen.get() && !arrange.get().on ? homeEpoch(viewer) : undefined
export const cardEpoch = () => openEpoch(true)
export const tileEpoch = () => openEpoch(false)
/** The timers act from Home as well as from their sheet, and a press made there is sent whatever covers Home next. */
export const timerEpoch = () => homeEpoch()

/** Viewers can browse dates, without access to the card action route. */
export const calendarEpoch = () => detail.get()?.group === 'calendar' ? openEpoch(true, true) : undefined

export async function calendarRequest<T>(name: string, epoch: number, body: Record<string, unknown>): Promise<T> {
  if (name !== 'calendar' || calendarEpoch() !== epoch) throw new Error('unavailable')
  if (import.meta.env.VITE_PANEL_CONTROLS === '1' && cardEpoch() === epoch) {
    return cardRequest<T>(name, epoch, body)
  }
  if (body.op !== 'read') throw new Error('rejected')
  return post<T>(name, epoch, body, calendarEpoch, './assets/calendar-view')
}

const errors: Record<number, string> = {
  400: 'rejected', 403: 'unavailable', 404: 'unavailable', 409: 'conflict', 413: 'rejected',
  422: 'rejected', 429: 'busy', 503: 'unavailable', 504: 'unconfirmed',
}

export async function cardRequest<T>(name: string, epoch: number, body: Record<string, unknown>): Promise<T> {
  return post<T>(name, epoch, body, cardEpoch)
}

/** The only card actions a Home tile may use outside an open sheet. */
const tileOps = {
  notice: ['show', 'clear', 'pause'],
  // Power stays in the Music sheet, which asks first.
  music: ['read', 'previous', 'play', 'pause', 'next', 'volume', 'mute', 'unmute'],
}

export async function tileRequest(name: keyof typeof tileOps, epoch: number, body: Record<string, unknown>): Promise<unknown> {
  if (!tileOps[name].includes(String(body.op))) throw new Error('rejected')
  return post(name, epoch, body, tileEpoch)
}

/** Timer rows keep their own epoch: a queued minute or a cancel outlives an opening sheet. */
export async function timerRequest(epoch: number, body: Record<string, unknown>): Promise<unknown> {
  if (!['read', 'add', 'cancel', 'stop'].includes(String(body.op))) throw new Error('rejected')
  return post('timer', epoch, body, timerEpoch)
}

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
  if (!response.ok) throw new Error(errors[response.status] || 'unconfirmed')
  const result: T = await response.json()
  if ((current !== timerEpoch && detail.get() !== sheet) || current() !== epoch) throw new Error('unconfirmed')
  return result
}
