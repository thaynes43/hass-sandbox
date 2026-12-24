const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

async function loadHome({ page, home, origin, sockets, snapshots, requests }, warm) {
  const from = requests.length
  const observed = []
  const pending = new Set()
  const started = (request) => {
    observed.push(request)
    pending.add(request)
  }
  let lastFinish = 0
  const finished = (request) => {
    pending.delete(request)
    lastFinish = performance.now()
  }
  page.on('request', started)
  page.on('requestfinished', finished)
  let socket
  let received = 0
  const countFrame = ({ payload }) => { received += Buffer.byteLength(payload) }
  const opened = (ws) => {
    socket = ws
    ws.on('framereceived', countFrame)
  }
  page.once('websocket', opened)
  const socketFrom = sockets.length
  const firstHome = snapshots.length

  // Also wait for HTTP to settle after the cold idle window. A delayed import
  // can begin after the initial quiet period or still be in flight at idle end.
  async function settledHttp() {
    lastFinish = performance.now()
    const deadline = lastFinish + 5000
    while (performance.now() < deadline) {
      await delay(100)
      if (pending.size > 0 || performance.now() - lastFinish < 500) continue
      const count = requests.length
      const sample = await page.evaluate(() => {
        const resources = performance.getEntriesByType('resource')
        const entries = [...performance.getEntriesByType('navigation'), ...resources]
        return {
          entries: entries.length,
          transferred: entries.reduce((sum, item) => sum + item.transferSize, 0),
          misses: entries.filter((item) => item.transferSize > 0).length,
          resources: resources.map(({ name, encodedBodySize, decodedBodySize }) => ({ name, encodedBodySize, decodedBodySize })),
        }
      })
      if (count === requests.length && sample.entries === count - from) return sample
    }
    throw new Error('Home HTTP requests did not settle or timing entries were missing')
  }

  try {
    const version = page.waitForResponse(origin + '/version.json')
    const response = warm ? await page.reload() : await page.goto(origin + '/')
    assert.equal(response.status(), 200)
    assert.equal(response.request().redirectedFrom(), null)
    assert.equal(page.url(), origin + '/')
    assert.equal(await response.headerValue('set-cookie'), null)
    await home()
    const manifest = await version
    assert.ok(manifest.ok())
    assert.equal(await manifest.finished(), null)
    const startup = await settledHttp()
    const idle = warm ? undefined : await idleHome(page)
    const http = warm ? startup : await settledHttp()
    assert.ok(http.transferred > 0 && http.entries >= 4, 'missing HTTP load measurements')
    assert.deepEqual(snapshots.slice(firstHome), ['home'])
    assert.deepEqual(sockets.slice(socketFrom), [origin.replace('https:', 'wss:') + '/ws'])
    assert.ok(received > 0)
    assert.equal(observed.length, requests.length - from)
    return {
      transfer: http.transferred + received,
      requests: http.entries + 1,
      misses: http.misses + 1,
      external: requests.slice(from).filter((url) => !url.startsWith(origin + '/')).length,
      observed,
      resources: http.resources,
      idle,
    }
  } finally {
    page.off('request', started)
    page.off('requestfinished', finished)
    page.off('websocket', opened)
    socket?.off('framereceived', countFrame)
  }
}

