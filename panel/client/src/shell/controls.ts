import { bindRoom, type DeviceControls } from '../core/device-controls.ts'
import type { SessionState } from '../core/session.ts'
import type { Readable } from '../core/store.ts'
import { detail, editingRoom, route, session, themeOpen, view } from './runtime.ts'

/**
 * Loaded with a room or a device detail, never by idle Home. Subscribe directly
 * to session transitions: a Svelte effect can coalesce a revoke and a regrant.
 * The runtime's projection subscriber runs first, so bindings and tiles use
 * the same cached Entry instances.
 */
export const controls: Readable<DeviceControls | undefined> = {
  subscribe(run) {
    const client = session
    const active = route.get().viewId
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !active || !('sendGranted' in client)) {
      run(undefined)
      return () => {}
    }
    const binding = bindRoom(active, (id, args) => client.sendGranted(id, args), true)
    let current: SessionState
    function refresh() {
      const visible = route.get().viewId === active && view.get().viewId === active && !editingRoom.get() && !themeOpen.get()
      run(binding.update(current, view.get().entries, visible ? current.grants ?? [] : []))
    }
    const stop = client.state.subscribe(state => { current = state; refresh() })
    // Opening/closing a sheet invalidates gestures on the surface it replaced.
    const layers = [route, detail, editingRoom, themeOpen].map(layer => layer.subscribe(() => {
      binding.clear()
      refresh()
    }))
    return () => {
      stop()
      for (const unsubscribe of layers) unsubscribe()
      binding.clear()
    }
  },
}
