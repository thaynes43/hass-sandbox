import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { playCamera } from '../src/views/camera-video.ts'

// No DOM, decoders or network. The payload is arbitrary bytes, not video.
const line = 'avc1.64001F,mp4a.40.2\n'
const bytes = (text: string) => new TextEncoder().encode(text)
const mime = 'application/octet-stream'
const wall = ['west', 'south', 'north', 'east', 'one', 'two', 'three', 'four', 'five']

let now = 0
beforeEach(() => {
  // Each case starts beyond the previous display cooldown.
  now += 1_000_000
  mock.timers.enable({ apis: ['setTimeout', 'Date'], now })
  mock.method(performance, 'now', () => Date.now())
})
afterEach(() => {
  mock.timers.reset()
  mock.restoreAll()
  Reflect.deleteProperty(globalThis, 'MediaSource')
  Reflect.deleteProperty(globalThis, 'document')
  Reflect.deleteProperty(globalThis, 'window')
})

function rig() {
  const page = Object.assign(new EventTarget(), { hidden: false, visibilityState: 'visible' })
  const appends: Uint8Array[] = []
  const removals: number[][] = []
  const revoked: string[] = []
  const states: string[] = []
  const requests: { path: string; options: RequestInit }[] = []
  const types: string[] = []
  const ranges = { length: 0, start: () => 20, end: () => 21 }
  const buffer = Object.assign(new EventTarget(), {
    buffered: ranges,
    appendBuffer(data: Uint8Array) { appends.push(data) },
    remove(start: number, end: number) { removals.push([start, end]) },
  })
  const video = Object.assign(new EventTarget(), {
    muted: false, currentTime: 0, src: '', paused: false, ended: false, seeking: false,
    play: async () => {},
    removeAttribute(name: string) { assert.equal(name, 'src'); video.src = '' },
    load: mock.fn(),
  })
  class Source extends EventTarget {
    static isTypeSupported = (type: string) => type.startsWith('video/mp4; codecs="avc1.')
    addSourceBuffer(type: string) { types.push(type); return buffer }
  }
  Object.assign(globalThis, { MediaSource: Source, document: page })
  const create = mock.method(URL, 'createObjectURL', (source: Source) => {
    queueMicrotask(() => source.dispatchEvent(new Event('sourceopen')))
    return 'blob:owned'
  })
  mock.method(URL, 'revokeObjectURL', (url: string) => revoked.push(url))
  const chunks: Uint8Array[] = []
  const pull = mock.fn((controller: ReadableStreamDefaultController<Uint8Array>) => {
    const next = chunks.shift()
    if (next) controller.enqueue(next)
  })
  let input!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start(c) { input = c }, pull }, { highWaterMark: 0 })
  const reply = { status: 200, redirected: false, headers: new Headers({ 'Content-Type': mime }), body }
  mock.method(globalThis, 'fetch', async (path: string, options: RequestInit) => {
    requests.push({ path, options })
    return reply
  })
  return {
    page, appends, removals, revoked, states, requests, types, ranges, buffer, video,
    Source, create, chunks, pull, input, reply,
    advance(time: number) {
      video.currentTime = time
      video.dispatchEvent(new Event('timeupdate'))
    },
    nextBody(prelude = 'avc1.64001F\nx') {
      reply.body = new ReadableStream({ start(c) { c.enqueue(bytes(prelude)) } })
    },
    start: (key: string | string[] = 'Test_1-a', epoch = 23, switching = false) =>
      playCamera(video as unknown as HTMLVideoElement, key, epoch, (state) => states.push(state), switching),
    update: async () => { buffer.dispatchEvent(new Event('updateend')); await setImmediate() },
  }
}

async function playing(target: string | string[] = 'Test_1-a') {
  const r = rig()
  r.chunks.push(bytes('avc1.64001F\nx'))
  const stop = r.start(target)
  await setImmediate()
  r.ranges.length = 1
  await r.update()
  assert.deepEqual(r.states, ['starting', 'playing'])
  return { ...r, stop }
}