async function measureInitialAssets(origin, { observed, resources }, { assets, initialFiles, lazyFiles }) {
  const timings = new Map()
  for (const entry of resources) {
    if (!timings.has(entry.name)) timings.set(entry.name, [])
    timings.get(entry.name).push(entry)
  }

  const sizes = { js: 0, css: 0 }
  const loaded = new Set()
  for (const request of observed) {
    const url = new URL(request.url())
    const name = url.pathname.slice(1)
    const asset = assets.get(name)
    const response = await request.response()
    const headers = response?.headers() ?? {}
    const mime = headers['content-type']?.split(';')[0].trim().toLowerCase()
    const js = asset?.type === 'js' || /\.(?:[cm]?js)$/i.test(name) || request.resourceType() === 'script' ||
      /^(?:text|application)\/(?:javascript|ecmascript|x-javascript)$/.test(mime ?? '')
    const css = asset?.type === 'css' || /\.css$/i.test(name) || request.resourceType() === 'stylesheet' || mime === 'text/css'
    assert.ok(url.origin !== origin || !lazyFiles.has(name), `Home loaded an on-demand asset: ${name}`)
    if (!js && !css) continue
    assert.notEqual(js, css, 'conflicting Home asset type')
    const type = js ? 'js' : 'css'
    assert.ok(url.origin === origin && !url.search && !url.hash && asset?.type === type, 'unrecognized Home script or stylesheet')
    assert.equal(request.redirectedFrom(), null)
    assert.equal(response?.status(), 200, 'Home asset did not return HTTP 200')
    assert.equal(headers['content-encoding'], 'gzip', 'Home asset was served without gzip')
    const size = timings.get(url.href)?.shift()
    assert.ok(size?.encodedBodySize > 0, 'missing encoded HTTP body size for Home asset')
    assert.equal(size.encodedBodySize, Number(headers['content-length']))
    assert.equal(size.decodedBodySize, asset.decoded)
    sizes[type] += size.encodedBodySize
    loaded.add(name)
  }
  for (const name of initialFiles) {
    if (assets.get(name).type !== 'other') assert.ok(loaded.has(name), `Home did not load an initial asset: ${name}`)
  }
  return sizes
}

async function idleHome(page) {
  return page.evaluate(async () => {
    if (!PerformanceObserver.supportedEntryTypes.includes('longtask')) throw new Error('No long task observer')
    const tasks = []
    const observer = new PerformanceObserver((list) => tasks.push(...list.getEntries()))
    observer.observe({ type: 'longtask' })
    const start = performance.now()
    await new Promise((done) => setTimeout(done, 60_100))
    const idleWindowMs = performance.now() - start
    tasks.push(...observer.takeRecords())
    observer.disconnect()
    const durations = tasks.filter((entry) => entry.startTime >= start).map((entry) => entry.duration)
    return {
      idleWindowMs,
      idleLongestTaskMs: Math.max(0, ...durations),
      idleTasksOver50PerMinute: durations.filter((ms) => ms > 50).length * 60_000 / idleWindowMs,
    }
  })
}

// Returns the limits as a check of its own: the caller runs it last, so a Home that is
// too large still fails, and the same run shows what else is wrong.
async function measureHome(display) {
  const { checkBundle, measureBundle } = await import('../../client/scripts/check-bundle.mjs')
  const { loadViolations } = await import('../../tools/budget.mjs')
  const bundle = measureBundle('panel/client/dist')
  const cold = await loadHome(display, false)
  const { js, css } = await measureInitialAssets(display.origin, cold, bundle)
  const warm = await loadHome(display, true)
  await display.home()
  assert.equal(await display.id('stale-banner').count(), 0)
  assert.equal(display.sockets.length, 2)
  const { usedSize: heapSampleBytes } = await display.cdp.send('Runtime.getHeapUsage')
  const metrics = {
    initialJsGzipBytes: js,
    initialCssGzipBytes: css,
    transferBytes: cold.transfer,
    coldRequests: cold.requests,
    warmMisses: warm.misses,
    otherOriginRequests: cold.external + warm.external,
    ...cold.idle,
  }
  const diagnostics = { warmTransferBytes: warm.transfer, warmRequests: warm.requests, heapSampleBytes }
  console.log('LAN Home desktop R1/R2/R4', JSON.stringify({ ...metrics, ...diagnostics }))
  assert.ok(Number.isFinite(heapSampleBytes) && heapSampleBytes > 0)
  return () => {
    assert.deepEqual(loadViolations(metrics), [])
    checkBundle('panel/client/dist', { packagedLimit: 190000 })
  }
}

module.exports = { measureHome }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected.cjs measured')
