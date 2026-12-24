import { controls } from '../shell/controls.ts'
import { session, view } from '../shell/runtime.ts'
import { climateRequest } from './card-actions.ts'
import { homeEpoch } from './card-epoch.ts'
import { writable } from './store.ts'
import { thermostatControl, type Asked } from './thermostat-control.ts'

/** One for each open sheet, for every thermostat on it. */
export function connectThermostats() {
  const place = view.get().viewId!
  const asked = writable<Record<string, Asked>>({})
  /** The thermostats that this display may set now. The gateway checks each command again. */
  const open = writable<readonly string[]>([])
  let cards: readonly string[] | undefined
  let epoch: number | undefined
  const control = thermostatControl(body => climateRequest(epoch!, body, place), asked.set)
  // First, so that the grants below are read with the cards of the same moment.
  const unlink = session.state.subscribe(state => { cards = state.cards })
  const stop = controls.subscribe(current => {
    const now = homeEpoch(false, place)
    // Nothing that was pressed in one session is sent in the next.
    if (now !== epoch) control.observe([])
    epoch = now
    const entries = now === undefined || !cards?.includes('climate') ? []
      : view.get().entries.filter(entry => entry.kind === 'climate' && current?.has(entry))
    control.observe(entries)
    open.set(entries.map(entry => entry.key))
  })
  return {
    ...control, asked, open,
    close() {
      stop()
      unlink()
      control.close()
    },
  }
}
export type Thermostats = ReturnType<typeof connectThermostats>
