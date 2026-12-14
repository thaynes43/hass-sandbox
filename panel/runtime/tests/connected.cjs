const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const { once } = require('node:events')
;(async () => {
  const proc = spawn(
    process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python',
    ['panel/runtime/tests/browser_server.py'],
    {
      env: { PATH: process.env.PATH, HOME: process.env.HOME, PYTHONPATH: '.:panel/gateway' },
      stdio: ['pipe', 'pipe', 'inherit'],
    },
  )
  let browser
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
    const { origin, activation, slugs } = await read()
    assert.ok(origin.startsWith('https://127.0.0.1:'))
    browser = await chromium.launch({ args: ['--mute-audio', '--disable-background-networking'] })
    const ctx = await browser.newContext({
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
        if (/do not forward|sensor\.zone_/.test(payload)) faults.push('raw upstream record leaked')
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
    await page.goto(origin + '/')
    assert.equal(new URL(page.url()).pathname, '/activate')
    const manager = await browser.newContext({
      ignoreHTTPSErrors: true,
      viewport: { width: 390, height: 844 },
    })
    const setup = await manager.newPage()
    setup.setDefaultTimeout(8500)
    await setup.goto(origin + '/activate')
    await setup.locator('details summary').click()
    await setup.locator('input[name=token]').fill(activation)
    await setup.locator('form:has(input[name=token]) button').click()
    await setup.getByTestId('panel-home').waitFor()
    await setup.goto(origin + '/activate')
    await setup.locator('button[name=create]').click()
    const code = (await setup.locator('main').innerText()).match(/\b[0-9]{6}\b/)?.[0]
    assert.ok(code)
    assert.ok(!setup.url().includes(code))
    assert.ok(await setup.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await manager.close()
    const field = page.locator('input[name=code]')
    assert.equal(await field.getAttribute('inputmode'), 'numeric')
    assert.ok(await field.evaluate(el => el.getBoundingClientRect().height >= 44))
    assert.ok(!(await page.locator('input[name=token]').isVisible()))
    await page.setViewportSize({ width: 1920, height: 540 })
    const pairButton = page.locator('form:has(input[name=code]) button')
    assert.ok(await pairButton.evaluate(el => el.getBoundingClientRect().bottom <= innerHeight))
    assert.ok(await field.evaluate(el => el.getBoundingClientRect().top >= 0))
    await field.tap()
    await page.keyboard.type(code)
    await pairButton.tap()
    await page.setViewportSize({ width: 1920, height: 1080 })
    await home()
    assert.equal(await page.evaluate(() => document.cookie), '')
    assert.match(browser.version(), /^134[.]/)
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
    const stats = await send('audit')
    assert.equal(stats.views, 13)
    assert.equal(stats.commands, 0)
    assert.equal(stats.scopes, 1)
    assert.deepEqual(faults, [])
    assert.ok(requests.every((r) => r.startsWith(origin + '/')))
    assert.equal(sockets.length, 2)
    await ctx.clearCookies()
    await send('disconnect')
    await page.locator('[data-testid="panel-state"][data-state="unauthorized"]').waitFor()
    assert.equal(await page.locator('[data-testid^="entry-"]').count(), 0)
    assert.deepEqual(faults, [])
    await page.reload()
    assert.equal(new URL(page.url()).pathname, '/activate')
    assert.equal(await id('panel-home').count(), 0)
    console.log(
      'Connected Panel passed two-browser pairing, 13 routes, updates, unavailable data, recovery, layout and sign-out in Chromium',
      browser.version(),
    )
  } finally {
    if (browser) await browser.close()
    if (proc.exitCode === null) {
      proc.stdin.end('finish\n')
      await once(proc, 'exit')
    }
  }
})().catch((e) => {
  console.error(e.stack)
  process.exitCode = 1
})