test('a frozen wall releases the slot, waits through grace, then reopens the same muted wall only once', async () => {
  const keys = [...wall]
  const r = await playing(keys)
  keys.reverse()
  r.advance(21)
  mock.timers.tick(17_999)
  r.advance(21)
  mock.timers.tick(1)
  assert.deepEqual(r.states, ['starting', 'playing', 'stalled'])
  assert.ok(r.requests[0].options.signal?.aborted)
  assert.deepEqual(r.revoked, ['blob:owned'])
  assert.equal(r.video.src, '')
  r.input.error(new Error('late read'))
  r.nextBody()
  mock.timers.tick(26_999)
  await setImmediate()
  assert.equal(r.requests.length, 1)
  mock.timers.tick(1)
  await setImmediate()
  assert.equal(r.requests.length, 2)
  const [first, second] = r.requests
  assert.equal(second.path, first.path)
  assert.deepEqual(second.options.headers, first.options.headers)
  assert.equal(second.options.signal?.aborted, false)
  await r.update()
  assert.ok(r.video.muted)
  assert.deepEqual(r.states, ['starting', 'playing', 'stalled', 'starting', 'playing'])
  r.advance(22)
  mock.timers.tick(18_000)
  assert.equal(r.states.at(-1), 'failed')
  assert.ok(second.options.signal?.aborted)
  assert.equal(r.revoked.length, 2)
  mock.timers.tick(600_000)
  assert.equal(r.requests.length, 2)
})

test('focus needs 30 seconds without progress and never restarts the five-minute clock', async () => {
  const r = await playing()
  // Actual progress keeps the first request alive. Repeated events alone cannot.
  for (let i = 1; i <= 15; i++) {
    mock.timers.tick(17_000)
    r.advance(20 + i)
  }
  assert.equal(r.states.at(-1), 'playing')
  mock.timers.tick(18_000)
  assert.equal(r.states.at(-1), 'stalled')
  r.nextBody()
  mock.timers.tick(11_999)
  assert.equal(r.requests.length, 1)
  mock.timers.tick(1)
  await setImmediate()
  await r.update()
  assert.equal(r.states.at(-1), 'playing')
  assert.equal(r.requests.length, 2)
  assert.equal(r.requests[1].path, './media/cameras/Test_1-a/live')
  assert.deepEqual(r.requests[1].options.headers, { 'X-Panel-Epoch': '23' })
  mock.timers.tick(14_999)
  r.advance(21)
  assert.equal(r.requests[1].options.signal?.aborted, false)
  mock.timers.tick(1)
  assert.ok(r.requests[1].options.signal?.aborted)
  assert.equal(r.states.at(-1), 'failed')
})

test('recovery skips a stream with less than one second left before the original deadline', async () => {
  const r = await playing()
  for (let i = 1; i <= 15; i++) {
    mock.timers.tick(17_000)
    r.advance(20 + i)
  }
  mock.timers.tick(14_500)
  r.advance(36)
  mock.timers.tick(18_000)
  assert.equal(r.states.at(-1), 'stalled')
  mock.timers.tick(12_000)
  assert.equal(r.states.at(-1), 'failed')
  assert.equal(r.requests.length, 1)
})

for (const exit of ['Stop', 'visibility event', 'hidden before event']) {
  test(`${exit} during the recovery delay prevents a late reopen`, async () => {
    const r = await playing()
    r.advance(21)
    mock.timers.tick(18_000)
    assert.equal(r.states.at(-1), 'stalled')
    if (exit === 'Stop') r.stop()
    else {
      r.page.visibilityState = 'hidden'
      if (exit === 'visibility event') r.page.dispatchEvent(new Event('visibilitychange'))
    }
    mock.timers.tick(27_000)
    r.page.visibilityState = 'visible'
    r.page.dispatchEvent(new Event('visibilitychange'))
    r.advance(22)
    r.stop()
    mock.timers.tick(300_000)
    assert.equal(r.requests.length, 1)
    assert.equal(r.revoked.length, 1)
    assert.deepEqual(r.states, ['starting', 'playing', 'stalled', 'idle'])
  })
}

for (const reason of ['paused', 'ended', 'seeking', 'never advanced', 'missed event', 'offline'] as const) {
  test(`${reason} cannot arm a reopen`, async () => {
    const r = await playing()
    if (reason === 'never advanced') {
      r.advance(20)
      r.advance(19)
      r.advance(20)
    } else {
      r.advance(21)
      if (reason === 'offline') r.input.error(new Error())
      else if (reason === 'missed event') r.video.currentTime = 22
      else r.video[reason] = true
    }
    await setImmediate()
    mock.timers.tick(18_000)
    assert.deepEqual(r.states, ['starting', 'playing', 'failed'])
    mock.timers.tick(300_000)
    assert.equal(r.requests.length, 1)
  })
}

test('malformed playback time fails closed even after real progress', async () => {
  const r = await playing()
  r.advance(21)
  r.advance(NaN)
  assert.deepEqual(r.states, ['starting', 'playing', 'failed'])
  mock.timers.tick(300_000)
  assert.equal(r.requests.length, 1)
})

