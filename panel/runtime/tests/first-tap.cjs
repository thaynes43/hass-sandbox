const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { withDisplay } = require('./connected.cjs')

async function firstTap({ origin, page, id, groups, snapshots, sockets }, warm) {
  const home = id('panel-home')
  const weather = home.getByTestId('group-weather')
  const detail = home.getByTestId('detail')
  const stale = id('stale-banner')
  const weatherIndex = groups.indexOf('weather')
  assert.ok(weatherIndex >= 0)
  const row = `row_0_${weatherIndex}`
  const reading = '20°C'
  const fromSnapshot = snapshots.length
  const fromSocket = sockets.length

  const start = process.hrtime.bigint()
  const response = warm
    ? await page.reload({ waitUntil: 'commit' })
    : await page.goto(origin + '/', { waitUntil: 'commit' })
  assert.equal(response?.status(), 200)
  assert.equal(response.request().redirectedFrom(), null)
  assert.equal(page.url(), origin + '/')
  await weather.getByTestId(`entry-${row}`).getByText(reading, { exact: true }).waitFor()
  assert.equal(await stale.count(), 0)
  assert.equal(await detail.count(), 0)

  await weather.tap()
  await Promise.all([
    detail.getByRole('heading', { level: 1, name: 'Weather', exact: true }).waitFor(),
    detail.getByTestId(`detail-${row}`).getByText(reading, { exact: true }).waitFor(),
  ])
  assert.equal(await stale.count(), 0)
  const elapsedMs = Number(process.hrtime.bigint() - start) / 1e6

  assert.deepEqual(snapshots.slice(fromSnapshot), ['home'])
  assert.deepEqual(sockets.slice(fromSocket), [origin.replace('https:', 'wss:') + '/ws'])
  if (warm) {
    const usedCache = await page.evaluate(() => performance.getEntriesByType('resource').some((entry) =>
      entry.name.startsWith(`${location.origin}/assets/`) && entry.transferSize === 0 && entry.encodedBodySize > 0,
    ))
    assert.ok(usedCache)
  }
  return elapsedMs
}

let stage = 'setup'

async function main() {
  const { firstTapEvidence, measureFirstTap } = await import('../../tools/first-tap.mjs')
  const { measureScope, throttle } = await import('../../tools/budget.mjs')
  const browser = await chromium.launch({ args: ['--mute-audio', '--disable-background-networking'] })
  let readings
  try {
    stage = 'Chromium version'
    const version = browser.version()
    assert.match(version, /^134[.]/)
    const chromiumMajor = Number(version.split('.')[0])
    stage = 'LAN fixture setup'
    await withDisplay(browser, 'lan', async (display) => {
      const { cdp, page, origin, send, requests, faults } = display
      // Use the same rate for the CDP setting and the validated report.
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: throttle })
      let httpWrites = 0
      page.on('request', (request) => {
        if (!['GET', 'HEAD'].includes(request.method())) httpWrites++
      })
      stage = 'cold first tap'
      const coldMs = await firstTap(display, false)
      stage = 'warm first tap'
      const warmMs = await firstTap(display, true)
      stage = 'read-only Home scope audit'
      const { failures } = measureScope(await send('scope'))
      assert.deepEqual(failures, [])
      const stats = await send('audit')
      assert.equal(stats.views, 1)
      assert.equal(stats.scopes, 1)
      assert.equal(stats.commands, 0)
      assert.equal(httpWrites, 0)
      assert.deepEqual(faults, [])
      assert.ok(requests.every((url) => url.startsWith(origin + '/')))
      readings = { evidence: firstTapEvidence, chromiumMajor, cpuThrottle: throttle, coldMs, warmMs }
      stage = 'fixture shutdown'
    })
  } finally {
    await browser.close()
  }
  stage = 'first-tap limits'
  const { metrics, failures } = measureFirstTap(readings)
  console.log('LAN R8', JSON.stringify(metrics))
  assert.deepEqual(failures, [])
}

main().catch(() => {
  // Playwright errors may contain page text and URLs. Publish only the stage.
  console.log(`LAN R8 failed during ${stage}`)
  process.exitCode = 1
})
