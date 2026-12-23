// Admission is checked again by the gateway for each request. Do not give an
// old sheet the epoch of a replacement session, even on the same display.
import { session, route, detail, themeOpen, arrange } from '../shell/runtime.ts'

function homeEpoch(tile: boolean, viewer = false): number | undefined {
  if ((!viewer && import.meta.env.VITE_PANEL_CONTROLS !== '1') || route.get().kind !== 'home'
    || (!!detail.get() === tile) || themeOpen.get() || arrange.get().on || document.hidden) return
  let epoch: number | undefined
  const unsubscribe = session.state.subscribe(state => {
    if ((viewer || ('grants' in state && Array.isArray(state.grants) && state.grants.length))
      && state.viewId === 'home' && state.requestedViewId === 'home' && state.phase === 'live'
      && state.available && !state.denied && !state.stale && state.epoch !== null) epoch = state.epoch
  })
  unsubscribe()
  return epoch
}

export const cardEpoch = () => homeEpoch(false)
export const timerTileEpoch = () => homeEpoch(true)

/** Viewers can browse dates, without access to the card action route. */
export const calendarEpoch = () => detail.get()?.group === 'calendar' ? homeEpoch(false, true) : undefined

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

/** A Home tile that uses card-actions outside an open sheet. The speaker card below is the other one. */
export async function timerTileRequest(epoch: number, body: Record<string, unknown>): Promise<unknown> {
  if (body.op !== 'read' && body.op !== 'stop') throw new Error('rejected')
  return post('timer', epoch, body, timerTileEpoch)
}

/** The speaker card keeps its controls on Home, on the same route as its sheet. */
export async function musicTileRequest(name: string, epoch: number, body: Record<string, unknown>): Promise<unknown> {
  if (name !== 'music' || body.op === 'on' || body.op === 'off') throw new Error('rejected')
  return post(name, epoch, body, timerTileEpoch)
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
  if (detail.get() !== sheet || current() !== epoch) throw new Error('unconfirmed')
  return result
}
