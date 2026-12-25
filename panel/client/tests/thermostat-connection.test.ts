import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { readView } from '../src/core/view-model.ts'

// Who may set a thermostat, from where, and in which session. The shell is a stand-in, and every reading is made up.
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    if (pathname.endsWith('/shell/controls.ts')) {
      return { format: 'module', shortCircuit: true, source: "import { writable } from '../core/store.ts'; export const controls = writable()" }
    }
    if (pathname.endsWith('/shell/runtime.ts')) {
      return { format: 'module', shortCircuit: true, source: `import { writable } from '../core/store.ts'
        export const session = { state: writable({}), give: command => command(3) }, view = writable({ entries: [] }), route = writable({}), detail = writable(null),
          themeOpen = writable(false), arrange = writable({ on: false })` }
    }
    if (/\/core\/card-(epoch|actions)\.ts$/.test(pathname)) {
      return { format: 'module-typescript', shortCircuit: true, source: readFileSync(fileURLToPath(url), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'1'") }
    }
    return next(url, context)
  },
})
const { connectThermostats } = await import('../src/core/thermostat-connection.ts')
const { cardRequest } = await import('../src/core/card-actions.ts')
const runtime = await import('../src/shell/runtime.ts') as unknown as Record<string, { set(value: unknown): void } & { state: { set(value: unknown): void } }>
const { controls } = await import('../src/shell/controls.ts') as unknown as { controls: { set(value: unknown): void } }

const settle = () => new Promise(resolve => setImmediate(resolve))
let calls: { url: string; init: RequestInit }[] = []
let answer: () => Promise<Response>
beforeEach(() => {
  calls = []
  answer = async () => Response.json({ status: 'sent' })
  mock.timers.enable({ apis: ['setTimeout'] })
  mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => { calls.push({ url, init }); return answer() })
  ;(globalThis as Record<string, unknown>).document = { hidden: false }
})
afterEach(() => {
  mock.timers.reset()
  mock.restoreAll()
  delete (globalThis as Record<string, unknown>).document
})

const row = (temperature: number, kind = 'climate') => ({
  label: 'Sample', group: 'climate', kind, state: 'heat', attributes: { temperature },
  details: { keys: [{ op: 'fan', name: 'Fan', now: 'auto', all: [['auto', 'Auto'], ['on', 'On']] }], target: { min: 45, max: 95, step: 0.5, one: true, two: true } },
})
/** The shell as it stands while a view is live. */
function live({ viewId = 'home', epoch = 7, cards = ['climate'], grants = ['a.temperature'], temperature = 70, phase = 'live' }: {
  viewId?: string; epoch?: number; cards?: string[]; grants?: string[]; temperature?: number; phase?: string
} = {}) {
  runtime.route.set({ viewId, kind: viewId === 'home' ? 'home' : 'room' })
  runtime.view.set({ viewId, entries: readView(viewId, { a: row(temperature), b: row(60), c: row(60, 'sensor') }).entries })
  runtime.session.state.set({ viewId, requestedViewId: viewId, phase, available: true, denied: null, stale: phase !== 'live', epoch, grants, cards })
  controls.set({ has: ({ key }: { key: string }) => phase === 'live' && grants.includes(key + '.temperature') })
}
function sheet() {
  const link = connectThermostats()
  let open: readonly string[] = []
  link.open.subscribe(next => { open = next })
  const entry = () => (runtime.view as unknown as { get(): { entries: ReturnType<typeof readView>['entries'] } }).get().entries.find(({ key }) => key === 'a')!
  return { link, open: () => open, entry, asked: () => link.asked.get().a }
}

test('one command names the epoch, the thermostat and the value, on Home and in its room', async () => {
  for (const viewId of ['home', 'rooms/primary']) {
    live({ viewId })
    const { link, open, entry } = sheet()
    assert.deepEqual(open(), ['a'], 'only the one with a grant')
    link.place(entry(), 'temperature', 74)
    await settle()
    const { url, init } = calls.pop()!
    const headers = init.headers as Record<string, string>
    assert.deepEqual([url, init.method, headers['X-Panel-Epoch'], headers['X-Panel-Command'], JSON.parse(String(init.body))],
      ['./assets/card-actions', 'POST', '7', '3', { name: 'climate', body: { op: 'target', key: 'a', mode: 'heat', temperature: 74 } }])
    link.close()
  }
})

