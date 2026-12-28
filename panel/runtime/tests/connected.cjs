const { measureHome } = require('./load-budget.cjs')
const { cameraScenes } = require('./connected-cameras.cjs')
const { calendarPage, hours } = require('./calendar-page.cjs')
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const { once } = require('node:events')
const { setTimeout: delay } = require('node:timers/promises')
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const { movingClock } = require('./page-clock.cjs')

// CLOCK_MONOTONIC in ms. On Linux the fault server's time.monotonic_ns() reads the same clock.
const now = () => Number(process.hrtime.bigint()) / 1e6

/** Cards have changed places in this Arrange. What moves them loads with its first tap, and Done does not wait for it. */
const arrangeMoved = (page) => page.locator('[data-testid="arrange-undo"]:enabled').waitFor()

async function withDisplay(browser, admission, check, week = false, cameras = null, hasTouch = true) {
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
        PANEL_TEST_ART: week === 'art' ? '1' : '0',
        ...(cameras && { PANEL_TEST_CAMERAS: '1' }),
        ...((cameras === 'on' || cameras === 'video') && { PANEL_CAMERA_STILLS: '1' }),
        ...(cameras === 'video' && { PANEL_CAMERA_VIDEO: '1' }),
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
      hasTouch,
      // The margin suite covers full motion separately. Avoid paying a full
      // animation for every click in the route and reconnect matrices.
      reducedMotion: 'reduce',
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
      requests = [],
      bodies = new Map()
    page.on('pageerror', (e) => faults.push(e.message))
    page.on('request', (req) => requests.push(req.url()))
    page.on('websocket', (ws) => {
      sockets.push(ws.url())
      ws.on('framereceived', ({ payload }) => {
        const msg = JSON.parse(String(payload))
        if (msg.type === 'snapshot' && msg.available) {
          snapshots.push(msg.viewId)
          bodies.set(msg.viewId, String(payload))
        }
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
    await check({ ...fixture, cdp, requests, ctx, page, id, home, audit, send, sockets, snapshots, bodies, faults })
  } finally {
    try {
      await ctx?.close()
    } finally {
      if (proc.exitCode === null && proc.signalCode === null) {
        proc.stdin.end('finish\n')
        try {
          await once(proc, 'exit', { signal: AbortSignal.timeout(15_000) })
        } finally {
          if (proc.exitCode === null && proc.signalCode === null) proc.kill('SIGKILL')
        }
      }
    }
  }
  // Preserve any browser assertion failure. A passing check also needs a clean server exit.
  assert.equal(proc.exitCode, 0, `browser_server.py exited with ${proc.signalCode ?? proc.exitCode}`)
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
    await id('back').tap()
    await id('panel-room').waitFor({state: 'detached'})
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
  // How cards change places loads with the first tap on Arrange, so an order is awaited and never read at once.
  const leads = (group) => page.locator(`[data-place="0"] [data-testid="${group}"]`).waitFor()
  const swap = async () => {
    await id('group-notifications').tap()
    await id('group-weather').tap()
  }
  await leads('group-weather')
  await swap()
  await leads('group-notifications')
  await id('arrange-undo').tap()
  await leads('group-weather')
  await swap()
  await leads('group-notifications')
  await id('arrange').tap()
  await id('arrange-bar').waitFor({ state: 'hidden' })
  assert.deepEqual(sockets, [origin.replace('https:', 'wss:') + '/ws'])
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.reload()
  await home()
  await updated()
  await leads('group-notifications')
  await id('arrange').tap()
  await resetHome(page)
  await leads('group-weather')
  await id('arrange').tap()
  await audit()
  assert.equal(sockets.length, 2)
  // Theme can now only open from outside a room. Keep denial visible
  // above the picker and verify data release before dismissing it.
  await delay(350) // Theme comes back where Done was, and a second tap there counts for nothing for this long.
  await id('theme-open').tap()
  await id('theme-close').waitFor()
  await ctx.clearCookies()
  await send('disconnect')
  await id('stale-banner').getByText('This display is not signed in').waitFor()
  assert.equal(await page.locator('[data-testid^="entry-"]').count(), 0)
  assert.equal(await page.locator('.home-layer .group, .home-layer img, .home-layer video').count(), 0, 'denial must release retained Home readings and media')
  await id('theme-close').tap()
  await page.locator('[data-testid="panel-state"][data-state="unauthorized"]').waitFor()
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

  await page.evaluate(() => { window.beforeDrop = true })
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
  assert.equal(await page.evaluate(() => window.beforeDrop), true, 'the page must recover without a reload')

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
  console.log('LAN R10', JSON.stringify({ ...metrics, refusedSockets: drop.refused, refusedAsks: drop.asked }))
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
  assert.equal(navy, 'rgb(16, 24, 39)')
  await open.focus()
  await page.keyboard.press('Enter')
  await id('theme-noctis').waitFor()
  assert.equal(await page.evaluate(() => document.activeElement.id), 'theme-noctis')
  const colors = new Set()
  for (const palette of ['noctis', 'ha', 'everyday', 'glass', 'christmas', 'princess', 'graphite']) {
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
  assert.equal(colors.size, 7)
  await id('mode-dark').tap()
  const graphite = await canvas()
  await close.tap()
  await home()
  assert.deepEqual([sockets.length, snapshots.length], before)

  // Theme and Arrange share a browser, but each preference has its own lifetime.
  await id('arrange').tap()
  await id('group-weather').tap()
  await id('group-music').tap()
  await arrangeMoved(page)
  await id('arrange').tap()
  await page.reload()
  await home()
  assert.equal(await canvas(), graphite)
  await page.locator('[data-place="0"] [data-testid="group-music"]').waitFor()
  await id('arrange').tap()
  await resetHome(page)
  await arrangeMoved(page)
  await id('arrange').tap()
  assert.equal(await canvas(), graphite)
  await id('group-weather').tap()
  await id('detail').waitFor()
  assert.ok(await open.evaluate(node => node.closest('[inert]') !== null))
  await id('back').tap()
  await open.tap()
  await id('theme-noctis').tap()
  await page.keyboard.press('Escape')
  await id('theme').waitFor({ state: 'hidden' })
  assert.equal(await page.evaluate(() => document.activeElement.id), 'theme-open')
  await home()
  assert.equal(await canvas(), navy)
}

// A saved palette paints its own colors in the first frame. Its dress (Christmas's lights) travels with the
// theme picker's file and only decorates: when it arrives nothing moves, and without it the page is the same
// palette in flat colors, with no error and the picker still opening.
/** Christmas's light page color as its palette in app.css sets it, so the check follows the palette. */
function christmasCanvas() {
  const css = readFileSync(join(__dirname, '..', '..', 'client', 'src', 'styles', 'app.css'), 'utf8')
  const hex = /--canvas: light-dark\(#([0-9a-f]{6}),/.exec(css.slice(css.indexOf("[data-palette='christmas'] {")))[1]
  return `rgb(${[0, 2, 4].map((at) => Number.parseInt(hex.slice(at, at + 2), 16)).join(', ')})`
}

async function checkDress({ origin, page, id, home, faults }) {
  // Lazy stylesheets have hashed names alone, so the dress is known by what it holds.
  const sheets = '**/assets/c-*.css'
  const serve = (answer) => {
    let seen
    const asked = new Promise((resolve) => (seen = resolve))
    const route = page.route(sheets, async (request) => {
      const response = await request.fetch()
      if (!(await response.text()).includes('[data-palette=christmas] header')) return request.fulfill({ response })
      seen()
      await answer(request, response)
    })
    return { route, asked }
  }
  const look = () => page.evaluate(() => ({
    canvas: getComputedStyle(document.body).backgroundColor,
    lights: getComputedStyle(document.querySelector('header > span.grow')).backgroundImage !== 'none',
    boxes: [...document.querySelectorAll('header, .home .place > .group, .rail a')]
      .map((node) => Object.values(node.getBoundingClientRect().toJSON()).map(Math.round).join()),
  }))
  await page.goto(origin + '/')
  await home()
  const flat = await look()
  await page.evaluate(() => localStorage.setItem('panel.theme', JSON.stringify({ v: 1, palette: 'christmas', mode: 'light' })))

  // Hold the dress back: Home is already Christmas, with no lights yet.
  let release
  const held = new Promise((resolve) => (release = resolve))
  const slow = serve(async (request, response) => { await held; await request.fulfill({ response }) })
  await slow.route
  await page.reload({ waitUntil: 'domcontentloaded' }) // A held stylesheet holds the load event too.
  await slow.asked
  await home()
  const first = await look()
  assert.equal(first.canvas, christmasCanvas(), 'Christmas paints its colors before its dress')
  assert.notEqual(first.canvas, flat.canvas)
  assert.equal(first.lights, false)
  release()
  await page.waitForFunction(() => getComputedStyle(document.querySelector('header > span.grow')).backgroundImage !== 'none')
  const dressed = await look()
  assert.equal(dressed.canvas, first.canvas)
  assert.deepEqual(dressed.boxes, first.boxes, 'the dress moves nothing when it arrives')
  await page.unroute(sheets)

  // Without the dress: the same palette, flat, usable, and the picker still opens.
  const lost = serve((request) => request.abort('internetdisconnected'))
  await lost.route
  await page.reload()
  await lost.asked
  await home()
  await delay(1000)
  const bare = await look()
  assert.equal(bare.canvas, first.canvas)
  assert.equal(bare.lights, false)
  assert.deepEqual(bare.boxes, first.boxes)
  await id('group-weather').tap()
  await id('detail').waitFor()
  await id('back').tap()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await home()
  // The picker says it is unavailable while its file is, and opens with the dress once it loads.
  await id('theme-open').tap()
  const notice = page.locator('#theme[role="status"]')
  await notice.filter({ hasText: 'Theme unavailable. Close and try again.' }).waitFor()
  await page.unroute(sheets)
  await notice.getByRole('button', { name: 'Back', exact: true }).tap()
  await notice.waitFor({ state: 'detached' })
  await home()
  await id('theme-open').tap()
  await id('theme-noctis').tap()
  assert.equal((await look()).lights, false)
  await id('theme-christmas').tap()
  assert.equal((await look()).lights, true)
  await id('theme-noctis').tap()
  await id('theme-close').tap()
  await home()
  const after = await look()
  assert.notEqual(after.canvas, first.canvas)
  assert.equal(after.lights, false)
  assert.deepEqual(faults, [])
}

// A room sits above Home. Its items and Theme are separate layers.
// Re-selecting a destination may leave the hash unchanged, so exercise real taps.
async function checkDismissal({ page, id, home, slugs, snapshots, sockets, requests }) {
  const top = id('nav-home')
  const detail = id('detail')
  const hidden = { state: 'hidden' }
  const room = (slug) => id('nav-' + slug)
  const escape = () => page.keyboard.press('Escape')
  const initial = sockets.length
  await home()
  assert.equal(new URL(page.url()).hash, '#/')
  const start = snapshots.length
  for (const group of ['weather', 'garage', 'locks', 'climate', 'photos']) {
    await id('group-' + group).tap()
    await detail.waitFor()
    assert.ok(await top.evaluate(node => !!node.closest('[inert]')))
    await detail.getByRole('button', { name: 'Close', exact: true }).tap()
    await detail.waitFor(hidden)
    await home()
  }
  await id('theme-open').tap()
  await id('theme').waitFor()
  await top.tap()
  await id('theme').waitFor(hidden)
  await home()
  await id('group-photos').tap()
  await detail.waitFor()
  await escape()
  await home()
  await id('arrange').tap()
  await id('arrange-bar').waitFor()
  await top.tap()
  await id('arrange-bar').waitFor(hidden)
  await id('arrange').tap()
  await id('arrange-bar').waitFor()
  await escape()
  await id('arrange-bar').waitFor(hidden)
  assert.equal(snapshots.length, start)

  const viewportBeforeDock = page.viewportSize()
  const paint = (link) => link.evaluate(node => {
    const style = getComputedStyle(node)
    return ['backgroundColor', 'backgroundImage', 'color', 'borderColor', 'boxShadow', 'transform']
      .map(name => style[name])
  })
  try {
    for (const viewport of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
      await page.setViewportSize(viewport)
      for (const input of ['mouse', 'touch']) {
        for (const [index, slug] of slugs.entries()) {
          const current = room(slug)
          await page.mouse.move(1, 1)
          const idle = await paint(current)
          if (input === 'mouse') await current.hover()
          const resting = await paint(current)
          const activate = () => input === 'mouse' ? current.click() : current.tap()
          const before = snapshots.length
          await activate()
          await id('entry-row_' + (index + 1) + '_0').waitFor()
          assert.equal(await current.getAttribute('aria-current'), 'page')
          assert.equal(new URL(page.url()).hash, '#/rooms/' + slug)
          if (index % 2) {
            await id('group-lights-detail').tap()
            await detail.waitFor()
            await detail.getByRole('button', { name: 'Close', exact: true }).tap()
            await detail.waitFor(hidden)
          }
          assert.ok(await current.evaluate(node => !!node.closest('[inert]')))
          const closeRoom = page.getByRole('button', { name: 'Close room', exact: true })
          if (input === 'mouse') await closeRoom.click()
          else await closeRoom.tap()
          await home()
          await id('panel-room').waitFor({ state: 'detached' })
          await page.waitForFunction(() => !document.querySelector('.rail [aria-current]'))
          assert.equal(await detail.count(), 0, 'room close must discard nested room state')
          if (input === 'mouse') await current.hover()
          await page.waitForFunction(({ testId, expected }) => {
            const style = getComputedStyle(document.querySelector(`[data-testid="${testId}"]`))
            return ['backgroundColor', 'backgroundImage', 'color', 'borderColor', 'boxShadow', 'transform']
              .every((name, i) => style[name] === expected[i])
          }, { testId: 'nav-' + slug, expected: resting })
          assert.deepEqual(await paint(current), resting,
            `${input} close must restore the resting dock paint: ${slug} at ${viewport.width}`)
          await page.mouse.move(1, 1)
          assert.deepEqual(await paint(current), idle, 'leaving the dock must remove pointer hover paint')
          await page.waitForFunction(() => !document.querySelector('.home-layer .wide[inert]'))
          assert.equal(await page.locator('[data-state="faulted"]').count(), 0,
            `${input} room close must leave Home free of fault tiles`)
          assert.deepEqual(snapshots.slice(before), ['rooms/' + slug, 'home'])
        }
      }
    }
  } finally {
    await page.setViewportSize(viewportBeforeDock)
  }

  await room(slugs[0]).tap()
  await id('entry-row_1_0').tap()
  await detail.waitFor()
  await escape()
  await detail.waitFor(hidden)
  await escape()
  await id('panel-room').waitFor(hidden)
  await room(slugs[1]).tap()
  await id('entry-row_2_0').tap()
  await detail.waitFor()
  await page.keyboard.down('Escape')
  await detail.waitFor(hidden)
  await page.keyboard.down('Escape') // holding the key must not dismiss the room underneath
  await page.keyboard.up('Escape')
  assert.equal(await id('panel-room').isVisible(), true)
  await id('entry-row_2_0').waitFor()
  await escape()
  await home()

  // Inject one render failure into the test response. Production has no fault
  // drill or switch; the real lazy route still exercises its error boundary.
  const scripts = () => requests.filter((url) => new URL(url).pathname.endsWith('.js')).length
  const loaded = scripts()
  let injected = 0
  const inject = async route => {
    const response = await route.fetch()
    const source = await response.text()
    if (!source.includes('data-testid="panel-diagnostics"')) return route.fulfill({ response, body: source })
    // The markup of Diagnostics, which its component asks for first when it renders.
    const markup = /([\w$]+)=([\w$]+\(`[^`]*data-testid="panel-diagnostics"[^`]*`(?:,\d+)?\))/
    assert.match(source, markup, 'Diagnostics has one template of its own')
    const body = source.replace(markup, (_, name, made) => `${name}=(build => {
      let faultOnce = true;
      return () => {
        if (faultOnce) { faultOnce = false; throw new Error('test-only render fault'); }
        return build();
      };
    })(${made})`)
    injected += 1
    await route.fulfill({ response, body })
  }
  await page.route('**/assets/*.js', inject)
  await id('nav-diagnostics').tap()
  const fault = page.locator('[data-slot="diagnostics"][data-state="faulted"]')
  await fault.waitFor()
  await page.unroute('**/assets/*.js', inject)
  assert.equal(injected, 1)
  assert.equal(await page.locator('.home-layer .group').count(), 0)
  // Its own file, and the names of the palettes where Theme has not brought them.
  const brought = scripts()
  assert.ok([1, 2].includes(brought - loaded), `${brought - loaded} scripts for Diagnostics`)
  assert.doesNotMatch(await fault.innerText(), /test-only render fault/)
  assert.equal(await id('nav-home').isVisible(), true)
  await fault.getByRole('button', { name: 'Try again' }).tap()
  await id('panel-diagnostics').waitFor()
  assert.equal(await id('seed-fault').count(), 0)
  assert.equal(await id('fault-drill').count(), 0)
  const facts = id('panel-diagnostics').locator('dl')
  assert.match(await facts.innerText(), /Commands\s+(?:None\. Read-only build\.|Display and view grants required\. None in Diagnostics\.)/)
  assert.match(await facts.innerText(), /Module faults\s+1\b/)
  await id('reset-layout').waitFor()
  await top.tap()
  await home()
  assert.equal(scripts(), brought, 'trying again needs no file')
  assert.equal(sockets.length, initial)
}

// Mouse events in a touch context do not exercise fine-pointer hover rules.
async function checkDesktopDock({ origin, page, id, home, slugs, faults }) {
  await page.goto(origin + '/')
  await home()
  assert.equal(await page.evaluate(() => matchMedia('(hover: hover) and (pointer: fine)').matches), true)
  const properties = ['backgroundColor', 'backgroundImage', 'color', 'borderColor', 'boxShadow', 'transform']
  const paint = link => link.evaluate((node, names) => {
    const style = getComputedStyle(node)
    return names.map(name => style[name])
  }, properties)
  for (const viewport of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
    await page.setViewportSize(viewport)
    for (const [index, slug] of slugs.entries()) {
      const link = id('nav-' + slug)
      await page.mouse.move(1, 1)
      const idle = await paint(link)
      await link.hover()
      const hovered = await paint(link)
      assert.notDeepEqual(hovered, idle, 'desktop hover must visibly identify the room')
      await link.click()
      await id('entry-row_' + (index + 1) + '_0').waitFor()
      assert.equal(await link.getAttribute('aria-current'), 'page')
      if (index % 2) await page.getByRole('button', { name: 'Close room', exact: true }).click()
      else await id('back').click()
      await home()
      await id('panel-room').waitFor({ state: 'detached' })
      await page.waitForFunction(() => !document.querySelector('.rail [aria-current], .home-layer .wide[inert]'))
      await link.hover()
      await page.waitForFunction(({ testId, expected, names }) => {
        const style = getComputedStyle(document.querySelector(`[data-testid="${testId}"]`))
        return names.every((name, i) => style[name] === expected[i])
      }, { testId: 'nav-' + slug, expected: hovered, names: properties })
      await page.mouse.move(1, 1)
      assert.deepEqual(await paint(link), idle, 'closing a room must restore its idle desktop paint')
      assert.equal(await page.locator('[data-state="faulted"]').count(), 0)
    }
  }
  assert.deepEqual(faults, [])
}

// Where the words for a missing file stand: in the middle of the screen, whole, with nothing over them, and
// every key large enough for a finger. A sheet keeps its header, so there it is the middle of what is below it.
async function inMiddle(page, message, above) {
  await message.waitFor()
  await message.evaluate(node => Promise.all((node.closest('[data-testid="detail"]') ?? node).getAnimations({ subtree: true }).map(motion => motion.finished)))
  await page.waitForFunction(node => window.getComputedStyle(node).opacity === '1', await message.elementHandle())
  const { width, height } = page.viewportSize(), box = await message.boundingBox()
  const over = above ? await above.boundingBox() : undefined
  const right = box.x + box.width / 2 - width / 2, low = box.y + box.height / 2 - ((over ? over.y + over.height : 0) + height) / 2
  assert.ok(Math.abs(right) < 2 && Math.abs(low) < (over ? 16 : 2) && box.x >= 0 && box.y >= 0, JSON.stringify([box, over]))
  // A sheet takes no press for its first 350 ms.
  for (const key of await message.getByRole('button').elementHandles()) await page.waitForFunction(node => {
    const { x, y, width, height } = node.getBoundingClientRect()
    return width >= 48 && height >= 48 && node.contains(document.elementFromPoint(x + width / 2, y + height / 2))
  }, key)
}
// Reset comes up where Arrange was, and takes no press there for 350 ms: a second tap on Arrange must not reset Home.
async function resetHome(page) {
  await page.getByTestId('arrange-reset').waitFor()
  await page.waitForTimeout(400)
  await page.getByTestId('arrange-reset').tap()
}
const LOST = route => route.abort('internetdisconnected')

// Chromium keeps a script that failed to load failed for the life of the page. Lose the
// network for one tap, then expect the display to recover by itself and the next tap to work.
async function checkFailedLoad({ origin, page, id, home }) {
  let loads = 0
  page.on('load', () => loads += 1)
  const failed = page.locator('.home > .lost').filter({ hasText: 'Weather is unavailable' })
  const version = origin + '/version.json'
  async function fail(answer) {
    await page.goto(origin + '/')
    await home()
    loads = 0
    await page.route('**/assets/*.js', answer)
    await id('group-weather').tap()
    await inMiddle(page, failed)
  }
  async function opened() {
    await id('detail').getByRole('heading', { level: 1, name: 'Weather', exact: true }).waitFor()
    await delay(3000)
    assert.equal(loads, 1, 'one failure reloads once')
    assert.ok(await id('detail').isVisible())
    assert.equal(new URL(page.url()).searchParams.get('panelReload'), '1')
  }

  await page.route('**/version.json', LOST)
  await fail(LOST)
  await delay(350) // What has just opened takes no press for this long, and without the sheet nothing on the page shows it.
  await page.getByRole('button', { name: 'Back to Home', exact: true }).tap()
  await failed.waitFor({ state: 'detached' })
  // Without a server the page must stay: a reload would leave the display on an error page.
  for (let read = 0; read < 2; read += 1) await page.waitForRequest(version, { timeout: 12_000 })
  assert.equal(loads, 0)
  assert.ok(await id('group-weather').isVisible())
  // Typing is activity like a touch. The reload is due 2 seconds after the last of it.
  await page.unroute('**/assets/*.js', LOST)
  const answered = page.waitForResponse(version, { timeout: 12_000 }).then(() => Date.now())
  let known = Infinity
  void answered.then(at => { known = at }, () => {})
  await page.unroute('**/version.json', LOST)
  for (const limit = Date.now() + 16_000; Date.now() < Math.min(known + 4000, limit);) {
    await page.keyboard.press('Shift')
    await delay(500)
    await page.evaluate(() => document.body.dispatchEvent(new InputEvent('input', { bubbles: true })))
    await delay(500)
  }
  await answered
  assert.equal(loads, 0, 'no reload under someone who types')
  await page.waitForEvent('load', { timeout: 12_000 })
  await home()
  assert.equal(await id('detail').count(), 0, 'a sheet that was given up stays closed')
  await id('group-weather').tap()
  await opened()

  // A restart of the same build: the proxy answers for one file with a page of its own. The sheet then opens by itself.
  const restarting = route => route.fulfill({ status: 503, contentType: 'text/html', body: '<!doctype html><p>Service unavailable</p>'.padEnd(2048) })
  await fail(restarting)
  const again = page.waitForEvent('load', { timeout: 12_000 })
  await page.unroute('**/assets/*.js', restarting)
  await again
  await opened()
  await page.reload()
  await home()
  assert.equal(await id('detail').count(), 0, 'it opens once, and not with every later page')
}

const SCRIPTS = '**/assets/*.js', STYLES = '**/assets/*.css', VERSION = '**/version.json'
const HANG = () => {}

// Home with the files that all sheets share, so that only the one a sheet has for itself is still to come.
async function withFrame({ origin, page, id, home }) {
  await page.goto('about:blank')
  await page.goto(origin + '/')
  await home()
  await id('group-schedule').tap()
  await id('detail').getByTestId(/^detail-/).first().waitFor()
  await id('back').tap()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await home()
}
async function forecast({ page, id }) {
  await id('weather-detail').waitFor()
  assert.equal(await page.locator('.lost').count(), 0)
}

// A sheet comes in two files: its frame, and what this one sheet shows. If either is lost, or only the styles, the
// words stand in the middle. The sheet opens by itself when the network is back.
const checkFailedSheet = size => async display => {
  const { origin, page, id, home } = display
  const frame = page.locator('.home > .lost'), own = id('detail').locator('.lost')
  const key = (message, name) => message.getByRole('button', { name, exact: true })
  const lose = async files => { await page.route(VERSION, LOST); await page.route(files, LOST) }
  const find = async files => { await page.unroute(files, LOST); await page.unroute(VERSION, LOST) }

  await page.setViewportSize(size)
  await page.goto(origin + '/')
  await home()
  await lose(STYLES)
  await id('group-weather').tap()
  await inMiddle(page, frame)
  assert.equal(await page.getByText('Opening…', { exact: true }).count(), 0)
  // The dimmed Home around the words leads back as well.
  await delay(350)
  await page.touchscreen.tap(20, size.height / 2)
  await frame.waitFor({ state: 'detached' })
  await id('group-weather').tap()
  await inMiddle(page, frame)
  await find(STYLES)
  await delay(350)
  await key(frame, 'Try again').tap()
  await forecast(display)

  await withFrame(display)
  await lose(SCRIPTS)
  await id('group-weather').tap()
  await inMiddle(page, own, id('back'))
  await own.getByRole('heading', { name: 'Weather is unavailable', exact: true }).waitFor()
  assert.equal(await id('detail').locator('.sheets').count(), 0)
  await delay(350)
  await key(own, 'Back to Home').tap()
  await id('detail').waitFor({ state: 'detached' })
  await id('group-weather').tap()
  await inMiddle(page, own, id('back'))
  const loaded = page.waitForEvent('load', { timeout: 16_000 })
  await find(SCRIPTS)
  if (size.width === 1280) {
    await delay(350)
    await key(own, 'Try again').tap()
  }
  await loaded
  await forecast(display)
}

// A missing file is told after ten seconds. This gives the page another such limit, and notes how many it has set and
// how many of them still run. `at` looks at the page that long after it has set the last one, so a slow tap takes none
// of that time. The clock is not moved on for it: a link that is silent for eight seconds is given up.
async function limitOf(page, ms) {
  await page.addInitScript(ms => {
    const set = window.setTimeout, clear = window.clearTimeout, running = new Set()
    window.limits = { set: 0, at: 0, running }
    window.setTimeout = (run, wait, ...rest) => {
      if (wait !== 10_000) return set(run, wait, ...rest)
      const limit = set(() => { running.delete(limit); run(...rest) }, ms)
      window.limits.set += 1
      window.limits.at = performance.now()
      running.add(limit)
      return limit
    }
    window.clearTimeout = limit => { running.delete(limit); clear(limit) }
  }, ms)
  const limits = () => page.evaluate(() => [window.limits.set, window.limits.running.size])
  limits.at = async ms => (await page.waitForFunction(ms => performance.now() - window.limits.at >= ms &&
    { running: window.limits.running.size, lost: document.querySelectorAll('.lost').length }, ms, { timeout: ms + 6000 })).jsonValue()
  return limits
}

/** Opens the forecast and holds its file back. Gives back what lets the file come, and every one asked for after it. */
async function holdForecast({ page, id }) {
  let held = []
  await page.route(SCRIPTS, route => held ? void held.push(route) : route.continue())
  await Promise.all([page.waitForRequest(SCRIPTS), id('group-weather').tap()])
  return (all = true) => {
    const late = held
    held = null
    return all && Promise.all(late.map(route => route.continue()))
  }
}

// No answer at all, neither a file nor a fault. A file that comes after the words opens its sheet. The page then
// reads the version once more and stays, also when the sheet is closed.
async function checkLateFile(display) {
  const { page, id, home } = display
  await movingClock(page)
  const limits = await limitOf(page, 2000)
  await withFrame(display)
  await page.route(VERSION, LOST)
  const release = await holdForecast(display)
  assert.deepEqual(await limits.at(1200), { running: 1, lost: 0 })
  await id('detail').locator('.lost').waitFor()
  let loads = 0
  page.on('load', () => { loads += 1 })
  await release()
  await forecast(display)
  await page.unroute(VERSION, LOST)
  await page.waitForResponse(VERSION)
  await id('back').tap()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await page.clock.runFor(12_000)
  await delay(1000)
  assert.equal(loads, 0, 'nothing is wrong with this page')
  await home()
}

// One that never comes needs a new page. The question for the version hangs as well. It is given up after ten seconds
// and asked again five seconds later.
async function checkSilentFile(display) {
  const { page, id } = display
  await limitOf(page, 2000)
  await withFrame(display)
  await page.route(VERSION, HANG)
  const release = await holdForecast(display)
  await id('detail').locator('.lost').waitFor()
  await release(false)
  await page.unroute(VERSION, HANG)
  await page.waitForEvent('load', { timeout: 18_000 })
  await forecast(display)
}

// A file that takes nine of the ten seconds, real ones, is not a missing one.
async function checkSlowFile(display) {
  const { page } = display
  const limits = await limitOf(page, 10_000)
  await withFrame(display)
  const release = await holdForecast(display)
  assert.deepEqual(await limits.at(9000), { running: 1, lost: 0 })
  await release()
  await forecast(display)
  assert.equal((await limits())[1], 0, 'the file that came ends its limit')
  await delay(2000)
  await forecast(display)
}

// The sheet that a new page opens by itself waits for the first answer. Whoever has opened or closed something by then
// keeps that alone: such a sheet would lie over it and take the header with it.
async function checkWaitingSheet({ origin, page, id, home, slugs }) {
  let held = null
  await page.routeWebSocket(/\/ws$/, socket => {
    const server = socket.connectToServer()
    server.onMessage(text => held ? void held.push(() => socket.send(text)) : socket.send(text))
  })
  const room = page.locator(`[data-testid="panel-room"][data-room="${slugs[0]}"]`)
  const arranged = page.locator('[data-testid="arrange"][aria-pressed="true"]')
  await page.goto(origin + '/')
  await home()
  for (const [name, act, open] of [
    ['nothing', async () => {}, id('weather-detail')],
    ['a room', () => id('nav-' + slugs[0]).tap(), room],
    ['the picker', () => id('theme-open').tap(), id('theme')],
    ['Arrange', () => id('arrange').tap(), arranged],
    ['Home', () => id('nav-home').tap(), id('group-weather')],
  ]) {
    await page.evaluate(() => sessionStorage.setItem('panel.sheet', JSON.stringify({ title: 'Weather', group: 'weather' })))
    await page.goto('about:blank')
    held = []
    await page.goto(origin + '/')
    await id('nav-' + slugs[0]).waitFor()
    await act()
    assert.deepEqual([await id('group-weather').count(), await id('detail').count()], [0, 0], name + ' is before the first answer')
    const late = held
    held = null
    for (const send of late) send()
    await id(name === 'a room' ? 'entry-row_1_0' : 'group-weather').waitFor({ state: 'attached' })
    await open.waitFor()
    await delay(500)
    assert.deepEqual([await open.isVisible(), await id('detail').count()], [true, name === 'nothing' ? 1 : 0], name)
  }
}

// A sheet that has its file stays as it is, also when the limit is over. This takes every third card of Home, from
// the given one.
const checkKeptSheets = first => async ({ origin, page, id, home }) => {
  const limits = await limitOf(page, 2000)
  await page.goto(origin + '/')
  await home()
  let loads = 0, before = 0
  page.on('load', () => { loads += 1 })
  const content = page.locator('[data-testid="detail"] > :not(.line, .sheet-handle, .exit-cctv)')
  const kept = async nodes => nodes.length > 0 && (await Promise.all(nodes.map(node => node.evaluate(it => it.isConnected)))).every(Boolean)
  const stays = async name => {
    // The calendar draws its days anew when its month has come.
    let nodes
    const end = Date.now() + 8000
    do {
      nodes = await content.elementHandles()
      await delay(500)
    } while (!(await kept(nodes)) && Date.now() < end)
    const [set, running] = await limits()
    assert.ok(set > before || /More info|other sheet/.test(name), name + ' has a limit')
    assert.equal(running, 0, name + ' has ended its limit')
    before = set
    await delay(1800)
    assert.deepEqual([await page.locator('.lost').count(), loads, await kept(nodes)], [0, 0, true], name + ' keeps its content')
  }
  const groups = await page.locator('[data-testid^="group-"]').evaluateAll(cards => cards.map(card => card.dataset.testid.slice(6)))
  assert.ok(groups.length > 12, groups.join())
  for (const group of groups.filter((_, at) => at % 3 === first)) {
    await id('group-' + group).tap()
    await id('detail').waitFor()
    await stays(group)
    if (group === 'board') {
      await id('board-info').tap()
      await stays('More info on the board')
    }
    if (await id('switch-time').count()) {
      await id('switch-time').tap()
      await stays('the other sheet of ' + group)
    }
    await id('back').tap()
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    await home()
  }
}

// A room comes with a file of its own. While that is on its way its frame stands there with its title, and if it
// is lost, a message in the middle of the dimmed Home. The room then opens by itself when the network is back, and at once for a tap on "Try again".
async function checkFailedRoom({ origin, page, id, home, slugs }) {
  const files = '**/assets/*.js'
  const message = page.locator('main > [data-slot^="rooms/"][data-state]')
  const lost = async () => {
    await page.locator('main > [data-state="faulted"]').getByText(/ is unavailable$/).waitFor()
    await inMiddle(page, message)
  }
  async function fail(address, slug) {
    await page.goto(address)
    await home()
    let release
    const held = new Promise(resolve => { release = resolve })
    const hold = async route => { await held; await LOST(route) }
    await page.route('**/version.json', LOST)
    await page.route(files, hold)
    await id('nav-' + slug).tap()
    await page.locator('main > [data-state="loading"]').getByRole('heading', { level: 1 }).waitFor()
    release()
    await lost()
    return () => Promise.all([page.unroute(files, hold), page.unroute('**/version.json', LOST)])
  }
  const opened = async slug => {
    await id('panel-room').waitFor()
    assert.equal(await id('panel-room').getAttribute('data-room'), slug)
    assert.equal(await message.count(), 0)
  }

  let back = await fail(origin + '/', slugs[0])
  await delay(350) // What has just opened takes no press for this long.
  await message.getByRole('button', { name: 'Back to Home', exact: true }).tap()
  await message.waitFor({ state: 'detached' })
  await id('nav-' + slugs[1]).tap()
  await lost()
  let loaded = page.waitForEvent('load', { timeout: 16_000 })
  await back()
  await loaded
  await opened(slugs[1])

  // This page is open under the address that a reload would ask for, as every page is after a release.
  await page.setViewportSize({ width: 1280, height: 720 })
  const { version } = await page.evaluate(async () => (await fetch('version.json')).json())
  await page.goto('about:blank')
  back = await fail(`${origin}/?panelVersion=${encodeURIComponent(version)}&panelReload=1`, slugs[2])
  await back()
  await delay(350)
  loaded = page.waitForEvent('load', { timeout: 12_000 })
  await message.getByRole('button', { name: 'Try again', exact: true }).tap()
  await loaded
  await opened(slugs[2])
}

// The first opening of a sheet waits for the sheet's own file and shows only its header, so nothing is drawn and then
// replaced. The plain row is for a file that takes longer than a second. A lost one is told at once.
async function checkSheetFile({ origin, page, id, home }) {
  const files = '**/assets/*.js'
  // When each part first appeared, in the page's own time.
  async function open(answer) {
    await page.goto(origin + '/')
    await home()
    // Another sheet brings the files that all sheets share. A script asked for after it is the forecast's own.
    await id('group-schedule').tap()
    await id('detail').getByTestId(/^detail-/).first().waitFor()
    await id('back').tap()
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    await home()
    await page.route(files, answer)
    await page.evaluate(() => {
      const parts = { sheet: '[data-testid="detail"] h1', plain: '[data-testid="detail"] .sheets', lost: '[data-testid="detail"] .lost', real: '[data-testid="weather-detail"]' }
      const seen = window.sheetParts = {}
      new MutationObserver(() => {
        for (const [name, part] of Object.entries(parts)) if (!(name in seen) && document.querySelector(part)) seen[name] = performance.now()
      }).observe(document.body, { childList: true, subtree: true })
    })
    await Promise.all([page.waitForRequest(files), id('group-weather').tap()])
  }
  const seen = () => page.evaluate(() => window.sheetParts)
  const plain = id('detail').locator('.sheets')

  await open(route => route.continue())
  await id('weather-detail').waitFor()
  assert.deepEqual(Object.keys(await seen()), ['sheet', 'real'], 'the plain row is never drawn before the layout')
  await page.unroute(files)

  let release
  const held = new Promise(resolve => { release = resolve })
  await open(async route => { await held; await route.continue() })
  await plain.waitFor()
  const slow = await seen()
  assert.ok(slow.plain - slow.sheet > 900 && !slow.real, 'a slow file leaves the header alone for a second: ' + JSON.stringify(slow))
  release()
  await id('weather-detail').waitFor()
  assert.equal(await plain.count(), 0)
  await page.unroute(files)

  await open(LOST)
  await id('detail').locator('.lost').waitFor()
  const lost = await seen()
  assert.ok(lost.lost - lost.sheet < 1000 && !lost.plain && !lost.real, 'a lost file is told at once: ' + JSON.stringify(lost))
  await page.unroute(files)
}

// Multiple browsers on one LAN computer share a display identity. The HTML
// can return 200 even when the gateway refuses the third WebSocket.
async function checkSharedAddress({ ctx, origin, page, send }) {
  const tabs = []
  try {
    for (let i = 0; i < 2; i++) {
      const tab = await ctx.newPage()
      tabs.push(tab)
      assert.equal((await tab.goto(origin + '/')).status(), 200)
      const home = tab.getByTestId('group-weather')
      const failure = tab.getByTestId('panel-state').getByText('The panel cannot reach the house')
      await home.or(failure).first().waitFor({ timeout: 8000 })
      assert.ok(await home.isVisible(), 'tab ' + (i + 2) + ' loaded the shell but could not get a Home reading')
    }
    // A visible card alone could contain an offline placeholder. Require a
    // fresh update in every tab, then restore the fixture before outage tests.
    for (const temp of [42, 20]) {
      await send('delta ' + temp)
      for (const tab of [page, ...tabs]) {
        await tab.getByTestId('group-weather').getByText(temp + '°C', { exact: true }).waitFor({ timeout: 8000 })
        assert.equal(await tab.getByTestId('stale-banner').isVisible(), false)
      }
    }
    assert.deepEqual(await ctx.cookies(), [])
  } finally {
    for (const tab of tabs) await tab.close()
    await page.bringToFront()
  }
}

async function checkMargins({ page, cdp, id, home, slugs, requests }) {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  const sheet = id('detail')
  const room = id('panel-room')
  const backdrop = page.locator('.home-layer')
  const originalViewport = page.viewportSize()
  const focused = async (trigger) => {
    await page.waitForFunction((testId) => document.activeElement?.getAttribute('data-testid') === testId,
      await trigger.getAttribute('data-testid'))
  }
  const bareHome = async () => {
    await home()
    assert.equal(new URL(page.url()).hash, '#/')
    assert.equal(await backdrop.getAttribute('inert'), null, 'dismissed Home must be interactive again')
    assert.equal(await room.count(), 0, 'dismissed room state must be removed')
    assert.equal(await sheet.count(), 0, 'an outside tap must not open a Home card underneath')
    assert.equal(await id('arrange-bar').count(), 0)
  }
  const captureHome = async () => {
    await page.waitForFunction(() => !document.querySelector('.home-layer .wide[inert]'))
    return backdrop.evaluate(node => {
      // Every notice of old values from here on, however briefly it shows.
      window.homeNotices = []
      window.homeNoticeWatch?.disconnect()
      window.homeNoticeWatch = new MutationObserver(records => {
        for (const { addedNodes } of records) for (const node of addedNodes) {
          if (node.dataset?.testid === 'stale-banner') window.homeNotices.push(node.textContent.trim())
        }
      })
      window.homeNoticeWatch.observe(document.querySelector('header'), { childList: true })
      window.retainedHomeCards = [...node.querySelectorAll('.group[data-count]')]
      return window.retainedHomeCards.map(card => [card.dataset.slot, card.dataset.count, card.textContent.trim()])
    })
  }
  let expectedHome
  const staticContext = async () => {
    await backdrop.waitFor()
    assert.equal(await backdrop.getAttribute('aria-hidden'), 'true')
    assert.equal(await backdrop.evaluate((node) => node.hasAttribute('inert') && node.inert), true,
      'the backdrop itself must be inert in Chromium 134')
    const cards = await backdrop.evaluate(node => {
      const cards = [...node.querySelectorAll('.group[data-count]')]
      return {
        sameNodes: cards.length === window.retainedHomeCards.length && cards.every((card, i) => card === window.retainedHomeCards[i]),
        readings: cards.map(card => [card.dataset.slot, card.dataset.count, card.textContent.trim()]),
        visible: cards.every(card => { const box = card.getBoundingClientRect(); return box.width > 0 && box.height > 0 }),
      }
    })
    assert.ok(expectedHome.length >= 14 && expectedHome.every(card => Number(card[1]) > 0), 'capture actual populated Home cards')
    assert.equal(cards.sameNodes, true, 'opening a room must preserve every real Home card node')
    assert.deepEqual(cards.readings, expectedHome, 'room navigation must retain the real Home readings')
    assert.equal(cards.visible, true, 'real Home cards remain laid out behind the room')
    assert.equal(await backdrop.locator('video, audio, source, iframe, object, embed').count(), 0)
    const effects = await page.locator('.home-layer, main > .scrim').evaluateAll((nodes) => nodes.map(node => {
      const style = getComputedStyle(node)
      return [style.filter, style.backdropFilter || 'none', style.animationName]
    }))
    assert.ok(effects.every(effect => effect.every(value => value === 'none')), 'room context needs no expensive effects')
    // Home's own, and the room's when a detail covers that.
    const dim = await page.locator('main .scrim').evaluateAll(nodes => nodes.length > 0 && nodes.every(node => {
      const style = getComputedStyle(node)
      const channels = style.backgroundColor.match(/[\d.]+/g)?.map(Number) ?? []
      return Number(style.opacity) > 0 && (channels.length === 3 || (channels[3] ?? 0) > 0) &&
        channels.slice(0, 3).every(channel => channel < 128)
    }))
    assert.equal(dim, true, 'a translucent dark scrim must dim the Home context')
    const duplicates = await page.locator('a[data-testid], button[data-testid], [role="button"][data-testid]').evaluateAll(nodes => {
      const ids = nodes.map(node => node.getAttribute('data-testid'))
      return ids.filter((id, index) => ids.indexOf(id) !== index)
    })
    assert.deepEqual(duplicates, [], 'retained Home must not duplicate interactive test IDs')
  }
  const settled = async layer => {
    await page.locator('.sheet-exit').waitFor({state: 'detached'})
    await layer.evaluate(async node => {
      // A nested sheet may temporarily have a transformed containing block.
      const room = node.parentElement.closest('[data-sheet]')
      await Promise.allSettled([...node.getAnimations(), ...(room?.getAnimations() ?? [])].map(a => a.finished))
    })
    const box = await layer.boundingBox()
    const viewport = page.viewportSize()
    assert.ok(box.y >= 16 && box.y < viewport.height * .1 && box.width > viewport.width * .84 &&
      Math.abs(box.y + box.height - viewport.height) < 1, 'sheet should meet the bottom of the viewport '+JSON.stringify({box,viewport}))
    return box
  }
  // Record the real release before the app handles it. Sample in the page so
  // the driver cannot miss a frame in which the sheet stands still or comes back.
  const traceExit = async (layer, event, expectedTop, release) => {
    await layer.evaluate((node, event) => {
      const parent = node.parentElement.closest('[data-sheet]')
      const target = node.classList.contains('room') ? '.room' : '.detail'
      const shade = (parent ?? document).querySelector('.scrim')
      const capture = document.startViewTransition
      node.addEventListener(event, ({ timeStamp }) => {
        const release = node.getBoundingClientRect().top
        const { transform } = getComputedStyle(node)
        const trace = window.sheetMotion = {
          release, rest: release - (transform === 'none' ? 0 : new DOMMatrixReadOnly(transform).m42), parent: parent?.getBoundingClientRect().top, hash: location.hash,
          screen: innerHeight, captures: 0, frames: [],
        }
        // A capture of the page holds every frame back until it is done.
        document.startViewTransition = () => { trace.captures++; throw new Error('no capture on the way out') }
        let after = 0
        function sample() {
          const shield = document.querySelector('.sheet-exit')
          const live = [...document.querySelectorAll(target)].map(el => el.getBoundingClientRect())
            .filter(rect => rect.height > 0).map(rect => rect.top)
          trace.frames.push({
            at: Math.round(performance.now() - timeStamp), live, hash: location.hash, parent: parent?.getBoundingClientRect().top,
            shade: shade.isConnected ? Number(getComputedStyle(shade).opacity) : undefined, shield: !!shield,
          })
          if (!live.length) after++
          if (after < 2 && trace.frames.length < 90) requestAnimationFrame(sample)
          else {
            document.startViewTransition = capture
            trace.done = true
          }
        }
        requestAnimationFrame(sample)
      }, { capture: true, once: true })
    }, event)
    await release()
    await page.waitForFunction(() => window.sheetMotion?.done)
    const trace = await page.evaluate(() => {
      const result = window.sheetMotion
      delete window.sheetMotion
      return result
    })
    const evidence = JSON.stringify(trace)
    assert.ok(Math.abs(trace.release - expectedTop) < 2, 'sheet did not follow the finger: ' + evidence)
    assert.equal(trace.captures, 0, 'the page was captured before the sheet moved')
    let last = trace.release
    let still = 0
    let gone = false
    for (const [index, frame] of trace.frames.entries()) {
      assert.equal(frame.parent, trace.parent, 'room moved under its detail: ' + evidence)
      assert.ok(frame.live.length <= 1, 'duplicate sheet: ' + evidence)
      const top = frame.live[0]
      if (top === undefined) { gone = true; continue }
      assert.ok(!gone && top >= last - 1, 'sheet reappeared or moved back up: ' + evidence)
      if (last < trace.screen - 1) {
        // The finger moved it until the release, so the next frame already shows it further down.
        still = top > last + 1 ? 0 : still + 1
        assert.ok(index ? still < 4 : !still, 'sheet stood still after the release: ' + evidence)
      }
      // While any of it is to be seen. A room is taken away a frame after its address has changed.
      if (top < trace.screen) {
        assert.ok(frame.shield && frame.hash === trace.hash && frame.shade !== undefined, 'the way out began before the sheet was gone: ' + evidence)
        assert.ok(Math.abs(frame.shade - Math.max(0, 1 - (top - trace.rest) / trace.screen)) < 0.05, 'the dark background must fade with the sheet: ' + evidence)
      }
      last = top
    }
    assert.ok(gone && last > trace.screen * 0.75, 'the sheet must leave the screen before it goes: ' + evidence)
    assert.ok(trace.frames[0].at < 250, 'the first moved frame came late: ' + evidence)
  }
  const swipe = async (layer, handle, distance, trace = false, { back = 0, rest = 0, flick = false } = {}) => {
    const box = await settled(layer)
    const from = handle ? await layer.locator(':scope > [data-sheet-handle]').boundingBox() : box
    const x = handle ? from.x + from.width / 2 : from.x + 32
    const y = from.y + (handle ? from.height / 2 : 9)
    const touch = (type, dy = 0, at = Date.now()) => cdp.send('Input.dispatchTouchEvent', {
      type, touchPoints: type === 'touchEnd' ? [] : [{ x, y: y + dy }], timestamp: at / 1000,
    })
    // What is asked of the page below takes a while, and a finger that waits near the start does not
    // close. So a flick makes the second half of its way only now, at a pace of its own.
    const lift = async () => {
      const now = Date.now()
      if (flick) {
        await touch('touchMove', distance * 0.75, now - 32)
        await touch('touchMove', distance, now - 16)
      }
      await touch('touchEnd', 0, now)
    }
    const shown = flick ? distance / 2 : distance
    await touch('touchStart')
    await touch('touchMove', distance / 2)
    if (back) await touch('touchMove', distance + back)
    await touch('touchMove', shown)
    // What is behind the sheet comes back as it goes down.
    const shade = await layer.evaluate(node => {
      const scrim = document.querySelector('.room-scrim') ?? document.querySelector('.scrim')
      return scrim && [Number(getComputedStyle(scrim).opacity), node.clientHeight, matchMedia('(prefers-reduced-motion: reduce)').matches]
    })
    if (shade) assert.ok(Math.abs(shade[0] - (shade[2] ? 1 : 1 - shown / shade[1])) < 0.05, 'the dark background must follow the sheet: ' + shade)
    if (rest) await delay(rest)
    if (trace) await traceExit(layer, 'touchend', box.y + distance, lift)
    else await lift()
    if (shade && (back || rest)) await page.waitForFunction(() => getComputedStyle(document.querySelector('.scrim')).opacity === '1')
  }
  const tapOutside = async (layer, side) => {
    const box = await settled(layer)
    const viewport = page.viewportSize()
    assert.ok(box && box.x >= 24 && box.x + box.width <= viewport.width - 24,
      'popup must leave touchable margins at ' + viewport.width)
    const x = side ? box.x + box.width + 12 : box.x - 12
    const y = box.y + box.height / 2
    assert.equal(await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.classList.contains('scrim'), [x, y]), true)
    await page.touchscreen.tap(x, y)
    await layer.waitFor({ state: 'hidden' })
  }
  try {
    // Home details also hand focus back after both touch and keyboard dismissal.
    const weather = id('group-weather')
    for (const keyboard of [false, true]) {
      await weather.focus()
      if (keyboard) await page.keyboard.press('Enter')
      else await weather.tap()
      await sheet.waitFor()
      assert.equal(await backdrop.getAttribute('inert'), null, 'Home detail preserves its own card tree')
      if (keyboard) await page.keyboard.press('Escape')
      else await tapOutside(sheet, false)
      await sheet.waitFor({ state: 'hidden' })
      await bareHome()
      await focused(weather)
    }
    for (const viewport of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
      await page.setViewportSize(viewport)
      // A finger that rests near the start or goes back up leaves the sheet. Any other swipe that
      // has started dismisses, from the grabber and from unused padding, with no synthetic tap
      // reaching Home.
      for (const [handle, distance] of [[true, 186], [false, 186], [true, 30]]) {
        await weather.tap()
        await sheet.waitFor()
        await swipe(sheet, handle, 28, false, { rest: 150 })
        await settled(sheet)
        await swipe(sheet, handle, 186, false, { back: 120 })
        assert.ok(await sheet.isVisible())
        await swipe(sheet, handle, distance, true, { flick: distance < 100 })
        await sheet.waitFor({ state: 'detached' })
        await page.locator('.sheet-exit').waitFor({ state: 'detached' })
        await bareHome()
      }
      await page.emulateMedia({ reducedMotion: 'reduce' })
      await weather.tap()
      await sheet.waitFor()
      assert.equal(await sheet.evaluate(el => el.getAnimations().length), 0)
      await swipe(sheet, true, 186)
      await sheet.waitFor({ state: 'detached' })
      assert.equal(await page.locator('.sheet-exit').count(), 0, 'no outgoing copy in reduced motion')
      await bareHome()
      await page.emulateMedia({ reducedMotion: 'no-preference' })
      const selected = viewport.height === 1080 ? slugs : [slugs[0], 'kitchen-dining']
      for (const [i, slug] of selected.entries()) {
        const trigger = id('nav-' + slug)
        const light = id('entry-row_' + (slugs.indexOf(slug) + 1) + '_0')
        expectedHome = await captureHome()
        const before = requests.length
        await trigger.tap()
        await light.waitFor()
        await staticContext()
        if (slug === 'kitchen-dining') {
          // An outside touch closes only the nested sheet and restores its opener.
          await light.focus()
          await light.tap()
          await sheet.waitFor()
          await staticContext()
          // So does one on the very border of the room around it, on either side.
          for (const side of [0, 1]) {
            await settled(sheet)
            const edge = await room.boundingBox()
            await page.touchscreen.tap(edge.x + (side ? edge.width - 0.5 : 0.5), edge.y + edge.height / 2)
            await sheet.waitFor({ state: 'hidden' })
            await focused(light)
            await light.tap()
            await sheet.waitFor()
          }
          await tapOutside(sheet, true)
          assert.equal(new URL(page.url()).hash, '#/rooms/' + slug)
          assert.ok(await light.isVisible())
          await focused(light)
          await staticContext()
          await light.focus()
          await page.keyboard.press('Enter')
          await sheet.waitFor()
          await page.keyboard.press('Escape')
          await sheet.waitFor({ state: 'hidden' })
          await focused(light)
          assert.ok(await room.isVisible(), 'Escape must dismiss just the detail')
          await light.tap()
          await sheet.waitFor()
          await swipe(sheet, true, 186, true)
          await focused(light)
          await light.tap()
          await sheet.waitFor()
          const nested = await settled(sheet)
          await traceExit(sheet, 'click', nested.y, () => sheet.getByRole('button', { name: 'Close', exact: true }).tap())
          await sheet.waitFor({ state: 'hidden' })
          await focused(light)
        }
        assert.deepEqual(requests.slice(before).filter(url => /\/(?:assets\/(?:art|frame|yard)|media\/cameras)\//.test(new URL(url).pathname)), [],
          'retained Home must issue no hidden media requests')
        await tapOutside(room, i % 2)
        await bareHome()
        await focused(trigger)
        assert.deepEqual(await page.evaluate(() => window.homeNotices), [], 'a room visit over a healthy link announces nothing')
        assert.ok(await backdrop.evaluate(node => [...node.querySelectorAll('.group[data-count]')]
          .every((card, i) => card === window.retainedHomeCards[i])), 'the way back keeps every Home card node')
        // Unlike a detail, a room stays mounted until its hashchange runs.
        if (slug === 'kitchen-dining') {
          await trigger.tap()
          await light.waitFor()
          await swipe(room, true, 186, true)
          await bareHome()
          await focused(trigger)
          await trigger.tap()
          await light.waitFor()
          const bounds = await settled(room)
          await traceExit(room, 'click', bounds.y, () => room.getByRole('button', { name: 'Close room', exact: true }).tap())
          await bareHome()
          await focused(trigger)
        }
        // Exercise the room's keyboard route independently of touch focus behavior.
        if (i === 0) {
          expectedHome = await captureHome()
          await trigger.focus()
          await page.keyboard.press('Enter')
          await light.waitFor()
          await staticContext()
          await page.keyboard.press('Escape')
          await room.waitFor({ state: 'hidden' })
          await bareHome()
          await focused(trigger)
        }
      }
    }
  } finally {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.evaluate(() => { window.homeNoticeWatch?.disconnect(); delete window.retainedHomeCards })
    await page.setViewportSize(originalViewport)
  }
}

async function checkRoomArrange({ page, id, home, slugs }) {
  const originalViewport = page.viewportSize()
  const slug = 'kitchen-dining'
  const n = slugs.indexOf(slug) + 1
  assert.ok(n > 0, 'Kitchen must use the existing connected room fixture')
  const keys = [`row_${n}_0`, `row_${n}_2`]
  const room = page.locator(`[data-testid="panel-room"][data-room="${slug}"]`)
  const editor = id('room-edit')
  const arrange = id('room-arrange')
  const detail = id('detail')
  const rowIds = (prefix, rows) => rows.map(key => prefix + key)
  const rendered = () => room.getByTestId('group-lights').locator('[data-testid^="entry-"]')
    .evaluateAll(rows => rows.map(row => row.dataset.testid))
  const draftOrder = () => editor.locator('[data-edit-section="lights"] [data-edit-entry]')
    .evaluateAll(rows => rows.map(row => row.dataset.editEntry))
  const focusedArrange = () => page.waitForFunction(() =>
    document.activeElement?.getAttribute('data-testid') === 'room-arrange')
  const openEditor = async () => {
    await arrange.focus()
    await page.keyboard.press('Enter')
    await editor.waitFor()
    await page.waitForFunction(() => document.activeElement?.id === 'room-edit-title')
  }
  const saved = async (expected) => {
    await id('room-edit-save').tap()
    await editor.waitFor({ state: 'hidden' })
    assert.deepEqual(await rendered(), rowIds('entry-', expected))
    await focusedArrange()
  }
  const groupShows = async (expected) => {
    const trigger = room.getByTestId('group-lights-detail')
    await trigger.focus()
    await page.keyboard.press('Enter')
    await detail.waitFor()
    assert.deepEqual(await detail.locator('[data-testid^="detail-row_"]')
      .evaluateAll(rows => rows.map(row => row.dataset.testid)), rowIds('detail-', expected),
    'group detail must follow the saved visible room order')
    await detail.getByRole('button', { name: 'Close', exact: true }).tap()
    await detail.waitFor({ state: 'hidden' })
    await page.waitForFunction(() =>
      document.activeElement?.getAttribute('data-testid') === 'group-lights-detail')
    assert.equal(new URL(page.url()).hash, '#/rooms/' + slug)
  }
  try {
    await home()
    // Measure the rendered icon boxes and label lines, including wrapped room names.
    for (const viewport of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
      await page.setViewportSize(viewport)
      const links = await id('rail').locator('a').evaluateAll(links => links.map(link => {
        const icon = link.querySelector('span')
        const walker = document.createTreeWalker(link, NodeFilter.SHOW_TEXT)
        const labels = []
        let text
        while ((text = walker.nextNode())) {
          if (!text.textContent.trim() || text.parentElement.closest('svg')) continue
          const range = document.createRange()
          range.selectNodeContents(text)
          labels.push(...Array.from(range.getClientRects(), rect => rect.toJSON()))
        }
        return { hit: link.getBoundingClientRect().toJSON(), icon: icon?.getBoundingClientRect().toJSON(), labels }
      }))
      assert.equal(links.length, 12)
      assert.equal(await id('rail').locator('a').last().innerText(), 'Bed & Bath')
      const first = links[0].icon
      assert.ok(first && first.width > 0 && first.height > 0)
      for (const { hit, icon, labels } of links) {
        assert.ok(Math.abs(hit.width - links[0].hit.width) <= 1, 'room buttons must have equal widths')
        assert.equal(labels.length, 1, 'each caption fits a single line at ' + viewport.width)
        assert.ok(icon && ['width', 'height'].every(edge => Math.abs(icon[edge] - first[edge]) <= 1),
          'all twelve rail icon boxes must have consistent dimensions at ' + viewport.height)
        assert.ok(Math.abs((icon.left + icon.right) - (hit.left + hit.right)) <= 2,
          'each rail icon must be centered in its hit target')
        assert.ok(labels.length > 0 && labels.every(label => label.left >= hit.left - 1 && label.right <= hit.right + 1 &&
          label.top >= hit.top - 1 && label.bottom <= hit.bottom + 1), 'rail labels must fit their hit targets')
        const group = {
          left: Math.min(icon.left, ...labels.map(label => label.left)),
          right: Math.max(icon.right, ...labels.map(label => label.right)),
          top: Math.min(icon.top, ...labels.map(label => label.top)),
          bottom: Math.max(icon.bottom, ...labels.map(label => label.bottom)),
        }
        // Measure the union of rendered label lines and icon, including the
        // second line of a wrapped name; a centered empty label track is insufficient.
        assert.ok(Math.abs((group.left + group.right - hit.left - hit.right) / 2) <= 2,
          'the actual icon and label group must center horizontally at ' + viewport.width)
        assert.ok(Math.abs((group.top + group.bottom - hit.top - hit.bottom) / 2) <= 2,
          'the actual icon and label group must center vertically at ' + viewport.width + ': ' + JSON.stringify({ hit, group }))
      }
    }
    await id('nav-' + slug).tap()
    await room.getByTestId('entry-' + keys[0]).waitFor()
    assert.deepEqual(await rendered(), rowIds('entry-', keys))

    await openEditor()
    assert.deepEqual(await draftOrder(), keys)
    const second = editor.locator(`[data-edit-entry="${keys[1]}"]`)
    await second.getByRole('button', { name: `Move Reading ${n} group 2 up`, exact: true }).press('Enter')
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.endsWith(' down'))
    assert.deepEqual(await draftOrder(), [...keys].reverse())
    await saved([...keys].reverse())
    await groupShows([...keys].reverse())

    await openEditor()
    await id('room-edit-visibility-' + keys[0]).tap()
    assert.equal(await id('room-edit-visibility-' + keys[0]).getAttribute('aria-pressed'), 'false')
    await saved([keys[1]])
    await groupShows([keys[1]])
    await id('back').tap()
    await home()
    await id('nav-' + slug).tap()
    await room.getByTestId('entry-' + keys[1]).waitFor()
    assert.deepEqual(await rendered(), rowIds('entry-', [keys[1]]), 'saved room choices must survive Home and back')

    for (const keyboard of [true, false]) {
      await openEditor()
      await id('room-edit-reset').tap()
      assert.deepEqual(await draftOrder(), keys)
      assert.equal(await id('room-edit-visibility-' + keys[0]).getAttribute('aria-pressed'), 'true')
      if (keyboard) await page.keyboard.press('Escape')
      else {
        const box = await room.boundingBox()
        assert.ok(box && box.x >= 24)
        const point = [box.x - 12, box.y + box.height / 2]
        assert.equal(await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.classList.contains('scrim'), point), true)
        await page.touchscreen.tap(...point)
      }
      await editor.waitFor({ state: 'hidden' })
      await focusedArrange()
      assert.equal(new URL(page.url()).hash, '#/rooms/' + slug, 'cancel must dismiss only the editor')
      assert.deepEqual(await rendered(), rowIds('entry-', [keys[1]]), 'cancel must discard the reset draft')
      await page.locator('.home-layer[inert] .group[data-count]').first().waitFor()
    }
    await openEditor()
    assert.deepEqual(await draftOrder(), [...keys].reverse(), 'cancel must leave the saved order intact')
    assert.equal(await id('room-edit-visibility-' + keys[0]).getAttribute('aria-pressed'), 'false')
    await id('room-edit-reset').tap()
    await saved(keys)
    await groupShows(keys)
    await id('back').tap()
    await home()
    assert.equal(new URL(page.url()).hash, '#/')
    assert.equal(await room.count(), 0)
    assert.equal(await editor.count(), 0)
    assert.equal(await detail.count(), 0)
    assert.equal(await page.locator('.home-layer[inert], main > .scrim').count(), 0, 'finish on bare Home')
  } finally {
    await page.setViewportSize(originalViewport)
  }
}

/** Every sheet of Home and of the rooms, two more displays at the same address, and the ways to close a sheet. */
async function checkSheets(display) {
  const { origin, groups, slugs, page, id, home, audit, send, sockets } = display
  assert.equal((await page.goto(origin + '/')).status(), 200)
  await home()
  const detail = id('detail')
  const back = id('back')
  // A sheet takes no press for its first 350 ms and while it leaves, and there are some 90 sheets here. The page looks
  // for that on every frame. tap() and waitFor() look again only after pauses of up to half a second.
  const leave = async () => {
    const pressable = () => page.waitForFunction(() => !document.querySelector('.sheet-exit'))
    await pressable()
    await back.tap()
    await pressable()
  }
  const detailRows = detail.locator('[data-testid^="detail-row_"]')
  assert.equal(groups.length, 16)
  for (const [i, group] of groups.entries()) {
    const card = id('group-' + (group === 'countdown' ? 'timers' : group))
    await card.tap()
    if (group === 'countdown') await id('switch-time').tap()
    // Climate now leads with a sensor list. Open the reading before checking its heading.
    if (group === 'climate') {
      await id('open-row_0_' + i).tap()
      await id('climate-reading').getByText('20°C', { exact: true }).waitFor()
      await id('history-row_0_' + i).getByText(/^Low 20\b.* High 20\b/).waitFor()
    }
    const label = `Reading 0 group ${i}`
    const row = `detail-row_0_${i}`
    if (group === 'calendar') {
      // This fixture has only a sensor and no month adapter, so there are no days to stand in for the month.
      // The sheet says that instead of a week without events, once the month request settles.
      await id('calendar-browser').getByText(/^Could not load these dates\./).waitFor()
      assert.ok(await id('calendar-week').isDisabled())
    } else if (group === 'board') {
      // The board has a sheet of its own, and the plain row is never drawn before it.
      // This fixture has no frame. More info lists the source.
      await id('board-detail').getByText('Vestaboard is not reporting', { exact: true }).waitFor()
      assert.equal(await detailRows.count(), 0, 'no plain row beside the board')
      await id('board-info').tap()
      await detail.getByTestId(row).getByRole('heading', { name: 'Board connection', exact: true }).waitFor()
    } else if (group === 'weather') {
      // The plain row and its heading are only there until the forecast sheet has loaded.
      await id('weather-detail').getByTestId(row).getByText(label, { exact: true }).waitFor()
    } else {
      await detail.getByTestId(row).getByRole('heading', { name: label, exact: true }).waitFor()
    }
    assert.equal(await detailRows.count(), group === 'calendar' ? 0 : 1, group)
    if (group === 'climate') {
      await id('climate-back').tap()
      await id('open-row_0_' + i).waitFor()
      assert.equal(await id('climate-reading').count(), 0)
    }
    await leave()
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
      await leave()

      for (const [j, value] of entries) {
        const entry = room.getByTestId(`entry-row_${n}_${j}`)
        await entry.getByText(value, { exact: true }).waitFor()
        await entry.tap()
        await detailReading(j, value)
        assert.equal(await detailRows.count(), 1)
        // The same number with the same unit as in Climate, but nothing says that it was measured.
        assert.equal(await detail.locator('[data-testid^="history-"]').count(), 0, 'no history without a class')
        await leave()
        await entry.waitFor()
      }
    }
    await leave()
    await home()
  }
  assert.equal((await send('audit')).reads, 1, 'of all readings only the measured temperature has a history')

  await checkSharedAddress(display)
  await checkDismissal(display)
  await checkMargins(display)

  // The page has kept its link all the way, and after some 90 sheets it still comes back from an outage.
  assert.equal(sockets.length, 1)
  const stale = id('stale-banner')
  await stale.waitFor({ state: 'hidden' })
  await send('outage')
  await stale.waitFor()
  await send('resume')
  await stale.waitFor({ state: 'hidden' })
  await id('group-weather').getByText('20°C', { exact: true }).waitFor()
  assert.equal(sockets.length, 1)
  await audit()
}

async function checkLan(display) {
  const { origin, slugs, ctx, page, id, home, audit, send, sockets, snapshots, faults } = display
  const checkLimits = await measureHome(display)
  assert.deepEqual(await ctx.cookies(), [])
  assert.equal((await send('audit')).reads, 0, 'Home by itself reads no history')

  const detail = id('detail')
  const back = id('back')
  const weather = id('group-weather')
  const stale = id('stale-banner')
  // Every room has been open before R10 measures a tap on one, as on a display in use. The audit counts them too.
  assert.equal(slugs.length, 12)
  for (const [i, slug] of slugs.entries()) {
    await id('nav-' + slug).tap()
    await id(`entry-row_${i + 1}_0`).getByText(`${21 + i}°C`, { exact: true }).waitFor()
    await back.tap()
    await home()
  }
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
  await checkRoomArrange(display)
  await audit()

  // An outage discards retained Home; room-only recovery must not revive it.
  await id('nav-' + slugs[0]).tap()
  await id('entry-row_1_0').tap()
  await detail.waitFor()
  const backdrop = page.locator('.home-layer .group')
  await backdrop.first().waitFor()
  await send('outage')
  await stale.waitFor()
  await backdrop.first().waitFor({ state: 'detached' })
  assert.equal(await page.locator('.home-layer img, .home-layer video').count(), 0)
  assert.ok(await detail.isVisible())
  await send('resume')
  await stale.waitFor({ state: 'hidden' })
  assert.equal(await backdrop.count(), 0, 'room recovery cannot resurrect pre-outage Home data')
  await detail.getByTestId('detail-row_1_0').waitFor()
  await back.tap()
  await back.tap()
  await home()
  await weather.getByText('62°C', { exact: true }).waitFor()
  await id('nav-' + slugs[0]).tap()
  await id('entry-row_1_0').waitFor()
  await backdrop.first().waitFor()
  await backdrop.filter({ hasText: '62°C' }).first().waitFor()


  // Revocation must release retained readings and media beneath a room.
  assert.ok(await id('theme-open').evaluate(node => !!node.closest('[inert]')))
  await send('unlist')
  const deniedRoom = id('panel-room').locator('[data-testid="panel-state"][data-state="unauthorized"]')
  await deniedRoom.getByText('This display is not signed in').waitFor()
  assert.equal(await page.locator('[data-testid^="entry-"]').count(), 0)
  assert.equal(await page.locator('.home-layer .group, .home-layer img, .home-layer video').count(), 0, 'denial must release retained Home readings and media')
  const denied = await page.reload()
  assert.equal(denied.status(), 403)
  assert.equal(await page.title(), 'Panel access denied')
  assert.equal(await page.locator('.home-layer .group').count(), 0)
  await page.getByRole('heading', { name: 'Panel access denied' }).waitFor()
  assert.equal(await page.locator('script, link, img, iframe, form').count(), 0)
  // The outgoing app can still retry up to navigation commit. Check the denied
  // document's own policy and observe a fresh visit with no previous app.
  assert.equal(denied.headers()['content-security-policy'], "default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
  const fresh = await ctx.newPage()
  const attempts = []
  fresh.on('websocket', socket => attempts.push(socket.url()))
  assert.equal((await fresh.goto(origin)).status(), 403)
  assert.deepEqual(attempts, [])
  await fresh.close()
  assert.equal(new URL(page.url()).pathname, '/')
  assert.equal(await id('panel-home').count(), 0)
  assert.deepEqual(await ctx.cookies(), [])
  assert.deepEqual(faults, [])
  checkLimits()
}

// Hold the page's Date.now at `at` (null restores it) and make the panel clock read it once.
// Only the panel's $now tick reads Date.now late; the session, telemetry and version
// watcher captured the real function at start, so no network timer moves and nothing waits.
async function setPanelTime(page, at) {
  await page.evaluate((at) => {
    window.realDateNow ??= Date.now
    Date.now = at === null ? window.realDateNow : () => at
    document.dispatchEvent(new Event('visibilitychange'))
  }, at)
}

// The Home Movies glance names one shelf (labels may be styled in capitals) and its first title only.
async function glanceShows(page, label, title, others) {
  await page.waitForFunction(([label, title, others]) => {
    const reel = document.querySelector('[data-testid="group-movies"] [data-testid="movie-glance"]')
    const text = reel?.querySelector('.titles')?.textContent ?? ''
    const active = reel?.querySelector('.tabs button[aria-pressed="true"]')
    return active?.getAttribute('aria-label') === label && !!active.querySelector('svg') && text.includes(title) &&
      others.every((other) => !text.includes(other))
  }, [label, title, others])
}

async function checkBoard({ origin, page, cdp, home, id, send, faults, requests }) {
  let boardReading, imageReading
  page.on('websocket', (ws) => {
    ws.on('framereceived', ({ payload }) => {
      const message = JSON.parse(String(payload))
      const model = message.type === 'snapshot' ? message.model : message.changes
      if (model?.board_status) boardReading = model.board_status
      if (model?.board_image) imageReading = model.board_image
      if (/"(?:current_frame|entity_picture|queue|queue_sequence|library|automations)"\s*:|sensor\.vestaboard_configuration_status|NeverShowBoard/.test(payload)) {
        faults.push('raw upstream board record leaked')
      }
    })
  })
  await page.goto(origin + '/')
  await home()

  const card = id('group-board')
  const detail = id('detail')
  const back = id('back')
  // Pairs at columns 22 and 1 cross a row boundary. The final glyph marks row 6, column 22.
  const initial = 'A1 abcdefgh' + ' '.repeat(10) + '?&' + ' '.repeat(108) + '0'
  const updated = 'Z9 hgfedcba' + ' '.repeat(10) + '"-' + ' '.repeat(108) + '/'
  const showsFrame = async (surface, expected) => {
    const frame = surface.getByTestId('board-frame')
    await frame.waitFor()
    await frame.getByText(expected[0], { exact: true }).waitFor()
    const cells = await frame.locator('*').evaluateAll((elements) => elements
      .filter((element) => element.children.length === 0)
      .map((cell) => [cell.textContent, cell.getAttribute('data-color')]))
    assert.equal(cells.length, 132)
    assert.deepEqual(cells, [...expected].map((cell) => /^[a-h]$/.test(cell) ? ['', cell] : [cell, null]))
    assert.equal(boardReading?.boardFrame, expected)
    assert.deepEqual(boardReading.attributes, {})
  }
  // Without a frame the flaps stay, blank, and one line on them says why. No raw reading shows.
  const showsNote = async (surface, note) => {
    const frame = surface.getByTestId('board-frame')
    await frame.locator('.say').getByText(note, { exact: true }).waitFor()
    assert.deepEqual(await frame.locator('span:not(.say)').evaluateAll(cells => cells.map(cell => cell.textContent)), Array(132).fill(' '))
    assert.equal(await surface.getByText(/^ok$|\d{4}-\d\d-\d\dT/i).count(), 0)
    assert.equal(Object.hasOwn(boardReading, 'boardFrame'), false)
  }
  const fitsHome = async () => {
    const metrics = await card.getByTestId('board-frame').evaluate(frame => {
      const bounds = frame.getBoundingClientRect()
      const tile = frame.parentElement.getBoundingClientRect()
      const cells = [...frame.children].map(cell => cell.getBoundingClientRect())
      const inside = (inner, outer) => inner.left >= outer.left - 1 && inner.right <= outer.right + 1 &&
        inner.top >= outer.top - 1 && inner.bottom <= outer.bottom + 1
      const active = {
        left: Math.min(...cells.map(cell => cell.left)), right: Math.max(...cells.map(cell => cell.right)),
        top: Math.min(...cells.map(cell => cell.top)), bottom: Math.max(...cells.map(cell => cell.bottom)),
      }
      const range = document.createRange()
      const pen = document.createElement('canvas').getContext('2d')
      // The ink of a letter, not its line box: that keeps room for accents and tails no flap can show.
      const ink = cell => {
        range.selectNodeContents(cell)
        const { left, right, top } = range.getBoundingClientRect()
        pen.font = getComputedStyle(cell).font
        const drawn = pen.measureText(cell.textContent)
        const line = top + drawn.fontBoundingBoxAscent
        return { left, right, top: line - drawn.actualBoundingBoxAscent, bottom: line + drawn.actualBoundingBoxDescent }
      }
      const glyphs = [...frame.children].filter(cell => cell.textContent.trim())
      return {
        heightFill: (active.bottom - active.top) / tile.height,
        widthFill: (active.right - active.left) / tile.width,
        grid: cells.length === 132 && cells.every((cell, at) =>
          Math.abs(cell.left - cells[at % 22].left) < 1 &&
          Math.abs(cell.top - cells[Math.floor(at / 22) * 22].top) < 1 &&
          (at % 22 === 0 || cell.left >= cells[at - 1].right - 1) &&
          (at < 22 || cell.top >= cells[at - 22].bottom - 1)),
        portrait: cells.every(cell => cell.width > 0 && cell.height > cell.width),
        fits: cells.every(cell => inside(cell, bounds)) && inside(active, tile) &&
          inside(active, { left: 0, top: 0, right: innerWidth, bottom: innerHeight }),
        // Whole on its flap, with the flap showing above and below it.
        glyphsFit: glyphs.length > 0 && glyphs.every(cell => {
          const flap = cell.getBoundingClientRect()
          const letter = ink(cell)
          return inside(letter, flap) && letter.top > flap.top + 1 && letter.bottom < flap.bottom - 1
        }),
        fontSize: Math.min(...glyphs.map(cell => parseFloat(getComputedStyle(cell).fontSize))),
      }
    })
    const width = page.viewportSize().width
    assert.ok(metrics.heightFill > 0.7, 'active board fills Home tile height at ' + width)
    assert.ok(metrics.widthFill > 0.75, 'active board fills Home tile width at ' + width)
    assert.ok(metrics.grid && metrics.portrait, 'board retains 22 columns and 6 portrait rows at ' + width)
    assert.ok(metrics.fits && metrics.glyphsFit, 'board cells and glyphs remain unclipped at ' + width)
    assert.ok(metrics.fontSize >= (width === 1920 ? 14 : 10), 'readable board glyphs at ' + width)
  }

  await showsFrame(card, initial)
  await fitsHome()
  assert.equal(imageReading?.kind, 'image')
  assert.equal(Object.hasOwn(imageReading, 'boardFrame'), false)
  assert.equal(Object.hasOwn(imageReading, 'boardStatus'), false)
  assert.deepEqual(imageReading.attributes, {})
  const posted = Date.parse('2025-01-01T12:00:00Z')
  await setPanelTime(page, posted)
  await card.tap()
  await id('board-detail').waitFor()
  await showsFrame(detail, initial)
  await detail.getByText('Calendar clock', { exact: true }).waitFor()
  await detail.getByText('Sleeping until 7:30 AM').waitFor()
  await id('board-ttl').getByText(/^\d+:05\s[AP]M · 5 min left$/).waitFor()
  await id('board-schedule').getByText('Fallback').waitFor()
  assert.equal(await id('board-plan').count(), 0, 'without the other program there is no second list')
  await id('board-schedule').getByText('Pending').waitFor()
  await id('board-schedule').getByText('Weather', { exact: true }).waitFor()
  assert.equal(await id('board-schedule').getByText('AI message').count(), 0)
  assert.equal(boardReading.boardStatus.sequence[0].at, posted / 1000 + 300)
  await setPanelTime(page, posted + 60000)
  await id('board-ttl').getByText('4 min left').waitFor()
  await id('board-schedule').getByText(/Fallback.*4 min left/).waitFor()
  await id('board-queue').tap()
  await id('board-schedule').getByText('Pending').waitFor({ state: 'detached' })
  await id('board-schedule').getByText('Art library', { exact: true }).waitFor()
  await id('board-schedule').getByText('Weather', { exact: true }).waitFor()
  assert.equal(await id('board-schedule').getByText(/Fallback|left/).count(), 0)
  await id('board-queue').press('Enter')
  await id('board-schedule').getByText('Pending').waitFor()
  await setPanelTime(page, posted + 301000)
  await id('board-schedule').getByText(/Fallback.*Estimate passed/).waitFor()
  await id('board-ttl').getByText('Expired').waitFor()
  // An idle controller still reports sleep and upcoming automations.
  await send('board idle')
  await showsNote(detail, 'Sleeping until 7:30 AM')
  await id('board-ttl').getByText('No expiry reported').waitFor()
  await id('board-schedule').getByText('Nothing queued').waitFor()
  await id('board-schedule').getByText('Weather', { exact: true }).waitFor()
  assert.equal(await detail.getByText('Calendar clock', { exact: true }).count(), 0)
  await id('board-info').tap()
  await id('detail-board_status').getByText('Board connection', { exact: true }).waitFor()
  await id('detail-board_status').getByText('Working', { exact: true }).waitFor()
  assert.equal(await id('detail-board_status').getByText(/^ok$/i).count(), 0)
  // The image's own reading is a time to read, never the raw timestamp.
  await send('board image')
  await id('detail-board_image').getByText(/\b\d{1,2}:58 [AP]M\b/).waitFor()
  await id('detail-board_image').getByText('Last changed', { exact: true }).waitFor()
  assert.doesNotMatch(await id('detail-board_image').innerText(), /\d{4}-\d\d-\d\d|T\d\d:|\+00/)
  await back.tap()
  await card.tap()
  await id('board-schedule').waitFor()
  await send('board update')
  await showsFrame(detail, updated)
  await id('board-schedule').getByText('Nothing queued').waitFor()
  assert.equal(await detail.getByText('Sleeping until 7:30 AM').count(), 0)
  await setPanelTime(page, null)
  await page.setViewportSize({ width: 1280, height: 720 })
  await back.tap()
  await showsFrame(card, updated)
  await fitsHome()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  const bounds = await card.boundingBox()
  const point = { x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height / 2 }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
  await delay(650)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await id('detail-board_status').waitFor()
  await showsFrame(detail, updated)
  await back.tap()
  await card.tap()
  await id('board-queue').waitFor()
  assert.ok(await id('board-detail').evaluate(panel => panel.scrollWidth <= panel.clientWidth + 1))
  await back.tap()
  await page.setViewportSize({ width: 1920, height: 1080 })

  await send('board malformed')
  await showsNote(card, 'No frame available')
  await card.tap()
  await showsNote(detail, 'No frame available')
  await detail.getByText('Manual', { exact: true }).waitFor()
  await send('board update')
  await showsFrame(detail, updated)
  assert.equal(await detail.getByText('No frame available').count(), 0)
  await send('board lost')
  await showsNote(detail, 'Vestaboard is not reporting')
  await back.tap()
  await showsNote(card, 'Vestaboard is not reporting')

  assert.equal((await send('audit')).commands, 0)
  assert.deepEqual(faults, [])
  assert.ok(requests.every((url) => url.startsWith(origin + '/') && !url.includes('NeverShowBoardImage')))
}

// Start with the garage detail open. An attribute update is not a door transition.
async function checkDoorTime({ page, id, send }) {
  const left = id('detail-left')
  const label = left.getByText('Last changed', { exact: true })
  const time = left.locator('dt:has-text("Last changed") + dd')
  const expected = seconds => page.evaluate(at => new Intl.DateTimeFormat(undefined,
    { weekday: 'short', hour: 'numeric', minute: '2-digit' }).format(at * 1000), seconds)
  const initial = await expected(1735835400)
  await label.waitFor()
  assert.equal(await time.textContent(), initial)
  assert.equal(await id('detail-right').getByText('Last changed').count(), 0)
  await send('week door_position')
  await left.locator('dd').filter({ hasText: /^87%$/ }).waitFor()
  assert.equal(await time.textContent(), initial)
  await send('week door_open')
  await page.locator('[data-testid="detail-left"][data-status="open"]').waitFor()
  assert.equal(await time.textContent(), await expected(1735836600))
  await send('week door_closed')
  await page.locator('[data-testid="detail-left"][data-status="closed"]').waitFor()
  assert.equal(await label.count(), 0)
  await send('week door_open')
  await label.waitFor()
  await send('week door_lost')
  await label.waitFor({ state: 'detached' })
  assert.equal((await send('audit')).commands, 0)
}

// Check actual glyph boxes at the room boundary, including wrapped titles,
// secondary lines and values. Element overflow alone misses a half-visible row.
// An engine without the CSS grid and an unusually sized final card must
// both keep their native positions. Dispatch the event for deterministic checks.
async function checkNativeStops(port, room) {
  const [requested, actual] = await port.evaluate((el, room) => {
    if (room) {
      for (const stack of el.children) stack.style.marginBottom = '16px'
    } else {
      el.style.setProperty('--snap-step', 'initial')
    }
    el.scrollTop = room ? el.scrollHeight : 41
    const requested = el.scrollTop
    el.dispatchEvent(new Event('scrollend'))
    const actual = el.scrollTop
    if (room) {
      for (const stack of el.children) stack.style.removeProperty('margin-bottom')
    } else {
      el.style.removeProperty('--snap-step')
    }
    el.scrollTop = 0
    return [requested, actual]
  }, room)
  assert.ok(requested > 0)
  assert.equal(actual, requested, room ? 'off-grid last row remains reachable' : 'native lunch scroll')
}

// Stop between two lines as a short swipe can. Measure the glyphs after the
// native scroll ends. An aligned start and a reachable last row are not enough.
async function checkRestingLines(port, width, label, end = false) {
  const result = await port.evaluate(async (el, end) => {
    const content = el.querySelector('.lunch-menu, .tile-detail') ?? el
    const lineHeight = parseFloat(getComputedStyle(content).lineHeight)
    if (!Number.isFinite(lineHeight) || lineHeight <= 0) return 'no line height'
    const target = end ? el.scrollHeight : lineHeight * 2.4
    if (!end && el.scrollHeight - el.clientHeight < target + lineHeight) return 'too short'
    const stopped = new Promise(resolve => {
      const deadline = setTimeout(() => resolve(false), 2000)
      el.addEventListener('scrollend', () => {
        clearTimeout(deadline)
        resolve(true)
      }, { once: true })
    })
    el.scrollTop = target
    if (!await stopped) return 'no scrollend'
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))
    const frame = el.getBoundingClientRect()
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
    const range = document.createRange()
    let visible = 0
    while (walker.nextNode()) {
      if (!walker.currentNode.textContent.trim()) continue
      range.selectNodeContents(walker.currentNode)
      for (const r of range.getClientRects()) {
        if (!r.width || r.bottom <= frame.top + 1 || r.top >= frame.bottom - 1) continue
        if (r.top < frame.top - 1 || r.bottom > frame.bottom + 1) return 'partial line'
        visible++
      }
    }
    const remaining = el.scrollHeight - el.clientHeight - el.scrollTop
    const moved = el.scrollTop > 1 && (end ? remaining <= 1 : remaining > 1)
    if (!end) el.scrollTop = 0
    return moved && visible ? 'whole lines' : 'no intermediate stop'
  }, end)
  assert.equal(result, 'whole lines', label + (end ? ' at bottom at ' : ' after scroll at ') + width)
}

async function checkRoomLines({ page, id }) {
  const port = id('room-scroll')
  const last = id('entry-window_63')
  await last.waitFor()
  await port.evaluate(async el => {
    await Promise.allSettled(el.closest('[data-sheet]').getAnimations().map(a => a.finished))
  })
  await page.evaluate(() => document.fonts.ready)
  await checkNativeStops(port, true)
  for (const [width, height] of [[1280, 720], [1440, 900], [1728, 1072], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    const metrics = await port.evaluate(el => {
      el.scrollTop = 0
      const bounds = el.getBoundingClientRect()
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
      const range = document.createRange()
      let partial = 0
      while (walker.nextNode()) {
        if (!walker.currentNode.textContent.trim()) continue
        range.selectNodeContents(walker.currentNode)
        for (const line of range.getClientRects()) {
          if (line.width && line.top < bounds.bottom - 2 && line.bottom > bounds.bottom + 2) partial++
        }
      }
      return {
        partial,
        overflow: el.scrollWidth - el.clientWidth,
        scrolls: el.scrollHeight > el.clientHeight,
        tap: Math.min(...Array.from(el.querySelectorAll('button'), b => b.getBoundingClientRect().height)),
      }
    })
    assert.equal(metrics.partial, 0, 'partial room text at ' + width)
    assert.ok(metrics.scrolls && metrics.overflow <= 1 && metrics.tap >= 48, 'room at ' + width + ' ' + JSON.stringify(metrics))
    await checkRestingLines(port, width, 'room')
    await checkRestingLines(port, width, 'room', true)
    const end = await last.boundingBox()
    const frame = await port.boundingBox()
    assert.ok(end.y >= frame.y && end.y + end.height <= frame.y + frame.height + 1)
  }
  await last.tap()
  await id('detail-window_63').waitFor()
  await id('back').tap()
}

// A separate session exercises the production server with synthetic Home sources.
// Exercise the actual publisher projection, image route and object URL lifecycle.
// Force several clock updates within a single shelf and while a sheet covers it.
async function checkArtwork(display) {
  const { page, id, home, origin, send, requests, faults } = display
  const count = () => requests.filter(url => url.startsWith(origin + '/assets/art/')).length
  const stable = async () => {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  }
  await page.goto(origin + '/')
  await home()
  // Home opens on the first shelf and gives it a whole turn. The clock is held in the fifteen seconds it stands in now.
  const start = Math.floor(Date.now() / 15_000) * 15_000
  await setPanelTime(page, start + 1000)
  await glanceShows(page, 'In theaters', 'Paper Birds', ['Blue Friday'])
  await page.waitForFunction(() => [...document.querySelectorAll('img.art, .notices img, .scenes img')].filter(img => img.naturalWidth).length === 3)
  const posters = id('group-movies').locator('img.art')
  const notice = id('group-notifications').locator('img')
  assert.ok(await id('group-notifications').locator('[aria-hidden=false] [data-testid=notice-glance]').evaluate(text => {
    const card = text.closest('.group').getBoundingClientRect()
    const image = text.previousElementSibling.getBoundingClientRect()
    const note = text.getBoundingClientRect()
    return image.height > 0 && image.bottom <= note.top && note.bottom <= card.bottom + 1 &&
      text.scrollHeight <= text.clientHeight + 1 && text.scrollWidth <= text.clientWidth + 1
  }), 'illustration leaves the entire notice visible')
  const timer = id('group-timers').locator('[aria-hidden=false] img')
  const src = async (el) => {
    const url = await el.getAttribute('src')
    assert.ok(url.startsWith('blob:' + origin + '/'))
    return url
  }
  const first = await src(posters)
  const current = await src(notice)
  const trip = await src(timer)
  // Home also fetches the first page of every other shelf, ahead of its turn, and then nothing more.
  for (let seen = -1; seen !== count();) {
    seen = count()
    await page.waitForTimeout(1000)
  }
  const initial = count()
  for (const seconds of [2, 3, 4]) {
    await setPanelTime(page, start + seconds * 1000)
    await stable()
    assert.equal(await src(notice), current)
    assert.equal(await src(timer), trip)
    assert.equal(await src(posters), first)
  }
  assert.equal(count(), initial)
  await id('group-weather').tap()
  await id('detail').waitFor()
  await setPanelTime(page, start + 16_000)
  await stable()
  assert.equal(await src(posters), first)
  assert.equal(count(), initial)
  await id('back').tap()
  await id('detail').waitFor({ state: 'detached' })
  // Closing a sheet never turns the shelf under the finger. It stays for one whole turn, and then the next one shows.
  for (const seconds of [16, 30]) {
    await setPanelTime(page, start + seconds * 1000)
    await stable()
    await glanceShows(page, 'In theaters', 'Paper Birds', ['Blue Friday'])
    assert.equal(await src(posters), first)
  }
  await setPanelTime(page, start + 46_000)
  await glanceShows(page, 'Movies on Plex', 'Blue Friday', ['Paper Birds'])
  await page.waitForFunction(url => {
    const poster = document.querySelector('[data-testid="group-movies"] img.art')
    return poster?.naturalWidth && poster.src !== url
  }, first)
  assert.equal(count(), initial, 'a turn shows posters that are already here')
  const plex = await src(posters)

  // Open the photo shelves while the Home movie stays on Plex. Keep the
  // number of reads bounded even for a full publisher category.
  await send('week catalog_art_20')
  await stable()
  assert.equal(await src(posters), plex, 'a refresh on another shelf keeps the current poster')
  const beforeOpen = requests.length
  const artSince = at => requests.slice(at).filter(url => url.startsWith(origin + '/assets/art/'))
  await id('group-movies').getByRole('button', { name: 'All movies and shows' }).tap()
  const sheet = id('movie-detail')
  const cinema = id('movie-shelf-in_theaters')
  await cinema.getByText('Art feature number 20', { exact: true }).waitFor()
  assert.equal(await cinema.getByTestId('movie-row').count(), 20)
  assert.equal(await sheet.getByTestId('movie-row').count(), 23)
  const decoded = async place => {
    await place.locator('img.art').waitFor()
    await place.locator('img.art').evaluate(img => img.decode())
  }
  const firstFilm = cinema.locator('.film').first()
  const lastFilm = cinema.locator('.film').last()
  await decoded(firstFilm)
  await stable()
  assert.equal(await lastFilm.locator('img').count(), 0)
  const loadedShelf = many => page.waitForFunction(many => {
    const rail = document.querySelector('[data-testid="movie-shelf-in_theaters"]')
    return [...rail.querySelectorAll('img.art')].filter(image => image.naturalWidth > 0).length === many
  }, many, { timeout: 20_000 })
  await loadedShelf(14)
  // The other two visible shelves each have one poster on this screen.
  // Let both finish before measuring additional reads for paging.
  await decoded(sheet.getByTestId('movie-shelf-plex_movies').locator('.film').first())
  await decoded(sheet.getByTestId('movie-shelf-plex_shows').locator('.film').first())
  const opened = artSince(beforeOpen)
  assert.ok(opened.length <= 14 && new Set(opened).size === opened.length, 'only posters in view, each asked for once')
  const reads = count()
  await setPanelTime(page, start + 80_000)
  await stable()
  assert.equal(count(), reads)
  const next = sheet.getByRole('button', { name: 'Next In theaters' })
  const previous = sheet.getByRole('button', { name: 'Previous In theaters' })
  // Measure the first page turn, before any movement back and forth can
  // warm the cache. Fourteen of twenty covers fit. Eight remain in view.
  const beforeLast = requests.length
  const kept = await src(cinema.locator('.film').nth(9).locator('img.art'))
  const arrow = await next.boundingBox()
  // As in Safari, where a tap gives a button no focus.
  await page.evaluate(() => {
    window.unfocused = event => event.preventDefault()
    document.addEventListener('mousedown', window.unfocused, true)
  })
  await next.tap()
  await loadedShelf(20)
  await decoded(lastFilm)
  assert.ok(await cinema.evaluate(el => el.scrollLeft > 0 && el.scrollHeight <= el.clientHeight + 1))
  assert.equal(await src(cinema.locator('.film').nth(9).locator('img.art')), kept)
  const lastPage = artSince(beforeLast)
  assert.equal(lastPage.length, 6)
  assert.equal(new Set(lastPage).size, 6)
  // At the end of the row the arrow stays under a finger that taps on, which would open the film below it. It goes with the finger.
  await page.touchscreen.tap(arrow.x + arrow.width / 2, arrow.y + arrow.height / 2)
  await stable()
  assert.equal(await id('movie-back').count(), 0, 'a tap past the end chooses no film')
  assert.equal(await next.isVisible(), true)
  await page.evaluate(() => document.removeEventListener('mousedown', window.unfocused, true))
  await previous.tap()
  assert.equal(await cinema.evaluate(el => el.scrollLeft), 0)
  await decoded(firstFilm)
  await stable()
  await sheet.getByRole('heading', { name: 'In theaters' }).tap()
  assert.equal(await previous.isVisible(), false)
  await lastFilm.scrollIntoViewIfNeeded()
  await decoded(lastFilm)
  await lastFilm.getByText('2020').waitFor()
  await page.setViewportSize({ width: 1280, height: 720 })
  await stable()
  assert.ok(await sheet.evaluate(el => el.scrollWidth <= el.clientWidth + 1))
  await page.touchscreen.tap(44, 364)
  await sheet.waitFor({ state: 'detached' })
  await page.setViewportSize({ width: 1920, height: 1080 })
  await home()
  const homeReads = count()
  await id('group-notifications').tap()
  const message = id('notice-detail')
  const reading = message.locator('[aria-hidden=false]')
  const wording = words => reading.getByTestId('notice-text').filter({ hasText: words }).waitFor()
  await reading.locator('img').waitFor()
  await reading.locator('img').evaluate(img => img.decode())
  assert.ok(await id('theme-open').evaluate(node => !!node.closest('[inert]')))
  assert.equal(count(), homeReads, 'the sheet shows the picture Home already has')
  await wording('Recycling day')
  await message.getByRole('button', { name: 'Next', exact: true }).tap()
  await wording('Pool reopening')
  assert.equal(await reading.locator('img').count(), 0)
  await message.getByRole('button', { name: 'Previous', exact: true }).tap()
  await wording('Recycling day')
  await reading.locator('img').waitFor()
  assert.equal(count(), homeReads, 'a turn asks for no picture that is already here')
  await id('notice-live').tap()
  // An art failure cannot suppress the notice or reuse the prior image.
  const fail = route => route.fulfill({ status: 404 })
  await page.route('**/assets/art/*', fail)
  const missing = page.waitForResponse(r => r.url().includes('/assets/art/') && r.status() === 404)
  await send('week notice_new')
  await missing
  await wording('Side gate open')
  await stable()
  assert.equal(await reading.locator('img').count(), 0)
  await send('week notice_drop')
  await wording('Recycling day')
  await page.unroute('**/assets/art/*', fail)
  await id('back').tap()
  await home()
  assert.equal(await src(notice), current)
  await id('group-timers').tap()
  // The sheet shows the same whole picture, on the same carousel.
  const feature = id('countdown-active').locator('[aria-hidden=false]')
  const framed = async () => {
    await feature.locator('img').waitFor()
    await feature.locator('img').evaluate(img => img.decode())
  }
  await framed()
  assert.match(await feature.innerText(), /Day trip/i)
  await id('back').tap()
  await id('theme-open').tap()
  await id('theme-close').waitFor()
  const covered = count()
  await send('week art_revision')
  await stable()
  assert.equal(count(), covered)
  await id('theme-close').tap()
  await id('group-timers').tap()
  await framed()
  await send('week birthday')
  await feature.getByText('Birthday').waitFor()
  assert.equal(await feature.locator('img').count(), 0)
  assert.match(await feature.innerText(), /NOW/)
  await id('back').tap()
  await id('group-timers').locator('[aria-hidden=false]').getByText('Birthday').waitFor()
  assert.equal(await timer.count(), 0)
  await checkLatePosters(display)
  await checkYard(display)
  await checkCover(display)
  await checkCuratedSummary(display)
  assert.equal((await send('audit')).commands, 0)
  assert.deepEqual(faults, [])
  assert.ok(requests.every(r => r.startsWith(origin + '/') || r.startsWith('blob:' + origin + '/')))
}

// One poster of the next shelf does not exist and one is never sent. The shelf turns all the same,
// after a short wait, with the two titles in place of their posters.
async function checkLatePosters({ page, id, home, origin }) {
  const art = new Map()
  const note = value => {
    if (!value || typeof value !== 'object') return
    if (value.title && value.art) art.set(value.art, value.title)
    Object.values(value).forEach(note)
  }
  page.once('websocket', ws => ws.on('framereceived', ({ payload }) => note(JSON.parse(String(payload)))))
  const met = new Set()
  const answer = route => {
    const title = art.get(route.request().url().split('/').at(-1))
    met.add(title)
    if (title === 'Art feature number 1') return route.fulfill({ status: 404 })
    if (title !== 'Art feature number 2') return route.continue()
  }
  await page.route('**/assets/art/*', answer)
  await page.goto(origin + '/')
  await home()
  const start = Math.floor(Date.now() / 15_000) * 15_000
  await setPanelTime(page, start)
  const drawn = expected => page.waitForFunction(expected => {
    const tiles = [...document.querySelectorAll('[data-testid="movie-glance"] .tile')].slice(0, expected.length)
    return tiles.length === expected.length &&
      tiles.every((tile, at) => !!tile.querySelector('img.art')?.naturalWidth === expected[at] && tile.textContent.includes('Art feature number ' + (at + 1)))
  }, expected)
  await drawn([false, false, true, true])
  await id('movie-glance').getByRole('button', { name: 'Coming soon', exact: true }).tap()
  await glanceShows(page, 'Coming soon', 'The Jetty', ['Art feature'])
  const turned = now()
  await setPanelTime(page, start + 45_000)
  await glanceShows(page, 'In theaters', 'Art feature number 1', ['The Jetty'])
  assert.ok(now() - turned > 2500, 'the shelf waits for a poster that may still come')
  assert.ok(met.has('Art feature number 1') && met.has('Art feature number 2'))
  await drawn([false, false, true, true])
  await page.unroute('**/assets/art/*', answer)
  await setPanelTime(page, null)
}

// A room's speaker shows the cover of what it plays, on its tile and in its sheet, from one request.
async function checkCover({ page, id, home, origin, requests, bodies }) {
  const reads = () => requests.filter(url => url.startsWith(origin + '/assets/art/'))
  await id('nav-living-room').tap()
  const tile = page.locator('.device-tile').filter({ has: id('entry-jukebox') })
  const cover = tile.locator('img.art')
  await cover.waitFor()
  await cover.evaluate(img => img.decode())
  const src = await cover.getAttribute('src')
  assert.ok(src.startsWith('blob:' + origin + '/'))
  const [picture, symbol] = await cover.evaluate(img => [img, img.closest('.symbol')].map(el => {
    const { x, y, width, height } = el.getBoundingClientRect()
    return [x, y, width, height].map(Math.round)
  }))
  assert.deepEqual(picture, symbol, 'the cover fills the round sign of the tile')
  assert.match(await tile.innerText(), /Paper Sails · Test Artist/)
  await id('entry-jukebox').tap()
  const large = page.locator('.sleeve img.art')
  await large.waitFor()
  assert.equal(await large.getAttribute('src'), src)
  const box = await large.boundingBox()
  assert.ok(box.width === box.height && box.width >= 200, JSON.stringify(box))
  // By its own name: a picture of Home that was still under way may be asked for again as the room opens.
  const names = [...bodies.get('rooms/living-room').matchAll(/"art":"([^"]+)"/g)].map(([, name]) => name)
  assert.equal(names.length, 1)
  assert.equal(reads().filter(url => url.endsWith('/' + names[0])).length, 1, 'one picture, one request')
  await id('back').tap()
  await id('device-detail').waitFor({ state: 'hidden' })
  const known = reads()
  await page.locator('[data-testid="panel-room"]').getByRole('button', { name: 'Close room', exact: true }).tap()
  await home()
  assert.deepEqual(reads().slice(known.length).filter(url => known.includes(url)), [], "Home's pictures were kept")

  // The first pictures of Home are still under way as the room opens, as many as are fetched at once. The gateway then
  // refuses them. That holds up no cover, and Home, dimmed behind the room, asks for nothing.
  const waiting = []
  let opened = false
  const slow = route => opened ? route.continue() : void waiting.push(route)
  await page.route('**/assets/art/*', slow)
  await page.goto(origin + '/')
  await home()
  while (waiting.length < 4) await page.waitForTimeout(50)
  await id('nav-living-room').tap()
  await tile.waitFor()
  opened = true
  const before = reads().length
  await Promise.all(waiting.map(route => route.fulfill({ status: 503 })))
  await cover.waitFor()
  assert.deepEqual(reads().slice(before).map(url => url.split('/').at(-1)), names)
  await page.unroute('**/assets/art/*', slow)
  await page.locator('[data-testid="panel-room"]').getByRole('button', { name: 'Close room', exact: true }).tap()
  await home()
}

// Reuse the artwork session so the initial Home request budget is exercised first.
async function checkYard({ page, id, home, origin, send, requests, faults }) {
  const reads = () => requests.filter(url => url.startsWith(origin + '/assets/yard/'))
  assert.equal(reads().length, 0)
  await id('nav-front-yard').tap()
  const map = page.locator('img.yard-bg')
  const lamp = page.locator('[data-yard="5"]')
  await page.waitForFunction(() => document.querySelector('img.yard-bg')?.naturalWidth > 0)
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  assert.equal(await page.locator('[data-yard]').count(), 19)
  assert.equal(await lamp.getAttribute('data-state'), 'on')
  assert.equal(await page.locator('[data-yard="1"]').getAttribute('data-state'), 'unknown')
  assert.equal(await page.locator('[data-yard="6"]').getAttribute('data-state'), 'off')
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({width, height})
    assert.ok(await map.evaluate(img => {
      const box = img.getBoundingClientRect()
      const room = document.querySelector('.bank-window').getBoundingClientRect()
      // The picture fills its sheet in one direction, as the original map does.
      return (box.width > room.width * 0.97 || box.height > room.height * 0.97) &&
        box.y >= room.y - 1 && box.bottom <= room.bottom + 1 &&
        [...document.querySelectorAll('[data-yard]')].every(button => {
          const b = button.getBoundingClientRect()
          const x = b.left + b.width / 2
          const y = b.top + b.height / 2
          return b.width >= 48 && b.height >= 48 && button.contains(document.elementFromPoint(x, y)) &&
            b.left >= box.x - 1 && b.right <= box.right + 1 && b.top >= box.y - 1 && b.bottom <= box.bottom + 1
        })
    }), 'visible map and reachable controls at ' + width)
  }
  // Every state looks different, and an unlit flower keeps its own tint.
  const look = n => page.locator(`[data-yard="${n}"] .mark`).evaluate(mark => {
    const { color, borderStyle, backgroundImage } = getComputedStyle(mark)
    return [color, borderStyle, backgroundImage === 'none'].join()
  })
  assert.equal(await look(6), 'rgb(255, 217, 241),solid,true', 'an unlit calla is pale pink')
  assert.match(await look(1), /dashed,true$/, 'an unknown light is dashed')
  assert.match(await look(5), /none,false$/, 'a lit lamp is filled')
  // The map has the sheet to itself. One press brings the named list beside it, in the order of the map: whole names,
  // two tiles side by side, and little to scroll.
  const listed = id('entry-yard_5')
  const toggle = page.locator('.yard-list')
  const more = page.locator('.bank-window .more')
  for (const [width, height, scrolls] of [[1280, 720, true], [1920, 1080, false]]) {
    await page.setViewportSize({ width, height })
    assert.deepEqual([await listed.isVisible(), await more.count()], [false, 0])
    await toggle.tap()
    await listed.waitFor()
    if (scrolls) await more.waitFor()
    assert.equal(await toggle.getAttribute('aria-expanded'), 'true')
    const list = await id('room-scroll').evaluate(el => {
      const tiles = [...el.querySelectorAll('.device-tile')], boxes = tiles.map(tile => tile.getBoundingClientRect())
      const left = document.querySelector('img.yard-bg').getBoundingClientRect().right
      return {
        order: tiles.map(tile => Number(tile.querySelector('.tile-detail').dataset.testid.replace('entry-yard_', ''))),
        columns: new Set(boxes.map(box => Math.round(box.x))).size,
        reading: boxes.every((box, i) => !i || box.y > boxes[i - 1].y || (box.y === boxes[i - 1].y && box.x > boxes[i - 1].x)),
        beside: boxes.every(box => box.x >= left),
        cut: tiles.filter(tile => tile.scrollWidth > tile.clientWidth || tile.scrollHeight > tile.clientHeight).length,
        low: boxes.some(box => box.height < 48),
        scrolls: el.scrollHeight - el.clientHeight > 4,
      }
    })
    assert.deepEqual(list, {
      order: Array.from({ length: 19 }, (_, i) => i + 1), columns: 2, reading: true, beside: true, cut: 0, low: false, scrolls,
    }, 'the list of the yard at ' + width)
    assert.equal(await more.count(), scrolls ? 1 : 0)
    await toggle.tap()
    await listed.waitFor({ state: 'hidden' })
    await more.waitFor({ state: 'detached' })
  }
  await lamp.tap()
  await id('detail').getByText('Lamp Post', {exact:true}).first().waitFor()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await page.touchscreen.tap(52, 520)
  await id('detail').waitFor({state:'hidden'})
  assert.deepEqual(reads(), [origin + '/assets/yard/dusk'])
  await id('back').tap()
  await id('theme-open').tap()
  await page.emulateMedia({colorScheme:'light'})
  await id('mode-auto').tap()
  await id('theme-close').tap()
  await id('nav-front-yard').tap()
  await page.waitForFunction(() => {
    const img = document.querySelector('img.yard-bg')
    return img?.naturalWidth / img?.naturalHeight > 1.7
  })
  assert.equal(reads().at(-1), origin + '/assets/yard/day')
  // List and Hide list change the size of the map, and a light comes under the finger. The second tap of a double tap is
  // not for it. Here it would open the light's details, and on a display with controls switch it.
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  const turn = async (shown, ...spots) => {
    for (const spot of spots) await page.touchscreen.tap(...spot)
    await listed.waitFor({ state: shown ? 'visible' : 'hidden' })
    await page.waitForTimeout(400) // the time of a double tap is over, and details would be there
  }
  const place = async (across, down) => toggle.boundingBox().then(({ x, y, width, height }) => [x + width * across, y + height * down])
  for (const [width, height, shown, light] of [[1280, 720, true, '.device-tile'], [1280, 720, false, '[data-yard]'], [1920, 1080, false, '[data-yard]']]) {
    await page.setViewportSize({ width, height })
    if (await listed.isVisible() === shown) await turn(!shown, await place(.5, .5))
    const spot = await place(shown ? .5 : .75, shown ? .5 : .1)
    await turn(shown, spot)
    assert.ok(await page.evaluate(([spot, light]) => !!document.elementFromPoint(...spot).closest(light), [spot, light]), `a light comes up at ${width}`)
    await turn(!shown, await place(.5, .5))
    await turn(shown, spot, spot)
    assert.equal(await id('detail').count(), 0, `the second tap at ${width} is for the light under ${shown ? 'List' : 'Hide list'}`)
  }
  if (await listed.isVisible()) await turn(false, await place(.5, .5))
  await id('back').tap()
  await id('nav-diagnostics').tap()
  await id('panel-diagnostics').waitFor()
  await page.waitForFunction(async () => {
    const response = await fetch('./assets/yard/day', { headers: { 'X-Panel-Frame': '1' } })
    return response.status === 404
  }, null, {polling: 500, timeout: 3000})
  await id('nav-home').tap()
  await home()
  assert.equal(await map.count(), 0)
  await page.route('**/assets/yard/*', route => route.fulfill({status:404,body:''}))
  const refused = page.waitForResponse(r => r.url().endsWith('/assets/yard/day') && r.status() === 404)
  await id('nav-front-yard').tap()
  await refused
  // The markers hold their places for a moment, then the full-width list stands in.
  await lamp.waitFor()
  assert.equal(await listed.isVisible(), false)
  const row = listed
  await row.waitFor()
  assert.equal(await map.count(), 0)
  assert.equal(await lamp.isVisible(), false)
  assert.ok((await id('room-scroll').boundingBox()).width > (await id('panel-room').boundingBox()).width * 0.75)
  await row.tap()
  await id('detail').waitFor()
  await id('back').tap()
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await page.touchscreen.tap(52, 520)
  await home()
  assert.equal((await send('audit')).commands, 0)
  assert.deepEqual(faults, [])
}

async function checkCuratedSummary({ page, id, home }) {
  await id('nav-kitchen-dining').tap()
  const cards = page.locator('.cluster .device-tile .tile-detail')
  const initial = ['entry-z_light', 'entry-a_shade']
  const order = () => cards.evaluateAll(items => items.map(node => node.dataset.testid))
  const meter = id('room-status').locator('[data-glance="fact-meter"]')
  await meter.waitFor()
  assert.deepEqual(await order(), initial)
  assert.match(await cards.first().innerText(), /Kitchen Main Lights/)
  // A line-based scroll stop can cut through the value below the tile name.
  const viewport = page.viewportSize()
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    const grid = await id('room-scroll').evaluate(node => {
      const step = parseFloat(getComputedStyle(node).getPropertyValue('--snap-step'))
      const tile = node.querySelector('.device-tile')
      const style = getComputedStyle(tile)
      return { step, height: node.clientHeight, row: tile.offsetHeight + parseFloat(style.marginTop) + parseFloat(style.marginBottom) }
    })
    assert.equal(grid.height % grid.step, 0, 'the room scroll window must hold whole rows')
    assert.equal(grid.step, grid.row, 'scroll by one full tile including its margins')
    assert.equal(await page.locator('.cluster .power').count(), 0)
    await cards.first().tap()
    const device = id('device-detail')
    await device.waitFor()
    assert.equal(await device.getAttribute('data-kind'), 'light')
    assert.equal(await device.locator('input, button').count(), 0)
    assert.ok(await device.evaluate(node => node.scrollHeight <= node.clientHeight + 1))
    await id('back').tap()
    await device.waitFor({ state: 'hidden' })
  }
  await page.setViewportSize(viewport)
  await id('room-arrange').tap()
  await id('room-edit-summary-meter').tap()
  await id('room-edit-visibility-meter').tap()
  await id('room-edit-save').tap()
  await id('entry-meter').waitFor()
  assert.equal(await meter.count(), 0)
  await id('back').tap()
  await home()
  await id('nav-kitchen-dining').tap()
  await id('entry-meter').waitFor()
  assert.equal(await meter.count(), 0)
  await id('room-arrange').tap()
  await id('room-edit-reset').tap()
  await id('room-edit-save').tap()
  await meter.waitFor()
  assert.deepEqual(await order(), initial)
  await id('back').tap()
  await home()
}

