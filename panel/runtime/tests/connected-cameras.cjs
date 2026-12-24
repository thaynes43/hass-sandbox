const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

const cameraPath = '/media/cameras'
const keys = Array.from({ length: 9 }, (_, index) => `qa_cam_${index + 1}`)
const privateSource = /camera\.(?:browser_fixture_|garage_g5_dome)|NeverShowCamera|\/api\/camera_proxy\/|synthetic-qa-ha-/i

async function until(read, message, timeout = 3500) {
  const end = performance.now() + timeout
  do {
    const value = await read()
    if (value) return value
    await delay(40)
  } while (performance.now() < end)
  assert.fail(message)
}

function observe(page, origin) {
  const requests = []
  const failed = new Set()
  const responses = new Set()
  const snapshots = []
  const leaked = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path === cameraPath || path.startsWith(cameraPath + '/')) requests.push({ request, path })
  })
  page.on('response', (response) => responses.add(response.request()))
  page.on('requestfailed', (request) => failed.add(request))
  page.on('websocket', (socket) => {
    socket.on('framereceived', ({ payload }) => {
      if (privateSource.test(payload)) leaked.push('upstream camera source in a gateway frame')
      const msg = JSON.parse(String(payload))
      if (msg.type === 'snapshot' && msg.available) snapshots.push(msg)
    })
  })
  return {
    requests, failed, responses, snapshots, leaked,
    // To compare, take these and never the requests. A comparison that fails prints what it got, and a request leads
    // to its page and the whole browser: that took more than 20 GB of memory.
    paths: () => requests.map(({ path }) => path),
    reads: () => requests.filter(({ path }) => path !== cameraPath),
    demand: (response) => response.url() === origin + cameraPath && response.request().method() === 'POST',
  }
}

async function land(display, trace) {
  const { page, origin, home, send } = display
  await page.goto(origin + '/')
  await home()
  const snapshot = await until(() => trace.snapshots.find((msg) => msg.viewId === 'home'), 'no live Home epoch')
  assert.ok(Number.isSafeInteger(snapshot.epoch) && snapshot.epoch > 0)
  await page.locator('[data-testid="group-cameras"][data-count="9"]:not([aria-disabled="true"])').waitFor()
  assert.deepEqual(trace.paths(), [], 'landing Home must not request camera media')
  assert.deepEqual((await send('camera stats')).cameraAttempts, [])
  return snapshot.epoch
}

function checkOpening(response, epoch, status) {
  assert.equal(response.status(), status)
  const body = response.request().postDataJSON()
  assert.deepEqual({ ...body, keys: [...body.keys].sort() }, { epoch, keys })
}

async function checkDefaultOff(display) {
  const { page, origin, id, send } = display
  const trace = observe(page, origin)
  const epoch = await land(display, trace)
  await delay(5200)
  assert.deepEqual(trace.paths(), [], 'a refresh interval on Home must not start camera media')
  const [demand] = await Promise.all([
    page.waitForResponse(trace.demand),
    id('group-cameras').tap(),
  ])
  checkOpening(demand, epoch, 404)
  const detail = id('cameras')
  await detail.getByText('Preview unavailable', { exact: true }).first().waitFor()
  assert.equal(await detail.getByText('Preview unavailable', { exact: true }).count(), 9)
  assert.equal(await detail.getByText('Camera 1', { exact: true }).count(), 1)
  assert.equal(await detail.locator('img').count(), 0)
  assert.doesNotMatch(await detail.innerHTML(), privateSource)
  assert.deepEqual(trace.paths().filter(path => path !== cameraPath), [], 'refused demand must never attempt a still')
  assert.deepEqual((await send('camera stats')).cameraAttempts, [])
  assert.deepEqual(trace.leaked, [])
  assert.deepEqual(display.faults, [])
}

