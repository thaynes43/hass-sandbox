const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

const cameraPath = '/media/cameras'
const keys = Array.from({ length: 9 }, (_, index) => `qa_cam_${index + 1}`)
const privateSource = /camera\.browser_fixture_|NeverShowCamera|\/api\/camera_proxy\//i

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
  assert.deepEqual(trace.requests, [], 'landing Home must not request camera media')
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
  assert.deepEqual(trace.requests, [], 'a refresh interval on Home must not start camera media')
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
  assert.deepEqual(trace.reads(), [], 'refused demand must never attempt a still')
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

async function checkConnectedCameras(browser, withDisplay) {
  assert.match(browser.version(), /^134[.]/)
  await withDisplay(browser, 'lan', checkDefaultOff, false, 'off')
  await withDisplay(browser, 'lan', checkEnabled, false, 'on')
  console.log('Connected cameras passed default-off fallback, nine JPEGs, selected still, refresh limit and teardown')
}

module.exports = { checkConnectedCameras }