async function checkViewerCalendar({ origin, page, id }, epoch) {
  const endpoint = origin + '/assets/calendar-view'
  const open = () => id('calendar-open').tap()
  const calls = []
  const record = request => {
    if (!['/assets/calendar-view', '/assets/card-actions'].includes(new URL(request.url()).pathname)) return
    calls.push({
      url: request.url(), method: request.method(), epoch: request.headers()['x-panel-epoch'],
      payload: request.postDataJSON(),
    })
  }
  const read = { url: endpoint, method: 'POST', epoch: String(epoch), payload: { name: 'calendar', body: { op: 'read' } } }
  const month = route => route.fulfill({ json: calendarPage({
    ...(route.request().postDataJSON().body.view === 'week'
      ? { view: 'week', start: '2028-02-27', end: '2028-03-05', label: 'Feb 27 – Mar 4, 2028', hours: hours(8, 21) }
      : { start: '2028-02-01', end: '2028-03-01' }),
    calendars: [{
      source: 'family', label: 'Family', available: true, create: false, revision: null,
      events: [{
        title: 'Practice', start: '2028-02-29T17:30:00-05:00', end: '2028-02-29T18:30:00-05:00',
        day: 'Tue, Feb 29, 2028', when: '5:30 PM – 6:30 PM', time: '5:30pm', place: ['73.08% 0% 19.23% 0%', 0.077], rank: 1,
        recurring: false, location: '', notes: '', edit: false, remove: false, revision: null,
      }],
    }],
  }) })
  page.on('request', record)
  await page.route(endpoint, month)
  try {
    await open()
    const browser = id('calendar-browser')
    const leapDay = id('calendar-day-2028-02-29')
    // One event in the cell, its time and title whole.
    await leapDay.getByText('5:30pm Practice', { exact: true }).waitFor()
    assert.deepEqual(await leapDay.locator('.entry').evaluateAll(entries => entries.map(el => {
      const cell = el.parentElement.getBoundingClientRect(), rect = el.getBoundingClientRect()
      return rect.top >= cell.top && rect.bottom <= cell.bottom && rect.left >= cell.left && rect.right <= cell.right &&
        el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1
    })), [true])
    const writes = browser.getByRole('button', { name: /Add|Edit|Delete/ })
    assert.equal(await writes.count(), 0)
    assert.equal(await browser.locator('[data-testid^="calendar-day-"]').count(), 29)
    assert.match(await leapDay.innerText(), /5:30pm/)
    assert.deepEqual(calls, [read])
    await leapDay.tap()
    await id('calendar-list').getByRole('heading', { name: 'Practice' }).waitFor()
    assert.equal(await id('calendar-list').getByRole('button').count(), 0)
    assert.equal(await writes.count(), 0)
    assert.equal(await id('calendar-editor').count(), 0)
    await browser.getByRole('button', { name: 'Back to month' }).tap()
    assert.deepEqual(calls, [read], 'the details of a day use what is there')
    // The week by the hour. A viewer has nothing to add, so an event and an empty hour both open the day.
    await id('calendar-week').tap()
    await browser.getByRole('heading', { name: 'Feb 27 – Mar 4, 2028' }).waitFor()
    assert.equal(await browser.locator('[data-testid^="calendar-day-"]').count(), 7)
    assert.equal(calls.pop().payload.body.view, 'week')
    for (const target of ['5:30pm Practice', 'Tue, Feb 29, 2028, open']) {
      await browser.getByRole('button', { name: target, exact: true }).tap()
      await id('calendar-list').getByRole('heading', { name: 'Practice' }).waitFor()
      assert.equal(await writes.count() + await id('calendar-editor').count(), 0)
      await browser.getByRole('button', { name: 'Back to week' }).tap()
    }
    await id('back').tap()
    assert.deepEqual(calls, [read])
    // A row on Home opens its own day, and asks for the month that has it.
    const row = id('group-calendar').locator('[data-day]').filter({ hasText: 'Late evening' })
    const day = await row.getAttribute('data-day')
    await row.tap()
    await id('calendar-list').waitFor()
    assert.equal(calls.length, 2)
    assert.deepEqual(calls.pop().payload.body, { op: 'read', at: day }, 'the month of the tapped day')
    await id('back').tap()
  } finally {
    await page.unroute(endpoint, month)
  }
  // This fixture serves the week feed without a monthly calendar handler.
  await open()
  const stood = id('calendar-browser')
  await stood.getByText('Month unavailable. Showing this week.', { exact: true }).waitFor()
  assert.equal(await stood.locator('[data-testid^="calendar-day-"]').count(), 7)
  const events = stood.locator('.entry')
  assert.equal(await events.filter({ hasText: 'Night walk' }).count(), 1)
  assert.equal(await events.filter({ hasText: 'Later in week' }).count(), 2)
  assert.ok(await id('calendar-month').isDisabled())
  // The same days as a list have the weather of each and the times in full.
  await id('calendar-list').tap()
  const forecast = await stood.locator('.list .listed > .muted').allTextContents()
  assert.equal(forecast.filter(line => /fog|snowy/i.test(line)).length, await stood.locator('.list > section').count())
  assert.match(forecast[0], /fog/i)
  await stood.getByText('9:30 PM – 10:30 PM', { exact: true }).waitFor()
  assert.equal(await stood.getByRole('heading', { name: 'Later in week' }).count(), 2)
  await id('back').tap()
  page.off('request', record)
  assert.deepEqual(calls, [read, read], 'each opening issues one viewer read and no card action')
}

