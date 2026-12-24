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
    function fail(): void {
      clearTimeout(late)
      if (mine !== attempt || state.get().status !== 'loading') return
      state.set({ status: 'faulted' })
      onFault()
    }
    // Lost for the person who waits. It still opens if it comes before a new page does.
    const late = setTimeout(fail, 10_000)
    Promise.resolve()
      .then(load)
      .then((module) => {
        clearTimeout(late)
        if (mine === attempt) state.set({ status: 'ready', module })
      }, fail)
  }

  run()
  return { state, retry: run }
}
