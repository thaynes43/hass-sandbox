import { writable, type Readable } from './store.ts'

export type ModuleStatus<T> = { status: 'loading' } | { status: 'ready'; module: T } | { status: 'faulted' }

export interface ModuleSlot<T> {
  state: Readable<ModuleStatus<T>>
  retry(): void
}

/**
 * Loads one lazy module for one slot. A loader that throws or rejects faults
 * this slot only: nothing propagates, so sibling slots and the shell keep
 * working. Render-time errors are caught by the boundary in ModuleSlot.svelte.
 */
export function createModuleSlot<T>(load: () => Promise<T>, onFault: () => void = () => {}): ModuleSlot<T> {
  const state = writable<ModuleStatus<T>>({ status: 'loading' })
  let attempt = 0

  function run(): void {
    const mine = ++attempt
    state.set({ status: 'loading' })
    Promise.resolve()
      .then(load)
      .then(
        (module) => {
          if (mine === attempt) state.set({ status: 'ready', module })
        },
        () => {
          if (mine !== attempt) return
          state.set({ status: 'faulted' })
          onFault()
        },
      )
  }

  run()
  return { state, retry: run }
}