async function checkEnabled(display) {
  const { page, ctx, origin, id, home, send, slugs } = display
  const trace = observe(page, origin)
  const epoch = await land(display, trace)
  const stats = () => send('camera stats')
  const probe = (key) => ctx.request.get(origin + cameraPath + '/' + key, {
    headers: { 'Sec-Fetch-Site': 'same-origin', 'X-Panel-Epoch': String(epoch) },
    maxRedirects: 0,
    timeout: 6000,
  })
  const direct = await probe(keys[0])
  assert.equal(direct.status(), 403, 'a live Home snapshot alone cannot authorize a still')
  assert.equal((await direct.body()).length, 0)
  assert.deepEqual((await stats()).cameraAttempts, [])

  await send('camera pause')
  const [demand] = await Promise.all([
    page.waitForResponse(trace.demand),
    id('group-cameras').tap(),
  ])
  checkOpening(demand, epoch, 204)

  // Hold the real HA response while a second waiter asks for the same key.
  const first = await until(async () => {
    const { cameraAttempts, cameraGets } = await stats()
    const started = cameraAttempts[0]
    if (started) return { ...started, gets: cameraGets[started.key] }
  }, 'the first demand did not reach the upstream camera proxy')
  const firstBrowserRead = await until(() => trace.reads().find(({ path }) => path === `${cameraPath}/${first.key}`)?.request, 'the first camera request was not observed in Chromium')
  const [peer] = await Promise.all([
    probe(first.key),
    (async () => {
      try {
        const during = await until(async () => {
          const state = await stats()
          return state.cameraGets[first.key] === first.gets + 1 && state
        }, 'the duplicate waiter did not reach the runtime')
        assert.equal(during.cameraAttempts.length, 1, 'duplicate waiters must share the producer')
      } finally {
        await send('camera resume')
      }
    })(),
  ])
  assert.equal(peer.status(), 200)
  assert.equal(peer.headers()['content-type'], 'image/jpeg')
  assert.equal(peer.headers()['cache-control'], 'no-store')
  const jpeg = await peer.body()
  assert.deepEqual(jpeg.subarray(0, 3), Buffer.from([0xff, 0xd8, 0xff]))
  assert.ok(jpeg.length <= 300_000)
  const browserResponse = await firstBrowserRead.response()
  assert.ok(browserResponse)
  assert.equal(browserResponse.status(), 200)

  const grid = page.locator('[data-testid="cameras"][data-selected=""]')
  await grid.waitFor()
  await checkWall(page, grid)
  const images = grid.locator('img')
  await images.nth(8).waitFor()
  const shown = await until(async () => {
    const sizes = await images.evaluateAll((items) => items.map((img) => [img.naturalWidth, img.naturalHeight, img.src]))
    return sizes.length === 9 && sizes.every(([width]) => width > 0) && sizes
  }, 'nine same-origin JPEGs did not decode')
  assert.deepEqual(shown.map(([width]) => width).sort((a, b) => a - b), keys.map((_, index) => 65 + index))
  assert.ok(shown.every(([, height, src]) => height === 48 && src.startsWith(`blob:${origin}/`)))
  const sharedImage = grid.locator('article').filter({ has: id('camera-' + first.key) }).locator('img')
  const displayedJpeg = await sharedImage.evaluate(async (img) => {
    const src = img.currentSrc
    if (!src.startsWith(`blob:${location.origin}/`)) throw new Error('expected a local camera object URL')
    const response = await fetch(src)
    if (!response.ok || response.headers.get('content-type') !== 'image/jpeg') throw new Error('expected a JPEG blob')
    return Array.from(new Uint8Array(await response.arrayBuffer()))
  })
  assert.deepEqual(Buffer.from(displayedJpeg), jpeg)
  assert.doesNotMatch(await grid.innerHTML(), privateSource)
  const { cameraAttempts: firstRound } = await stats()
  assert.deepEqual(firstRound.map(({ key }) => key).sort(), keys, 'one upstream read per camera in the first round')
  assert.deepEqual(trace.reads().map(({ path }) => path).sort(), keys.map((key) => `${cameraPath}/${key}`))

  await send('camera pause')
  await id('camera-' + keys[0]).tap()
  const selected = page.locator(`[data-testid="cameras"][data-selected="${keys[0]}"]`)
  await selected.getByText('Camera 1', { exact: true }).waitFor()
  assert.equal(await selected.getByTestId('camera-video-toggle').count(), 0, 'stills-only must hide the live video control')
  assert.equal(await selected.locator('img').evaluate(async (img) => {
    await img.decode()
    return img.naturalWidth
  }), 65)
  await selected.getByTestId('camera-back').tap()
  await grid.waitFor()

  const refresh = await until(async () => (await stats()).cameraAttempts[9], 'no scheduled second read', 8500)
  const firstAt = firstRound.find(({ key }) => key === refresh.key).at
  // Socket setup after the broker timestamp can vary by a few milliseconds.
  assert.ok(refresh.at - firstAt >= 4980, 'upstream refresh ran within the five-second minimum')

  const refreshing = await until(() => trace.reads().findLast(({ path, request }) =>
    path === `${cameraPath}/${refresh.key}` && !trace.responses.has(request) && !trace.failed.has(request),
  )?.request, 'expected a browser refresh waiting for the held upstream response')
  const [withdrawal] = await Promise.all([
    page.waitForResponse((response) => trace.demand(response) && response.request().postDataJSON().keys.length === 0),
    page.waitForEvent('requestfailed', { predicate: (request) => request === refreshing }),
    id('back').tap(),
  ])
  assert.equal(withdrawal.status(), 204)
  assert.deepEqual(withdrawal.request().postDataJSON(), { epoch, keys: [] })
  await home()
  await id('detail').waitFor({ state: 'hidden' })
  const stopped = await send('camera resume')
  assert.equal(stopped.cameraAttempts.length, 10, 'closing must cancel any producer queued behind the held read')
  const closedRequestCount = trace.requests.length
  await delay(5200)
  assert.equal(trace.requests.length, closedRequestCount, 'camera requests resumed after returning Home')
  assert.deepEqual((await stats()).cameraAttempts, stopped.cameraAttempts)

  const slug = slugs[0]
  await id('nav-' + slug).tap()
  await id('panel-room').waitFor()
  await until(() => trace.snapshots.some((msg) => msg.viewId === 'rooms/' + slug && msg.epoch !== epoch), 'no new room epoch')
  const stale = await probe(keys[0])
  assert.equal(stale.status(), 403)
  assert.equal((await stale.body()).length, 0)
  assert.deepEqual((await stats()).cameraAttempts, stopped.cameraAttempts)

  for (const { request, path } of trace.requests) {
    assert.equal(request.url(), origin + path, 'camera requests must use exact same-origin paths')
    if (path === cameraPath) {
      assert.equal(request.method(), 'POST')
      const body = request.postDataJSON()
      assert.deepEqual(Object.keys(body).sort(), ['epoch', 'keys'])
      assert.equal(body.epoch, epoch)
      assert.ok(body.keys.every((key) => keys.includes(key)))
      assert.equal(body.keys.length, new Set(body.keys).size)
    } else {
      assert.ok(keys.includes(path.slice(cameraPath.length + 1)), 'unexpected camera media path')
      assert.equal(request.method(), 'GET')
      assert.equal(request.headers()['x-panel-epoch'], String(epoch))
    }
  }
  assert.doesNotMatch(await page.content(), privateSource)
  assert.deepEqual(trace.leaked, [])
  assert.deepEqual(display.faults, [])
  assert.deepEqual(display.sockets, [origin.replace('https:', 'wss:') + '/ws'])
  assert.ok(display.requests.every((url) => url.startsWith(origin + '/') || url.startsWith(`blob:${origin}/`)))
  assert.equal((await stats()).commands, 0)
}

