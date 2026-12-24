import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test, { type TestContext } from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { cameraDemand, cameraEntries, cameraOn, garageCamera } from '../src/core/camera-demand.ts'
import { watchCameras } from '../src/core/camera-view.ts'
import type { ReadOnlySessionState } from '../src/core/session.ts'
import { describe, readView } from '../src/core/view-model.ts'

const live: ReadOnlySessionState = {
  viewId: 'home', requestedViewId: 'home', phase: 'live', epoch: 7, seq: 0, model: {},
  stale: false, available: true, denied: false,
  stats: { reconnects: 0, lastReconnectMs: null, resyncs: 0, dropped: 0 },
}
const front = { label: 'Synthetic porch', group: 'cameras', kind: 'camera', state: 'idle', attributes: {} }
const nine = Array.from({ length: 9 }, (_, i) => 'feed' + i)

test('only bound Home cameras in the open epoch can request pictures, with stable keys across diffs', () => {
  const entries = readView('home', {
    cam_a: front,
    cam_b: { ...front, label: 'Synthetic yard', state: null },
    'camera.synthetic': { ...front }, '../escape': { ...front }, 'cam?query': { ...front },
    motion: { ...front, kind: 'binary_sensor' }, wrong: { ...front, group: 'health' },
  }).entries
  const rows = cameraEntries(entries)
  assert.deepEqual(rows.map(e => [e.label, describe(e, 0).value]), [['Synthetic porch', 'Idle'], ['Synthetic yard', 'Unavailable']])
  const many = readView('home', Object.fromEntries([...nine, 'last'].map(key => [key, { ...front }]))).entries
  assert.deepEqual(cameraEntries(many).map(e => e.key), nine)
  // One that is off stays in the demand. Taking it out would start the pictures of all the others again.
  assert.deepEqual(rows.map(cameraOn), [true, false])
  const both = cameraDemand(rows, live, 7, true)
  assert.equal(both, 'cam_a,cam_b')
  for (const [a, b] of [['idle', 'idle'], ['unavailable', 'recording'], ['unknown', 'idle'], [null, 'idle']]) {
    assert.equal(cameraDemand([{ ...rows[0], state: a }, { ...rows[1], state: b }], live, 7, true), both)
  }
  for (const state of ['unavailable', 'unknown', '', null]) {
    assert.equal(cameraDemand(rows.map(row => ({ ...row, state })), live, 7, true), '', 'nothing to ask for')
  }
  assert.equal(cameraDemand([{ ...rows[0], label: 'New name', state: 'recording' }], live, 7, true), 'cam_a')
  assert.equal(cameraDemand(rows, live, 7, false), '')
  for (const change of [{ stale: true }, { available: false }, { denied: true }, { phase: 'syncing' as const },
    { epoch: 8 }, { epoch: null }, { viewId: 'rooms/den' }]) {
    assert.equal(cameraDemand(rows, { ...live, ...change }, 7, true), '')
  }
})

// The gateway marks a camera on Home only, and with true only: its test_home_wire.py holds that contract.
test('garage requires one marked Home camera and scopes every request to that opaque key', async t => {
  const named = { ...front, label: 'Garage' }
  const marked = { ...front, garageCamera: true }
  const home = readView('home', { front: named, garage: marked }).entries
  const camera = garageCamera(home)
  assert.ok(camera)
  assert.equal(camera.key, 'garage')
  for (const other of [{ ...named }, { ...marked, kind: 'binary_sensor' }, { ...marked, group: 'garage' }]) {
    assert.equal(garageCamera(readView('home', { other }).entries), undefined)
  }
  assert.equal(garageCamera(readView('home', { one: marked, two: marked }).entries), undefined)
  assert.equal(cameraDemand([{ ...camera, state: null }], live, 7, true), '')
  const { calls, open, tick, revoked } = rig(t)
  const feed = open(cameraDemand([camera], live, 7, true).split(','))
  await tick()
  feed.stop()
  await tick()
  assert.deepEqual(calls.map(call => call.options.body ?? call.url), [
    JSON.stringify({ epoch: 7, keys: ['garage'] }), path + '/garage', JSON.stringify({ epoch: 7, keys: [] }),
  ])
  assert.equal(revoked.length, 1)
})

