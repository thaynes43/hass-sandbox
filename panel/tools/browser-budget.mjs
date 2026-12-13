import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { readFile, writeFile } from 'node:fs/promises'
import { extname, resolve, sep } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { gzipSync } from 'node:zlib'
import { chromium } from 'playwright'
import { WebSocket } from 'ws'
import { minimumSoakMs, requiredDropMs, throttle } from './budget.mjs'
import { fixture, startMockHa } from './mock-ha.mjs'

const minute = 60_000
const [, , mode, distPath, output, runtimeLog] = process.argv
assert.ok(process.platform === 'linux' && process.env.PANEL_BUDGET_CI === '1',
  'Browser execution requires the isolated Linux CI job')
assert.ok(mode === 'scaffold' || mode === 'integrated', 'Choose scaffold or integrated')
assert.ok(distPath && output, 'Specify a build directory and output JSON path')
const dist = resolve(distPath)

async function serveScaffold() {
  const contentTypes = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' }
  const server = createServer(async (request, response) => {
    const path = new URL(request.url, 'http://127.0.0.1').pathname
    const filename = resolve(dist, '.' + (path === '/' ? '/index.html' : path))
    if (!filename.startsWith(dist + sep)) return response.writeHead(404).end()
    try {
      const body = gzipSync(await readFile(filename))
      response.writeHead(200, {
        'content-type': contentTypes[extname(filename)] ?? 'application/octet-stream',
        'content-encoding': 'gzip',
        'cache-control': path.startsWith('/assets/') ? 'public, max-age=31536000, immutable' : 'no-cache',
      }).end(body)
    } catch {
      response.writeHead(path === '/favicon.ico' ? 204 : 404).end()
    }
  })
  await new Promise((done, reject) => server.once('error', reject).listen(0, '127.0.0.1', done))
  return {
    origin: `http://127.0.0.1:${server.address().port}`,
    close: () => new Promise((done) => server.close(done)),
  }
}

function trackRequests(cdp, origin) {
  let requests = []
  let byId = new Map()
  const remember = (id, url, redirects = null) => {
    if (redirects && byId.has(id)) {
      Object.assign(byId.get(id), { bytes: redirects.encodedDataLength, status: redirects.status })
    }
    const request = { id, url, bytes: null, cached: false }
    requests.push(request)
    byId.set(id, request)
  }
  cdp.on('Network.requestWillBeSent', ({ requestId, request, redirectResponse }) => {
    if (/^https?:/.test(request.url)) remember(requestId, request.url, redirectResponse)
  })
  cdp.on('Network.webSocketCreated', ({ requestId, url }) => remember(requestId, url))
  cdp.on('Network.webSocketHandshakeResponseReceived', ({ requestId, response }) => {
    const headerText = response.headersText ??
      Object.entries(response.headers).map(([name, value]) => `${name}: ${value}\r\n`).join('')
    Object.assign(byId.get(requestId), { bytes: Buffer.byteLength(headerText), status: response.status })
  })
  cdp.on('Network.requestServedFromCache', ({ requestId }) => {
    if (byId.has(requestId)) byId.get(requestId).cached = true
  })
  cdp.on('Network.responseReceived', ({ requestId, response, type }) => {
    if (!byId.has(requestId)) return
    const request = byId.get(requestId)
    request.cached ||= response.fromDiskCache || response.fromPrefetchCache
    Object.assign(request, { type, status: response.status })
  })
  cdp.on('Network.loadingFinished', ({ requestId, encodedDataLength }) => {
    if (byId.has(requestId)) byId.get(requestId).bytes = encodedDataLength
  })
  return {
    reset() {
      requests = []
      byId = new Map()
    },
    async measure(cold) {
      const current = [...requests]
      let otherOriginRequests = 0
      let transferBytes = 0
      let initialJsGzipBytes = 0
      let initialCssGzipBytes = 0
      for (const request of current) {
        const requestOrigin = new URL(request.url.replace(/^ws/, 'http')).origin
        if (requestOrigin !== origin) {
          otherOriginRequests++
          continue
        }
        assert.ok(Number.isFinite(request.bytes), 'Initial request still pending or failed')
        const missingFavicon = request.status === 404 && new URL(request.url).pathname === '/favicon.ico'
        assert.ok(request.status === 101 || (request.status >= 200 && request.status < 400) || missingFavicon,
          'Unexpected initial response status')
        transferBytes += request.bytes
        if (cold && (request.type === 'Script' || request.type === 'Stylesheet')) {
          const { body, base64Encoded } = await cdp.send('Network.getResponseBody', { requestId: request.id })
          assert.ok(body.length > 0, 'An initial JS or CSS response was empty')
          const bytes = gzipSync(Buffer.from(body, base64Encoded ? 'base64' : 'utf8')).length
          if (request.type === 'Script') initialJsGzipBytes += bytes
          else initialCssGzipBytes += bytes
        }
      }
      return cold
        ? { transferBytes, initialJsGzipBytes, initialCssGzipBytes, coldRequests: current.length, otherOriginRequests }
        : { warmMisses: current.filter((request) => !request.cached).length, otherOriginRequests }
    },
  }
}