function installVideoDriver() {
  // Chromium opens the MediaSource itself. Supply the codec and buffering behavior
  // here so this lane does not require a proprietary H.264 decoder.
  const mimes = ['video/mp4; codecs="avc1.64001F"', 'video/mp4; codecs="avc1.64001F,mp4a.40.2"']
  const sources = new Map()
  const runs = window.cameraVideoRuns = []
  const create = URL.createObjectURL
  const revoke = URL.revokeObjectURL
  const play = HTMLMediaElement.prototype.play

  class FixtureMediaSource extends MediaSource {
    static isTypeSupported(type) {
      return mimes.includes(type)
    }

    addSourceBuffer(type) {
      if (!mimes.includes(type)) throw new TypeError('unexpected camera MIME type')
      const run = this.run
      const buffer = new EventTarget()
      buffer.appendBuffer = (part) => {
        run.bytes.push(...part)
        queueMicrotask(() => buffer.dispatchEvent(new Event('updateend')))
      }
      Object.defineProperty(buffer, 'buffered', { get: () => ({
        length: Number(run.bytes.length >= 24), start: () => 0, end: () => 1,
      }) })
      return buffer
    }
  }

  window.MediaSource = FixtureMediaSource
  URL.createObjectURL = (source) => {
    const url = create.call(URL, source)
    if (source instanceof FixtureMediaSource) {
      source.run = { bytes: [], played: false, revoked: false }
      runs.push(source.run)
      sources.set(url, source.run)
    }
    return url
  }
  URL.revokeObjectURL = (url) => {
    const run = sources.get(url)
    if (run) {
      run.revoked = true
      sources.delete(url)
    }
    revoke.call(URL, url)
  }
  HTMLMediaElement.prototype.play = function () {
    const run = sources.get(this.src)
    if (!run) return play.call(this)
    run.played = true
    return Promise.resolve()
  }
}