test('a camera that is off is not asked for a still, and is again once it is on', async t => {
  const { state, open, calls, tick } = rig(t)
  state.off = 'way1'
  open(['way0', 'way1', 'way2'])
  await tick()
  const asked = () => calls.splice(0).filter(call => call.url !== path).map(call => call.url.slice(path.length + 1))
  assert.deepEqual(asked(), ['way0', 'way2'])
  await tick(5000)
  assert.deepEqual(asked(), ['way0', 'way2'])
  state.off = ''
  await tick(5000)
  assert.deepEqual(asked(), ['way0', 'way1', 'way2'])
  assert.equal(calls.length, 0, 'and nobody declares the demand again for it')
})

const path = '/media/cameras'
const jpeg = [255, 216, 255, 224, 255, 217]
const image = (data = jpeg, headers = {}) => new Response(new Uint8Array(data), { headers: {
  'content-type': 'image/jpeg', 'content-length': String(jpeg.length), 'cache-control': 'no-store', ...headers,
} })
const accepted = (video = false) => new Response(null, {
  status: 204, headers: video ? { 'x-panel-camera-video': '1' } : {},
})
type Call = { url: string; options: RequestInit }

function rig(t: TestContext) {
  const calls: Call[] = []
  const revoked: string[] = []
  const videoCapabilities: boolean[] = []
  const wallCapabilities: boolean[] = []
  let time = 0
  const state = {
    selected: '', off: '', frames: undefined as ReadonlyMap<string, string> | null | undefined,
    respond: (call: Call): Response | Promise<Response> => call.url === path ? accepted() : image(),
  }
  t.mock.timers.enable({ apis: ['setTimeout'] })
  t.mock.method(performance, 'now', () => time)
  t.mock.method(URL, 'revokeObjectURL', (url: string) => revoked.push(url))
  t.mock.method(globalThis, 'fetch', async (url: string, options: RequestInit) => {
    calls.push({ url, options })
    return state.respond({ url, options })
  })
  function open(keys: string[], epoch = 7) {
    const feed = watchCameras(epoch, keys, key => (!state.selected || key === state.selected) && key !== state.off, frames => state.frames = frames,
      (enabled, wall) => {
        videoCapabilities.push(enabled)
        wallCapabilities.push(wall)
      })
    t.after(async () => {
      feed.stop()
      await setImmediate()
    })
    return feed
  }
  async function tick(ms = 0) {
    time += ms
    t.mock.timers.tick(ms)
    await setImmediate()
  }
  return { state, open, calls, tick, revoked, videoCapabilities, wallCapabilities }
}

test('one demand and serial same-origin stills, selection refreshes only its key, stop revokes and withdraws', async t => {
  const { state, open, calls, tick, revoked, videoCapabilities } = rig(t)
  const held = Promise.withResolvers<Response>()
  state.respond = ({ url }) => url === path ? accepted() : url === path + '/feed0' ? held.promise : image()
  assert.equal(calls.length, 0)
  const feed = open([...nine])
  await tick()
  assert.equal(calls.length, 2)
  assert.equal(calls[0].options.body, JSON.stringify({ epoch: 7, keys: nine }))
  assert.equal(calls[0].options.method, 'POST')
  assert.deepEqual(calls[0].options.headers, { 'Content-Type': 'application/json' })
  held.resolve(image())
  await tick()
  assert.deepEqual(calls.slice(1).map(c => c.url), nine.map(k => path + '/' + k))
  assert.equal(state.frames?.size, 9)
  assert.deepEqual(videoCapabilities, [false])
  for (const { url, options } of calls) {
    assert.equal(options.redirect, 'error')
    assert.equal(options.mode, 'same-origin')
    assert.equal(options.cache, 'no-store')
    if (url !== path) assert.deepEqual(options.headers, { Accept: 'image/jpeg', 'X-Panel-Epoch': '7' })
  }
  state.selected = nine[3]
  await tick(4000)
  assert.equal(calls.length, 10)
  await tick(1000)
  assert.equal(calls.length, 11)
  assert.equal(calls.at(-1)?.url, path + '/feed3')
  assert.equal(revoked.length, 1)
  feed.failed(nine[3])
  assert.equal(state.frames?.get(nine[3]), '')
  feed.stop()
  await tick(120_000)
  assert.equal(new Set(revoked).size, 10)
  assert.equal(calls.length, 12)
  assert.equal(calls.at(-1)?.options.body, JSON.stringify({ epoch: 7, keys: [] }))
})

