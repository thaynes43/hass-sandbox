// Admission is checked again by the gateway for each request. Do not give an
// old sheet the epoch of a replacement session, even on the same display.
// Home's cards read these before anyone acts, so this file stays free of the request code.
import { session, route, detail, themeOpen, arrange } from '../shell/runtime.ts'

/** The epoch of Home, or of the room that is open, while its readings are live. */
export function homeEpoch(viewer = false, place = 'home'): number | undefined {
  if ((!viewer && import.meta.env.VITE_PANEL_CONTROLS !== '1') || route.get().viewId !== place || document.hidden) return
  let epoch: number | undefined
  const unsubscribe = session.state.subscribe(state => {
    if ((viewer || ('grants' in state && Array.isArray(state.grants) && state.grants.length))
      && state.viewId === place && state.requestedViewId === place && state.phase === 'live'
      && state.available && !state.denied && !state.stale && state.epoch !== null) epoch = state.epoch
  })
  unsubscribe()
  return epoch
}

/** A sheet's epoch, on Home or in the room that is open, or that of Home with nothing over it. */
export const openEpoch = (sheet: boolean, viewer = false, place?: string) =>
  !!detail.get() === sheet && !themeOpen.get() && !arrange.get().on ? homeEpoch(viewer, place) : undefined
export const cardEpoch = () => openEpoch(true)
export const tileEpoch = () => openEpoch(false)
/** The timers act from Home as well as from their sheet, and a press made there is sent whatever covers Home next. */
export const timerEpoch = () => homeEpoch()
