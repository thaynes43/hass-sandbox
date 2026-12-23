import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import { EVERYDAY_LAYOUT, loadOrder, type StorageLike } from '../src/core/layout.ts'

// The page's wiring needs a browser. These stand in for the four values that Arrange takes from it.
registerHooks({
  load(url, context, next) {
    if (!url.endsWith('/shell/runtime.ts')) return next(url, context)
    return { format: 'module', shortCircuit: true, source: `
      import { writable } from '${new URL('../src/core/store.ts', import.meta.url).href}'
      export const DISPLAY_ID = 'd1'
      export const kept = new Map()
      const store = { getItem: key => kept.get(key) ?? null, setItem: (key, value) => kept.set(key, value), removeItem: key => kept.delete(key) }
      export const storage = () => store
      export const slotOrder = writable(${JSON.stringify(EVERYDAY_LAYOUT.slots.map(({ id }) => id))})
      export const arrange = writable({ on: false, picked: null, undo: [] })` }
  },
})

test('two taps change two places, Undo goes back step by step, and Reset can be undone too', async () => {
  const { arrange, slotOrder, storage } = await import('../src/shell/runtime.ts')
  const { pickGroup, resetLayout, undoArrange } = await import('../src/shell/arrange.ts')
  const saved = () => loadOrder(storage() as StorageLike, 'd1', EVERYDAY_LAYOUT)
  const start = slotOrder.get()
  const [first, second, third] = start

  // A tap that arrives after Arrange has ended moves nothing.
  pickGroup(first)
  undoArrange()
  assert.deepEqual([arrange.get(), slotOrder.get()], [{ on: false, picked: null, undo: [] }, start])

  arrange.set({ on: true, picked: null, undo: [] })
  pickGroup('timers')
  assert.equal(arrange.get().picked, null, 'a fixed card')
  pickGroup(first)
  assert.equal(arrange.get().picked, first)
  pickGroup(first)
  assert.equal(arrange.get().picked, null, 'let go again')

  pickGroup(first)
  pickGroup(second)
  const once = [second, first, ...start.slice(2)]
  assert.deepEqual([slotOrder.get(), saved(), arrange.get()], [once, once, { on: true, picked: null, undo: [start] }])
  pickGroup(first)
  pickGroup(third)
  assert.deepEqual(slotOrder.get().slice(0, 3), [second, third, first])
  undoArrange()
  assert.deepEqual([slotOrder.get(), saved(), arrange.get().undo], [once, once, [start]])

  resetLayout()
  assert.deepEqual([slotOrder.get(), saved(), arrange.get().undo], [start, start, [start, once]])
  resetLayout()
  assert.equal(arrange.get().undo.length, 2, 'nothing changed, so nothing to undo')
  undoArrange()
  assert.deepEqual([slotOrder.get(), saved()], [once, once])

  // Diagnostics resets without Arrange, and does not start it.
  arrange.set({ on: false, picked: null, undo: [] })
  resetLayout()
  assert.deepEqual([slotOrder.get(), saved(), arrange.get()], [start, start, { on: false, picked: null, undo: [] }])
})