test('unavailable demand leaves status only and never polls', async t => {
  const { state, open, calls, tick, videoCapabilities } = rig(t)
  state.respond = () => new Response(null, { status: 404, headers: { 'x-panel-camera-video': '1' } })
  open(['unserved'])
  await tick()
  await tick(120_000)
  assert.equal(calls.length, 1)
  assert.equal(state.frames, null)
  assert.deepEqual(videoCapabilities, [false])
})

test('accepted live video capability is cleared when the demand stops', async t => {
  const { state, open, tick, videoCapabilities, wallCapabilities } = rig(t)
  state.respond = ({ url }) => url === path ? accepted(true) : image()
  const feed = open(['live'])
  await tick()
  assert.deepEqual(videoCapabilities, [true])
  assert.deepEqual(wallCapabilities, [false])
  feed.stop()
  await tick()
  assert.deepEqual(videoCapabilities, [true, false])
})

test('wall playback requires an accepted demand with both exact capability headers', async t => {
  const { state, open, tick, wallCapabilities } = rig(t)
  for (const [status, video, wall, enabled] of [
    [204, '1', '1', true], [204, '0', '1', false], [204, '1', 'true', false], [403, '1', '1', false],
  ] as const) {
    state.respond = ({ url }) => url === path ? new Response(null, {
      status, headers: { 'x-panel-camera-video': video, 'x-panel-camera-wall': wall },
    }) : image()
    const feed = open(nine.map(key => 'wall_' + key))
    await tick()
    assert.equal(wallCapabilities.at(-1), enabled)
    feed.stop()
    assert.equal(wallCapabilities.at(-1), false)
    await tick()
  }
})

test('live playback cancels pending stills, ignores late replies and resumes once on fallback', async t => {
  const { state, open, calls, tick, revoked } = rig(t)
  const held = Promise.withResolvers<Response>()
  state.respond = ({ url }) => url === path ? accepted(true) : calls.length === 3 ? held.promise : image()
  const feed = open(['primary', 'secondary', 'tertiary'])
  await tick()
  const old = state.frames?.get('primary')
  assert.ok(old)
  feed.setPlaying(true)
  assert.ok(calls[2].options.signal?.aborted)
  held.resolve(image())
  await tick(20_000)
  assert.deepEqual(revoked, [old])
  assert.deepEqual([...state.frames ?? []], [['primary', '']])
  assert.equal(calls.length, 3)
  state.selected = 'secondary'
  feed.setPlaying(false)
  feed.setPlaying(false)
  await tick()
  assert.equal(calls.length, 4)
  assert.equal(calls.at(-1)?.url, path + '/secondary')
  assert.ok(state.frames?.get('secondary'))
  feed.stop()
  feed.setPlaying(false)
  await tick(10_000)
  assert.equal(calls.length, 5)
  assert.equal(calls.at(-1)?.options.body, JSON.stringify({ epoch: 7, keys: [] }))
})

test('playback asks for nothing: the stream itself keeps the demand', async t => {
  const { state, open, calls, tick } = rig(t)
  state.respond = ({ url }) => url === path ? accepted(true) : image()
  const feed = open(['quiet'])
  await tick()
  feed.setPlaying(true)
  for (let i = 0; i < 40; i++) await tick(90_000)
  assert.equal(calls.length, 2)
  feed.setPlaying(false)
  await tick()
  assert.equal(calls.at(-1)?.url, path + '/quiet')
})