async function checkWeek(display) {
  const { origin, page, cdp, home, id, send, faults, requests } = display
  let photoReading, lunchReport, rotationReport, homeEpoch
  page.on('websocket', (ws) => {
    ws.on('framereceived', ({ payload }) => {
      const message = JSON.parse(String(payload))
      if (message.type === 'snapshot' && message.viewId === 'home' && message.available) homeEpoch = message.epoch
      const model = message.type === 'snapshot' ? message.model : message.changes
      if (model?.frame) photoReading = model.frame
      if (model?.menu) lunchReport = model.menu
      if (model?.rotation) rotationReport = model.rotation
    })
  })
  await checkBoard(display)
  const calendar = id('group-calendar')
  // The fixture's six events: one tomorrow, four the day after, one two days later. The card starts a
  // day while fewer than four events are listed, draws whole rows only and counts every event it leaves out.
  const nyToday = Date.parse(new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' }).format())
  const [tomorrow, dayAfter] = [1, 2].map(days => new Date(nyToday + days * 864e5).toISOString().slice(0, 10))
  const allDay = ['School orchestra rehearsal in the main hall', 'Third']
  // Where the whole range would crowd the titles, the start stands alone. At 720p the last row has no room.
  for (const [width, height, late, walk] of [
    [1728, 1072, '8:30 – 9:30 PM', '9:30 – 10:30 PM'], [1440, 900, '8:30 PM', '9:30 PM'],
    [1280, 720, '8:30 PM', undefined], [1920, 1080, '8:30 – 9:30 PM', '9:30 – 10:30 PM'],
  ]) {
    await page.setViewportSize({width, height})
    const homeCards = page.locator('.home .group')
    assert.equal(await homeCards.count(), 15)
    assert.deepEqual(await homeCards.evaluateAll(cards => cards
      .filter(el => el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1)
      .map(el => el.dataset.slot)), [], 'clipped cards at ' + width)
    assert.ok((await calendar.boundingBox()).width > width * 0.22)
    // Check individual title and time lines, including a wrapped title at 720p.
    await calendar.getByText('Late evening', { exact: true }).waitFor()
    const week = await id('calendar-preview').evaluate(async list => {
      // The card fits its rows in the frame after a resize.
      for (let frame = 0; frame < 2; frame++) await new Promise(requestAnimationFrame)
      const seen = el => el.checkVisibility({ visibilityProperty: true })
      const bounds = list.getBoundingClientRect()
      const whole = el => {
        const rect = el.getBoundingClientRect()
        return rect.top >= bounds.top - 1 && rect.bottom <= bounds.bottom + 1 &&
          rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1 &&
          el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1
      }
      const parts = el => [el, ...el.querySelectorAll('span')]
      const rows = [...list.querySelectorAll('.cal-row')]
      const drawn = rows.filter(seen)
      return {
        days: [...list.querySelectorAll('[data-day]')].map(day => [day.dataset.day, parts(day).some(seen),
          [...day.querySelectorAll('.cal-row')].filter(seen).map(row => row.innerText.split('\n'))]),
        cut: drawn.filter(row => !parts(row).filter(seen).every(whole)).map(row => row.innerText),
        overlaps: drawn.filter((row, n) => n && row.getBoundingClientRect().top < drawn[n - 1].getBoundingClientRect().bottom)
          .map(row => row.innerText),
        remains: rows.filter(row => !seen(row) && parts(row).some(seen)).map(row => row.textContent),
        misread: rows.filter(row => (row.getAttribute('aria-hidden') === 'true') === seen(row)).map(row => row.textContent),
      }
    })
    // Two events of one day that both last all day have no order of their own.
    week.days[1]?.[2].splice(0, 2, ...week.days[1][2].slice(0, 2).sort())
    assert.deepEqual(week, {
      days: [
        [tomorrow, true, [['Early', 'All day']]],
        [dayAfter, true, [...allDay.map(title => [title, 'All day']), ['Late evening', late], ...(walk ? [['Night walk', walk]] : [])]],
      ],
      cut: [], overlaps: [], remains: [], misread: [],
    }, 'whole calendar events at ' + width)
    assert.equal(await id('calendar-open').innerText(), walk ? '1 more this week' : '2 more this week')
    // UniFi Connect Home, measured on screen independent of DOM order.
    const box = await homeCards.evaluateAll(cards => Object.fromEntries(cards.map(card =>
      [card.dataset.slot.slice('home.'.length), card.getBoundingClientRect().toJSON()])))
    const columns = [
      ['weather', 'music', 'notifications'],
      ['garage', 'locks', 'climate', 'timers', 'lunch', 'schedule'],
      ['board', 'calendar', 'movies'],
      ['photos', 'health'],
    ]
    let edge = 0
    for (const column of columns) {
      const top = box[column[0]]
      assert.ok(top.left > edge && top.top === box.weather.top, column[0])
      edge = top.right
      let bottom = 0
      for (const tile of column) {
        assert.ok(box[tile].left === top.left && box[tile].top > bottom, tile)
        bottom = box[tile].bottom
      }
      assert.ok(Math.abs(bottom - box.notifications.bottom) <= 1, column.at(-1))
    }
    assert.ok(box.locks.right < box.cameras.left && box.locks.top === box.cameras.top)
    assert.equal(box.cameras.right, box.garage.right)
    assert.ok(box.notifications.height > height * 0.28 && box.notifications.height < height * 0.38)
    assert.ok(box.music.height < box.notifications.height && box.health.height < box.photos.height)
    const rooms = await id('rail').locator('a').evaluateAll(links => links.map(link => link.getBoundingClientRect().toJSON()))
    assert.equal(rooms.length, 12)
    assert.ok(rooms.every(room => room.top > box.health.bottom && room.bottom <= height && room.left >= 0 && room.right <= width))
  }
  assert.equal(await calendar.getByText('Later in week').count(), 0, 'the event it leaves out is counted, not drawn')
  await id('forecast-days').waitFor()
  await checkViewerCalendar(display, homeEpoch)

  const detail = id('detail')
  const text = async (needle, shown = true) => {
    await page.waitForFunction(([word, expected]) =>
      document.querySelector('[data-testid="detail"]')?.innerText.includes(word) === expected, [needle, shown])
  }
  const weather = id('group-weather')
  await id('forecast-days').waitFor()
  await id('forecast-days').getByText('Fog', { exact: true }).waitFor()
  const within = (card) => card.evaluate((el) =>
    el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1)
  assert.ok(await within(weather), 'default forecast must fit')
  await id('forecast-days').locator('.rain').filter({ hasText: '43%' }).first().waitFor()
  await weather.tap()
  await id('weather-detail').waitFor()
  await text('43%')
  await id('history-outside').getByText(/^Low \d+° · High \d+°/).waitFor()
  assert.equal(await id('weather-detail').locator('[data-testid^="forecast-day-"]').count(), 7)
  await id('back').tap()
  await id('arrange').tap()
  await id('group-notifications').tap()
  await weather.tap()
  await arrangeMoved(page)
  await id('arrange').tap()
  await id('forecast-days').waitFor()
  await id('forecast-days').getByText('Fog', { exact: true }).waitFor()
  assert.ok(await within(weather), 'compact forecast must fit')
  await id('arrange').tap()
  await resetHome(page)
  await id('arrange').tap()

  // H15: the frame's displayed filter may change even when playback does not.
  const photos = id('group-photos')
  const initialFilter = 'Sea & Sky'
  const renamedFilter = 'Road (B&W)'
  const photoShows = async (surface, playback, filter) => {
    await id(surface).waitFor()
    await page.waitForFunction(({ surface, playback, filters, filter }) => {
      const text = document.querySelector(`[data-testid="${surface}"]`)?.innerText
      return text?.includes(playback) && filters.every((name) => text.includes(name) === (name === filter))
    }, { surface, playback, filters: [initialFilter, renamedFilter], filter })
    assert.equal(photoReading?.state, playback.toLowerCase())
    assert.equal(photoReading?.photoFilter, filter)
    assert.equal(Object.hasOwn(photoReading, 'photoFilter'), filter !== undefined)
    assert.deepEqual(photoReading.attributes, {})
    assert.equal(await id(surface).locator('img, picture, video, audio, canvas').count(), 0)
  }
  await photoShows('group-photos', 'Playing', initialFilter)
  // The gateway draws each photo at the picture's exact size, so nothing on the display scales,
  // letterboxes or blurs one. No browser access to HA, filenames or an album.
  const photoCardBefore = await photos.boundingBox()
  const photoRequests = () => requests.filter((url) => url.includes('/assets/frame/'))
  const picture = (surface) => page.locator(`[data-testid="${surface}"] .deck-slide[aria-hidden="false"] img`)
  const currentFrame = async (surface) => {
    const revision = photoReading.photoRevision
    assert.match(revision, /^[a-f0-9]{24}$/)
    await page.waitForFunction(({ surface, revision }) => {
      const view = document.querySelector(`[data-testid="${surface}"] .deck-view`)
      const image = view?.querySelector('.deck-slide[aria-hidden="false"] img')
      return view?.dataset.key === revision && image?.complete && image.naturalWidth > 0
    }, { surface, revision })
    const fit = await picture(surface).evaluate(image => {
      const view = image.closest('.deck-view')
      return {
        source: image.getAttribute('src'), natural: [image.naturalWidth, image.naturalHeight],
        view: [view.clientWidth, view.clientHeight].map(side => Math.round(side * devicePixelRatio)),
        gap: Math.max(...['left', 'top', 'right', 'bottom'].map(side =>
          Math.abs(image.getBoundingClientRect()[side] - view.getBoundingClientRect()[side]))),
        filter: getComputedStyle(image).filter, slides: view.querySelectorAll('img').length,
      }
    })
    assert.match(fit.source, /^blob:/)
    assert.deepEqual(fit.natural, fit.view, 'the photo has the exact size of its picture')
    assert.ok(fit.gap < 1, 'the photo fills its picture to every edge')
    assert.equal(fit.filter, 'none')
    assert.equal(fit.slides, 1, 'a display that cannot turn photos never loads the others')
    assert.ok(photoRequests().some((url) => url.endsWith(`/assets/frame/${revision}-${fit.view.join('x')}`)))
    return fit.source
  }
  // The browser hears of a new photo a moment after the fixture publishes it.
  const publishPhoto = async (command) => {
    const before = photoReading?.photoRevision
    await send(command)
    for (const end = Date.now() + 5000; !photoReading?.photoRevision || photoReading.photoRevision === before;) {
      assert.ok(Date.now() < end, `${command} did not reach the browser`)
      await new Promise(resolve => setTimeout(resolve, 20))
    }
  }
  await publishPhoto('week portrait')
  const portraitOnCard = await currentFrame('group-photos')
  assert.deepEqual(await photos.boundingBox(), photoCardBefore, 'loading a photo preserves the Home card geometry')
  for (const name of ['Previous', 'Next', 'Pause', 'Play']) {
    assert.equal(await photos.getByRole('button', { name, exact: true }).count(), 0, 'a viewer only looks')
  }
  const firstRevision = photoReading.photoRevision
  await photos.getByTitle('Photo settings').tap()
  await id('detail').waitFor()
  await currentFrame('detail')
  const fetcher = id('detail-fetcher')
  await fetcher.getByText('Last fetch', {exact: true}).waitFor()
  await fetcher.getByText('Next fetch', {exact: true}).waitFor()
  await fetcher.getByText('12', {exact: true}).waitFor()
  assert.doesNotMatch(await fetcher.innerText(), /NeverShow/)
  assert.equal(photoRequests().length, 2, 'one for the card and one for the larger picture')
  // During a transient failure, keep the last good photo until the bounded retry.
  const oldFrame = await picture('detail').getAttribute('src')
  await page.route('**/assets/frame/*', route => route.fulfill({ status: 503 }), { times: 1 })
  const transient = page.waitForResponse(r => r.url().includes('/assets/frame/') && r.status() === 503)
  await send('week landscape')
  await transient
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  assert.equal(await picture('detail').getAttribute('src'), oldFrame)
  assert.notEqual(await currentFrame('detail'), oldFrame)
  assert.notEqual(photoReading.photoRevision, firstRevision)
  assert.equal(photoRequests().length, 4)
  assert.equal(await picture('group-photos').getAttribute('src'), portraitOnCard, 'the covered card rests')
  await id('back').tap()
  await currentFrame('group-photos')
  assert.equal(photoRequests().length, 5)
  await send('week no_photo')
  await photos.locator('img').waitFor({ state: 'detached' })
  assert.equal(photoReading.photoRevision, undefined)
  assert.ok(!requests.some((url) => url.includes('/local/')))
  // A photo that was here a moment ago is still here. A late name for it needs no request either.
  await publishPhoto('week portrait')
  const samePhoto = await currentFrame('group-photos')
  assert.equal(samePhoto, portraitOnCard)
  await send('week photo_rename')
  await photos.getByText(renamedFilter, { exact: true }).waitFor()
  assert.equal(await picture('group-photos').getAttribute('src'), samePhoto)
  assert.equal(photoRequests().length, 5)
  // A new photo that is slow to arrive never blanks the picture.
  let release
  const pending = new Promise(resolve => { release = resolve })
  await page.route('**/assets/frame/*', async route => { await pending; await route.continue() }, { times: 1 })
  const loading = page.waitForRequest(r => r.url().includes('/assets/frame/'))
  try {
    await send('week new_album')
    await loading
    assert.equal(await picture('group-photos').getAttribute('src'), samePhoto)
  } finally {
    release()
  }
  assert.notEqual(await currentFrame('group-photos'), samePhoto)
  assert.equal(photoRequests().length, 6)
  await photos.getByText(initialFilter, { exact: true }).waitFor()
  await send('week no_photo')
  await photos.locator('img').waitFor({ state: 'detached' })
  await photoShows('group-photos', 'Playing', initialFilter)
  await photos.tap()
  await photoShows('detail-frame', 'Playing', initialFilter)
  await send('week photo_rename')
  await photoShows('detail-frame', 'Playing', renamedFilter)
  await id('back').tap()
  await photoShows('group-photos', 'Playing', renamedFilter)
  await send('week photo_pause')
  await photoShows('group-photos', 'Paused', renamedFilter)
  await photos.tap()
  await photoShows('detail-frame', 'Paused', renamedFilter)
  await send('week photo_invalid')
  await photoShows('detail-frame', 'Paused')
  await send('week photo_rename')
  await photoShows('detail-frame', 'Paused', renamedFilter)
  await send('week photo_clear')
  await photoShows('detail-frame', 'Paused')
  await id('back').tap()
  await photoShows('group-photos', 'Paused')
  assert.ok(!requests.some((url) => url.includes('NeverShowPhoto')))
  assert.equal((await send('audit')).commands, 0)
  assert.deepEqual(faults, [])

  // H3: a viewer turns and holds its own Home card without changing the publisher.
  const notices = id('group-notifications')
  const noticeView = notices.getByTestId('carousel-view')
  const noticePress = (name) => notices.getByRole('button', { name, exact: true }).tap()
  const noticeShows = async (message, held) => {
    await notices.locator('[aria-hidden=false] [data-testid=notice-glance]')
      .filter({ hasText: new RegExp(`^\\s*${message}\\s*$`) }).waitFor()
    await notices.getByRole('button', { name: held ? 'Play' : 'Pause', exact: true }).waitFor()
    assert.equal(await notices.locator('[aria-hidden=false]').count(), 1)
    assert.doesNotMatch(await notices.innerText(), /NeverShow/)
    assert.equal(await id('notice-detail').count(), 0)
    assert.equal(await id('notice-clear').count(), 0, 'a viewer cannot dismiss')
  }
  // Chromium takes a quick swipe that nobody claims for a fling, and then the next tap, on any
  // button, for the finger that stops it: down and up arrive, and no click.
  await page.evaluate(() => addEventListener('touchmove', event => { window.swipeClaimed = event.defaultPrevented }))
  const swipeClaimed = async () => assert.equal(await page.evaluate(() => window.swipeClaimed), true, 'a swipe must not cost the next tap')
  const swipeNotice = async (from, to) => {
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    const rect = await notices.boundingBox()
    assert.ok(rect, 'Home notifications card must be visible')
    const point = fraction => ({ x: rect.x + rect.width * fraction, y: rect.y + rect.height / 2 })
    const move = (type, x) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: x ? [point(x)] : [] })
    await move('touchStart', from)
    await move('touchMove', (from + to) / 2)
    await move('touchMove', to)
    await move('touchEnd')
    await swipeClaimed()
  }
  await noticeShows('Recycling day', false)
  await noticeView.press('ArrowRight')
  await noticeShows('Pool reopening', true)
  await noticeView.press('ArrowLeft')
  await noticeShows('Recycling day', true)
  await noticePress('Play')
  await noticeShows('Recycling day', false)
  await swipeNotice(0.8, 0.2)
  await noticeShows('Pool reopening', true)
  // A held notice stays through the publisher's own turn. Play goes to the one on display.
  await send('week notice_rotate_paused')
  await noticeShows('Pool reopening', true)
  await noticePress('Play')
  await noticeShows('Delivery expected', false)
  await noticePress('Previous')
  await noticeShows('Pool reopening', true)
  await send('week notice_remove')
  await noticeShows('Delivery expected', false)
  await send('week notice_restore')
  await noticeShows('Recycling day', false)
  await noticePress('Next')
  await noticeShows('Pool reopening', true)
  await swipeNotice(0.2, 0.8)
  await noticeShows('Recycling day', true)

  await noticeView.tap()
  await id('notice-detail').waitFor()
  const noticeSlide = id('notice-detail').locator('[aria-hidden=false]')
  const readingTurn = name => id('notice-detail').getByRole('button', { name, exact: true }).tap()
  const readingIs = words => noticeSlide.getByTestId('notice-text').filter({ hasText: words }).waitFor()
  const following = () => id('notice-detail').locator('[data-view=live]').waitFor()
  await following()
  await readingIs('Recycling day')
  assert.equal((await send('audit')).commands, 0)
  assert.deepEqual(faults, [])

  await readingTurn('Next')
  await readingIs('Pool reopening')
  await noticeSlide.getByTestId('notice-inactive').waitFor()
  await readingTurn('Previous')
  await noticeSlide.getByTestId('notice-active').waitFor()
  await send('week rotate')
  await noticeSlide.getByTestId('notice-inactive').waitFor()
  await readingIs('Recycling day')
  await readingTurn('Next')
  await readingIs('Pool reopening')
  await page.keyboard.press('ArrowLeft')
  await readingIs('Recycling day')
  const stage = await id('notice-detail').getByTestId('carousel-view').boundingBox()
  const touch = (x) => ({ x: Math.round(stage.x + stage.width * x), y: Math.round(stage.y + stage.height / 2) })
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [touch(0.7)] })
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [touch(0.5)] })
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [touch(0.3)] })
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await swipeClaimed()
  await readingIs('Pool reopening')
  await id('notice-live').tap()
  await following()
  await readingIs('Delivery expected')
  await readingTurn('Previous')
  await readingIs('Pool reopening')
  await send('week remove')
  await id('notice-lost').waitFor()
  await following()
  await send('week return')
  await id('notice-position').filter({ hasText: '3 of 3' }).waitFor()
  await readingIs('Delivery expected')
  await id('notice-lost-ok').tap()
  await send('week clear')
  await text('Unavailable')
  await text('Delivery expected', false)
  await id('back').tap()
  const status = async (key, value) => {
    await page.locator(`[data-testid="detail-${key}"][data-status="${value}"]`).waitFor()
  }
  const homeMusic = id('music-glance')
  await homeMusic.getByText('Paper Sails').waitFor()
  await homeMusic.getByText('Test Artist').waitFor()
  const beforeMusic = page.viewportSize()
  await page.setViewportSize({ width: 1280, height: 720 })
  assert.ok(await homeMusic.locator('.words').evaluate(words => {
    const title = words.querySelector('.track')
    const original = title.textContent
    const line = title.getBoundingClientRect().height
    title.textContent = original.repeat(20)
    const whole = title.getBoundingClientRect().height >= 1.9 * line && words.scrollWidth <= words.clientWidth + 1 &&
      words.lastElementChild.getBoundingClientRect().bottom <= words.closest('.card').getBoundingClientRect().bottom
    title.textContent = original
    return whole
  }), 'a long track takes a second line and keeps its artist on the card')
  await page.setViewportSize(beforeMusic)
  await homeMusic.locator('.words').tap()
  await id('now-playing').waitFor()
  await text('Paper Sails')
  await text('Test Artist')
  await text('25%')
  await send('week next_track')
  await text('Silver Clouds')
  await text('Paper Sails', false)
  await text('0%')
  await send('week player_pause')
  await text('Paused')
  await text('Silver Clouds')
  await send('week player_idle')
  await text('Idle')
  await text('Silver Clouds', false)
  await text('Test Artist', false)
  await send('week player_unknown')
  await text('Unknown')
  await text('0%', false)
  await send('week player_lost')
  await text('Unavailable')
  await text('Unknown', false)
  await id('back').tap()
  await id('group-music').waitFor()

  await id('nav-kitchen-dining').tap()
  await checkRoomLines(display)
  await id('entry-room_player').tap()
  await id('now-playing').waitFor()
  await text('Kitchen speaker')
  await text('The Tide')
  await text('100%')
  assert.ok(await within(detail))
  await id('back').tap()
  await id('group-media-detail').tap()
  await id('detail-room_player').waitFor()
  assert.equal(await id('now-playing').count(), 0)
  await id('back').tap()
  await id('back').tap()
  await home()

  // A half-width slot has room for one title. Do not spend that line on the shelf name.
  await id('arrange').tap()
  await id('group-movies').tap()
  await id('group-cameras').tap()
  await arrangeMoved(page)
  await id('arrange').tap()
  await page.locator('[data-fit="half"] [data-testid="movie-glance"] .reading:not(.muted)').first().waitFor()
  await id('arrange').tap()
  await resetHome(page)
  await id('arrange').tap()

  // H14: the Home card rotates one published shelf every 15 s of the panel clock.
  const shelves = [
    ['In theaters', 'Paper Birds'],
    ['Movies on Plex', 'Blue Friday'],
    ['Shows on Plex', 'A small world'],
    ['Coming soon', 'The Jetty'],
  ]
  // Past the whole turn a shelf keeps after the last sheet closed. Which shelf that is depends on the visit so far.
  const startSlot = Math.floor((await page.evaluate(() => Date.now())) / 15_000) + 2
  await setPanelTime(page, startSlot * 15_000)
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  const standing = await id('movie-glance').locator('.tabs button[aria-pressed="true"]').getAttribute('aria-label')
  const from = shelves.findIndex(([label]) => label === standing)
  assert.ok(from >= 0)
  const shelfShows = async turns => {
    const [label, title] = shelves[(from + turns) % shelves.length]
    await glanceShows(page, label, title, shelves.map(([, other]) => other).filter((other) => other !== title))
  }
  // Start just before the next shelf, then let the real clock callback advance
  // the card without a second visibility event. A minute-only clock times out.
  await page.evaluate(start => {
    const offset = start + 14_000 - window.realDateNow()
    Date.now = () => window.realDateNow() + offset
    document.dispatchEvent(new Event('visibilitychange'))
  }, startSlot * 15_000)
  await shelfShows(1)
  for (let turns = 2; turns <= shelves.length + 1; turns++) {
    await setPanelTime(page, (startSlot + turns) * 15_000 + 7500)
    await shelfShows(turns)
  }
  assert.equal((await send('audit')).commands, 0)
  await setPanelTime(page, null)
  const library = id('group-movies').getByRole('button', { name: 'All movies and shows' })
  const category = id('movie-glance').getByRole('button', { name: 'Movies on Plex', exact: true })
  await category.tap()
  assert.equal(await category.getAttribute('aria-pressed'), 'true')
  await id('movie-glance').getByText('Blue Friday', { exact: true }).tap()
  await id('movie-title').getByRole('heading', { name: 'Blue Friday' }).waitFor()
  const checkMediaTitle = async () => {
    assert.equal(await id('detail').getAttribute('aria-label'), 'Media & Movies')
    assert.equal(await id('detail').locator('h1').textContent(), 'Media & Movies')
  }
  await checkMediaTitle()
  await id('back').tap()
  // Blank card padding uses the group opener, bypassing the title buttons.
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await id('group-movies').tap({ position: { x: 5, y: 32 } })
  await id('movie-detail').waitFor()
  await checkMediaTitle()
  await id('back').tap()
  await library.tap()
  await id('movie-detail').waitFor()
  assert.equal(await id('movie-row').count(), 4)
  for (const title of ['Paper Birds', 'Blue Friday', 'A small world', 'The Jetty']) await text(title)
  await send('week film_error')
  await text('Paper Birds', false)
  assert.equal(await id('movie-row').count(), 0)
  await send('week film_back')
  await text('Paper Birds')
  await send('week catalog')
  await text('Evening Tide')
  assert.equal(await id('movie-row').count(), 1)
  // OP1401: a film opens its details in place, and its own Back returns to it.
  const film = id('movie-shelf-in_theaters').locator('button.film')
  await film.tap()
  await id('movie-title').getByRole('heading', { name: 'Evening Tide' }).waitFor()
  assert.equal(await film.getAttribute('aria-pressed'), 'true')
  await id('movie-back').tap()
  await id('movie-title').waitFor({ state: 'detached' })
  assert.equal(await id('movie-detail').count(), 1)
  assert.equal((await send('audit')).commands, 0)
  await send('week catalog_full')
  await text('Test feature number 20')
  assert.equal(await id('movie-row').count(), 80)
  for (const slug of ['in_theaters', 'plex_movies', 'plex_shows', 'coming_soon']) {
    const shelf = id('movie-shelf-' + slug)
    const last = shelf.getByTestId('movie-row').last()
    assert.equal(await last.innerText(), 'Test feature number 20')
    await shelf.locator('.film').last().scrollIntoViewIfNeeded()
    assert.ok(await shelf.evaluate(el => {
      const bottom = el.querySelector('.tile:last-child .film').getBoundingClientRect().bottom
      return el.scrollTop > 0 && bottom <= el.getBoundingClientRect().bottom + 1
    }))
  }
  // H14: use the full connected feed to page within one category. Advance
  // the display clock only, never the transport or the test server clock.
  await id('back').tap()
  await home()
  const movies = id('group-movies')
  const preview = id('movie-glance')
  const first = (startSlot + 4) * 15_000 + 2_000
  await setPanelTime(page, first)
  await preview.getByRole('button', { name: 'In theaters', exact: true }).tap()
  // The row holds every title and scrolls. Only whole tiles inside it count as shown.
  const inRow = () => preview.locator('.titles').evaluate(row => {
    const frame = row.getBoundingClientRect()
    return [...row.querySelectorAll('.tile')].filter(tile => {
      const box = tile.getBoundingClientRect()
      return box.left >= frame.left - 2 && box.right <= frame.right + 2
    }).map(tile => Number(/Test feature number (\d+)/.exec(tile.textContent)[1]))
  })
  // A row still gliding can pass four whole tiles on its way, so it must also have stopped.
  const settled = async wanted => {
    const limit = Date.now() + 8000
    const left = () => preview.locator('.titles').evaluate(row => row.scrollLeft)
    let titles
    let still
    do {
      const before = await left()
      await page.waitForTimeout(100)
      titles = await inRow()
      still = before === await left()
    } while (!(still && wanted(titles)) && Date.now() < limit)
    assert.ok(still && wanted(titles), 'titles shown: ' + titles + (still ? '' : ', still moving'))
    return titles
  }
  const pageOf = async (number, label = 'In theaters') => {
    await glanceShows(page, label, 'Test feature number ' + number, [])
    await settled(titles => titles.join() === [number, number + 1, number + 2, number + 3].join())
    assert.ok(await within(movies))
    assert.equal(await id('movie-detail').count(), 0)
  }
  const swipe = async (from, to) => {
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    const rect = await preview.boundingBox()
    const point = fraction => ({ x: rect.x + rect.width * fraction, y: rect.y + rect.height / 2 })
    const move = (type, x) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: x ? [point(x)] : [] })
    await move('touchStart', from)
    await move('touchMove', (from + to) / 2)
    await move('touchMove', to)
    await move('touchEnd')
  }
  await pageOf(1)
  // A line of a caption is whole or absent, never cut through its letters.
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    assert.deepEqual(await preview.locator('.caption').evaluateAll(all => all.flatMap(caption => {
      const box = caption.getBoundingClientRect()
      return [...caption.children].filter(line => {
        const text = line.getBoundingClientRect()
        return text.height && text.left < box.right - 1 && text.bottom > box.bottom + 1
      }).map(line => line.textContent)
    })), [], 'whole caption lines at ' + width)
  }
  await pageOf(1)
  // The posters follow the finger and come to rest on whole tiles, as far on as it went.
  await swipe(0.8, 0.2)
  const moved = await settled(titles => titles.length === 4 && titles[0] > 1)
  assert.deepEqual(moved, moved.map((_, at) => moved[0] + at))
  await setPanelTime(page, first + 20_000)
  await page.waitForTimeout(300)
  assert.deepEqual(await inRow(), moved)
  assert.ok(await movies.getByRole('button', { name: 'Previous titles' }).isEnabled(), 'the way back stays while the clock runs')
  // The first swipe has no pace of its own and may run up to the end of the row, so the way back takes as many
  // swipes as it needs. Each of them must move the row.
  for (let at = moved[0], swipes = 0; at > 1; swipes++) {
    assert.ok(swipes < 8, 'eight swipes back reach the first title, now at ' + at)
    await swipe(0.2, 0.8)
    const [now] = await settled(titles => titles.length === 4 && titles[0] < at)
    at = now
  }
  await pageOf(1)
  // A finger on the arrows, at the smaller size and with the row gliding as it does on the wall.
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.setViewportSize({ width: 1280, height: 720 })
  const onward = movies.getByRole('button', { name: 'Next titles' })
  const backward = movies.getByRole('button', { name: 'Previous titles', includeHidden: true })
  await pageOf(1)
  assert.ok(await backward.isDisabled())
  await onward.tap()
  await pageOf(5)
  assert.ok(await backward.isEnabled())
  await onward.tap()
  await pageOf(9)
  await backward.tap()
  await pageOf(5)
  await backward.tap()
  await pageOf(1)
  await movies.press('ArrowRight')
  await pageOf(5)
  await movies.press('ArrowLeft')
  await pageOf(1)
  await onward.tap()
  await pageOf(5)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1920, height: 1080 })
  // The last touch was in the second fifteen seconds. The shelf stays where it was left for two whole turns of
  // the clock after that, and the next shelf starts at its first title.
  await setPanelTime(page, first + 57_999)
  await pageOf(5)
  await setPanelTime(page, first + 58_000)
  await pageOf(1, 'Movies on Plex')
  await setPanelTime(page, first + 75_000)
  await pageOf(1, 'Shows on Plex')
  await library.tap()
  await id('movie-detail').waitFor()
  assert.equal(await id('movie-row').count(), 80)
  await setPanelTime(page, null)
  assert.equal((await send('audit')).commands, 0)
  await send('week catalog_empty')
  await id('movie-shelf-coming_soon').getByText('Nothing listed').waitFor()
  await id('movie-shelf-in_theaters').getByText('Not reported').waitFor()
  assert.equal(await id('movie-row').count(), 0)
  await send('week catalog_removed')
  await id('movie-shelf-coming_soon').getByText('Not reported').waitFor()
  await id('back').tap()
  await id('group-movies').waitFor()
  assert.equal(await id('movie-glance').count(), 0)
  const doors = () => id('group-garage').locator('.cells > span').evaluateAll(items =>
    items.map(item => item.innerText.trim().replace(/\s+/g, ' ')))
  const namedDoors = state => ['Side Entrance Unknown', 'Main Workshop ' + state, 'Passenger Side Closed']
  assert.deepEqual(await doors(), namedDoors('Opening'))
  await id('group-garage').tap()
  await id('access-detail').waitFor()
  await status('left', 'moving')
  await status('right', 'closed')
  await status('ambiguous', 'unknown')
  assert.equal(await id('detail-ambiguous').locator('.big').innerText(), 'Unknown')
  await checkDoorTime(display)
  await id('back').tap()
  assert.deepEqual(await doors(), namedDoors('Offline'))

  const locks = id('group-locks')
  assert.match(await locks.innerText(), /1 jammed/i)
  assert.doesNotMatch(await locks.innerText(), /all ok/i)
  await locks.tap()
  await status('lock_1', 'locked')
  await status('lock_2', 'unlocked')
  await status('lock_3', 'jammed')
  await status('lock_4', 'unavailable')
  await status('lock_5', 'unknown')
  assert.equal(await id('detail-lock_5').locator('.big').innerText(), 'Unknown')
  await send('week lock_lost')
  await status('lock_3', 'unavailable')
  await send('week lock_back')
  await status('lock_3', 'locked')
  await id('back').tap()

  // Compact Home climate: the auto range lists first with current and both targets,
  // its single-target sibling keeps its own reading, and a lost range shows no stale targets.
  const climate = id('group-climate')
  const range = id('entry-dual')
  const reading = async (key, current, target) => {
    await id('climate-current-' + key).getByText(current, { exact: true }).waitFor()
    await id('climate-target-' + key).filter({hasText: target}).waitFor()
  }
  const compact = () => reading('dual', '68.5', '62.5–78.5°')
  await compact()
  assert.equal(await climate.locator('[data-testid^="entry-"]').first().getAttribute('data-testid'), 'entry-dual')
  await reading('zone_1', '66', '70°')
  await id('arrange').tap()
  await climate.tap()
  await id('group-garage').tap()
  await arrangeMoved(page)
  await id('arrange').tap()
  assert.equal(await climate.locator('[data-testid^="entry-"]').count(), 2)
  assert.doesNotMatch(await climate.innerText(), /more/, 'a count of other readings explains nothing')
  // The cell hides what does not fit, so each temperature answers for its own width.
  for (const [width, height] of [[1280, 720], [1440, 900], [1728, 1072], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    for (const part of ['entry-dual', 'climate-current-dual', 'climate-target-dual', 'entry-zone_1', 'climate-current-zone_1', 'climate-target-zone_1']) {
      assert.ok(await id(part).evaluate(el => el.scrollWidth <= el.clientWidth + 1), part + ' is whole at ' + width)
    }
    // Half degrees in a range are the longest reading. It stands on one line all the same, inside its cell and clear of
    // the temperature. A cell grows with its text, so the row that holds the cells is the measure.
    assert.ok(await range.evaluate(cell => {
      const set = cell.querySelector('.set'), text = document.createRange()
      text.selectNodeContents(set)
      const [name, current, line, words, row] = [cell.children[0], cell.querySelector('.current'), set, text, cell.parentElement].map(el => el.getBoundingClientRect())
      return line.height < 2 * parseFloat(getComputedStyle(set).fontSize) && line.top >= name.bottom - 1 && line.bottom <= row.bottom + 1
        && words.left >= current.right + 1 && words.right <= cell.getBoundingClientRect().right
    }), 'the range fits on one line at ' + width)
  }
  await send('week no_current')
  await reading('dual', '—', '62.5–78.5°')
  await send('week restore_targets')
  await compact()
  await send('week no_high')
  await reading('dual', '68.5', '—')
  await send('week restore_targets')
  await compact()
  await id('arrange').tap()
  await climate.tap()
  await id('group-weather').tap()
  assert.ok(await climate.evaluate(el => el.scrollHeight <= el.clientHeight + 1))
  await id('arrange-reset').tap()
  await id('arrange').tap()
  await send('week range_lost')
  await id('climate-mode-dual').filter({hasText: 'Unavailable'}).waitFor()
  await reading('dual', '—', 'Offline')
  for (const stale of ['62.5', '78.5', '68.5']) assert.equal(await range.getByText(stale).count(), 0)
  await reading('zone_1', '66', '70°')
  await send('week range_back')
  await compact()
  assert.equal((await send('audit')).commands, 0)

  await climate.tap()
  await id('climate-detail').waitFor()
  for (const word of ['66°', '67°', '68.5°', '70°', 'Heating', '38%']) await text(word)
  await text('62.5°')
  await text('78.5°')
  await send('week zone_lost')
  await text('66°', false)
  await text('Unavailable')
  await text('67°')
  await send('week zone_unknown')
  await text('Unknown')
  await text('66°', false)
  await send('week zone_back')
  await text('66°')
  await text('Heating')
  await id('back').tap()
  assert.equal(await id('group-countdown').count(), 0)
  assert.equal(await page.locator('.scenes').count(), 1)
  const icons = page.locator('.frame svg path[data-icon]')
  assert.ok(await icons.evaluateAll(paths => paths.length >= 31 &&
    paths.every(path => path.hasAttribute('d') && path.getTotalLength() > 0)), 'Home icons have native SVG geometry')
  const countdown = id('group-timers')
  await countdown.tap()
  await id('countdown-detail').waitFor()
  await id('switch-time').tap()
  await id('timer-detail').waitFor()
  await id('switch-time').tap()
  assert.equal(await id('countdown-row').count(), 2)
  assert.match(await id('countdown-active').innerText(), /Day trip/i)
  const featured = id('countdown-active').locator('[aria-hidden=false]')
  await id('countdown-active').getByRole('button', { name: 'Next' }).tap()
  await featured.getByText('Birthday').waitFor()
  assert.equal(await id('countdown-active').getAttribute('data-view'), 'browse')
  await id('countdown-live').tap()
  await featured.getByText('Day trip').waitFor()
  assert.equal(await id('countdown-active').getAttribute('data-view'), 'live')
  await send('week birthday')
  await featured.getByText('Birthday').waitFor()
  assert.match(await featured.innerText(), /NOW/)
  await id('back').tap()
  const timers = id('group-timers')
  const quiet = timers.locator('[aria-hidden=false]')
  await quiet.getByText('Birthday').waitFor()
  assert.match(await quiet.innerText(), /NOW/)
  await quiet.tap()
  await id('countdown-detail').waitFor()
  assert.equal((await detail.getByRole('heading', { level: 1 }).innerText()).trim(), 'Countdown')
  assert.match(await featured.innerText(), /Birthday/i)
  await id('back').tap()
  await home()
  // The source can go idle with the last active item still in its attributes.
  await send('week countdown_idle')
  await id('timer-glance-idle').waitFor()
  assert.equal((await timers.locator('.head .title').innerText()).trim(), 'Timers')
  assert.equal(await quiet.count(), 0)
  await timers.tap()
  await id('timer-detail').waitFor()
  assert.equal(await id('timer-countdown').count(), 0)
  await id('back').tap()
  await send('week birthday')
  await quiet.waitFor()
  for (const [command, status] of [['pause', 'paused'], ['run', 'active'], ['ring', 'ringing']]) {
    await send('week ' + command)
    await timers.locator('[data-status="' + status + '"]').waitFor()
    assert.ok(await within(timers), 'three active rows fit the fixed slot')
  }
  assert.equal(await timers.locator('[data-status]').count(), 3)
  // A ring takes the attention, not another timer's place.
  assert.deepEqual(await timers.locator('[data-status]').evaluateAll(rows => rows.map(row => row.dataset.timer)), ['1', '2', '3'])
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  assert.equal(await page.locator('.scenes').count(), 0)
  await timers.tap()
  await id('timer-detail').waitFor()
  for (const word of ['Tea', 'Ringing', 'Pasta', 'Bread']) await text(word)
  await id('back').tap()
  const lunch = id('group-lunch')
  // A short menu still opens from its body. An overflowing one leaves the swipe to the browser.
  await lunch.getByText(/\bSoup \d\b/).first().tap()
  await id('school-detail').waitFor()
  await id('back').tap()
  await home()
  await send('week lunch_long')
  const menu = lunch.getByTestId('lunch-scroll')
  await menu.getByText(/\bYogurt cup \d\b/).waitFor()
  await lunch.getByText(/\bStale\b/i).first().waitFor()

  // The gateway chooses the preview date when it projects the rows, including weekend cutoffs.
  const date = lunchReport?.state?.match(/\d{4}-\d{2}-\d{2}/)?.[0]
  assert.ok(date, 'the publisher reported a date for the Home preview')
  const current = lunchReport.schoolDays.filter(row => row.date === date)
  assert.equal(current.length, 2)
  assert.ok(current.every(row => row.status === 'stale'))
  // The card's heading names the day the menu is for.
  assert.match(await lunch.getByTestId('lunch-date').innerText(), new RegExp('^(?:Today|Tomorrow|Next) · ' + new Intl.DateTimeFormat('en-US', {
    timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric',
  }).format(new Date(date + 'T12:00:00Z')) + '$'))
  assert.deepEqual(await menu.locator('.lunch-school').allTextContents(), current.map(row => row.title))
  assert.deepEqual(lunchReport.schoolCard.rows.map(row => row.title), current.map(row => row.title))
  const sections = menu.getByTestId('lunch-school-section')
  const ports = menu.getByTestId('lunch-menu-scroll')
  assert.equal(await sections.count(), 2)
  assert.equal(await ports.count(), 2)
  // The whole published menus. The day's summary text stops at 512 characters, the card does not.
  const choices = current.map(({ title }) => lunchReport.lunchMenus.schools
    .find(school => school.title === title).days.find(day => day.date === date).options)
  assert.deepEqual(choices.map(list => list.length), [18, 18])
  for (let school = 0; school < current.length; school++) {
    // Preserve each complete choice in source order, allowing separately rendered option numbers.
    const rendered = await sections.nth(school).locator('.lunch-menu').innerText()
    let after = 0
    for (const choice of choices[school]) {
      const found = rendered.indexOf(choice, after)
      assert.ok(found >= after, 'complete published choice for ' + current[school].title + ': ' + choice)
      after = found + choice.length
    }
  }
  const items = /\b(?:Soup|Salad|Fruit bowl|Yogurt cup) \d\b/g
  const shown = (await menu.innerText()).match(items) ?? []
  assert.equal(shown.length, 4)
  assert.deepEqual([...shown].sort(), choices.flat().filter(choice => choice.match(items)).sort())
  // Both school names and some food remain in view together. The containing
  // board stays fixed; only the two independent menu regions can scroll.
  for (const [width, height] of [[1280, 720], [1440, 900], [1728, 1072], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    const preview = await menu.evaluate(async el => {
      await document.fonts.ready
      for (const port of el.querySelectorAll('[data-testid="lunch-menu-scroll"]')) port.scrollTop = 0
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      const clip = el.getBoundingClientRect()
      const card = el.closest('button').getBoundingClientRect()
      const inside = (rect, bounds) => rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1 &&
        rect.top >= bounds.top - 1 && rect.bottom <= bounds.bottom + 1
      const words = selector => {
        const range = document.createRange()
        range.selectNodeContents(el.closest('button').querySelector(selector))
        return [...range.getClientRects()]
      }
      return {
        // With the warning beside them the name keeps one line, and the day is whole.
        name: words('.head > .title').length,
        day: words('[data-testid="lunch-date"]').every(line => inside(line, card) && line.bottom <= clip.top + 1),
        fixed: el.scrollHeight <= el.clientHeight + 1 && inside(clip, card),
        schools: Array.from(el.querySelectorAll('[data-testid="lunch-school-section"]'), section => {
          const school = section.querySelector('.lunch-school')
          const port = section.querySelector('[data-testid="lunch-menu-scroll"]')
          const view = port.getBoundingClientRect()
          const walker = document.createTreeWalker(port, NodeFilter.SHOW_TEXT)
          const range = document.createRange()
          let food = 0, partial = 0
          while (walker.nextNode()) {
            if (!walker.currentNode.textContent.trim()) continue
            range.selectNodeContents(walker.currentNode)
            for (const line of range.getClientRects()) {
              if (!line.width || line.bottom <= view.top + 1 || line.top >= view.bottom - 1) continue
              if (!inside(line, view)) partial++
              else food++
            }
          }
          return {
            heading: inside(school.getBoundingClientRect(), clip),
            viewport: view.height > 0 && inside(view, clip),
            food: food > 0,
            partial,
            mask: getComputedStyle(port).maskImage,
            horizontal: port.scrollWidth - port.clientWidth,
          }
        }),
      }
    })
    assert.ok(preview.fixed, 'lunch board fits its fixed card at ' + width)
    assert.equal(preview.name, 1, 'the name of the card stays on one line at ' + width)
    assert.ok(preview.day, 'the day of the menu is whole at ' + width)
    assert.equal(preview.schools.length, 2)
    for (const school of preview.schools) {
      assert.ok(school.heading && school.viewport && school.food, 'both school meals are simultaneously visible at ' + width)
      assert.equal(school.partial, 0, 'no partial menu line at ' + width)
      assert.equal(school.mask, 'none')
      assert.ok(school.horizontal <= 1, 'menu wraps within its school section at ' + width)
    }
    for (let school = 0; school < current.length; school++) {
      await checkRestingLines(ports.nth(school), width, current[school].title + ' lunch')
      await checkRestingLines(ports.nth(school), width, current[school].title + ' lunch', true)
    }
  }

  for (let school = 0; school < current.length; school++) {
    const port = ports.nth(school)
    const sibling = ports.nth(1 - school)
    await port.evaluate(el => { el.scrollTop = 0 })
    await page.waitForFunction(index => document.querySelectorAll('[data-testid="lunch-menu-scroll"]')[index]?.scrollTop === 0, school)
    const siblingTop = await sibling.evaluate(el => el.scrollTop)
    const bounds = await port.boundingBox()
    const overflow = await port.evaluate(el => el.scrollHeight - el.clientHeight)
    assert.ok(bounds && overflow > 1, 'each long school menu must overflow its own section')
    const point = fraction => ({ x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height * fraction })
    const drag = (type, fraction) => cdp.send('Input.dispatchTouchEvent', {
      type, touchPoints: fraction === undefined ? [] : [point(fraction)],
    })
    const maxSwipes = Math.ceil(overflow / (bounds.height * 0.4)) + 2
    for (let i = 0; i < maxSwipes; i++) {
      const top = await port.evaluate(el => el.scrollTop)
      if (top >= overflow - 1) break
      await drag('touchStart', 0.84)
      await drag('touchMove', 0.62)
      await drag('touchMove', 0.21)
      // Stop any fling before the next gesture or heading tap.
      await delay(160)
      await drag('touchMove', 0.2)
      await drag('touchEnd')
      assert.equal(await detail.count(), 0)
      await page.waitForFunction(({ index, previous }) =>
        document.querySelectorAll('[data-testid="lunch-menu-scroll"]')[index]?.scrollTop > previous, { index: school, previous: top })
    }
    assert.ok(await port.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop <= 1), 'finger scroll reaches the end of ' + current[school].title)
    assert.equal(await sibling.evaluate(el => el.scrollTop), siblingTop, 'scrolling one school preserves the other menu')
    const lastItem = choices[school].at(-1)
    assert.match(lastItem, /^(?:Fruit bowl|Yogurt cup)/)
    assert.ok(await port.evaluate((el, item) => {
      const clip = el.getBoundingClientRect()
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT)
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const start = node.textContent.indexOf(item)
        if (start < 0) continue
        const range = document.createRange()
        range.setStart(node, start)
        range.setEnd(node, start + item.length)
        const lines = Array.from(range.getClientRects())
        return lines.length > 0 && lines.every(line => line.top >= clip.top - 1 && line.bottom <= clip.bottom + 1)
      }
      return false
    }, lastItem), 'the finger scroll reveals the complete last item for ' + current[school].title)
    assert.equal(await sections.nth(school).getAttribute('data-more'), null, 'the more-menu hint clears at the end')
    assert.equal(await menu.evaluate(el => el.scrollTop), 0, 'the board itself never scrolls between schools')
  }
  await home()
  await lunch.locator('.head').tap()
  await id('school-detail').waitFor()
  const later = lunchReport.schoolDays.find(row => row.text.startsWith('Soup 6,'))
  assert.ok(later, 'the later menu remains available in detail')
  // The week opens first. The later date is in that school's month view, which may be the next month.
  await id('lunch-week-menu').waitFor()
  // A school nobody selected has its own tab. The week, Home and a hidden one say nothing of it.
  assert.doesNotMatch(await id('lunch-week-menu').innerText() + JSON.stringify(lunchReport.schoolCard), /Dumplings|Unselected/)
  assert.doesNotMatch(JSON.stringify(lunchReport), /NeverShow/)
  await id('lunch-tabs-menu').getByRole('button', { name: 'Unselected', exact: true }).tap()
  await id('school-rows-menu').getByText(/\bDumplings \d\b/).waitFor()
  await id('lunch-tabs-menu').getByRole('button', { name: later.title, exact: true }).tap()
  const shownMonth = await id('lunch-month-menu').getAttribute('data-month')
  if (shownMonth !== later.date.slice(0, 7)) await id('lunch-next-menu').tap()
  await id(`school-day-menu-${later.date}`).tap()
  await text('Soup 6')
  await text('Stale')
  await send('week ok')
  await text('Stale', false)
  await send('week hide')
  await text('Soup', false)
  await id('back').tap()

  const schedule = id('group-schedule')
  const scheduleGlance = schedule.getByTestId('schedule-glance')
  const rows = scheduleGlance.getByTestId('schedule-row')
  // The card has one row for today and one for the next school day, in that order.
  const scheduleRow = date => rows.nth(scheduleDates.indexOf(date))
  const monthDay = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' })
  const dateNames = () => rotationReport?.schoolCard?.rows.map(row => row.title)
  // Republish just before checking Home. The rest of the week test may have crossed New York midnight.
  let { scheduleDates } = await send('week schedule_current')
  const nyDate = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', dateStyle: 'short' })
  const stillCurrent = () => nyDate.format(Date.now()) === nyDate.format(new Date(`${scheduleDates[0]}T12:00:00Z`))
  try {
    await scheduleRow(scheduleDates[0]).waitFor()
  } catch (error) {
    if (stillCurrent()) throw error
  }
  if (!stillCurrent()) {
    ({ scheduleDates } = await send('week schedule_current'))
    await scheduleRow(scheduleDates[0]).waitFor()
  }
  const [today, next] = scheduleDates
  await setPanelTime(page, Date.parse(`${today}T12:00:00Z`))
  const expectedSchedule = [
    { date: today, day: 1, note: 'Early release', icons: ['flask', 'earth', 'run', 'music', 'laptop', 'cog', 'trumpet', 'library', 'violin'] },
    { date: next, day: 2, note: '', icons: ['palette'] },
  ]
  assert.deepEqual(rotationReport?.scheduleGlance, expectedSchedule)
  assert.equal(await rows.count(), 2)
  assert.equal(rotationReport.schoolCard.today, today)
  assert.deepEqual(dateNames(), [today, next].map(date => monthDay.format(new Date(date))))
  assert.match(await scheduleRow(today).innerText(), /\bToday\b/i)
  // The next school day here is the day after, which the original card calls Tomorrow too.
  assert.match(await scheduleRow(next).innerText(), new RegExp(`^Tomorrow\\s+${monthDay.format(new Date(next))}\\b`))
  for (const { date, day, icons, note } of expectedSchedule) {
    const row = scheduleRow(date)
    assert.deepEqual(await row.locator('.rotation-day > span').allTextContents(), ['Day', String(day)])
    await row.locator(`[data-icon="${icons[0]}"]`).waitFor()
    assert.deepEqual(await row.locator('[data-icon]').evaluateAll(elements => elements.map(el => el.dataset.icon)),
      note ? [...icons, 'clock-alert'] : icons)
  }
  const dense = scheduleRow(today)
  assert.equal(await dense.getByTestId('schedule-note').textContent(), 'Early release',
    'an early release is marked beside the classes, with its words for assistive technology')
  assert.ok(await dense.locator('.rotation-icons').evaluate(el => {
    const clip = el.getBoundingClientRect()
    const icons = [...el.querySelectorAll('svg')].map(icon => icon.getBoundingClientRect())
    return icons.length === 10 && el.scrollWidth <= el.clientWidth + 1 && icons.every(icon =>
      icon.width >= 16 && icon.height >= 16 && icon.left >= clip.left - 1 && icon.right <= clip.right + 1 &&
      icon.top >= clip.top - 1 && icon.bottom <= clip.bottom + 1) &&
      Math.max(...icons.map(icon => icon.width)) - Math.min(...icons.map(icon => icon.width)) <= 1
  }), 'all nine classes and the note remain fully visible with equal sizes')
  await schedule.getByText(/^Partial$/i).waitFor()
  assert.ok(await within(schedule), 'the two schedule rows fit the fixed slot')
  assert.doesNotMatch(await schedule.innerText(), /NeverShow/)
  await rows.first().tap()
  await id('school-detail').waitFor()
  const schoolRows = id('school-rows-rotation')
  const matrix = id('school-matrix-rotation')
  await matrix.waitFor()
  assert.doesNotMatch(JSON.stringify(rotationReport), /NeverShow/)
  // Numbers, not the codes of the school's system. A period that Home leaves out has its row.
  assert.deepEqual(await matrix.getByRole('rowheader').allTextContents(), ['1', '2', '3', '4'])
  assert.doesNotMatch(JSON.stringify(rotationReport), /6B\d|ADV/)
  // This display may only look. See `schedule` in home-card-controls.cjs for one that may act.
  assert.doesNotMatch(JSON.stringify(rotationReport), /Alder|Sample West|"who"/)
  assert.doesNotMatch(JSON.stringify(rotationReport.schoolCard), /Lunch|Advisory|Alder/)
  assert.equal(await matrix.getByRole('columnheader').count(), 7)
  assert.match(await matrix.getByRole('columnheader').nth(1).innerText(), /Today/)
  assert.match(await matrix.getByRole('columnheader').nth(2).innerText(), /Tomorrow/)
  const said = scope => scope.locator('.subject').evaluateAll(items => items.map(el => [el.textContent.trim(), el.dataset.quiet ?? '']))
  // The teacher and the room in the cell, the full name once in the legend, and what is no lesson muted.
  assert.deepEqual(await said(matrix), [
    ['Advisory', 'true'], ['Science', ''], ['Art', ''], ['Science', ''], ['Music', ''], ['History', ''], ['Lunch', 'true'],
  ])
  assert.deepEqual(await said(id('school-legend-rotation')), [
    ['Science Science of made-up things', ''], ['Advisory', 'true'], ['History', ''], ['Art', ''], ['Music', ''], ['Lunch', 'true'],
  ])
  assert.match(await id('school-updated-rotation').innerText(), /^6-day rotation · Updated \w{3} \d{1,2}, 5:00 AM · Calendar ✓ · PowerSchool ✗$/)
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    assert.ok(await within(matrix), 'rotation fits the sheet at ' + width)
    assert.ok(await id('school-detail').evaluate(el => el.scrollWidth <= el.clientWidth + 1))
  }
  await id(`school-day-rotation-${today}`).tap()
  await schoolRows.waitFor()
  await schoolRows.getByText('Early release', { exact: true }).waitFor()
  const lines = (await schoolRows.getByRole('listitem').allInnerTexts()).map(line => line.split(/\s+/).join(' ').trim())
  assert.equal(lines.length, 10)
  assert.deepEqual([lines[0], lines[1], lines.at(-1)], ['2 Science 8:15–9:05 AM', 'Lunch', 'Science'])
  assert.doesNotMatch(await schoolRows.innerText(), /History|NeverShow/)
  await id(`school-day-rotation-${next}`).tap()
  await schoolRows.getByText('Art', { exact: true }).waitFor()
  await id(`school-day-rotation-${scheduleDates.at(-1)}`).tap()
  await text('Lab 6')
  await text('Partial')
  assert.doesNotMatch(await detail.innerText(), /NeverShow/)
  await id('school-rotation-rotation').tap()
  await matrix.waitFor()
  // Out of season the summary goes, and what the calendar lists stays, so Home can say when school is back.
  assert.doesNotMatch(await id(`school-day-rotation-${today}`).innerText(), /No school/)
  await send('week summer')
  await id(`school-day-rotation-${today}`).getByText('No school').waitFor()
  // The source still reports only a part, and those listings still show, so the warning stays with them.
  assert.match(await id('school-notice-rotation-partial').innerText(), /^Partial · Some classes may be missing$/)
  assert.equal(rotationReport?.state, null)
  assert.deepEqual(rotationReport?.scheduleGlance, expectedSchedule)
  assert.deepEqual(dateNames(), [today, next].map(date => monthDay.format(new Date(date))))
  await id('back').tap()
  await home()
  assert.equal(await rows.count(), 2)
  // The season input says so on its own, although the calendar still lists classes today.
  assert.match(await scheduleRow(today).innerText(), /Today[^]*No school/i)
  assert.equal(await scheduleRow(today).locator('[data-icon]').count(), 0)
  assert.doesNotMatch(await schedule.innerText(), /Unavailable|not updating/)
  await setPanelTime(page, null)

  // The shared clock checks the heartbeat on Home and inside the open sheet.
  // Use the fixture's local wall time so this assertion needs no long wait.
  const pulse = Date.parse('2001-12-21T14:33:22-05:00')
  const statuses = page.locator('[data-testid="health-glance"] [data-state]')
  const checkStates = () => statuses.evaluateAll((items) => items.map((item) => item.dataset.state))
  await setPanelTime(page, pulse + 60_000)
  await id('health-glance').locator('[data-state="ok"]').first().waitFor()
  assert.deepEqual(await statuses.allTextContents(), ['MQTT Broker', 'Zigbee', 'Printer', 'Voice', 'UPS'])
  assert.deepEqual(await checkStates(), ['degraded', 'ok', 'warning', 'unknown', 'ok'])
  // On a compact place at 1280 x 720 the checks do not all fit. Only whole rows show, wherever the card is scrolled,
  // and the head counts the faults among the others: the top of the next row showed, and they went uncounted.
  const beforeHealth = page.viewportSize()
  await page.setViewportSize({ width: 1280, height: 720 })
  await id('arrange').tap()
  await id('group-health').tap()
  await id('group-garage').tap()
  await arrangeMoved(page)
  await id('arrange').tap()
  await page.locator('[data-place="3"] [data-testid="group-health"]').waitFor()
  const healthFit = () => id('group-health').evaluate((card) => {
    const edge = card.getBoundingClientRect(), top = edge.top + card.clientTop, bottom = top + card.clientHeight
    const rows = [...card.querySelectorAll('.checkers [data-state], .checkers .rest')].filter((row) => row.getClientRects().length)
    const hidden = rows.filter((row) => getComputedStyle(row).visibility === 'hidden')
    return {
      // A row may run a pixel into its half-leading, where nothing is drawn.
      cut: rows.filter((row) => !hidden.includes(row) && (row.getBoundingClientRect().top < top - 1 || row.getBoundingClientRect().bottom > bottom + 1))
        .map((row) => row.textContent),
      hidden: hidden.length,
      faults: hidden.filter((row) => ['warning', 'degraded', 'critical'].includes(row.dataset.state)).length,
      head: card.querySelector('.head').innerText.replace(/\s+/g, ' '),
    }
  })
  const healthSettled = async (where) => {
    for (const start = Date.now(); ; await page.waitForTimeout(50)) {
      const fit = await healthFit()
      const said = fit.faults ? fit.head.includes(`+${fit.faults} failing`) : !fit.head.includes('failing')
      if ((fit.hidden || where !== 'at rest') && !fit.cut.length && said) return fit
      assert.ok(Date.now() - start < 3000, `Health on a compact place ${where}: ${JSON.stringify(fit)}`)
    }
  }
  assert.ok((await healthSettled('at rest')).faults >= 1, 'the fixture keeps a fault under the edge')
  await id('group-health').evaluate((card) => { card.scrollTop = card.scrollHeight })
  await healthSettled('scrolled to its end')
  await id('group-health').evaluate((card) => { card.scrollTop = 0 })
  await healthSettled('scrolled back')
  await id('arrange').tap()
  await resetHome(page)
  await id('arrange').tap()
  await page.locator('[data-place="3"] [data-testid="group-garage"]').waitFor()
  await page.setViewportSize(beforeHealth)
  await id('group-health').tap()
  await id('health-detail').waitFor()
  await id('health-lane-fault').waitFor()
  const lanes = id('health-detail').locator('section[data-testid^="health-lane-"]')
  assert.equal(await lanes.first().getAttribute('data-rank'), 'fault')
  assert.match(await id('health-lane-fault').innerText(), /MQTT Broker/)
  assert.match(await id('health-lane-missing').innerText(), /Voice/)
  assert.equal(await id('health-lane-ok').locator('article').count(), 2)
  assert.equal(await id('health-detail').getByRole('img', { name: 'Reported OK' }).count(), 2)
  const healthResults = id('health-results')
  const openCheck = async name => {
    await id('health-detail').getByRole('button', { name, exact: true }).tap()
    await healthResults.getByRole('heading', { name, exact: true }).waitFor()
  }
  const backToChecks = healthResults.getByRole('button', { name: 'Back to checks' })
  await openCheck('MQTT Broker')
  const resultRows = healthResults.getByRole('row')
  assert.deepEqual(await resultRows.nth(1).getByRole('cell').allTextContents(), ['critical', 'timeout', '—'])
  assert.equal(await resultRows.nth(1).getByRole('rowheader').textContent(), 'Broker Connectivity')
  // The names and readings of the house, whole, and without the address in one of them.
  assert.deepEqual(await healthResults.getByRole('rowheader').allTextContents(), ['Broker Connectivity', 'Made-up side door', 'Retained topics'])
  assert.deepEqual(await resultRows.nth(2).getByRole('cell').allTextContents(), ['warning', 'timeout (partial failure)', '—'])
  assert.match(await resultRows.nth(3).innerText(), /At … a reading that goes on,/)
  assert.doesNotMatch(await healthResults.innerText(), /192\.0/)
  // A long reading makes its row higher. It pushes nothing out of its column.
  const cells = await resultRows.evaluateAll(rows => rows.map(row => Array.from(row.children, cell => [Math.round(cell.getBoundingClientRect().left), cell.scrollWidth - cell.clientWidth])))
  assert.ok(cells.every(row => row.every(([left, over], column) => left === cells[0][column][0] && over <= 0)), JSON.stringify(cells))
  await backToChecks.tap()
  await id('health-detail').getByRole('button', { name: 'Alert history' }).tap()
  const history = id('health-history')
  await history.getByText('Latest 20 of 25', { exact: true }).waitFor()
  const line = history.getByRole('row')
  assert.deepEqual([await line.nth(1).getByRole('cell').allTextContents(), await line.nth(1).locator('[data-sign]').getAttribute('data-sign')],
    [['2:31 PM', 'Note', 'Note hidden'], 'note'], 'a viewer learns of a note, but not what it says')
  assert.deepEqual([await line.nth(2).getByRole('cell').allTextContents(), await line.nth(2).locator('[data-sign]').getAttribute('data-sign')],
    [['2:30 PM', 'Broker Connectivity', 'OK for 1h → critical'], 'critical'])
  assert.doesNotMatch(await history.innerText(), /NeverShow/)
  await id('health-detail').getByRole('button', { name: 'Back to checks' }).tap()
  await openCheck('UPS')
  assert.match(await healthResults.innerText(), /24 of 24 passing/)
  assert.match(await healthResults.innerText(), /No individual results reported/)
  await backToChecks.tap()
  await openCheck('Zigbee')
  assert.match(await healthResults.innerText(), /Last checked 2:32 PM/)
  assert.match(await healthResults.innerText(), /3 of 3 passing/)
  assert.doesNotMatch(await healthResults.innerText(), /NeverShow/)
  assert.deepEqual(await healthResults.getByRole('rowheader').allTextContents(), ['Coordinator Ping', 'Integration Status', 'Web UI'])
  assert.deepEqual(await resultRows.nth(1).getByRole('cell').allTextContents(), ['OK', '12ms', 'Dec 20, 11:10 AM'])
  await setPanelTime(page, pulse + 181_000)
  await text('Stale')
  assert.deepEqual(await checkStates(), Array(5).fill('unknown'))
  assert.equal(await id('health-lane-ok').count(), 0)
  assert.equal(await id('health-detail').getByRole('img', { name: 'Reported OK' }).count(), 0)
  assert.match(await healthResults.innerText(), /Current results are unavailable/)
  assert.doesNotMatch(await healthResults.innerText(), /12ms|passing|OK|Last checked/)
  // Heartbeat expiry moved Zigbee to another lane and replaced its original button.
  await backToChecks.press('Enter')
  const movedCheck = id('health-lane-missing').getByRole('button', { name: 'Zigbee', exact: true })
  await movedCheck.waitFor()
  assert.ok(await movedCheck.evaluate(button => document.activeElement === button))
  await setPanelTime(page, null)
  await send('week lost')
  await text('Unavailable')
  await send('outage')
  await id('stale-banner').waitFor()
  await send('resume')
  await id('stale-banner').waitFor({ state: 'hidden' })
  await detail.waitFor()
  await id('back').tap()
  await home()
  const report = await send('audit')
  assert.equal(report.commands, 0)
  assert.equal(report.scopes, 1)
  assert.deepEqual(faults, [])
  // Chromium also reports local object URL loads as requests. Only a JPEG
  // created by this same-origin renderer may use one, never an HTTP redirect.
  const blobs = requests.filter(url => url.startsWith('blob:'))
  // Two photos, each for the card and for the sheet, and the new album's.
  // Neither the 503 nor a label-only update may create another object URL.
  assert.ok(blobs.length <= 8)
  // The card's first photo returns once after "no photo". It is drawn from the address the store kept,
  // in a new element, which Chromium may report again. No other address may load twice.
  const again = blobs.filter((url, at) => blobs.indexOf(url) !== at)
  assert.ok(again.length <= 1 && again.every(url => url === portraitOnCard), 'loaded again: ' + again.join(' '))
  assert.ok(blobs.every(url => url.startsWith('blob:' + origin + '/') && /^[-a-f0-9]{36}$/.test(url.split('/').pop())))
  assert.ok(requests.every(url => url.startsWith(origin + '/') || blobs.includes(url)))
}


