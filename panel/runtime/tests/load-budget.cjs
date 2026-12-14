const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

// Home is ready once the UI and version check are complete. Also require
// 500 ms without HTTP starts or completions, bounded by a five-second deadline.
// Observe the full interval, including requests still in flight at readiness.
async function loadHome({ page, home, origin, sockets, snapshots, requests }, warm) {
  const from = requests.length
  const pending = new Set()
  const started = (request) => pending.add(request)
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
  page.once('websocket', (ws) => {
    socket = ws
    ws.on('framereceived', countFrame)
  })
  const socketFrom = sockets.length
  const firstHome = snapshots.length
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
  lastFinish = performance.now()
  const deadline = lastFinish + 5000
  let http
  while (performance.now() < deadline) {
    await delay(100)
    if (pending.size > 0 || performance.now() - lastFinish < 500) continue
    const count = requests.length
    const sample = await page.evaluate(() => {
      const entries = [...performance.getEntriesByType('navigation'), ...performance.getEntriesByType('resource')]
      return {
        entries: entries.length,
        transferred: entries.reduce((sum, item) => sum + item.transferSize, 0),
        misses: entries.filter((item) => item.transferSize > 0).length,
      }
    })
    if (count === requests.length && sample.entries === count - from) {
      http = sample
      break
    }
  }
  page.off('request', started)
  page.off('requestfinished', finished)
  socket?.off('framereceived', countFrame)
  assert.ok(http, 'startup HTTP requests did not settle or timing entries were missing')
  assert.ok(http.transferred > 0 && http.entries >= 4, 'missing HTTP load measurements')
  assert.deepEqual(snapshots.slice(firstHome), ['home'])
  assert.deepEqual(sockets.slice(socketFrom), [origin.replace('https:', 'wss:') + '/ws'])
  assert.ok(received > 0)
  const urls = requests.slice(from)
  return {
    transfer: http.transferred + received,
    requests: http.entries + 1,
    misses: http.misses + 1,
    external: urls.filter((url) => !url.startsWith(origin + '/')).length,
  }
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

async function measureHome(display) {
  const { checkBundle } = await import('../../client/scripts/check-bundle.mjs')
  const { loadViolations } = await import('../../tools/budget.mjs')
  const cold = await loadHome(display, false)
  const warm = await loadHome(display, true)
  const idle = await idleHome(display.page)
  await display.home()
  assert.equal(await display.id('stale-banner').count(), 0)
  assert.equal(display.sockets.length, 2)
  const { usedSize: heapSampleBytes } = await display.cdp.send('Runtime.getHeapUsage')
  const { js, css } = checkBundle('panel/client/dist')
  const metrics = {
    initialJsGzipBytes: js,
    initialCssGzipBytes: css,
    transferBytes: cold.transfer,
    coldRequests: cold.requests,
    warmMisses: warm.misses,
    otherOriginRequests: cold.external + warm.external,
    ...idle,
  }
  const diagnostics = { warmTransferBytes: warm.transfer, warmRequests: warm.requests, heapSampleBytes }
  console.log('LAN Home desktop R1/R2/R4', JSON.stringify({ ...metrics, ...diagnostics }))
  assert.ok(Number.isFinite(heapSampleBytes) && heapSampleBytes > 0)
  assert.deepEqual(loadViolations(metrics), [])
}

module.exports = { measureHome }
