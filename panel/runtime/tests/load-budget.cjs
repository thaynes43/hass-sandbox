const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

// Resource Timing covers HTTP responses. WebSocket upgrades and the initial
// Home payload are counted separately. No URLs or payloads go into the report.
async function loadHome({ page, home, origin, sockets, snapshots, requests }, warm) {
  const frames = []
  const from = requests.length
  const socketFrom = sockets.length
  const firstHome = snapshots.length
  const version = page.waitForResponse(origin + '/version.json')
  page.once('websocket', (socket) => {
    socket.on('framereceived', ({ payload }) => {
      if (frames.length) return
      const msg = JSON.parse(String(payload))
      if (msg.type === 'snapshot' && msg.available && msg.viewId === 'home') frames.push(Buffer.byteLength(payload))
    })
  })
  const response = warm ? await page.reload() : await page.goto(origin + '/')
  assert.equal(response.status(), 200)
  assert.equal(response.request().redirectedFrom(), null)
  assert.equal(page.url(), origin + '/')
  assert.equal(await response.headerValue('set-cookie'), null)
  await home()
  const manifest = await version
  assert.ok(manifest.ok())
  await manifest.finished()
  assert.deepEqual(snapshots.slice(firstHome), ['home'])
  assert.deepEqual(sockets.slice(socketFrom), [origin.replace('https:', 'wss:') + '/ws'])
  assert.ok(frames[0] > 0)
  const http = await page.evaluate(() => {
    const entries = [...performance.getEntriesByType('navigation'), ...performance.getEntriesByType('resource')]
    return {
      entries: entries.length,
      transferred: entries.reduce((sum, item) => sum + item.transferSize, 0),
      misses: entries.filter((item) => item.transferSize > 0).length,
    }
  })
  const urls = requests.slice(from)
  assert.ok(http.transferred > 0 && http.entries >= 4, 'missing HTTP load measurements')
  assert.equal(http.entries, urls.length, 'unaccounted HTTP request')
  return {
    transfer: http.transferred + frames[0],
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
  await delay(500) // Let the first paint and startup work settle before measuring idle time.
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
  console.log('LAN Home desktop R1/R2/R4', JSON.stringify({ ...metrics, heapSampleBytes }))
  assert.ok(Number.isFinite(heapSampleBytes) && heapSampleBytes > 0)
  assert.deepEqual(loadViolations(metrics), [])
}

module.exports = { measureHome }