// The scenes of a part: what `withDisplay` takes after the browser. Each has a gateway and a display of its own and
// shares nothing with another, so they can run side by side. The longest come first: then the workers end together.
const VIEWS = {
  'Home week, forecast, board, photos, notices, timers, schools and health': ['lan', checkWeek, true],
  'covers and posters': ['lan', checkArtwork, 'art'],
  'a desktop without touch': ['lan', checkDesktopDock, false, null, false],
  'activation, 13 routes, updates, unavailable data, recovery, layout and sign-out': ['token', checkToken],
  ...cameraScenes,
  'Christmas': ['lan', checkDress],
}
// It compares times, so nothing may run beside it.
const VIEWS_ALONE = { 'the file of a sheet': ['lan', checkSheetFile] }
const FILES = {
  'a file that failed': ['lan', checkFailedLoad],
  'a file that never comes': ['lan', checkSilentFile],
  'a late file': ['lan', checkLateFile],
  'a lost sheet, 1920x1080': ['lan', checkFailedSheet({ width: 1920, height: 1080 })],
  'a lost sheet, 1280x720': ['lan', checkFailedSheet({ width: 1280, height: 720 })],
  'sheets that stay, 1 of 3': ['lan', checkKeptSheets(0)],
  'sheets that stay, 2 of 3': ['lan', checkKeptSheets(1)],
  'sheets that stay, 3 of 3': ['lan', checkKeptSheets(2)],
  'a slow file': ['lan', checkSlowFile],
  'a sheet that waits': ['lan', checkWaitingSheet],
  'a lost room': ['lan', checkFailedRoom],
}

