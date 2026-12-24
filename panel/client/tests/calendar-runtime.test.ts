import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import type { SessionState } from '../src/core/session.ts'
import type { Writable } from '../src/core/store.ts'

// What the page shows and keeps: a sheet with content, or only the words that it could not load.
const shows = { content: true }
const kept = new Map<string, string>()
Object.assign(globalThis, { testPage: {
  querySelector: () => shows.content ? {} : null,
  sessionStorage: { getItem: (key: string) => kept.get(key), setItem: (key: string, value: string) => kept.set(key, value), removeItem: (key: string) => kept.delete(key) },
} })

// Load the real shell subscription without starting the browser or opening a socket. A query loads it anew, as a new page does.
registerHooks({
  load(url, context, next) {
    if (!/\/shell\/runtime\.ts(\?|$)/.test(url)) return next(url, context)
    const source = readFileSync(new URL(url), 'utf8')
      .replace("declare const __PANEL_VERSION__: string", "const __PANEL_VERSION__ = 'test'")
      .replace('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
    return { format: 'module-typescript', shortCircuit: true, source: `
      const { testPage } = globalThis
      const document = { hidden: false, documentElement: { setAttribute() {} }, querySelector: testPage.querySelector }
      const window = { location: { hash: '', search: '', href: 'https://panel.test/', replace() {} }, sessionStorage: testPage.sessionStorage }
      ${source}` }
  },
})

test('garage stays open for live updates and closes before another session can inherit it', async () => {
  const { detail, session } = await import('../src/shell/runtime.ts')
  const state = session.state as Writable<SessionState>
  const viewer: SessionState = {
    ...state.get(), phase: 'live', available: true, stale: false, viewId: 'home', model: {}, epoch: 1,
  }
  const wall = { ...viewer, grants: ['lamp.set'] }
  const sheet = { title: 'Garage', group: 'garage' }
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
  // to the sheet, so it stays. A loss closes it as before.
  state.set({ ...wall, epoch: null, phase: 'offline', stale: true, grants: undefined })
  detail.set(sheet)
  state.set({ ...wall, epoch: 3 })
  assert.equal(detail.get(), sheet)
  state.set({ ...wall, epoch: null, phase: 'offline', stale: true, grants: undefined })
  assert.equal(detail.get(), null)
  // One that could not load shows nothing of the old session. It waits for its file.
  state.set(wall)
  shows.content = false
  detail.set(sheet)
  state.set({ ...wall, epoch: null, phase: 'offline', stale: true, grants: undefined })
  state.set({ ...wall, epoch: 4 })
  assert.equal(detail.get(), sheet)
  shows.content = true
  state.set({ ...wall, epoch: 5 })
  assert.equal(detail.get(), null)
  for (const stays of ['lunch', 'movies']) {
    state.set({ ...wall, epoch: null, phase: 'offline', stale: true, grants: undefined })
    detail.set({ title: stays, group: stays })
    state.set(viewer)
    assert.equal(detail.get()?.group, stays)
  }
})

test('a sheet from before a reload opens once, with the first live session', async () => {
  const keep = JSON.stringify({ title: 'Music', group: 'music' })
  let pages = 0
  const page = async () => {
    kept.set('panel.sheet', keep)
    const runtime = await import(`../src/shell/runtime.ts?page=${pages++}`) as typeof import('../src/shell/runtime.ts')
    assert.equal(kept.size, 0, 'the page after this one gets it only from this one')
    const state = runtime.session.state as Writable<SessionState>
    const live: SessionState = { ...state.get(), phase: 'live', available: true, stale: false, viewId: 'home', model: {}, epoch: 1, grants: ['lamp.set'] }
    return { ...runtime, live, set: (change: object = {}) => state.set({ ...live, model: {}, ...change }) }
  }
  const down = { phase: 'offline', stale: true, available: false, epoch: null, grants: undefined, model: null } as const

  // The link drops again before the first session. Then it opens, and a later session does not open it again.
  const { detail, set } = await page()
  set(down)
  assert.equal(detail.get(), null)
  set()
  assert.deepEqual(detail.get(), { title: 'Music', group: 'music' })
  set(down)
  set({ epoch: 2 })
  assert.deepEqual(detail.get(), { title: 'Music', group: 'music' })
  detail.set(null)
  set(down)
  set({ epoch: 3 })
  assert.equal(detail.get(), null)

  // The page loads again before that session. Then the next one opens the sheet. One with its content is not kept.
  type Watcher = { options: { reload(target: string, attempt: number): void } }
  for (const [stage, content, left] of [['waiting', true, keep], ['lost', false, keep], ['open', true, undefined]] as const) {
    const last = await page()
    last.set(down)
    if (stage !== 'waiting') last.set()
    shows.content = content
    ;(last.version as unknown as Watcher).options.reload('next', 1)
    shows.content = true
    assert.equal(kept.get('panel.sheet'), left, stage)
    kept.clear()
  }

  // Another sheet, another view and a refusal each end the wait.
  for (const end of [
    (now: Awaited<ReturnType<typeof page>>) => now.detail.set({ title: 'Lunch', group: 'lunch' }),
    (now: Awaited<ReturnType<typeof page>>) => now.dismissLayers(),
    (now: Awaited<ReturnType<typeof page>>) => now.set({ ...down, denied: true }),
  ]) {
    const next = await page()
    next.set(down)
    end(next)
    next.set()
    assert.notEqual(next.detail.get()?.group, 'music')
    next.detail.set(null)
    next.set({ epoch: 2 })
    assert.equal(next.detail.get(), null)
  }
})

for (const group of ['calendar', 'movies']) {
  test(`the ${group} sheet stays open over a lost connection, a new session and other rights, but not over a refusal`, async () => {
    const { detail, session } = await import('../src/shell/runtime.ts')
    const state = session.state as Writable<SessionState>
    const wall: SessionState = {
      ...state.get(), phase: 'live', available: true, stale: false, viewId: 'home', model: {}, epoch: 1, grants: ['lamp.set'],
    }
    const sheet = { title: group, group }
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
}
