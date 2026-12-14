const { measureHome } = require('./load-budget.cjs')
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const { once } = require('node:events')
const { setTimeout: delay } = require('node:timers/promises')

// CLOCK_MONOTONIC in ms. On Linux the fault server's time.monotonic_ns() reads the same clock.
const now = () => Number(process.hrtime.bigint()) / 1e6

async function withDisplay(browser, admission, check, week = false) {
  const proc = spawn(
    process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python',
    ['panel/runtime/tests/browser_server.py'],
    {
      env: {
        PATH: process.env.PATH,
        HOME: process.env.HOME,
        PYTHONPATH: '.:panel/gateway',
        PANEL_ADMISSION: admission,
        PANEL_TEST_WEEK: week ? '1' : '0',
      },
      stdio: ['pipe', 'pipe', 'inherit'],
    },
  )
  let ctx
  try {
    const output = createInterface({ input: proc.stdout })[Symbol.asyncIterator]()
    const read = async () => {
      const res = await output.next()
      assert.ok(!res.done, 'runtime closed')
      return JSON.parse(res.value)
    }
    const send = async (cmd) => {
      proc.stdin.write(cmd + '\n')
      return read()
    }
    const fixture = await read()
    const { origin } = fixture
    assert.ok(origin.startsWith('https://127.0.0.1:'))
    ctx = await browser.newContext({
      ignoreHTTPSErrors: true,
      hasTouch: true,
      viewport: { width: 1920, height: 1080 },
      timezoneId: 'America/New_York',
    })
    const page = await ctx.newPage()
    page.setDefaultTimeout(8500)
    const cdp = await ctx.newCDPSession(page)
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 })
    const faults = [],
      sockets = [],
      snapshots = [],
      requests = []
    page.on('pageerror', (e) => faults.push(e.message))
    page.on('request', (req) => requests.push(req.url()))
    page.on('websocket', (ws) => {
      sockets.push(ws.url())
      ws.on('framereceived', ({ payload }) => {
        const msg = JSON.parse(String(payload))
        if (msg.type === 'snapshot' && msg.available) snapshots.push(msg.viewId)
        if (/NeverShow|do not forward|sensor\.zone_/.test(payload)) faults.push('raw upstream record leaked')
      })
      ws.on('framesent', ({ payload }) => {
        if (JSON.parse(String(payload)).type === 'command') faults.push('unexpected write')
      })
    })
    const id = (t) => page.getByTestId(t)
    const home = async () => {
      await id('panel-home').waitFor()
      await id('group-weather').waitFor()
    }
    const audit = async () => {
      await checkScope(send, admission)
      const stats = await send('audit')
      assert.equal(stats.views, 13)
      assert.equal(stats.commands, 0)
      assert.equal(stats.scopes, 1)
      assert.deepEqual(faults, [])
      assert.ok(requests.every((r) => r.startsWith(origin + '/')))
    }
    await check({ ...fixture, cdp, requests, ctx, page, id, home, audit, send, sockets, snapshots, faults })
  } finally {
    try {
      await ctx?.close()
    } finally {
      if (proc.exitCode === null && proc.signalCode === null) {
        proc.stdin.end('finish\n')
        await once(proc, 'exit')
      }
    }
  }
}

// Measure gateway frames separately from the two deliberate unfiltered probes.
async function checkScope(send, admission) {
  const { measureScope } = await import('../../tools/budget.mjs')
  const { metrics, failures } = measureScope(await send('scope'))
  console.log(`${admission} Home R3`, JSON.stringify(metrics))
  assert.deepEqual(failures, [])
}