async function measureLoad(page, cdp, target, metrics) {
  const tracker = trackRequests(cdp, target.origin)
  await cdp.send('Network.enable')
  const load = async () => {
    const response = await page.goto(target.origin, { waitUntil: 'load' })
    assert.ok(response?.ok(), 'Panel initial document failed to load')
    await target.waitForLamp?.(page, false)
    // Let load-triggered requests complete. Live updates travel over the open WebSocket.
    await page.waitForLoadState('networkidle')
  }
  await load()
  Object.assign(metrics, await tracker.measure(true))
  await page.goto('about:blank')
  tracker.reset()
  await load()
  const warm = await tracker.measure(false)
  metrics.warmMisses = warm.warmMisses
  metrics.otherOriginRequests += warm.otherOriginRequests
  await cdp.send('Network.disable')
}

async function measureIdle(page, metrics, windowMs) {
  Object.assign(metrics, await page.evaluate(async (windowMs) => {
    if (!PerformanceObserver.supportedEntryTypes.includes('longtask')) throw new Error('Long Task API unavailable')
    const tasks = []
    const collect = (entries) => entries.forEach((entry) => tasks.push(entry.duration))
    const observer = new PerformanceObserver((list) => collect(list.getEntries()))
    observer.observe({ type: 'longtask' })
    const start = performance.now()
    await new Promise((done) => setTimeout(done, windowMs))
    collect(observer.takeRecords())
    observer.disconnect()
    return {
      idleWindowMs: performance.now() - start,
      idleLongestTaskMs: tasks.reduce((longest, ms) => Math.max(longest, ms), 0),
      idleTasksOver50PerMinute: tasks.filter((ms) => ms > 50).length,
    }
  }, windowMs))
}

async function heapBytes(cdp) {
  await cdp.send('HeapProfiler.collectGarbage')
  const { usedSize } = await cdp.send('Runtime.getHeapUsage')
  assert.ok(Number.isFinite(usedSize) && usedSize > 0, 'Chromium heap metric unavailable')
  return usedSize
}

async function measureRecovery(target, mock, page, metrics) {
  await target.tapLamp(page, true)
  await target.waitForLamp(page, true)
  const answering = await mock.restart()
  await target.waitForLamp(page, false)
  metrics.restartRecoveryMs = performance.now() - answering

  const dropStart = performance.now()
  const restored = target.disconnectPanel(page, requiredDropMs)
  const changed = mock.burst({ durationMs: 20 })
  const stale = async () => {
    await target.waitForStale(page)
    metrics.dropStaleMs = performance.now() - dropStart
  }
  const [linkReturn, changes] = await Promise.all([restored, changed, stale()])
  assert.equal(changes, 1)
  assert.ok(Number.isFinite(linkReturn) && linkReturn <= performance.now(), 'Link restoration timestamp missing')
  metrics.dropWindowMs = linkReturn - dropStart
  await target.waitForLamp(page, true)
  metrics.dropRecoveryMs = performance.now() - linkReturn

  await target.sleepPanel(page)
  const wakeStart = performance.now()
  await target.wakePanel(page)
  await target.tapLamp(page, false)
  await target.waitForLamp(page, false)
  metrics.wakeTapMs = performance.now() - wakeStart
}

async function measureSoak(target, mock, page, cdp, metrics) {
  const start = performance.now()
  const baseline = await heapBytes(cdp)
  metrics.soakHeapSamples = 1
  metrics.steadyHeapBytes = Math.max(metrics.steadyHeapBytes, baseline)
  metrics.soakReloadsOrCrashes = 0
  const reload = () => { metrics.soakReloadsOrCrashes++ }
  const navigation = (frame) => { if (frame === page.mainFrame()) reload() }
  page.on('framenavigated', navigation)
  page.on('crash', reload)
  page.on('close', reload)
  let heap = baseline
  try {
    while (performance.now() - start < minimumSoakMs) {
      assert.equal(await mock.burst(), fixture.burst.durationMs * fixture.burst.changesPerSecond / 1000)
      await target.waitForLamp(page, false)
      heap = await heapBytes(cdp)
      metrics.soakHeapSamples++
      metrics.steadyHeapBytes = Math.max(metrics.steadyHeapBytes, heap)
      const remaining = minimumSoakMs - (performance.now() - start)
      await delay(Math.max(0, Math.min(9 * minute, remaining)))
    }
    heap = await heapBytes(cdp)
    metrics.soakHeapSamples++
    metrics.steadyHeapBytes = Math.max(metrics.steadyHeapBytes, heap)
    metrics.soakWindowMs = performance.now() - start
    metrics.heapGrowthBytesPerDay = Math.max(0, heap - baseline) * (24 * 60 * minute) / metrics.soakWindowMs
  } finally {
    page.off('framenavigated', navigation)
    page.off('crash', reload)
    page.off('close', reload)
  }
}

