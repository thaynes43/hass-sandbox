import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { afterEach, beforeEach, test } from 'node:test'
import type { CamerasProps } from './cameras/mount.ts'

// Connected camera entry (OP1280). Every key, label and byte here is made up, `fetch` is a fake
// and the grid is a stub: nothing leaves the process and nothing is drawn.
const ORIGIN = 'http://panel.test'
const ROUTES = `${ORIGIN}/media/cameras`

interface Call {
  url: string
  init: RequestInit
}
type Reply = (call: Call) => Response | Promise<Response>

const calls: Call[] = []
const mounts: { target: unknown; props: CamerasProps }[] = []
const page = { origin: ORIGIN, protocol: 'http:' }
const fakeDocument = {}
const state = { reply: null as Reply | null, unmounts: 0, mountError: null as Error | null, canceled: 0 }

class FakeElement {
  isConnected = true
  ownerDocument: unknown = fakeDocument
}

Object.assign(globalThis, {
  window: { location: page },
  document: fakeDocument,
  HTMLElement: FakeElement,
  fetch: async (url: unknown, init: RequestInit = {}): Promise<Response> => {
    assert.equal(typeof url, 'string')
    const call = { url: url as string, init }
    calls.push(call)
    init.signal?.throwIfAborted()
    if (!state.reply) throw new Error('no reply was set')
    return state.reply(call)
  },
  mountConnectedCameras: (target: unknown, props: CamerasProps) => {
    if (state.mountError) throw state.mountError
    mounts.push({ target, props })
    return async () => void (state.unmounts += 1)
  },
})

// The real mount needs a DOM and a compiled component, and the stylesheet is not a module here.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === './cameras/mount.ts' && context.parentURL?.endsWith('/tests/camera-connected.ts')) {
      const stub = 'export const mountCameras = (target, props) => globalThis.mountConnectedCameras(target, props)'
      return { url: `data:text/javascript,${encodeURIComponent(stub)}`, shortCircuit: true }
    }
    if (specifier.endsWith('.css')) return { url: 'data:text/javascript,export{}', shortCircuit: true }
    return nextResolve(specifier, context)
  },
})

const { openCameras } = await import('./camera-connected.ts')

const BYTES = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0xff, 0xd9])
const NINE = Array.from({ length: 9 }, (_, index) => ({ id: `feed${index}`, label: `Synthetic ${index + 1}` }))
const KEYS = NINE.map((camera) => camera.id)

interface Shape {
  status?: number
  headers?: Record<string, string>
  chunks?: Uint8Array[] | null
  type?: string
  redirected?: boolean
  url?: string
}

function reply(call: Call, shape: Shape = {}): Response {
  const { status = 200, headers = {}, chunks = null, type = 'basic', redirected = false, url = call.url } = shape
  const body =
    chunks &&
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(chunk)
        controller.close()
      },
      cancel: () => void (state.canceled += 1),
    })
  return { status, headers: new Headers(headers), body, type, redirected, url } as unknown as Response
}

const STILL = { 'content-type': 'image/jpeg', 'content-length': String(BYTES.length), 'cache-control': 'no-store' }

/** Accepts every demand and answers every still with the same eight bytes. */
const gateway: Reply = (call) =>
  call.init.method === 'POST' ? reply(call, { status: 204 }) : reply(call, { headers: STILL, chunks: [BYTES] })

/** A gateway that answers every still with `shape`. */
const answering = (shape: Shape): Reply => (call) => (call.init.method === 'POST' ? reply(call, { status: 204 }) : reply(call, shape))

const target = (): HTMLElement => new FakeElement() as unknown as HTMLElement
const posted = (call: Call): unknown => JSON.parse(call.init.body as string)
const stops: (() => Promise<void>)[] = []
async function open(epoch = 7, cameras: unknown = NINE, home: unknown = () => {}, at: unknown = target()) {
  const stop = await openCameras(at as HTMLElement, epoch, cameras as typeof NINE, home as () => void)
  stops.push(stop)
  return stop
}

beforeEach(() => {
  calls.length = 0
  mounts.length = 0
  Object.assign(page, { origin: ORIGIN, protocol: 'http:' })
  Object.assign(state, { reply: gateway, unmounts: 0, mountError: null, canceled: 0 })
})

// A test that fails part way does not leave the page's one view held for the next.
afterEach(async () => {
  state.reply = gateway
  for (const stop of stops.splice(0)) await stop().catch(() => {})
})