async function checkToken({ origin, activation, slugs, ctx, page, id, home, audit, send, sockets, snapshots, faults }) {
  await page.goto(origin + '/')
  assert.equal(new URL(page.url()).pathname, '/activate')
  await page.locator('input[name=token]').fill(activation)
  await page.locator('button').tap()
  await home()
  assert.equal(await page.evaluate(() => document.cookie), '')
  assert.ok(!/fixture|sample data|demo mode|fixture lamp/i.test(await page.locator('body').innerText()))
  assert.deepEqual(
    await page.evaluate(() => [
      document.documentElement.scrollHeight,
      document.documentElement.scrollWidth,
    ]),
    [1080, 1920],
  )
  const updated = () => id('group-weather').getByText(/73/).first().waitFor()
  await send('delta')
  await updated()
  for (const slug of slugs) {
    await id('nav-' + slug).tap()
    await id('panel-room').waitFor()
    const n = slugs.indexOf(slug) + 1
    await id('entry-row_' + n + '_0').waitFor()
    if (n === 1) await id('entry-row_1_1').getByText('Unavailable').waitFor()
  }
  await id('nav-home').tap()
  await home()
  await updated()
  await id('group-weather').tap()
  await id('detail').waitFor()
  await id('back').tap()
  await home()
  await id('arrange').tap()
  await id('arrange-bar').waitFor()
  const before = snapshots.length
  await send('outage')
  await id('stale-banner').waitFor()
  assert.ok(await id('arrange-bar').isVisible())
  await send('resume')
  await id('stale-banner').waitFor({ state: 'hidden' })
  await updated()
  assert.ok(snapshots.length > before && snapshots.at(-1) === 'home')
  const first = () => page.locator('[data-place="0"] [data-testid^="group-"]').getAttribute('data-testid')
  const swap = async () => {
    await id('group-notifications').tap()
    await id('group-weather').tap()
  }
  assert.equal(await first(), 'group-notifications')
  await swap()
  assert.equal(await first(), 'group-weather')
  await id('arrange-undo').tap()
  assert.equal(await first(), 'group-notifications')
  await swap()
  await id('arrange').tap()
  assert.deepEqual(sockets, [origin.replace('https:', 'wss:') + '/ws'])
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.reload()
  await home()
  await updated()
  assert.equal(await first(), 'group-weather')
  await id('arrange').tap()
  await id('arrange-reset').tap()
  assert.equal(await first(), 'group-notifications')
  await id('arrange').tap()
  await audit()
  assert.equal(sockets.length, 2)
  await ctx.clearCookies()
  await send('disconnect')
  await page.locator('[data-testid="panel-state"][data-state="unauthorized"]').waitFor()
  assert.equal(await page.locator('[data-testid^="entry-"]').count(), 0)
  assert.deepEqual(faults, [])
  await page.reload()
  assert.equal(new URL(page.url()).pathname, '/activate')
  assert.equal(await id('panel-home').count(), 0)
}