for (const fault of ['denied', 'busy', 'malformed']) {
  test(`a ${fault} recovery response returns to snapshots without another request`, async () => {
    const r = await playing(wall)
    r.advance(21)
    mock.timers.tick(18_000)
    if (fault === 'malformed') r.nextBody('avc1.invalid\nx')
    else r.reply.status = fault === 'busy' ? 503 : 403
    mock.timers.tick(27_000)
    await setImmediate()
    assert.deepEqual(r.states, ['starting', 'playing', 'stalled', 'starting', 'failed'])
    assert.ok(r.requests[1].options.signal?.aborted)
    mock.timers.tick(300_000)
    await setImmediate()
    assert.equal(r.requests.length, 2)
    assert.equal(r.create.mock.callCount(), 1)
  })
}

test('the persisted cooldown survives page reload and leaves explicit Play available', async () => {
  const getItem = mock.fn(() => String(Date.now() - 100_000))
  const setItem = mock.fn()
  Object.assign(globalThis, { window: { localStorage: { getItem, setItem } } })
  const r = await playing(wall)
  r.advance(21)
  mock.timers.tick(18_000)
  assert.equal(r.states.at(-1), 'failed')
  assert.equal(getItem.mock.callCount(), 1)
  assert.equal(setItem.mock.callCount(), 0)
  r.nextBody()
  const stop = r.start()
  await setImmediate()
  await r.update()
  assert.equal(r.states.at(-1), 'playing')
  stop()
})

test('a blocked storage write still limits automatic recovery across target switches', async () => {
  const setItem = mock.fn(() => { throw new Error() })
  Object.assign(globalThis, { window: { localStorage: { getItem: () => 'bad', setItem } } })
  const r = await playing(wall)
  r.advance(21)
  mock.timers.tick(18_000)
  r.nextBody()
  mock.timers.tick(27_000)
  await setImmediate()
  await r.update()
  assert.equal(setItem.mock.callCount(), 1)
  assert.equal(r.states.at(-1), 'playing')
  r.stop()
  r.nextBody()
  r.start()
  await setImmediate()
  await r.update()
  r.advance(21)
  mock.timers.tick(18_000)
  assert.equal(r.states.at(-1), 'failed')
  mock.timers.tick(300_000)
  assert.equal(r.requests.length, 3)
  assert.equal(setItem.mock.callCount(), 1)
})

test('one muted mosaic sends all nine Home keys in the exact supplied order', async () => {
  const r = rig()
  r.chunks.push(bytes('avc1.64001F\nx'))
  const stop = r.start(wall)
  await setImmediate()
  assert.equal(r.requests.length, 1)
  const [{ path, options: { signal, ...options } }] = r.requests
  assert.equal(path, './media/cameras/wall/mosaic')
  assert.deepEqual(options, {
    method: 'GET', mode: 'same-origin', redirect: 'error', cache: 'no-store',
    headers: { 'X-Panel-Epoch': '23', 'X-Panel-Keys': wall.join() },
  })
  assert.ok(r.video.muted)
  r.ranges.length = 1
  await r.update()
  assert.deepEqual(r.states, ['starting', 'playing'])
  stop()
  assert.ok(signal?.aborted)
  assert.deepEqual(r.revoked, ['blob:owned'])
})

test('partial, excess, duplicate and malformed wall keys cannot start a request', () => {
  const r = rig()
  r.start(wall.slice(1))
  r.start([...wall, 'six'])
  const sparse = [...wall]
  delete sparse[3]
  r.start(sparse)
  r.start([null, ...wall.slice(1)] as unknown as string[])
  for (const key of ['south', 'one,two', 'a/b', 'a\nb', '', 'x'.repeat(65)]) {
    r.start([key, ...wall.slice(1)])
  }
  assert.equal(r.requests.length, 0)
})

for (const mode of ['first open', 'switch', 'cancel switch', 'denied switch']) {
  test(`a busy slot gets one delayed retry only on an active switch: ${mode}`, async () => {
    const r = rig()
    r.reply.status = mode === 'denied switch' ? 403 : 503
    const stop = r.start(wall, 23, mode !== 'first open')
    await setImmediate()
    mock.timers.tick(999)
    await setImmediate()
    assert.equal(r.requests.length, 1)
    if (mode === 'cancel switch') stop()
    mock.timers.tick(1)
    await setImmediate()
    mock.timers.tick(5000)
    await setImmediate()
    assert.equal(r.requests.length, mode === 'switch' ? 2 : 1)
    assert.deepEqual(r.states, ['starting', mode === 'cancel switch' ? 'idle' : 'failed'])
    assert.ok(r.requests[0].options.signal?.aborted)
  })
}