async function measureSubscription(mock, token, metrics) {
  const { subscriptions } = mock.audit()
  const scoped = new Set(subscriptions.flat())
  metrics.homeEntities = scoped.size
  metrics.unlistedEntities = [...scoped].filter((entity) => entity !== fixture.entityId).length

  const socket = new WebSocket(mock.url)
  try {
    const denial = await new Promise((done, reject) => {
      const timer = setTimeout(() => reject(new Error('Unfiltered subscription probe timed out')), 3000)
      socket.once('close', () => {
        clearTimeout(timer)
        reject(new Error('Probe disconnected'))
      })
      socket.once('error', reject)
      socket.on('message', (data) => {
        const message = JSON.parse(data.toString())
        if (message.type === 'auth_required') socket.send(JSON.stringify({ type: 'auth', access_token: token }))
        if (message.type === 'auth_ok') socket.send(JSON.stringify({ type: 'subscribe_entities', id: 1 }))
        if (message.type === 'result') {
          clearTimeout(timer)
          done(message.success === false && message.error?.code === 'unauthorized')
        }
      })
    })
    metrics.unfilteredSubscriptionChecks = 1
    // Also fail when the gateway itself attempted an out-of-scope subscription.
    metrics.unfilteredSubscriptionsAccepted = Number(!denial)
    if (mock.audit().deniedSubscriptions !== 1) throw new Error('Gateway attempted an out-of-scope subscription')
  } finally {
    socket.terminate()
  }
}

const report = {
  evidence: mode === 'scaffold' ? 'scaffold' : 'integrated-fixture',
  cpuThrottle: throttle,
  metrics: {},
}
const metrics = report.metrics
let target
let browser
let mock
let token
try {
  if (mode === 'scaffold') {
    target = await serveScaffold()
  } else {
    assert.ok(runtimeLog, 'Specify a runtime log destination for the CI secret scan')
    const integrationPath = new URL('./budget-integration.mjs', import.meta.url)
    const integration = await import(integrationPath).catch((error) => {
      if (error.code === 'ERR_MODULE_NOT_FOUND' && error.url === integrationPath.href) {
        throw new Error('OP1024/OP1025 integration adapter missing (budget-integration.mjs)')
      }
      throw error
    })
    token = randomUUID()
    mock = await startMockHa({ synthetic: true, token })
    target = await integration.start({ mock, token, dist, runtimeLog })
    assert.match(target.origin, /^http:\/\/127\.0\.0\.1:\d+$/)
    for (const method of ['close', 'waitForLamp', 'tapLamp', 'waitForStale', 'disconnectPanel',
      'sleepPanel', 'wakePanel', 'inspectHome', 'inspectStylesAndTimers']) {
      assert.equal(typeof target[method], 'function', `Integration adapter must supply ${method}`)
    }
  }
  browser = await chromium.launch({ args: ['--mute-audio', '--disable-background-networking'] })
  report.chromiumMajor = Number(browser.version().split('.')[0])
  assert.equal(report.chromiumMajor, 134)
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 }, serviceWorkers: 'block' })
  const page = await context.newPage()
  page.setDefaultTimeout(15_000)
  const cdp = await context.newCDPSession(page)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: throttle })
  await measureLoad(page, cdp, target, metrics)
  await measureIdle(page, metrics, minute)
  metrics.steadyHeapBytes = await heapBytes(cdp)
  if (mode === 'integrated') {
    await measureSubscription(mock, token, metrics)
    const home = await target.inspectHome()
    const styles = await target.inspectStylesAndTimers()
    metrics.homeViewsInspected = home.viewsInspected
    metrics.forbiddenHomeFeatures = home.violations
    metrics.styleTimerFilesInspected = styles.filesInspected
    metrics.disallowedStylesOrTimers = styles.violations
    await measureRecovery(target, mock, page, metrics)
    await measureSoak(target, mock, page, cdp, metrics)
  }
} catch (error) {
  // Node/browser errors may contain adapter URLs or log output. Publish only a fixed status.
  console.error(error.message === 'OP1024/OP1025 integration adapter missing (budget-integration.mjs)'
    ? error.message : `Panel ${mode} collection failed; see partial metrics and adapter contract`)
  process.exitCode = 1
} finally {
  const cleanup = [
    () => browser?.close(),
    () => target?.close(),
    () => mock?.close(),
  ]
  for (const close of cleanup) {
    try {
      await close()
    } catch {
      console.error('Panel budget cleanup failed')
      process.exitCode = 1
    }
  }
  if (token && !process.exitCode) {
    try {
      const log = await readFile(runtimeLog, 'utf8')
      assert.ok(!log.includes(token))
    } catch {
      console.error('Panel fixture runtime log missing or synthetic identity appeared in it')
      process.exitCode = 1
    }
  }
  if (mode === 'integrated' && process.exitCode) report.evidence = 'incomplete-integrated-fixture'
  await writeFile(output, JSON.stringify(report) + '\n', { mode: 0o600 })
  console.log(`Panel ${report.evidence} observations: ${JSON.stringify(metrics)}`)
}