test('the entry is installed on the page and imports the shipped stylesheet', () => {
  assert.equal((globalThis as unknown as { window: { openCameras: unknown } }).window.openCameras, openCameras)
  const source = readFileSync(new URL('./camera-connected.ts', import.meta.url), 'utf8')
  assert.match(source, /^import '\.\.\/src\/styles\/app\.css'$/m)
  assert.equal(source.match(/\bfetch\(/g)?.length, 2)
  assert.doesNotMatch(source, /localStorage|sessionStorage|indexedDB|cookie|caches\.|keepalive|sendBeacon|WebSocket|EventSource|setInterval|location\.(href|assign|replace)|referrerPolicy/)
})

test('inputs that are not exactly a target, an epoch, plain cameras and a callback are refused before any request', async () => {
  const away = Object.assign(new FakeElement(), { isConnected: false })
  const foreign = Object.assign(new FakeElement(), { ownerDocument: {} })
  for (const at of [null, {}, 'body', away, foreign]) await assert.rejects(open(7, NINE, () => {}, at), TypeError)
  for (const epoch of [0, -1, 1.5, NaN, Infinity, 2 ** 53, '7', null, undefined, 7n]) {
    await assert.rejects(openCameras(target(), epoch as number, NINE, () => {}), TypeError)
  }
  const one = { id: 'feed0', label: 'Synthetic 1' }
  const cameras: unknown[] = [
    null,
    'feed0',
    {},
    [],
    [...NINE, { id: 'feed9', label: 'Synthetic 10' }],
    [one, one],
    [null],
    ['feed0'],
    Array(2),
    [{ id: 'feed0' }],
    [{ ...one, url: `${ORIGIN}/media/cameras/feed0` }],
    [Object.create(one)],
    [new (class Camera { id = 'feed0'; label = 'Synthetic 1' })()],
    [{ id: 7, label: 'Synthetic 1' }],
    [{ id: 'feed0', label: 7 }],
    [{ id: 'feed0', label: '  ' }],
    [{ id: 'feed0', label: 'x'.repeat(81) }],
  ]
  for (const id of ['', '.', '..', '../ws', 'feed0/x', 'feed0?x=1', 'feed0#x', '%66eed0', 'feed 0', 'feed0\n', '//other.test/x', 'http://other.test/x', '\\other', 'x'.repeat(65)]) {
    cameras.push([{ id, label: 'Synthetic 1' }])
  }
  for (const list of cameras) await assert.rejects(open(7, list), TypeError)
  for (const home of [null, undefined, 'home', {}]) await assert.rejects(openCameras(target(), 7, NINE, home as () => void), TypeError)
  for (const location of [{ origin: 'null', protocol: 'file:' }, { origin: 'null', protocol: 'http:' }, { origin: 'blob:x', protocol: 'blob:' }]) {
    Object.assign(page, location)
    await assert.rejects(open(), TypeError)
  }
  assert.equal(calls.length, 0)
  assert.equal(mounts.length, 0)
})

test('legal camera labels can use all 80 code points, including supplementary characters', async () => {
  const label = 'Camera 📷'.padEnd(81, 'x')
  assert.equal(Array.from(label).length, 80)
  const stop = await open(7, [{ id: 'feed0', label }])
  assert.equal(mounts[0].props.cameras[0].label, label)
  await stop()
})

test('demand is accepted before the grid is mounted, and stop removes it once', async () => {
  const order: string[] = []
  state.reply = async (call) => {
    order.push(`${call.init.method} ${mounts.length}`)
    return gateway(call)
  }
  let homes = 0
  const at = target()
  const cameras = structuredClone(NINE)
  const stop = await openCameras(at, 7, cameras, () => void (homes += 1))

  assert.deepEqual(order, ['POST 0'])
  assert.equal(mounts.length, 1)
  assert.equal(mounts[0].target, at)
  assert.deepEqual(mounts[0].props.cameras, NINE)
  assert.notEqual(mounts[0].props.cameras, cameras)
  const [first] = calls
  assert.equal(first.url, ROUTES)
  assert.equal(first.init.body, `{"epoch":7,"keys":${JSON.stringify(KEYS)}}`)
  assert.deepEqual(first.init.headers, { 'Content-Type': 'application/json' })
  const { mode, credentials, cache, redirect } = first.init
  assert.deepEqual({ mode, credentials, cache, redirect }, { mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error' })
  assert.ok(first.init.signal instanceof AbortSignal)

  // One view at a time, and the refusal asks the gateway nothing.
  await assert.rejects(open(), /already open/)
  assert.equal(calls.length, 1)

  // The grid's own callbacks: a selection changes no demand, and an idle exit reaches the caller.
  mounts[0].props.select('feed3')
  mounts[0].props.select(null)
  mounts[0].props.home()
  assert.equal(homes, 1)
  assert.equal(calls.length, 1)

  const closing = stop()
  assert.equal(stop(), closing)
  await closing
  await stop()
  assert.equal(state.unmounts, 1)
  assert.equal(calls.length, 2)
  assert.equal(calls[1].url, ROUTES)
  assert.equal(calls[1].init.method, 'POST')
  assert.deepEqual(posted(calls[1]), { epoch: 7, keys: [] })
  assert.equal(calls[1].init.signal?.aborted, false)

  // Nothing reaches the caller or the gateway from a view that has stopped.
  mounts[0].props.home()
  assert.equal(homes, 1)
  await assert.rejects(mounts[0].props.load('feed0', new AbortController().signal))
  assert.equal(calls.length, 2)

  // The page can open the view again, with fewer cameras and a later epoch.
  const again = await open(8, [{ id: 'cam_side-2', label: 'Side' }])
  assert.deepEqual(posted(calls[2]), { epoch: 8, keys: ['cam_side-2'] })
  await again()
  assert.deepEqual(posted(calls[3]), { epoch: 8, keys: [] })
})

test('a still is asked for by key and epoch on the page origin and returned as the bytes declared', async () => {
  const stop = await open(Number.MAX_SAFE_INTEGER)
  const { load } = mounts[0].props
  state.reply = answering({ headers: { ...STILL, 'content-type': 'Image/JPEG', 'cache-control': 'private, No-Store' }, chunks: [BYTES.slice(0, 3), BYTES.slice(3)] })
  const blob = await load('feed4', new AbortController().signal)

  assert.equal(blob.type, 'image/jpeg')
  assert.deepEqual(new Uint8Array(await blob.arrayBuffer()), BYTES)
  const { url, init } = calls[1]
  assert.equal(url, `${ROUTES}/feed4`)
  assert.equal(init.method, 'GET')
  assert.deepEqual(init.headers, { Accept: 'image/jpeg', 'X-Panel-Epoch': '9007199254740991' })
  assert.equal(init.body, undefined)
  const { mode, credentials, cache, redirect } = init
  assert.deepEqual({ mode, credentials, cache, redirect }, { mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error' })

  // A key the view did not open with, or a call without the grid's signal, asks the gateway nothing.
  await assert.rejects(load('feed9', new AbortController().signal))
  await assert.rejects(load(`${ORIGIN}/ws`, new AbortController().signal))
  await assert.rejects(load('feed0', undefined as unknown as AbortSignal))
  assert.equal(calls.length, 2)
  await stop()
})

test('an answer that is not a direct, complete, uncached JPEG of the declared length is refused once', async () => {
  const stop = await open()
  const { load } = mounts[0].props
  const big = new Uint8Array(300_001)
  const refused: Shape[] = [
    { status: 204, headers: STILL, chunks: [BYTES] },
    { status: 206, headers: STILL, chunks: [BYTES] },
    { status: 304, headers: STILL, chunks: [BYTES] },
    { status: 403, headers: STILL, chunks: [BYTES] },
    { status: 404 },
    { status: 409, headers: { 'content-type': 'application/json' }, chunks: [BYTES] },
    { headers: STILL, chunks: [BYTES], redirected: true },
    { headers: STILL, chunks: [BYTES], type: 'cors' },
    { headers: STILL, chunks: [BYTES], type: 'opaque' },
    { headers: STILL, chunks: [BYTES], url: `${ROUTES}/feed1` },
    { headers: STILL, chunks: [BYTES], url: 'http://other.test/media/cameras/feed0' },
    { headers: STILL, chunks: null },
    { headers: { ...STILL, 'content-type': 'image/png' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-type': 'image/jpeg; charset=utf-8' }, chunks: [BYTES] },
    { headers: { 'content-length': '8', 'cache-control': 'no-store' }, chunks: [BYTES] },
    { headers: { 'content-type': 'image/jpeg', 'cache-control': 'no-store' }, chunks: [BYTES] },
    { headers: { 'content-type': 'image/jpeg', 'content-length': '8' }, chunks: [BYTES] },
    { headers: { ...STILL, 'cache-control': 'max-age=60' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-encoding': 'gzip' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '0' }, chunks: [] },
    { headers: { ...STILL, 'content-length': '08' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '+8' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '8.0' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '8e0' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '8, 8' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '300001' }, chunks: [big] },
    { headers: { ...STILL, 'content-length': '7' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '9' }, chunks: [BYTES] },
    { headers: { ...STILL, 'content-length': '4' }, chunks: [BYTES.slice(0, 4), big] },
  ]
  for (const [index, shape] of refused.entries()) {
    state.reply = answering(shape)
    await assert.rejects(load('feed0', new AbortController().signal), /^Error: cameras: still/, `case ${index}`)
    // One request per load: a refusal is never asked again here.
    assert.equal(calls.length, index + 2, `case ${index}`)
  }
  // A refused body is given up, not read, whenever there is one that is not yet exhausted.
  assert.ok(state.canceled >= 11)

  // The limit itself is a still.
  const most = new Uint8Array(300_000)
  state.reply = answering({ headers: { ...STILL, 'content-length': '300000' }, chunks: [most] })
  assert.equal((await load('feed0', new AbortController().signal)).size, 300_000)
  await stop()
})

test('the grid signal and stop both abort a still in flight', async () => {
  const stop = await open()
  const { load } = mounts[0].props
  const pending: Reply = (call) =>
    new Promise<Response>((_, reject) => {
      const { signal } = call.init
      signal?.addEventListener('abort', () => reject(signal.reason), { once: true })
    })

  state.reply = (call) => (call.init.method === 'POST' ? gateway(call) : pending(call))
  const grid = new AbortController()
  const first = load('feed0', grid.signal)
  grid.abort()
  await assert.rejects(first)
  assert.equal(calls[1].init.signal?.aborted, true)

  const second = load('feed1', new AbortController().signal)
  assert.equal(calls[2].init.signal?.aborted, false)
  await stop()
  await assert.rejects(second)
  assert.equal(calls[2].init.signal?.aborted, true)
  // The withdrawal is its own request and is not aborted with the view.
  assert.deepEqual(posted(calls[3]), { epoch: 7, keys: [] })
  assert.equal(calls[3].init.signal?.aborted, false)

  const gone = new AbortController()
  gone.abort()
  await assert.rejects(mounts[0].props.load('feed2', gone.signal))
  assert.equal(calls.length, 4)
})

test('an unconfirmed demand mounts nothing and sends only a withdrawal', async () => {
  const refusals: Reply[] = [
    (call) => reply(call, { status: 200 }),
    (call) => reply(call, { status: 202 }),
    (call) => reply(call, { status: 403 }),
    (call) => reply(call, { status: 409, chunks: [BYTES] }),
    (call) => reply(call, { status: 204, redirected: true }),
    (call) => reply(call, { status: 204, type: 'opaqueredirect' }),
    (call) => reply(call, { status: 204, url: `${ORIGIN}/media/other` }),
    () => {
      throw new TypeError('Failed to fetch')
    },
  ]
  for (const [index, refusal] of refusals.entries()) {
    state.reply = (call) => call.init.body === JSON.stringify({ epoch: 7, keys: [] }) ? gateway(call) : refusal(call)
    await assert.rejects(open(), `case ${index}`)
    assert.equal(calls.length, 2 * (index + 1), `case ${index}`)
    assert.deepEqual(posted(calls[2 * index + 1]), { epoch: 7, keys: [] })
  }
  assert.equal(mounts.length, 0)
  assert.equal(state.canceled, 1)

  // A refusal does not hold the page's one view.
  state.reply = gateway
  await (await open())()
  assert.equal(mounts.length, 1)
})

test('a view that cannot be mounted withdraws the demand it made', async () => {
  state.mountError = new Error('synthetic mount failure')
  await assert.rejects(open(), /synthetic mount failure/)
  assert.deepEqual(calls.map(posted), [{ epoch: 7, keys: KEYS }, { epoch: 7, keys: [] }])

  state.mountError = null
  const at = target()
  state.reply = (call) => {
    Object.assign(at, { isConnected: false })
    return gateway(call)
  }
  await assert.rejects(open(7, NINE, () => {}, at), /target removed/)
  assert.equal(mounts.length, 0)
  assert.deepEqual(posted(calls[3]), { epoch: 7, keys: [] })

  state.reply = gateway
  await (await open())()
})

test('stop reports a withdrawal the gateway refused, after the grid is gone, and frees the page', async () => {
  const stop = await open()
  state.reply = (call) => reply(call, { status: 403 })
  const closing = stop()
  await assert.rejects(closing, /demand refused/)
  assert.equal(stop(), closing)
  assert.equal(state.unmounts, 1)
  assert.equal(calls.length, 2)

  state.reply = gateway
  await (await open())()
  assert.equal(state.unmounts, 2)
})