// R10 on the synthetic loopback link only: a Home Assistant restart, a 60 s severed
// display app link and a verified pause of page JavaScript. Each interval starts at the fault server's
// boundary or before resuming page JavaScript, and ends when the browser was seen showing the result.
// Waits for that observation can only lengthen a reading. This is not physical sleep,
// WiFi loss or a soak.
async function checkRecovery({ page, cdp, id, slugs, send }) {
  assert.equal(process.platform, 'linux', 'R10 timestamps need the shared Linux monotonic clock')
  const { measureRecovery, recoveryEvidence, recoveryClock } = await import('../../tools/budget.mjs')
  const weather = id('group-weather')
  const stale = id('stale-banner')
  const reading = (value) => weather.getByText(`${value}°C`, { exact: true })
  await reading('73').waitFor()
  await stale.waitFor({ state: 'hidden' })

  const restart = await send('restart 61')
  await reading('61').waitFor({ timeout: 15_000 })
  await stale.waitFor({ state: 'hidden' })
  restart.freshAt = now()

  const drop = await send('drop')
  await stale.waitFor({ timeout: 15_000 })
  drop.staleAt = now()
  await send('delta 62')
  drop.after = '62'
  assert.ok(await reading('61').isVisible())
  await delay(Math.max(0, drop.downAt + 60_250 - now())) // Passive: the link stays down.
  assert.ok(await stale.isVisible())
  assert.ok(await reading('61').isVisible())
  assert.equal(await reading('62').isVisible(), false)
  Object.assign(drop, await send('restore'))
  await reading('62').waitFor({ timeout: 10_000 })
  await stale.waitFor({ state: 'hidden' })
  drop.freshAt = now()

  const slug = slugs[1]
  // In Chromium headless shell a lifecycle freeze can be a no-op. Stop JS
  // at an explicit breakpoint and confirm both debugger events. The delayed
  // page timer independently verifies that the renderer stopped executing JS.
  await cdp.send('Debugger.enable')
  const paused = new Promise((resolve) => cdp.once('Debugger.paused', () => resolve()))
  const resumed = new Promise((resolve) => cdp.once('Debugger.resumed', () => resolve()))
  const suspended = page.evaluate(() => {
    const start = performance.now()
    window.pauseProbe = new Promise((resolve) => setTimeout(() => resolve(performance.now() - start), 100))
    debugger // eslint-disable-line no-debugger
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))
  })
  await paused
  const wake = { frozenAt: now() }
  await delay(5050)
  wake.activeAt = now()
  await cdp.send('Debugger.resume')
  await resumed
  await suspended
  wake.tapAt = now()
  await id('nav-' + slug).tap()
  await page
    .locator(`[data-testid="panel-room"][data-room="${slug}"]`)
    .getByTestId('entry-row_2_0')
    .getByText('22°C', { exact: true })
    .waitFor({ timeout: 5000 })
  wake.shownAt = now()
  assert.ok(await page.evaluate(() => window.pauseProbe) >= 5000, 'the page timer was not suspended')
  await cdp.send('Debugger.disable')
  await id('back').tap()
  await weather.waitFor()

  const report = { evidence: recoveryEvidence, clock: recoveryClock, restart, drop, wake }
  const { metrics, failures } = measureRecovery(report)
  console.log('LAN R10', JSON.stringify({ ...metrics, refusedRetries: drop.refused }))
  assert.deepEqual(failures, [])
}

// Use the rendered palette. Auto must follow changes while the panel stays open.
async function checkAppearance({ page, id, home, sockets, snapshots }) {
  const canvas = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor)
  const open = id('theme-open')
  const close = id('theme-close')
  await home()
  const before = [sockets.length, snapshots.length]
  await page.emulateMedia({ colorScheme: 'light' })
  const navy = await canvas()
  assert.equal(navy, 'rgb(36, 46, 66)')
  await open.focus()
  await page.keyboard.press('Enter')
  await id('theme-noctis').waitFor()
  assert.equal(await page.evaluate(() => document.activeElement.id), 'theme-noctis')
  const colors = new Set()
  for (const palette of ['noctis', 'ha', 'everyday', 'graphite']) {
    await id('theme-' + palette).tap()
    await id('mode-dark').tap()
    const dark = await canvas()
    await id('mode-light').tap()
    const light = await canvas()
    assert.notEqual(dark, light)
    colors.add(dark)
    await id('mode-auto').tap()
    assert.equal(await canvas(), light)
    await page.emulateMedia({ colorScheme: 'dark' })
    assert.equal(await canvas(), dark)
    await page.emulateMedia({ colorScheme: 'light' })
    assert.equal(await canvas(), light)
  }
  assert.equal(colors.size, 4)
  await id('mode-dark').tap()
  const graphite = await canvas()
  await close.tap()
  await home()
  assert.deepEqual([sockets.length, snapshots.length], before)

  // Theme and Arrange share a browser, but each preference has its own lifetime.
  await id('arrange').tap()
  await id('group-weather').tap()
  await id('group-music').tap()
  await id('arrange').tap()
  await page.reload()
  await home()
  assert.equal(await canvas(), graphite)
  await page.locator('[data-place="1"] [data-testid="group-music"]').waitFor()
  await id('arrange').tap()
  await id('arrange-reset').tap()
  await id('arrange').tap()
  assert.equal(await canvas(), graphite)
  await id('group-weather').tap()
  await id('detail').waitFor()
  await open.tap()
  await id('theme-noctis').tap()
  await page.keyboard.press('Escape')
  await id('detail').waitFor()
  assert.equal(await page.evaluate(() => document.activeElement.id), 'theme-open')
  await id('back').tap()
  await home()
  assert.equal(await canvas(), navy)
}