test('one exact request, a split prelude, binary tail and no read during an append', async () => {
  const r = rig()
  const tail = Uint8Array.of(0, 255, 10, 0)
  r.chunks.push(...Array.from(line.slice(0, -1), bytes), Uint8Array.of(10, ...tail), Uint8Array.of(7))
  const stop = r.start()
  await setImmediate()
  assert.equal(r.requests.length, 1)
  const [{ path, options: { signal, ...options } }] = r.requests
  assert.equal(path, './media/cameras/Test_1-a/live')
  assert.deepEqual(options, {
    method: 'GET', mode: 'same-origin', redirect: 'error', cache: 'no-store', headers: { 'X-Panel-Epoch': '23' },
  })
  assert.deepEqual(r.types, ['video/mp4; codecs="avc1.64001F,mp4a.40.2"'])
  assert.deepEqual(r.appends, [tail])
  assert.equal(r.chunks.length, 1)
  assert.deepEqual(r.states, ['starting'])
  assert.ok(r.video.muted)
  r.ranges.length = 1
  await r.update()
  assert.equal(r.video.currentTime, 20)
  assert.deepEqual(r.states, ['starting', 'playing'])
  assert.deepEqual(r.appends, [tail, Uint8Array.of(7)])
  stop()
  stop()
  await r.update()
  assert.ok(signal?.aborted)
  assert.equal(r.video.src, '')
  assert.equal(r.video.load.mock.callCount(), 1)
  assert.deepEqual(r.revoked, ['blob:owned'])
  assert.deepEqual(r.states, ['starting', 'playing', 'idle'])
})

test('large reads are sliced, ahead data pauses consumption, old ranges are removed serially', async () => {
  const r = rig()
  r.chunks.push(bytes('avc1.64001F\n'), new Uint8Array(262145), Uint8Array.of(6))
  r.ranges.length = 1
  r.ranges.end = () => 33
  const stop = r.start()
  await setImmediate()
  await r.update()
  assert.deepEqual(r.appends.map(data => data.length), [262144])
  assert.equal(r.pull.mock.callCount(), 2)
  r.video.currentTime = 30
  r.video.dispatchEvent(new Event('timeupdate'))
  await setImmediate()
  assert.deepEqual(r.removals, [[0, 26]])
  assert.equal(r.appends.length, 1)
  await r.update()
  assert.deepEqual(r.appends.map(data => data.length), [262144, 1])
  stop()
})

test('a decoder that accepts bytes but never returns a frame has a hard input limit', async () => {
  const r = rig()
  const block = new Uint8Array(262144)
  r.chunks.push(bytes(line), ...Array<Uint8Array>(66).fill(block))
  r.buffer.appendBuffer = () => queueMicrotask(() => r.buffer.dispatchEvent(new Event('updateend')))
  r.start()
  await setImmediate()
  assert.deepEqual(r.states, ['starting', 'failed'])
  assert.equal(r.chunks.length, 1)
  assert.deepEqual(r.revoked, ['blob:owned'])
})

test('a hidden page, missing MSE or invalid selection cannot open a request', () => {
  const r = rig()
  r.page.hidden = true
  r.start()
  r.page.hidden = false
  for (const key of ['', '..', 'a/b', 'a?x', 'a#b', 'a'.repeat(65)]) r.start(key)
  for (const epoch of [0, -1, 2.5, Infinity, 2 ** 54]) r.start('a', epoch)
  Reflect.deleteProperty(globalThis, 'MediaSource')
  r.start()
  assert.equal(r.requests.length, 0)
  assert.equal(r.create.mock.callCount(), 0)
})

for (const fault of ['denied', 'redirected', 'partial', 'wrong type', 'unsupported', 'non-ASCII', 'other codec', 'CRLF', 'overlong']) {
  test(`${fault} leaves the still in place without retry`, async () => {
    const r = rig()
    if (fault === 'denied') r.reply.status = 403
    if (fault === 'redirected') r.reply.redirected = true
    if (fault === 'partial') r.reply.status = 206
    if (fault === 'wrong type') r.reply.headers.set('content-type', 'text/html')
    if (fault === 'unsupported') r.Source.isTypeSupported = () => false
    if (fault === 'non-ASCII') r.chunks.push(Uint8Array.of(255))
    if (fault === 'other codec') r.chunks.push(bytes('hvc1.64001F\n'))
    if (fault === 'CRLF') r.chunks.push(bytes('avc1.64001F\r\n'))
    if (fault === 'overlong') r.chunks.push(bytes('a'.repeat(48)), bytes('b'.repeat(48)))
    r.chunks.push(bytes(line))
    r.start()
    await setImmediate()
    assert.deepEqual(r.states, ['starting', 'failed'])
    if (fault === 'overlong') assert.equal(r.pull.mock.callCount(), 2)
    assert.equal(r.create.mock.callCount(), 0)
    assert.ok(r.requests[0].options.signal?.aborted)
    mock.timers.tick(120_000)
    assert.equal(r.requests.length, 1)
  })
}