/** Each worker takes the next scene, and after them those of `alone` run one by one. A failed one stops no other, and in the end every one is named. */
async function runScenes(browser, part, scenes, workers, alone = {}) {
  const failed = []
  const work = async (waiting) => {
    for (let next; (next = waiting.shift());) {
      const [name, scene] = next, start = now()
      console.log(`${part}: ${name} …`) // A scene that hangs is named too.
      try {
        await withDisplay(browser, ...scene)
        console.log(`${part}: ${name} passed in ${Math.round((now() - start) / 1000)} s`)
      } catch (error) {
        console.error(`${part}: ${name} failed.`, error)
        failed.push(name)
      }
    }
  }
  const waiting = Object.entries(scenes)
  await Promise.all(Array.from({ length: workers }, () => work(waiting)))
  await work(Object.entries(alone))
  assert.deepEqual(failed, [])
}

module.exports = { withDisplay, checkBoard, checkDoorTime }

// CI runs `connected.cjs measured`, the timed LAN checks, `connected.cjs sheets`, which opens and closes every sheet, and
// `connected.cjs views`, everything else, on separate runners. `connected.cjs files` follows the first, when nothing is
// measured any more. Without a name all of them run.
const parts = {
  views: browser => runScenes(browser, 'Views', VIEWS, 2, VIEWS_ALONE),
  measured: async (browser) => {
    await withDisplay(browser, 'lan', checkLan)
    console.log('Connected Panel passed LAN admission, recovery and denial with simulated forwarding')
  },
  sheets: async (browser) => {
    await withDisplay(browser, 'lan', checkSheets)
    console.log('Connected Panel passed Home and room details, a shared address and every way to close a sheet')
  },
  // What a missing file does is mostly waiting.
  files: browser => runScenes(browser, 'Files', FILES, 4),
}

// A scene that fails closes its page. A wait it had started but not come to fails then too, with nobody to take it, and
// Node would end here: without the name of the scene and its fault, and in the middle of the one beside it.
if (require.main === module) process.on('unhandledRejection', (error) => {
  console.error('A wait that nobody took up failed.', error)
  process.exitCode = 1
})

if (require.main === module) (async () => {
  const names = process.argv.length > 2 ? process.argv.slice(2) : Object.keys(parts)
  assert.ok(names.every(name => Object.hasOwn(parts, name)), 'name a part: ' + Object.keys(parts).join(', '))
  const browser = await chromium.launch({ args: ['--mute-audio', '--disable-background-networking'] })
  try {
    assert.match(browser.version(), /^134[.]/)
    for (const name of names) await parts[name](browser)
  } finally {
    await browser.close()
  }
})().catch((e) => {
  console.error(e.stack)
  process.exitCode = 1
})
