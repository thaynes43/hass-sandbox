import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import type { Sheet } from '../src/core/music-sheet.ts'

// Where a speaker may be asked from, and in which session. The shell is a stand-in, and every reading is made up.
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    if (pathname.endsWith('/shell/runtime.ts')) {
      return { format: 'module', shortCircuit: true, source: `import { writable } from '../core/store.ts'
        export const session = { state: writable({}), give: press => { const sent = press(9); session.held.push(sent); return sent }, keeps: () => session.left, held: [] }, route = writable({}), detail = writable(null), assistant = writable(null),
          foreground = writable(true), themeOpen = writable(false), arrange = writable({ on: false })` }
    }
    if (pathname.endsWith('/core/card-epoch.ts')) {
      return { format: 'module-typescript', shortCircuit: true, source: readFileSync(fileURLToPath(url), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'1'") }
    }
    return next(url, context)
  },
})
const { connectMusic } = await import('../src/core/music-connection.ts')
const { homeMusic } = await import('../src/core/music-home.ts')
const sheets = await import('../src/core/music-sheet.ts')
type Shell = Record<string, { set(value: unknown): void } & { state: { set(value: unknown): void } }>
const runtime = await import('../src/shell/runtime.ts') as unknown as Shell

const ROOM = 'rooms/sample'
const player = (letter: string, patch = {}) => ({
  id: 'item_' + letter.repeat(24), home: 'item_' + (letter + '0').repeat(12), revision: letter.repeat(32), label: 'Speaker ' + letter, state: 'playing',
  percent: 40, muted: false, title: 'Song', artist: null, actions: ['pause'], track: { at: 61, of: 245, set: true }, ...patch,
})
const [own, other] = [player('a'), player('b')]
const settle = () => new Promise(resolve => setImmediate(resolve))
let calls: { epoch: string; body: { name: string; body: Record<string, unknown> } }[] = []
let players = [own]
/** The command that each request belongs to. */
let given: string[] = []
beforeEach(() => {
  calls = []
  given = []
  players = [own]
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] })
  mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body))
    const headers = init.headers as Record<string, string>
    calls.push({ epoch: headers['X-Panel-Epoch'], body })
    const number = headers['X-Panel-Command']
    given.push(number)
    await null // on its way
    // As the gateway does once Home is left.
    if ((runtime.session as unknown as { left?: boolean }).left && !number) return new Response(null, { status: 403 })
    return Response.json(body.body.op === 'read' ? { players } : { sent: true })
  })
  Object.assign(globalThis, { document: { hidden: false }, window: Object.assign(globalThis, { location: { origin: 'https://panel.test' } }) })
  runtime.detail.set({ key: own.id })
  runtime.themeOpen.set(false)
  runtime.assistant.set(null)
})
afterEach(() => {
  Object.assign(runtime.session, { left: false })
  mock.timers.reset()
  mock.restoreAll()
})
/** The shell as it stands while a view is live. */
function live({ viewId = ROOM, epoch = 7, cards = ['music'], grants = ['a.volume'], phase = 'live' } = {}) {
  runtime.route.set({ viewId, kind: viewId === 'home' ? 'home' : 'room' })
  runtime.session.state.set({ viewId, requestedViewId: viewId, phase, available: true, denied: null, stale: phase !== 'live', epoch, grants, cards })
}
function sheet(place?: string) {
  const link = connectMusic(own.id, place)
  let now!: Sheet
  link.subscribe(value => { now = value })
  const close = link.open()
  return { link, close, now: () => now }
}

test('a room asks for its speaker under its own epoch, every three seconds, and only while its sheet is open', async () => {
  live()
  const [begun, ended] = [mock.method(globalThis, 'setInterval'), mock.method(globalThis, 'clearInterval')]
  const { close, now } = sheet(ROOM)
  await settle()
  assert.deepEqual(calls, [{ epoch: '7', body: { name: 'music', body: { op: 'read' } } }])
  assert.equal(now().current?.label, 'Speaker a')
  mock.timers.tick(3000)
  await settle()
  assert.equal(calls.length, 2)
  close()
  assert.deepEqual([begun.mock.callCount(), ended.mock.calls.map(call => call.arguments[0])], [1, begun.mock.calls.map(call => call.result)], 'nothing wakes the page any more')
  mock.timers.tick(30_000)
  live({ epoch: 8 })
  await settle()
  assert.deepEqual([calls.length, now().current], [2, undefined])
})

