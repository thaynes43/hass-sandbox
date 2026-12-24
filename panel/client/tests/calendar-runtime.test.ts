import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import type { SessionState } from '../src/core/session.ts'
import type { Writable } from '../src/core/store.ts'

// Load the real shell subscription without starting the browser or opening a socket.
registerHooks({
  load(url, context, next) {
    if (!url.endsWith('/shell/runtime.ts')) return next(url, context)
    const source = readFileSync(new URL(url), 'utf8')
      .replace("declare const __PANEL_VERSION__: string", "const __PANEL_VERSION__ = 'test'")
      .replace('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
    return { format: 'module-typescript', shortCircuit: true, source: `
      const document = { hidden: false, documentElement: { setAttribute() {} } }
      const window = { location: { hash: '', search: '' } }
      ${source}` }
  },
})

for (const group of ['garage', 'movies']) {
  test(group + ' stays open for live updates and closes before another session can inherit it', async () => {
    const { detail, session } = await import('../src/shell/runtime.ts')
    const state = session.state as Writable<SessionState>
    const viewer: SessionState = {
      ...state.get(), phase: 'live', available: true, stale: false, viewId: 'home', model: {}, epoch: 1,
    }
    const wall = { ...viewer, grants: ['lamp.set'] }
    const sheet = { title: group, group }
    state.set(wall)
    detail.set(sheet)
    state.set({ ...wall })
    state.set({ ...wall, seq: 1, model: {} })
    assert.equal(detail.get(), sheet)

    // A disconnected browser keeps the model. A new gateway can start again at epoch 1.
    state.set({ ...state.get(), epoch: null, phase: 'offline', stale: true, grants: undefined })
    assert.equal(detail.get(), null)
    state.set(viewer)
    assert.equal(detail.get(), null)
    for (const change of [wall, viewer, { ...viewer, epoch: 2 }, { ...viewer, epoch: 2, available: false }]) {
      detail.set(sheet)
      state.set(change)
      assert.equal(detail.get(), null)
    }
    // While the link is down a sheet has neither a camera nor keys of an older session. The new one brings both
    // to the garage sheet, so that one stays. A loss closes it as before.
    state.set({ ...wall, epoch: null, phase: 'offline', stale: true, grants: undefined })
    detail.set(sheet)
    state.set({ ...wall, epoch: 3 })
    assert.equal(detail.get(), group === 'garage' ? sheet : null)
    state.set({ ...wall, epoch: null, phase: 'offline', stale: true, grants: undefined })
    assert.equal(detail.get(), null)
    detail.set({ title: 'Lunch', group: 'lunch' })
    state.set(viewer)
    assert.equal(detail.get()?.group, 'lunch')
  })
}

test('the calendar sheet stays open over a lost connection, a new session and other rights, but not over a refusal', async () => {
  const { detail, session } = await import('../src/shell/runtime.ts')
  const state = session.state as Writable<SessionState>
  const wall: SessionState = {
    ...state.get(), phase: 'live', available: true, stale: false, viewId: 'home', model: {}, epoch: 1, grants: ['lamp.set'],
  }
  const sheet = { title: 'Calendar', group: 'calendar' }
  state.set(wall)
  detail.set(sheet)
  for (const change of [{ epoch: null, phase: 'offline', stale: true }, {}, { epoch: 2 }, { epoch: 2, available: false }, { epoch: 3, grants: undefined }] as const) {
    state.set({ ...wall, ...change })
    assert.equal(detail.get(), sheet)
  }
  // A refusal empties the model.
  state.set({ ...wall, model: {}, epoch: null, denied: true })
  assert.equal(detail.get(), null)
})
