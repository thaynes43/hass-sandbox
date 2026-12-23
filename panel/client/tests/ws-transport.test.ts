import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { ReadOnlyPanelSession } from '../src/core/session.ts'
import { ASK_MS, createWsConnect } from '../src/core/ws-transport.ts'
import { read, snapshot } from './helpers.ts'

/** The browser's own WebSocket: it reports by event, and a closed attempt ends with 1006. */
class FakeSocket extends EventTarget {
  static readonly CONNECTING = 0
  static all: FakeSocket[] = []
  static get last(): FakeSocket { return FakeSocket.all.at(-1)! }
  readyState = 0
  sent: { type: string, requestId: string }[] = []
  readonly url: string
  constructor(url: string) {
    super()
    this.url = url
    FakeSocket.all.push(this)
  }
  send(text: string): void { this.sent.push(JSON.parse(text)) }
  close(): void { if (this.readyState < 2) this.end(this.readyState ? 1005 : 1006) }
  open(): void {
    this.readyState = 1
    this.dispatchEvent(new Event('open'))
  }
  end(code: number): void {
    this.readyState = 3
    this.dispatchEvent(Object.assign(new Event('close'), { code }))
  }
  /** Answers the hello with Home. */
  answer(): void {
    this.open()
    this.dispatchEvent(Object.assign(new Event('message'), { data: JSON.stringify(snapshot(this.sent[0].requestId, 'home', 1)) }))
  }
}

type Reply = () => Promise<{ status: number }>
const status = (code: number): Reply => async () => ({ status: code })
const lost: Reply = async () => { throw new TypeError('Failed to fetch') }
let reply = lost
let asked = 0
let limit = new AbortController()
const before = { WebSocket: globalThis.WebSocket, fetch: globalThis.fetch }

beforeEach(() => {
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 })
  FakeSocket.all = []
  reply = lost
  asked = 0
  mock.method(AbortSignal, 'timeout', (ms: number) => {
    assert.equal(ms, ASK_MS)
    limit = new AbortController()
    return limit.signal
  })
  Object.assign(globalThis, {
    WebSocket: FakeSocket,
    fetch: (path: string, init: RequestInit) => {
      assert.deepEqual([path, init.method, init.cache, init.redirect], ['/session', 'HEAD', 'no-store', 'error'])
      asked += 1
      return reply()
    },
  })
})
afterEach(() => {
  Object.assign(globalThis, before)
  mock.restoreAll()
  mock.timers.reset()
})

/** Lets the answer to a plain request arrive. */
const settle = async () => { for (let i = 0; i < 10; i++) await Promise.resolve() }
const pass = async (ms: number) => {
  for (; ms > 0; ms -= 50) {
    mock.timers.tick(50)
    await settle()
  }
}
function boot() {
  const session = new ReadOnlyPanelSession({ connect: createWsConnect(), random: () => 1 })
  session.start()
  return { session, state: () => read(session.state) }
}
/** A live display whose gateway goes away, as a restart or a severed link ends it. */
async function dropped() {
  const panel = boot()
  FakeSocket.last.answer()
  assert.equal(panel.state().phase, 'live')
  FakeSocket.last.end(1012)
  await pass(250)
  FakeSocket.last.end(1006)
  await settle()
  assert.deepEqual([FakeSocket.all.length, asked], [2, 1])
  return panel
}

test('the first attempt of a page is a socket at once, with no request before it', () => {
  const { state } = boot()
  assert.deepEqual(FakeSocket.all.map((socket) => socket.url), ['/ws'])
  FakeSocket.last.answer()
  assert.equal(state().phase, 'live')
  assert.equal(asked, 0)
})

test('while the gateway is down the display asks, opens no socket, and is live with the first yes', async () => {
  const { state } = await dropped()
  await pass(60_000)
  assert.equal(FakeSocket.all.length, 2, 'one socket in the whole drop')
  assert.ok(asked >= 30 && asked <= 33, `about one request in two seconds, not ${asked}`)
  assert.deepEqual([state().stale, state().denied], [true, false])

  reply = status(204)
  const before = asked
  await pass(2000)
  assert.deepEqual([FakeSocket.all.length, asked], [3, before + 1])
  FakeSocket.last.answer()
  assert.equal(state().phase, 'live')
})

test('an error or a page from a proxy counts as down, and only a 401 as signed out', async () => {
  const { state } = await dropped()
  for (const code of [502, 503, 200, 304, 403, 404, 500]) {
    reply = status(code)
    const before = asked
    await pass(4000)
    assert.ok(asked > before)
    assert.deepEqual([FakeSocket.all.length, state().denied], [2, false], String(code))
    assert.ok(state().model, 'the last readings stay')
  }
  reply = status(401)
  await pass(2000)
  assert.deepEqual([FakeSocket.all.length, state().denied, state().model], [2, true, null])

  // It is signed in again: the next request finds out.
  reply = status(204)
  await pass(2000)
  FakeSocket.last.answer()
  assert.deepEqual([FakeSocket.all.length, state().denied, state().phase], [3, false, 'live'])
})

test('a gateway that answers but refuses the socket is tried at the usual pace and is not a sign-out', async () => {
  const { state } = await dropped()
  reply = status(204)
  await pass(500)
  const made: number[] = []
  for (let time = 0; time < 60_000; time += 50) {
    if (FakeSocket.last.readyState === 0) {
      made.push(time)
      const before = asked
      FakeSocket.last.end(1006)
      await settle()
      assert.equal(asked, before + 1, 'one request for each refused socket')
      assert.equal(state().denied, false)
      assert.ok(state().model)
    }
    await pass(50)
  }
  const waits = made.slice(1).map((time, i) => time - made[i])
  assert.deepEqual(waits.slice(0, 3), [1000, 2000, 2000])
  assert.ok(waits.slice(1).every((wait) => wait === 2000), String(waits))
})

test('a request without an answer ends at its own limit, and a socket with a connection of its own follows', async () => {
  const { state } = await dropped()
  reply = () => new Promise((_, reject) => limit.signal.addEventListener('abort', () => reject(limit.signal.reason)))
  await pass(500)
  assert.deepEqual([FakeSocket.all.length, asked], [2, 2])
  limit.abort()
  await settle()
  assert.deepEqual([state().phase, state().denied], ['offline', false])
  await pass(1000)
  assert.deepEqual([FakeSocket.all.length, asked], [3, 2])

  // The link refuses again: from here the display asks.
  reply = lost
  FakeSocket.last.end(1006)
  await settle()
  await pass(10_000)
  assert.equal(FakeSocket.all.length, 3)
  assert.ok(asked > 5)
})

test('on a silent link each attempt is a socket of its own, given up in time, and nothing is asked', async () => {
  const { state } = boot()
  FakeSocket.last.answer()
  await pass(65_000)
  // Eight seconds without a word, then five for each attempt and at most two before the next.
  assert.deepEqual([FakeSocket.all.length, asked], [10, 0])
  assert.deepEqual(FakeSocket.all.map((socket) => socket.readyState), [...Array(9).fill(3), 0])
  FakeSocket.last.answer()
  assert.equal(state().phase, 'live')
})

test('wake asks at once, and a stopped session opens nothing when a late yes arrives', async () => {
  const { session } = await dropped()
  await pass(10_000)
  reply = status(204)
  const before = asked
  session.wake()
  assert.equal(asked, before + 1, 'without waiting for the timer')
  session.stop()
  await settle()
  assert.equal(FakeSocket.all.length, 2)
})