test('a display that lost its demand while its session lived on asks again, once a round and never after it closed', async t => {
  const { state, open, calls, tick } = rig(t)
  const posts = () => calls.filter(c => c.url === path).map(c => JSON.parse(String(c.options.body)).keys)
  let lost = false
  state.respond = ({ url }) => {
    if (url === path) {
      lost = false
      return accepted()
    }
    return lost ? new Response(null, { status: 403 }) : image()
  }
  const feed = open(['awake', 'asleep'])
  await tick()
  lost = true
  await tick(5000)
  assert.deepEqual(posts(), [['awake', 'asleep'], ['awake', 'asleep']])
  assert.equal(state.frames?.get('awake'), '')
  await tick(5000)
  assert.ok(state.frames?.get('awake') && state.frames.get('asleep'))
  assert.equal(posts().length, 2)
  // Another refusal than 403 is no lost demand.
  state.respond = ({ url }) => url === path ? accepted() : new Response(null, { status: 503 })
  await tick(5000)
  assert.equal(posts().length, 2)
  const held = Promise.withResolvers<Response>()
  state.respond = ({ url }) => url === path ? accepted() : held.promise
  await tick(5000)
  feed.stop()
  held.resolve(new Response(null, { status: 403 }))
  await tick(60_000)
  assert.deepEqual(posts().slice(2), [[]])
})

test('a repeated demand still waiting its turn when the cameras close is never sent', async t => {
  const { state, open, calls, tick } = rig(t)
  const posts = () => calls.filter(c => c.url === path).map(c => JSON.parse(String(c.options.body)).keys)
  state.respond = ({ url }) => url === path ? accepted() : new Response(null, { status: 403 })
  const feed = open(['queued'])
  await tick()
  const held = Promise.withResolvers<Response>()
  state.respond = ({ url, options }) => {
    if (url !== path) return new Response(null, { status: 403 })
    return JSON.parse(String(options.body)).keys.length ? held.promise : accepted()
  }
  await tick(5000)
  await tick(5000)
  const before = posts().length
  assert.equal(before, 3, 'the first, its repeat, and one still under way')
  feed.stop()
  held.resolve(accepted())
  await tick(60_000)
  assert.deepEqual(posts().slice(before), [[]])
})

test('a lost demand reply is withdrawn once without retrying the subscription', async t => {
  const { state, open, calls, tick } = rig(t)
  state.respond = () => {
    if (calls.length === 1) throw new Error('lost')
    return accepted()
  }
  const feed = open(['lost'])
  await tick()
  assert.equal(state.frames, null)
  feed.stop()
  await tick(120_000)
  assert.deepEqual(calls.map(c => JSON.parse(String(c.options.body))), [
    { epoch: 7, keys: ['lost'] }, { epoch: 7, keys: [] },
  ])
})

test('a frame outside the selection expires and gets a new still when the grid returns', async t => {
  const { state, open, tick, revoked } = rig(t)
  open(['chosen', 'other'])
  await tick()
  const old = state.frames?.get('other')
  assert.ok(old)
  state.selected = 'chosen'
  await tick(20_000)
  assert.ok(revoked.includes(old))
  assert.equal(state.frames?.get('other'), '')
  state.selected = ''
  await tick(5000)
  const current = state.frames?.get('other')
  assert.ok(current && current !== old)
})

test('late demand cannot start a still and release precedes the reopened sheet', async t => {
  const { state, open, calls, tick, videoCapabilities } = rig(t)
  const held = Promise.withResolvers<Response>()
  state.respond = () => calls.length === 1 ? held.promise : accepted()
  const first = open(['old'])
  await tick()
  first.stop()
  assert.ok(calls[0].options.signal?.aborted)
  const second = open(['new'], 8)
  held.resolve(accepted(true))
  await tick()
  assert.deepEqual(calls.slice(0, 3).map(c => JSON.parse(String(c.options.body))), [
    { epoch: 7, keys: ['old'] }, { epoch: 7, keys: [] }, { epoch: 8, keys: ['new'] },
  ])
  assert.equal(calls[3].url, path + '/new')
  assert.deepEqual(videoCapabilities, [false, false])
  second.stop()
})