test('a cold upstream can start past the playback timeout but cannot hold the player indefinitely', async () => {
  const r = rig()
  r.chunks.push(bytes(line + 'x'))
  r.start()
  await setImmediate()
  // An initial seek can emit timeupdate before playback starts.
  r.video.dispatchEvent(new Event('timeupdate'))
  mock.timers.tick(60_000)
  assert.deepEqual(r.states, ['starting'])
  assert.equal(r.requests[0].options.signal?.aborted, false)
  mock.timers.tick(15_000)
  assert.deepEqual(r.states, ['starting', 'failed'])
  assert.ok(r.requests[0].options.signal?.aborted)
})

for (const exit of ['hide', 'EOF', 'reader error', 'MSE error', 'play rejection', 'timeout']) {
  test(`${exit} tears down once and late events cannot restore playback`, async () => {
    const r = rig()
    r.chunks.push(bytes(line + 'x'))
    if (exit === 'play rejection') r.video.play = async () => { throw new Error() }
    const stop = r.start()
    await setImmediate()
    r.ranges.length = 1
    await r.update()
    if (exit === 'hide') {
      r.page.hidden = true
      r.page.dispatchEvent(new Event('visibilitychange'))
    }
    if (exit === 'EOF') r.input.close()
    if (exit === 'reader error') r.input.error(new Error())
    if (exit === 'MSE error') r.buffer.dispatchEvent(new Event('error'))
    if (exit === 'timeout') mock.timers.tick(18_000)
    await setImmediate()
    assert.ok(r.requests[0].options.signal?.aborted)
    assert.equal(r.states.at(-1), exit === 'hide' ? 'idle' : 'failed')
    assert.equal(r.video.src, '')
    stop()
    r.page.hidden = false
    r.page.dispatchEvent(new Event('visibilitychange'))
    r.video.dispatchEvent(new Event('error'))
    await r.update()
    mock.timers.tick(120_000)
    assert.deepEqual(r.revoked, ['blob:owned'])
    assert.equal(r.requests.length, 1)
  })
}

test('stopping during the prelude ignores even a late successful read', async () => {
  const r = rig()
  const stop = r.start()
  await setImmediate()
  stop()
  r.input.enqueue(bytes(line + 'x'))
  await setImmediate()
  assert.deepEqual(r.states, ['starting', 'idle'])
  assert.equal(r.create.mock.callCount(), 0)
})

test('the player watches session and target changes, starting automatically for Garage or a wall grant', () => {
  const source = readFileSync(new URL('../src/views/CameraVideo.svelte', import.meta.url), 'utf8')
  assert.match(source, /<video bind:this=\{video\} muted playsinline class:playing=\{phase === 'playing'\}/)
  assert.doesNotMatch(source, /autoplay|<source|<img|\bsrc=/)
  assert.match(source, /\$live.epoch === epoch && !bannerText\(\$live\)/)
  assert.match(source, /if \(!current \|\| !epoch \|\| !\(cameraKey \|\| wallKeys\)\) return/)
  assert.match(source, /if \(inline \|\| wallEnabled\) untrack\(\(\) => start\(switching\)\)/)
  assert.match(source, /return \(\) => \{\s*switching = active\s*cancel\?\.\(\)/)
  assert.match(source, /playCamera\(video, cameraKey \|\| wallKeys\.split\(','\), epoch/)
  assert.match(source, /onclick=\{toggle\}/)
  assert.match(source, /phase === 'playing' \|\| phase === 'stalled'/)
  assert.match(source, /if \(active\) cancel\?\.\(\)\s*else if \(current\) start\(false\)/)
  assert.match(source, /\{#if cameraKey \|\| phase !== 'playing'\}/)
  assert.match(source, /active \? inline \? 'Pause video' : 'Stop' : phase === 'failed' \? 'Retry live' : 'Play live'/)
  assert.match(source, /min-width: 44px; min-height: 48px/)
})