async function checkVideo(display) {
  const { page, ctx, origin, id, home, send, sockets, faults, requests } = display
  await page.addInitScript(installVideoDriver)
  const trace = observe(page, origin)
  const epoch = await land(display, trace)
  const liveRequests = () => trace.reads().filter(({ path }) => path.endsWith('/live'))
  const stats = () => send('video stats')
  const livePath = key => `${cameraPath}/${key}/live`
  const probe = key => ctx.request.get(origin + livePath(key), {
    headers: { 'Sec-Fetch-Site': 'same-origin', 'X-Panel-Epoch': String(epoch) },
    maxRedirects: 0,
    timeout: 6000,
  })
  const initial = await probe(keys[2])
  assert.equal(initial.status(), 403, 'the live route requires open camera demand')
  assert.equal((await initial.body()).length, 0)
  assert.deepEqual((await stats()).videoOpened, [])
  assert.deepEqual(trace.paths(), [], 'Home must leave both still and live media idle')

  const [demand] = await Promise.all([
    page.waitForResponse(trace.demand),
    id('group-cameras').tap(),
  ])
  checkOpening(demand, epoch, 204)
  assert.equal(demand.headers()['x-panel-camera-video'], '1')
  const grid = page.locator('[data-testid="cameras"][data-selected=""]')
  const toggle = id('camera-video-toggle')
  assert.equal(await toggle.count(), 0, 'the camera grid offers no live player')
  const select = async (index) => {
    await id('camera-' + keys[index]).tap()
    const selected = page.locator(`[data-testid="cameras"][data-selected="${keys[index]}"]`)
    await selected.getByTestId('camera-video-toggle').waitFor()
    const image = selected.locator('img')
    await image.waitFor()
    assert.equal(await image.evaluate(async (el) => {
      await el.decode()
      return el.naturalWidth
    }), 65 + index)
    return selected
  }
  const start = async (index) => {
    const [response] = await Promise.all([
      page.waitForResponse(response => response.url() === origin + livePath(keys[index])),
      toggle.tap(),
    ])
    assert.equal(response.status(), 200)
    assert.equal(response.headers()['content-type'], 'application/octet-stream')
    assert.equal(response.headers()['cache-control'], 'no-store')
    assert.equal(response.headers()['x-content-type-options'], 'nosniff')
    assert.equal(response.request().method(), 'GET')
    const headers = await response.request().allHeaders()
    assert.equal(headers['x-panel-epoch'], String(epoch))
    assert.equal(headers['sec-fetch-site'], 'same-origin')
    assert.equal(headers.authorization, undefined)
    assert.ok(!privateSource.test(JSON.stringify(response.headers())), 'live headers must keep upstream data private')
  }
  const playing = selected => selected.locator('video.playing')
  const runState = () => page.evaluate(() => window.cameraVideoRuns.map(({ bytes, played, revoked }) => ({
    hex: bytes.map(byte => byte.toString(16).padStart(2, '0')).join(''), played, revoked,
  })))
  const bytes = '0000000c6674797066616b650000000c6d6f6f6666616b65'
  const closed = count => until(async () => (await stats()).videoClosed.length === count, 'live reader did not close')
  // Every failed player asks again by itself, so the first wait of two seconds is all there is to see this.
  const fallback = async (selected) => {
    await selected.getByText('Video unavailable', { exact: true }).waitFor()
    await selected.getByRole('button', { name: 'Retry live', exact: true }).waitFor()
    await selected.locator('img').waitFor()
    assert.equal(await selected.locator('video').isVisible(), false)
    assert.equal(await selected.locator('video').getAttribute('src'), null)
  }

  let selected = await select(2)
  assert.equal(await toggle.innerText(), 'Play live')
  assert.deepEqual(liveRequests(), [], 'selecting a preview must wait for the play tap')
  await start(2)
  await playing(selected).waitFor()
  assert.deepEqual(await runState(), [{ hex: bytes, played: true, revoked: false }])
  const liveUrl = await playing(selected).getAttribute('src')

  // Camera 1's Home summary changes even while the camera detail covers it.
  // Wait for each applied HA diff, then deliver a fresh fragment to the same player.
  const sample = '0000000c6d6f6f666d6f7265'
  let received = bytes
  for (const [state, label] of [['unavailable', '1 offline'], ['idle', 'All online']]) {
    await send(`camera-state ${keys[0]} ${state}`)
    await id('group-cameras').getByText(label, { exact: true }).waitFor({ state: 'attached' })
    assert.equal(await playing(selected).getAttribute('src', { timeout: 2000 }), liveUrl)
    const { videoOpened, videoClosed } = await send('video sample')
    assert.deepEqual(videoOpened, [keys[2]])
    assert.deepEqual(videoClosed, [])
    received += sample
    await until(async () => (await runState())[0]?.hex === received, 'the original player did not receive the next fragment')
    assert.deepEqual(await runState(), [{ hex: received, played: true, revoked: false }])
    assert.equal(liveRequests().length, 1, 'other cameras must leave the live request in place')
    assert.ok(!trace.requests.some(({ request, path }) =>
      path === cameraPath && request.postDataJSON().keys.length === 0), 'other cameras must preserve camera demand')
  }

  await selected.getByTestId('camera-back').tap()
  await grid.waitFor()
  const restored = grid.getByTestId('camera-' + keys[0])
  await restored.waitFor()
  assert.doesNotMatch(await grid.innerText(), /\b(Idle|Recording)\b|resolution channel/i)
  assert.ok(await restored.isEnabled(), 'the grid must show Camera 1 as available again')
  const restoredStill = grid.locator('article').filter({ has: id('camera-' + keys[0]) }).locator('img')
  await restoredStill.waitFor()
  assert.equal(await restoredStill.evaluate(async (img) => {
    await img.decode()
    return img.naturalWidth
  }), 65)
  await closed(1)
  assert.deepEqual(await runState(), [{ hex: received, played: true, revoked: true }])

  selected = await select(4)
  assert.equal(liveRequests().length, 1, 'selecting another preview must also wait for the play tap')
  await send('video unsupported')
  await start(4)
  await fallback(selected)
  assert.equal((await runState()).length, 1, 'the unsupported codec must never initialize playback')
  assert.equal(await id('camera-sound').count(), 0)

  // The camera recovers, now with sound, and its picture starts without a tap. It opens muted.
  await send('video sound')
  await playing(selected).waitFor({ timeout: 15_000 })
  const video = playing(selected)
  const sound = id('camera-sound')
  assert.equal(await sound.innerText(), 'Unmute')
  assert.equal(await video.evaluate(el => el.muted), true)
  const target = await sound.boundingBox()
  assert.ok(target.width >= 48 && target.height >= 48, 'the sound key needs a full touch target')
  await sound.tap()
  await sound.getByText('Mute', { exact: true }).waitFor()
  assert.equal(await video.evaluate(el => el.muted), false)

  // A stream that ends comes back by itself, with the sound as it was left.
  const lost = await video.getAttribute('src')
  await send('video end')
  await until(async () => await video.count() && await video.getAttribute('src') !== lost, 'the ended stream did not come back', 15_000)
  assert.equal(await video.evaluate(el => el.muted), false)
  assert.equal(await sound.innerText(), 'Mute')
  assert.deepEqual((await runState()).at(-2), { hex: bytes, played: true, revoked: true })
  const { videoOpened: tries } = await stats()
  await closed(tries.length - 1)

  await send('video supported')
  const [withdrawal] = await Promise.all([
    page.waitForResponse(response => trace.demand(response) && response.request().postDataJSON().keys.length === 0),
    id('back').tap(),
  ])
  assert.equal(withdrawal.status(), 204)
  assert.deepEqual(withdrawal.request().postDataJSON(), { epoch, keys: [] })
  await home()
  await id('detail').waitFor({ state: 'hidden' })
  await closed(tries.length)
  assert.deepEqual((await runState()).at(-1), { hex: bytes, played: true, revoked: true })
  const denied = await probe(keys[4])
  assert.equal(denied.status(), 403, 'returning Home withdraws live demand')
  assert.equal((await denied.body()).length, 0)
  // Garage is a single selected camera immediately, even with the wall off.
  const garage = id('garage-camera')
  const [opening] = await Promise.all([page.waitForResponse(trace.demand), id('group-garage').tap()])
  assert.deepEqual(opening.request().postDataJSON(), { epoch, keys: [keys[8]] })
  assert.equal(opening.headers()['x-panel-camera-wall'], undefined)
  await garage.getByText('Live', { exact: true }).waitFor()
  assert.equal(await garage.getByTestId('camera-back').count(), 0)
  const playingUrl = await playing(garage).getAttribute('src')
  assert.ok(playingUrl.startsWith('blob:'))
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    const stage = await garage.boundingBox()
    const video = await playing(garage).boundingBox()
    assert.ok(video.width >= width * .39 && video.height >= height * .39 &&
      ['x', 'y', 'width', 'height'].every(k => Math.abs(stage[k] - video[k]) <= 1),
    `Garage playback must fill the stage at ${width}×${height}: ${JSON.stringify({ stage, video })}`)
  }
  // Enlarge grows the running picture over the whole screen and covers the doors. Escape returns to them.
  const doors = id('access-detail').locator('article[data-testid^="detail-"]')
  await garage.getByRole('button', { name: /^Enlarge / }).tap()
  await until(async () => {
    const box = await playing(garage).boundingBox()
    return box && box.x === 0 && box.y === 0 && box.width === 1920 && box.height === 1080
  }, 'the garage picture did not fill the screen')
  assert.equal(await doors.first().isVisible(), false, 'nothing under the enlarged picture may be reached')
  assert.equal(await id('back').isVisible(), false)
  await page.keyboard.press('Escape')
  await doors.first().waitFor()
  assert.ok((await playing(garage).boundingBox()).width < 1920)
  assert.equal(await playing(garage).getAttribute('src'), playingUrl, 'enlarging restarted the player')
  await doors.first().tap()
  await send(`camera-state ${keys[0]} unavailable`)
  await id('group-cameras').getByText('1 offline', { exact: true }).waitFor({ state: 'attached' })
  assert.equal(await playing(garage).getAttribute('src'), playingUrl, 'a sibling tap or Home diff restarted the player')
  await garage.getByRole('button', { name: 'Pause video' }).tap()
  await closed(tries.length + 1)
  await garage.getByText('Snapshots', { exact: true }).waitFor()
  assert.equal(await garage.getByText('Live', { exact: true }).count(), 0)
  await garage.getByRole('button', { name: 'Play live' }).tap()
  await garage.getByText('Live', { exact: true }).waitFor()
  const [release] = await Promise.all([page.waitForResponse(trace.demand), page.keyboard.press('Escape')])
  assert.deepEqual(release.request().postDataJSON(), { epoch, keys: [] })
  await id('detail').waitFor({ state: 'hidden' })
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await closed(tries.length + 2)
  assert.ok(!trace.reads().some(({ path }) => path.endsWith('/mosaic')), 'Garage must never open a wall')
  const { videoOpened, videoClosed, commands } = await stats()
  assert.ok(tries.length >= 4 && tries.length <= 7, `the camera was asked for at growing waits, not ${tries.length} times`)
  const selections = [keys[2], ...Array(tries.length - 1).fill(keys[4]), keys[8], keys[8]]
  assert.deepEqual(videoOpened, selections)
  assert.deepEqual(videoClosed, selections)
  assert.deepEqual(liveRequests().map(({ request }) => request.url()), selections.map(key => origin + livePath(key)))
  assert.equal(commands, 0)
  assert.ok(!privateSource.test(await page.content()), 'the page must keep upstream data private')
  assert.deepEqual(trace.leaked, [])
  assert.deepEqual(faults, [])
  assert.deepEqual(sockets, [origin.replace('https:', 'wss:') + '/ws'])
  assert.ok(requests.every(url => (url.startsWith(origin + '/') || url.startsWith(`blob:${origin}/`)) &&
    !privateSource.test(url)), 'all page resources must stay on the Panel origin')
}

