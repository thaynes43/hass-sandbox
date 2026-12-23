import { cardEpoch, cardRequest } from './card-actions.ts'
import { climateSession, type ClimateState } from './climate-range.ts'
import { controls } from '../shell/controls.ts'
import { view } from '../shell/runtime.ts'

/** The detail is loaded on demand. Never acquire a fresh epoch for an open sheet. */
export function connectClimate(show: (state: ClimateState) => void) {
  const session = climateSession(cardEpoch, cardRequest, show)
  const stop = controls.subscribe(current => {
    // Keep the existing per-thermostat temperature grant as an additional UI gate.
    const home = view.get()
    const visible = home.viewId === 'home' ? home.byGroup.climate ?? [] : []
    const granted = visible.filter(entry => current?.has(entry))
    const busy = granted.filter(entry => current?.adjustments(entry).some(button => button.pending))
    session.observe(granted, busy.map(entry => entry.key))
  })
  return {
    allowed: session.allowed,
    step: session.step,
    setMode: session.setMode,
    close() {
      stop()
      session.close()
    },
  }
}