test('a late still is discarded, rapid reopen keeps the same five second floor across epochs', async t => {
  const { state, open, calls, tick } = rig(t)
  const held = Promise.withResolvers<Response>()
  state.respond = ({ url }) => url === path ? accepted() : held.promise
  const first = open(['porch'])
  await tick()
  first.stop()
  assert.ok(calls[1].options.signal?.aborted)
  open(['porch'], 8)
  held.resolve(image())
  await tick()
  assert.equal(state.frames?.size, 0)
  assert.equal(calls.length, 4)
  await tick(5000)
  assert.equal(calls.length, 5)
  assert.equal(calls[4].url, path + '/porch')
})

test('bad headers, excess bytes, truncated and disguised bodies become unavailable with no object URL', async t => {
  const { state, open, tick } = rig(t)
  const invalid = [
    image(jpeg, { 'content-length': '300001' }), image(jpeg, { 'content-type': 'text/html' }),
    image(jpeg, { 'cache-control': 'public' }), image(jpeg, { 'content-encoding': 'gzip' }),
    image([...jpeg, 1]), image(jpeg.slice(1)), image([1, 2, 3, 4, 5, 6]),
    new Response(null, { status: 503 }),
  ]
  const keys = invalid.map((_, i) => 'bad' + i)
  state.respond = ({ url }) => url === path ? accepted() : invalid.shift()!
  open([...keys])
  await tick()
  assert.deepEqual([...state.frames ?? []], keys.map(k => [k, '']))
})

test('Cameras stay on screen: no view closes, pauses or watches for touches, only hiding stops them', () => {
  const view = readFileSync(new URL('../src/views/CameraDetail.svelte', import.meta.url), 'utf8')
  const detail = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
  assert.match(detail, /if \(homeGroup === 'cameras'\) \{\s*void import\('\.\/CameraDetail.svelte'\)/)
  assert.match(detail, /homeGroup === 'cameras' \? cameraEntries\(entries\) : \[\]/)
  assert.match(detail, /const cctv = \$derived\(homeGroup === 'cameras' && cameras\.length > 0\)/)
  assert.match(detail, /\{:else if cctv\}\s*\{#if CameraDetail\}\s*<CameraDetail entries=\{cameras\}/)
  assert.doesNotMatch(view, /setTimeout|setInterval|detail\.set|pointerdown|addEventListener/)
  assert.match(view, /onvisibilitychange=.*!document.hidden/)
  // The wall follows the session, so a restarted gateway brings it back. A camera on screen stays the same one.
  assert.match(detail, /<CameraDetail entries=\{cameras\} epoch=\{\$live\.epoch\} demand=\{cameraDemand\(cameras, \$live, \$live\.epoch, !\$themeOpen\)\}/)
  assert.match(view, /epoch: current,[^\n]+\$props\(\)[\s\S]+const epoch = \$derived\(current\)/, 'a new reading must not restart the picture')
  assert.equal(view.match(/selection = /g)?.length, 3, 'only its declaration, a tap and Escape change what is enlarged')
  assert.match(view, /visible \? demand : ''/)
  assert.match(view, /feed\.stop\(\)/)
  assert.match(view, /!inline && wallEnabled && keys\.split\(','\)\.length === 9 \? keys : ''/)
  assert.match(view, /\{#if videoEnabled && frames && epoch && \(selected \? wanted\(selected\) : wallKeys\)\}\s*<CameraVideo/)
})

test('the garage picture is locked to one marked camera and grows without touching its feed', () => {
  const view = readFileSync(new URL('../src/views/CameraDetail.svelte', import.meta.url), 'utf8')
  assert.match(view, /entries\.length === 1 && entries\[0\]\.garageCamera && entries\[0\]\.key === demand/)
  assert.match(view, /selected = \$derived\(inline \? keys : selection\)/)
  assert.match(view, /large = \$derived\(inline \? full : !!selected\)/)
  assert.match(view, /if \(event\.key === 'Escape' && large\)/)
  assert.match(view, /if \(inline\) full = !full/)
  // What decides about the feed and the player knows nothing of the size.
  for (const line of view.split('\n').filter(line => /keys = |wanted = |videoEnabled|<CameraVideo/.test(line))) assert.doesNotMatch(line, /full|large/)
})
