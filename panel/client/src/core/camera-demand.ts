import type { ReadOnlySessionState } from './session.ts'
import { bannerText } from './status.ts'
import { describe, type Entry } from './view-model.ts'

// Both the lazy grid and its text fallback use the same Home bindings.
// readView validated each opaque key, so none can contain a comma or slash.
export function cameraEntries(entries: readonly Entry[]) {
  return entries.filter(e => e.group === 'cameras' && e.kind === 'camera').slice(0, 9)
}

// One existing Home wall key only. Never substitute a similarly named camera.
export function garageCamera(entries: readonly Entry[]) {
  const marked = cameraEntries(entries).filter(e => e.garageCamera)
  return marked.length === 1 ? marked[0] : undefined
}

/** Home Assistant reports this camera, so there is a picture to ask for. */
export const cameraOn = (e: Entry) => !!e.state && describe(e, 0).tone !== 'na'

/** All of the cameras for as long as one of them is on: one that drops out must not start the others again. */
export function cameraDemand(rows: readonly Entry[], live: ReadOnlySessionState, epoch: number | null, visible: boolean) {
  if (!visible || !epoch || epoch !== live.epoch || live.viewId !== 'home' || live.phase !== 'live' || bannerText(live)) return ''
  return rows.some(cameraOn) ? rows.map(e => e.key).join() : ''
}
