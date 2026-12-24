import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { mock, test } from 'node:test'
import type { SessionState } from '../src/core/session.ts'
import type { Writable } from '../src/core/store.ts'

// Load the real shell clock without a browser or a socket.
registerHooks({
  load(url, context, next) {
    if (!url.endsWith('/shell/runtime.ts')) return next(url, context)
    const source = readFileSync(new URL(url), 'utf8')
      .replace("declare const __PANEL_VERSION__: string", "const __PANEL_VERSION__ = 'test'")
      .replace('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
    return { format: 'module-typescript', shortCircuit: true, source: `
      const document = { hidden: false, documentElement: { setAttribute() {} }, addEventListener() {} }
      const window = { location: { hash: '', search: '' }, addEventListener() {} }
      ${source}` }
  },
})

// core/opening.ts hides the words that say something waits with a class on the page.
Object.assign(globalThis, { document: { body: { classList: { toggle() {} } } } })

test('a repair counts down by the second in an open Health sheet, and Home keeps its own pace', async () => {
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 0 })
  const { detail, now, session, startRuntime, version } = await import('../src/shell/runtime.ts')
  Object.assign(session, { start() {} })
  Object.assign(version, { start() {} })
  const state = session.state as Writable<SessionState>
  const home = (due: number | null) => state.set({
    ...state.get(), phase: 'live', available: true, stale: false, viewId: 'home', epoch: 1, model: {
      hc1: {
        label: 'Made-up printer', group: 'health', kind: 'checker', state: 'critical', attributes: {},
        healthReport: { results: [], repair: { status: due ? 'pending' : 'idle', due, auto: true, delay: 5 } },
      },
    },
  })
  startRuntime()
  /** How often the shared time changes in a minute. */
  const pace = () => {
    let changes = -1
    const stop = now.subscribe(() => { changes += 1 })
    for (let step = 0; step < 600; step += 1) mock.timers.tick(100)
    stop()
    return changes
  }
  home(null)
  // Each change comes just after its boundary, so start between two of them.
  mock.timers.tick(100)
  assert.equal(pace(), 4)
  detail.set({ title: 'Health', group: 'health' })
  assert.equal(pace(), 4, 'nothing counts down')
  home(4_000_000)
  assert.equal(pace(), 60, 'a pending repair')
  detail.set(null)
  assert.equal(pace(), 4, 'Home with a pending repair')
  detail.set({ title: 'Lunch', group: 'lunch' })
  assert.equal(pace(), 1, 'another sheet')
  detail.set({ title: 'Health', group: 'health' })
  assert.equal(pace(), 60)
  home(null)
  assert.equal(pace(), 4, 'the repair is off the list')
  mock.timers.reset()
})