/** The garage sheet stays through a lost link, with its place for the picture, and plays again on the new one: one stream each, and none left over. */
async function checkGarageReturn({ page, ctx, id, send, origin, home, faults }) {
  await page.addInitScript(installVideoDriver)
  const trace = observe(page, origin)
  const epoch = await land({ page, origin, home, send }, trace)
  const garage = id('garage-camera'), live = garage.getByText('Live', { exact: true })
  const streams = async (opened, closed) => {
    let seen
    await until(async () => {
      const { videoOpened, videoClosed } = await send('video stats')
      seen = [videoOpened.length, videoClosed.length]
      return seen[0] === opened && seen[1] === closed
    }, `${opened} streams opened and ${closed} closed`).catch(error => { throw new Error(`${error.message}, not ${seen}`) })
  }
  /** Away and back. Nobody touches the sheet, and what stands in it keeps its place. */
  const interrupt = async (last, label) => {
    const box = await garage.boundingBox()
    await ctx.setOffline(true)
    await send('disconnect')
    await garage.getByText('Preview unavailable', { exact: true }).waitFor()
    assert.deepEqual(await garage.boundingBox(), box, label + ': the picture keeps its place')
    await streams(last, last)
    const asked = trace.requests.length
    await delay(1200)
    assert.equal(trace.requests.length, asked, label + ': nobody asks without a link')
    const [demand] = await Promise.all([page.waitForResponse(trace.demand), ctx.setOffline(false)])
    const asks = demand.request().postDataJSON()
    assert.deepEqual(asks.keys, [keys[8]])
    assert.ok(asks.epoch > since, 'the picture belongs to the new link')
    since = asks.epoch
    await garage.locator('video.playing').waitFor()
    await streams(last + 1, last)
  }
  let since = epoch
  const close = async () => {
    await page.keyboard.press('Escape')
    await id('detail').waitFor({ state: 'detached' })
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  }
  await id('group-garage').tap()
  await live.waitFor()
  await close()
  // Opened again without a link, the sheet has a place for the picture and nothing in it.
  await ctx.setOffline(true)
  await send('disconnect')
  await id('group-garage').tap()
  await garage.getByText('Preview unavailable', { exact: true }).waitFor()
  await streams(1, 1)
  await ctx.setOffline(false)
  await live.waitFor()
  await streams(2, 1)
  await interrupt(2, 'small')
  await live.waitFor()
  await garage.getByRole('button', { name: /^Enlarge / }).tap()
  await id('camera-back').waitFor()
  await interrupt(3, 'enlarged')
  await id('camera-back').tap()
  await live.waitFor()
  await close()
  await streams(4, 4)
  assert.deepEqual(faults, [])
}

