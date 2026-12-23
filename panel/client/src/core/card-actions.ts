// Admission is checked again by the gateway for each request. Do not give an
// old sheet the epoch of a replacement session, even on the same display.
import { session, route, detail, themeOpen, arrange } from '../shell/runtime.ts'

function homeEpoch(tile: boolean): number | undefined {
  if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || route.get().kind !== 'home'
    || (!!detail.get() === tile) || themeOpen.get() || arrange.get().on || document.hidden) return
  let epoch: number | undefined
  const unsubscribe = session.state.subscribe(state => {
    if ('grants' in state && Array.isArray(state.grants) && state.grants.length
      && state.viewId === 'home' && state.requestedViewId === 'home' && state.phase === 'live'
      && state.available && !state.denied && !state.stale && state.epoch !== null) epoch = state.epoch
  })
  unsubscribe()
  return epoch
}

export const cardEpoch = () => homeEpoch(false)
export const timerTileEpoch = () => homeEpoch(true)

const errors: Record<number, string> = {
  400: 'rejected', 403: 'unavailable', 404: 'unavailable', 409: 'conflict', 413: 'rejected',
  422: 'rejected', 429: 'busy', 503: 'unavailable', 504: 'unconfirmed',
}

export async function cardRequest<T>(name: string, epoch: number, body: Record<string, unknown>): Promise<T> {
  return post<T>(name, epoch, body, cardEpoch)
}

/** The one Home tile allowed to use card-actions outside an open sheet. */
export async function timerTileRequest(epoch: number, body: Record<string, unknown>): Promise<unknown> {
  if (body.op !== 'read' && body.op !== 'stop') throw new Error('rejected')
  return post('timer', epoch, body, timerTileEpoch)
}

async function post<T>(name: string, epoch: number, body: Record<string, unknown>, current: () => number | undefined): Promise<T> {
  if (current() !== epoch) throw new Error('unavailable')
  const sheet = detail.get()
  const response = await fetch('./assets/card-actions', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Panel-Epoch': String(epoch) },
    mode: 'same-origin', redirect: 'error', cache: 'no-store', body: JSON.stringify({ name, body }),
    signal: globalThis.AbortSignal.timeout(16_000),
  }).catch(() => { throw new Error('unconfirmed') })
  if (!response.ok) throw new Error(errors[response.status] || 'unconfirmed')
  const result: T = await response.json()
  if (detail.get() !== sheet || current() !== epoch) throw new Error('unconfirmed')
  return result
}
