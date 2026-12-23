import type { Send } from '../core/device-grants.ts'
import type { Entry } from '../core/view-model.ts'
import { CommandDesk } from '../core/commands.ts'
import type { SessionState } from '../core/session.ts'
import type { Readable } from '../core/store.ts'
import { detail, editingRoom, route, session, themeOpen, view } from './runtime.ts'

interface Binding<T> {
  update(state: SessionState, entries: readonly Entry[], grants: readonly string[]): T
  clear(): void
}

/**
 * Subscribe directly to session transitions. A Svelte effect can coalesce
 * a revoke and a regrant. Both the Home player and deferred device sheets
 * receive the same projected entries and checks on their current grants.
 */
export function controlStore<T>(bind: (viewId: string, send: Send) => Binding<T>): Readable<T | undefined> {
  return { subscribe }
  function subscribe(run: (value: T | undefined) => void) {
    const client = session
    const active = route.get().viewId
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !active || !('equip' in client)) {
      run(undefined)
      return () => {}
    }
    // The commands come with the first controls. Every later surface uses the same ones.
    const desk = client.equip(host => new CommandDesk(host))
    const binding = bind(active, (id, args) => desk.sendGranted(id, args))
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
  }
}