/** A camera that Home Assistant reports unavailable says so in its tile and comes back by itself. The others play on as if nothing were. */
async function checkCameraOff({ page, id, send, origin, home, faults }) {
  const trace = observe(page, origin)
  await land({ page, origin, home, send }, trace)
  const tile = key => page.locator('[data-testid="cameras"] article').filter({ has: id('camera-' + key) })
  const off = page.getByTestId('cameras').getByText('Camera unavailable', { exact: true })
  const demands = () => trace.requests.filter(({ path }) => path === cameraPath).map(({ request }) => request.postDataJSON().keys)
  const pictures = async count => until(async () => await page.getByTestId('cameras').locator('img').count() === count, `${count} pictures`, 8500)
  await id('group-cameras').tap()
  await pictures(9)
  await send(`camera-state ${keys[4]} unavailable`)
  await tile(keys[4]).getByText('Camera unavailable', { exact: true }).waitFor()
  await pictures(8)
  assert.equal(await off.count(), 1)
  assert.ok(await id('camera-' + keys[4]).isDisabled())
  const { length } = trace.reads()
  await until(() => trace.reads().length >= length + 8, 'the other eight are not refreshed', 8500)
  assert.ok(!trace.reads().slice(length).some(({ path }) => path.endsWith('/' + keys[4])), 'nobody asks for a camera that is off')
  await send(`camera-state ${keys[4]} idle`)
  await off.waitFor({ state: 'detached' })
  await pictures(9)
  assert.deepEqual(demands(), [keys], 'one that goes or returns must not start the others again')
  for (const key of keys) await send(`camera-state ${key} unavailable`)
  await until(async () => await off.count() === 9 && demands().length === 2, 'nine that are off')
  await send(`camera-state ${keys[2]} idle`)
  await tile(keys[2]).locator('img').waitFor()
  await pictures(1)
  assert.equal(await off.count(), 8)
  assert.deepEqual(demands(), [keys, [], keys])
  assert.deepEqual(faults, [])
}

