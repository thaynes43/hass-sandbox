import { writable, type Readable } from './store.ts'

export type ModuleStatus<T> = { status: 'loading' } | { status: 'ready'; module: T } | { status: 'faulted' }

export interface ModuleSlot<T> {
  state: Readable<ModuleStatus<T>>
  retry(): void
  /** Whoever waited has left. What comes or fails after that counts for nothing. */
  stop(): void
}

/**
 * Loads one lazy module for one slot. A loader that throws or rejects faults
 * this slot only: nothing propagates, so sibling slots and the shell keep
 * working. Render-time errors are caught by the boundary in ModuleSlot.svelte.
 */
export function createModuleSlot<T>(load: () => Promise<T>, onFault: () => void = () => {}): ModuleSlot<T> {
  const state = writable<ModuleStatus<T>>({ status: 'loading' })
  let attempt = 0
  let late: ReturnType<typeof setTimeout> | undefined

  function run(): void {
    const mine = ++attempt
    clearTimeout(late)
    state.set({ status: 'loading' })
    function fail(): void {
      if (mine !== attempt || state.get().status !== 'loading') return
      clearTimeout(late)
      state.set({ status: 'faulted' })
      onFault()
    }
    // Lost for the person who waits. It still opens if it comes before a new page does.
    late = setTimeout(fail, 10_000)
    Promise.resolve()
      .then(load)
      .then((module) => {
        if (mine !== attempt) return
        clearTimeout(late)
        state.set({ status: 'ready', module })
      }, fail)
  }

  run()
  return { state, retry: run, stop: () => { attempt += 1; clearTimeout(late) } }
}