async function checkLan(display) {
  const { origin, groups, slugs, ctx, page, id, home, audit, send, sockets, snapshots, faults } = display
  await measureHome(display)
  assert.deepEqual(await ctx.cookies(), [])

  const detail = id('detail')
  const back = id('back')
  const detailRows = detail.locator('[data-testid^="detail-row_"]')
  assert.equal(groups.length, 16)
  for (const [i, group] of groups.entries()) {
    const card = id('group-' + group)
    await card.tap()
    await detail
      .getByTestId(`detail-row_0_${i}`)
      .getByRole('heading', { name: `Reading 0 group ${i}`, exact: true })
      .waitFor()
    assert.equal(await detailRows.count(), 1)
    await back.tap()
    await card.waitFor()
  }

  assert.equal(slugs.length, 12)
  for (const [i, slug] of slugs.entries()) {
    const n = i + 1
    await id('nav-' + slug).tap()
    const room = page.locator(`[data-testid="panel-room"][data-room="${slug}"]`)
    const reading = `${20 + n}°C`
    const roomGroups = [
      { group: 'lights', entries: [[0, reading], [2, reading]] },
      { group: 'sensors', entries: [[1, n === 1 ? 'Unavailable' : reading]] },
    ]
    const detailReading = (j, value) =>
      detail.getByTestId(`detail-row_${n}_${j}`).getByText(value, { exact: true }).waitFor()
    for (const { group, entries } of roomGroups) {
      await room.getByTestId(`group-${group}-detail`).tap()
      for (const [j, value] of entries) await detailReading(j, value)
      assert.equal(await detailRows.count(), entries.length)
      await back.tap()

      for (const [j, value] of entries) {
        const entry = room.getByTestId(`entry-row_${n}_${j}`)
        await entry.getByText(value, { exact: true }).waitFor()
        await entry.tap()
        await detailReading(j, value)
        assert.equal(await detailRows.count(), 1)
        await back.tap()
        await entry.waitFor()
      }
    }
    await back.tap()
    await home()
  }

  const weather = id('group-weather')
  const stale = id('stale-banner')
  const oldReading = weather.getByText('20°C', { exact: true })
  await oldReading.waitFor()
  await stale.waitFor({ state: 'hidden' })
  const before = snapshots.length
  await send('outage')
  await stale.waitFor()
  await send('delta')
  assert.ok(await oldReading.isVisible())
  await send('resume')
  await weather.getByText('73°C', { exact: true }).waitFor()
  await stale.waitFor({ state: 'hidden' })
  assert.ok(snapshots.length > before && snapshots.at(-1) === 'home')
  assert.equal(sockets.length, 2)
  await audit()
  await checkRecovery(display)
  await audit()
  await checkAppearance(display)
  await audit()

  // Revocation must stay visible even when Theme covers the empty view.
  await id('theme-open').tap()
  await id('theme-close').waitFor()
  await send('unlist')
  await stale.getByText('This display is not signed in').waitFor()
  await id('theme-close').tap()
  await page.locator('[data-testid="panel-state"][data-state="unauthorized"]').waitFor()
  assert.equal(await page.locator('[data-testid^="entry-"]').count(), 0)
  const denied = await page.reload()
  assert.equal(denied.status(), 403)
  assert.equal(new URL(page.url()).pathname, '/')
  assert.equal(await id('panel-home').count(), 0)
  assert.deepEqual(await ctx.cookies(), [])
  assert.deepEqual(faults, [])
}

module.exports = { withDisplay }

if (require.main === module) (async () => {
  const browser = await chromium.launch({ args: ['--mute-audio', '--disable-background-networking'] })
  try {
    assert.match(browser.version(), /^134[.]/)
    await withDisplay(browser, 'token', checkToken)
    console.log(
      'Connected Panel passed activation, 13 routes, updates, unavailable data, recovery, layout and sign-out in Chromium',
      browser.version(),
    )
    await withDisplay(browser, 'lan', checkLan)
    console.log('Connected Panel passed LAN admission, Home and room details, recovery and denial with simulated forwarding')
  } finally {
    await browser.close()
  }
})().catch((e) => {
  console.error(e.stack)
  process.exitCode = 1
})