/**
 * The file that draws the picture does not come. Its place says so beside doors that work on. Only a new page has the
 * file (version.ts): it comes by itself or with "Try again", and opens the sheet again.
 */
async function checkGarageFile({ page, id, send, origin, home }) {
  await page.addInitScript(installVideoDriver)
  const garage = id('garage-camera'), lost = garage.locator('.lost')
  const missing = route => route.abort('internetdisconnected')
  for (const asked of [false, true]) {
    const trace = observe(page, origin)
    await land({ page, origin, home, send: async () => ({ cameraAttempts: [] }) }, trace)
    // The locks bring everything else that this sheet needs.
    await id('group-locks').tap()
    await id('access-detail').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    await page.route('**/version.json', missing)
    await page.route('**/assets/*.js', missing)
    await id('group-garage').tap()
    await lost.getByRole('heading', { name: 'The picture is unavailable', exact: true }).waitFor()
    assert.ok(await id('access-detail').locator('.access-card').first().isVisible(), 'the doors do not need it')
    const [place, words] = [await garage.boundingBox(), await lost.boundingBox()]
    assert.ok(words.x >= place.x && words.y >= place.y && words.width <= place.width && words.height <= place.height, 'the words fit in the place of the picture')
    const loaded = page.waitForEvent('load', { timeout: 16_000 })
    await page.unroute('**/assets/*.js', missing)
    await page.unroute('**/version.json', missing)
    await delay(400) // A sheet takes no press for its first 350 ms.
    if (asked) await lost.getByRole('button', { name: 'Try again', exact: true }).tap()
    await loaded
    await garage.locator('video.playing').waitFor()
    // The picture ends with its sheet. Otherwise the next page would seem to ask for one.
    await Promise.all([page.waitForResponse(trace.demand), page.keyboard.press('Escape')])
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  }
}