test('a viewer, a gateway without the card and a lost link leave nothing to press', async () => {
  for (const state of [{ grants: [] }, { cards: [] }, { cards: ['timer'] }, { phase: 'connecting' }, { grants: ['b.level'] }]) {
    live(state)
    const { link, open, entry } = sheet()
    assert.deepEqual(open(), [], JSON.stringify(state))
    link.place(entry(), 'temperature', 74)
    link.nudge(entry(), 'temperature', 1)
    link.choose(entry(), 'fan', 'on')
    mock.timers.tick(5000)
    link.close()
    await settle()
    assert.equal(calls.length, 0, JSON.stringify(state))
  }
})

test('nothing pressed in one session is sent in the next', async () => {
  live()
  const { link, entry, asked, open } = sheet()
  link.nudge(entry(), 'temperature', 1)
  // The session is replaced between two ticks, with no reading in between.
  live({ epoch: 8 })
  mock.timers.tick(5000)
  await settle()
  assert.equal(calls.length, 0)
  assert.deepEqual([asked().target, asked().note, open()], [{}, 'Not sent. The connection was lost.', ['a']])
  link.nudge(entry(), 'temperature', 1)
  mock.timers.tick(5000)
  await settle()
  assert.equal((calls[0].init.headers as Record<string, string>)['X-Panel-Epoch'], '8')
  link.close()
})

test('a sheet that closes sends what was pressed before, and its answer is no fault', async () => {
  live()
  const { link, entry, asked } = sheet()
  link.nudge(entry(), 'temperature', 1)
  runtime.detail.set(null)
  link.close()
  await settle()
  assert.equal(calls.length, 1)
  // A sheet that opens over it, such as the next one, does not turn an answer into silence.
  const next = sheet()
  next.link.place(next.entry(), 'temperature', 75)
  runtime.detail.set({ group: 'climate' })
  await settle()
  assert.equal(next.asked().note, '')
  assert.equal(asked().busy, true, 'the closed one says no more')
  next.link.close()
})

test('an answer belongs to the sheet that asked, as long as it is open', async () => {
  live()
  const ask = () => {
    runtime.detail.set({ group: 'music' })
    return cardRequest('music', 7, { op: 'read' })
  }
  assert.deepEqual(await ask(), { status: 'sent' })
  for (const next of [{ group: 'music' }, null]) {
    const asked = ask()
    runtime.detail.set(next)
    await assert.rejects(asked, { message: 'unconfirmed' })
  }
  assert.ok(calls.every(({ init }) => !('X-Panel-Command' in init.headers!)), 'a reading belongs to no command')
  runtime.detail.set(null)
})

test('only a thermostat can be set, and a closed sheet follows the session no more', () => {
  live({ grants: ['a.temperature', 'c.temperature'] })
  const { link, open } = sheet()
  assert.deepEqual(open(), ['a'], 'a sensor is none, whatever its grant')
  link.close()
  live({ grants: [] })
  assert.deepEqual(open(), ['a'])
})

test('what the gateway answers is said in words', async () => {
  live()
  const { link, entry, asked } = sheet()
  for (const [status, note] of [
    [422, 'Not changed. The thermostat did not take it.'], [409, 'Not changed. The thermostat is in another mode now.'],
    [403, 'Not sent. Try again.'], [429, 'Not sent. Try again.'], [503, 'Not sent. Try again.'],
    [504, 'Not confirmed yet. That can take a few minutes.'], [500, 'Not confirmed yet. That can take a few minutes.'],
  ] as const) {
    answer = async () => new Response(null, { status })
    link.place(entry(), 'temperature', 80)
    await settle()
    assert.equal(asked().note, note, String(status))
    assert.deepEqual(asked().target, note.startsWith('Not confirmed') ? { temperature: 80 } : {})
    live({ temperature: 80 })
    live({ temperature: 70 })
  }
  answer = async () => { throw new TypeError('network') }
  link.place(entry(), 'temperature', 80)
  await settle()
  assert.equal(asked().note, 'Not confirmed yet. That can take a few minutes.')
  link.close()
})