test('a room without the card, a display without grants, another view and a covered sheet ask nothing', async () => {
  for (const state of [{ cards: [] }, { cards: ['climate'] }, { grants: [] }, { viewId: 'home' }, { viewId: 'rooms/other' }, { phase: 'syncing' }]) {
    live(state)
    const { close } = sheet(ROOM)
    mock.timers.tick(6000)
    await settle()
    close()
    assert.deepEqual(calls, [], JSON.stringify(state))
  }
  live()
  for (const [name, covers] of [['themeOpen', true], ['assistant', {}], ['detail', { key: 'another' }]] as const) {
    const { close, link, now } = sheet(ROOM)
    await settle()
    const [before, current] = [calls.length, now().current!]
    runtime[name].set(covers)
    link.seek(current, 200)
    mock.timers.tick(6000)
    await settle()
    assert.equal(calls.length, before, name)
    close()
    runtime.themeOpen.set(false)
    runtime.assistant.set(null)
    runtime.detail.set({ key: own.id })
  }
})

test('Home asks without waiting for the name of the card, as it always did', async () => {
  live({ viewId: 'home', cards: [] })
  const { close } = sheet()
  await settle()
  close()
  assert.equal(calls.length, 1)
})

test('what is pressed in a room goes out under its epoch, once', async () => {
  live()
  const { close, link, now } = sheet(ROOM)
  await settle()
  link.seek(now().current!, 200)
  await settle()
  close()
  const sent = calls.filter(({ body }) => body.body.op !== 'read')
  assert.deepEqual(sent, [{ epoch: '7', body: { name: 'music', body: { op: 'seek', player: own.id, seconds: 200, revision: own.revision } } }])
})

test("a room's answer keeps the other speakers of the last one", async () => {
  live({ viewId: 'home' })
  players = [own, other]
  const home = sheet()
  await settle()
  home.close()
  live()
  players = [player('a', { state: 'paused' })]
  const room = sheet(ROOM)
  await settle()
  room.close()
  assert.deepEqual(sheets.lastPlayers.map(({ label, state }) => [label, state]), [['Speaker a', 'paused'], ['Speaker b', 'playing']])
})

test('a press on the card of Home goes out whatever covers Home before the first reading, and never for another session', async () => {
  const session = runtime.session as unknown as { left?: boolean; held: Promise<unknown>[] }
  const room = { viewId: 'home', requestedViewId: ROOM, phase: 'syncing', available: true, denied: null, stale: false, epoch: 7, grants: undefined, cards: [] }
  const leave = (left: boolean) => {
    runtime.route.set({ viewId: ROOM, kind: 'room' })
    session.left = left
    runtime.session.state.set(room)
  }
  const covers: Record<string, [() => void, boolean]> = {
    'a sheet': [() => runtime.detail.set({ key: 'another' }), true],
    'the theme': [() => runtime.themeOpen.set(true), true],
    'a room': [() => leave(true), true],
    'a room, too long ago': [() => leave(false), false],
    'Music Assistant': [() => runtime.assistant.set({}), false],
    'another session': [() => live({ viewId: 'home', epoch: 8 }), false],
  }
  for (const [name, [cover, sent]] of Object.entries(covers)) {
    Object.assign(session, { left: false, held: [] })
    calls = []
    given = []
    runtime.themeOpen.set(false)
    runtime.assistant.set(null)
    runtime.detail.set(null)
    live({ viewId: 'home' })
    const told: string[] = []
    const home = homeMusic(own.id, (_, text) => told.push(text))
    home.press({ ...own, id: '' } as unknown as Parameters<typeof home.press>[0], 'pause', undefined, Date.now(), () => true)
    assert.equal(session.held.length, 1)
    cover()
    await session.held[0]
    await settle()
    // The card has read by itself before the press. In a room that is refused, so the press reads as well, by its number.
    const asked = calls.map(({ body }, at) => `${body.body.op} ${given[at] ?? ''}`)
    if (sent) assert.deepEqual(asked.slice(0, asked.indexOf('pause 9') + 1), ['read ', ...(name === 'a room' ? ['read 9'] : []), 'pause 9'], name)
    const writes = calls.filter(({ body }) => body.body.op === 'pause')
    assert.deepEqual(writes.map(({ epoch }) => epoch), sent ? ['7'] : [], name)
    if (!sent) assert.ok(told.includes('Not sent · try again') || told.includes('Controls unavailable'), name)
    // Covered, the card asks nothing by itself once its press has gone.
    const { length } = calls
    mock.timers.tick(6000)
    await settle()
    if (name !== 'another session') assert.equal(calls.length, length, name)
    home.close()
  }
})