/**
 * A sheet is tapped, and the session changes before its file is there. The tap still opens it, for the new session:
 * once with the first sheet of a page, which fetches the frame of all sheets, and once with the sheet's own file.
 * The picture in it belongs to the new session alone, and it ends with the sheet.
 */
async function checkLateSheet({ page, id, send, origin, home, faults }) {
  await page.addInitScript(installVideoDriver)
  const streams = () => send('video stats').then(({ videoOpened, videoClosed }) => [videoOpened.length, videoClosed.length].join())
  const close = async () => {
    await page.keyboard.press('Escape')
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  }
  for (const [round, own] of [[1, false], [2, true]]) {
    const trace = observe(page, origin)
    const first = await land({ page, origin, home, send: async () => ({ cameraAttempts: [] }) }, trace)
    if (own) {
      // Its file is not the one of the garage (chunkGroups in vite.config.ts).
      await id('group-board').tap()
      await id('board-detail').waitFor()
      await close()
    }
    let release
    const held = new Promise(resolve => { release = resolve })
    const late = async route => { await held; await route.continue() }
    await page.route('**/assets/*.js', late)
    const asked = page.waitForRequest('**/assets/*.js')
    await id('group-garage').tap()
    await asked
    await send('disconnect')
    const { epoch } = await until(() => trace.snapshots.find(msg => msg.viewId === 'home' && msg.epoch > first), 'no new session', 8000)
    release()
    await id('access-detail').locator('.access-card').first().waitFor()
    const demands = () => trace.requests.filter(({ path }) => path === cameraPath).map(({ request }) => request.postDataJSON())
    await id('garage-camera').locator('video.playing').waitFor()
    assert.deepEqual(demands(), [{ epoch, keys: [keys[8]] }], 'only the new session asks for the picture')
    assert.equal(await streams(), `${round},${round - 1}`)
    assert.equal(await page.locator('.fail').count(), 0)
    await page.unroute('**/assets/*.js', late)
    await close()
    await until(() => demands().length === 2, 'the picture is not given back')
    assert.deepEqual(demands()[1], { epoch, keys: [] })
    await until(async () => await streams() === `${round},${round}`, 'the picture outlives its sheet')
  }
  assert.deepEqual(faults, [])
}

/** The scenes of the cameras: what `withDisplay` takes after the browser. */
const cameraScenes = {
  'camera pictures': ['lan', checkEnabled, false, 'on'],
  'camera video': ['lan', checkVideo, false, 'video'],
  'one camera switched off': ['lan', checkCameraOff, false, 'on'],
  'cameras switched off': ['lan', checkDefaultOff, false, 'off'],
  'Garage picture after a lost link': ['lan', checkGarageReturn, false, 'video'],
  'the file of the Garage picture': ['lan', checkGarageFile, false, 'video'],
  'a sheet tapped while the session changes': ['lan', checkLateSheet, false, 'video'],
}

module.exports = { cameraScenes }


async function checkWall(page, grid) {
  const saved = page.viewportSize()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    assert.deepEqual(await grid.boundingBox(), { x: 0, y: 0, width, height })
    const cells = await grid.locator('article > button').evaluateAll(nodes => nodes.map(button => {
      const { x, y, width, height } = button.getBoundingClientRect()
      return { x, y, width, height, hit: document.elementFromPoint(x + width / 2, y + height / 2) === button }
    }))
    assert.equal(cells.length, 9)
    for (const [i, cell] of cells.entries()) {
      assert.ok(cell.hit && Math.abs(cell.x - i % 3 * width / 3) < 1 && Math.abs(cell.y - Math.floor(i / 3) * height / 3) < 1)
      assert.ok(Math.abs(cell.width - width / 3) < 1 && Math.abs(cell.height - height / 3) < 1)
    }
    assert.equal(await page.locator('header[inert], nav[inert]').count(), 2)
    assert.ok(await page.getByTestId('back').isVisible())
  }
  if (saved) await page.setViewportSize(saved)
}
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected.cjs views')
