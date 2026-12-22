// Full Room and Detail components, three isolated displays and one fake upstream.
// The real gateway crosses stdio only; Chromium has no network transport.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { mkdir } = require('node:fs/promises')
const { join } = require('node:path')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function bounded(promise, task) {
  let timer
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('timeout during ' + task)), 10000)
    })])
  } finally { clearTimeout(timer) }
}

async function run() {
  const bundle = await script('pilot-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/pilot/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  let completed = false
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    async function next() {
      const { done, value } = await bounded(stream.next(), 'pilot peer read')
      assert.ok(!done, 'pilot peer closed')
      return JSON.parse(value)
    }
    const { key, other } = await next()
    assert.match(key, /^item_[0-9a-f]{24}$/)
    assert.match(other, /^item_[0-9a-f]{24}$/)
    assert.notEqual(key, other)
    const ids = ['a', 'b', 'c']
    const pages = {}
    const faults = []
    // Independent contexts have separate document, storage, pointer and session state.
    for (const id of ids) {
      const context = await browser.newContext({
        viewport: { width: 1920, height: 1080 }, hasTouch: true,
        offline: true, serviceWorkers: 'block',
      })
      await context.route('**/*', route => { faults.push(id + ': network request'); return route.abort() })
      const page = pages[id] = await context.newPage()
      page.setDefaultTimeout(5000)
      page.on('pageerror', err => faults.push(id + ': ' + err.message))
      page.on('request', () => faults.push(id + ': request'))
      page.on('websocket', () => faults.push(id + ': socket'))
      await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
      await page.clock.pauseAt(new Date('2031-01-01T00:01:00Z'))
      await page.addStyleTag({ content: bundle.css })
      await page.addScriptTag({ content: bundle.js })
    }
    assert.equal(browser.contexts().length, 3)
    const state = id => pages[id].evaluate(() => window.driver.state())
    const expectedGrants = id => id === 'c' ? [] : [key + '.level', key + '.set']
    const quick = (id, item = key) => pages[id].getByTestId('entry-' + item + '-power')
    const entry = (id, item = key) => pages[id].getByTestId('entry-' + item)
    const detail = id => pages[id].getByTestId('device-detail')
    const level = id => pages[id].getByTestId('device-level')
    const power = id => pages[id].getByTestId('device-power')
    const statuses = (result, id) => result.frames[id].filter(frame => frame.type === 'result').map(frame => frame.status)
    let calls = 0
    let forged = 0

    async function exchange(id, extra = [], expected = []) {
      const outgoing = await pages[id].evaluate(() => window.driver.drain())
      assert.deepEqual(outgoing.filter(frame => frame.type === 'command').map(frame => [frame.actionId, frame.args]), expected,
        id + ': exact commands per completed gesture')
      peer.stdin.write(JSON.stringify({ client: id, frames: [...outgoing, ...extra] }) + '\n')
      const result = await next()
      assert.equal(result.calls, calls, 'only accepted commands call the upstream')
      assert.deepEqual(Object.keys(result.frames).sort(), ids)
      for (const recipient of ids) {
        assert.ok(Array.isArray(result.frames[recipient]))
        await pages[recipient].evaluate(frames => window.driver.receive(frames), result.frames[recipient])
      }
      assert.deepEqual(faults, [], 'no browser faults, requests or sockets')
      return result
    }
    async function quiet() {
      for (const id of ids) await exchange(id)
    }
    async function reject(id, actionId, args, epoch = null, status = 'rejected') {
      const result = await exchange(id, [{
        type: 'command', actionId, args, requestId: 'forged-' + ++forged,
        epoch: epoch ?? (await state(id)).epoch,
      }])
      assert.deepEqual(statuses(result, id), [status])
    }
    async function open(id, item = key) {
      await entry(id, item).tap()
      await detail(id).waitFor()
      assert.equal(await detail(id).getAttribute('data-kind'), 'light')
      assert.equal(await pages[id].getByTestId('detail-' + item).count(), 1, 'real Detail wrapper contains the instrument')
      await exchange(id) // Opening the sheet must never issue a device command.
    }
    async function back(id) {
      await pages[id].getByTestId('back').tap()
      await detail(id).waitFor({ state: 'hidden' })
      await exchange(id)
    }
    async function target(id, locator, minimum = 48) {
      const box = await locator.boundingBox()
      const viewport = pages[id].viewportSize()
      assert.ok(box && box.width >= minimum && box.height >= minimum, 'usable touch target: ' + JSON.stringify(box))
      assert.ok(box.x >= -1 && box.y >= -1 && box.x + box.width <= viewport.width + 1 && box.y + box.height <= viewport.height + 1,
        'touch target remains inside the display')
    }
    async function inert(id, locator) {
      if (await locator.count()) {
        assert.ok(await locator.isDisabled(), 'unavailable action is disabled')
        await locator.dispatchEvent('click')
        await locator.dispatchEvent('keydown', { key: 'ArrowRight' })
        await locator.dispatchEvent('keyup', { key: 'ArrowRight' })
      }
      await exchange(id)
    }
    async function reported(on, percent) {
      for (const id of ids) {
        const snapshot = await state(id)
        assert.equal(snapshot.model[key].state, on ? 'on' : 'off', id + ': reported power')
        assert.equal(Math.round(snapshot.model[key].attributes.brightness / 255 * 100), percent, id + ': reported brightness')
        assert.deepEqual(snapshot.pendingActions, [], id + ': no pending command')
      }
    }
    async function preview(name) {
      if (process.env.PRIVATE_PILOT_PREVIEW) {
        await mkdir(process.env.PRIVATE_PILOT_PREVIEW, { recursive: true })
        await pages.a.screenshot({ path: join(process.env.PRIVATE_PILOT_PREVIEW, name + '.png') })
      }
    }

    // Each real hello/view pair is routed through the same gateway instance.
    await quiet()
    for (const id of ids) {
      assert.equal((await state(id)).viewId, 'rooms/kitchen-dining')
      assert.equal((await state(id)).phase, 'live')
      assert.deepEqual([...((await state(id)).grants ?? [])].sort(), expectedGrants(id), id + ': real gateway grants')
      assert.equal(await pages[id].getByTestId('panel-room').getAttribute('data-room'), 'kitchen-dining')
      assert.ok(await entry(id).isVisible())
    }
    await reported(true, 50)
    assert.ok(await quick('a').isEnabled())
    assert.ok(await quick('b').isEnabled())
    assert.equal(await quick('c').count(), 0, 'spectator has no quick power control')
    assert.equal(await quick('a', other).count(), 0, 'ungranted item has no quick control')
    await preview('room')

    // The actual room and sheet keep their touch targets at all supported sizes.
    for (const [width, height] of [[1280, 720], [1728, 1072], [1920, 1080]]) {
      await pages.a.setViewportSize({ width, height })
      await target('a', quick('a'))
      await target('a', entry('a'))
      await open('a')
      await target('a', level('a'), 64)
      await target('a', power('a'), 64)
      await target('a', pages.a.getByTestId('back'))
      await back('a')
    }
    await open('a', other)
    assert.equal(await level('a').count(), 0)
    assert.equal(await power('a').count(), 0)
    await back('a')
    await reject('a', other + '.set', { on: false })
    await reject('a', other + '.level', { percent: 35 })
    await reject('c', key + '.set', { on: false })
    await reject('c', key + '.level', { percent: 35 })
    for (const id of ids) await open(id)
    assert.equal(await level('a').inputValue(), '50')
    assert.equal(await level('b').inputValue(), '50')
    assert.equal(await level('c').count(), 0, 'spectator has no range control')
    assert.equal(await power('c').count(), 0, 'spectator has no detail power control')
    await preview('detail')

    // A real touchscreen tap previews first and sends exactly once on release.
    const cdp = await pages.a.context().newCDPSession(pages.a)
    const box = await level('a').boundingBox()
    assert.ok(box)
    const point = { x: box.x + box.width / 2, y: box.y + 8 + (box.height - 16) * (1 - (35 - 1) / 99) }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
    // Canceling a live drag makes no call. A new gesture must capture anew.
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] })
    await exchange('a')
    assert.equal(await level('a').inputValue(), '50')
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
    const tapped = Number(await level('a').inputValue())
    assert.ok(tapped >= 1 && tapped <= 100 && tapped !== 50)
    await exchange('a')
    await reported(true, 50)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    calls++
    assert.deepEqual(statuses(await exchange('a', [], [[key + '.level', { percent: tapped }]]), 'a'), ['accepted'])
    assert.deepEqual((await state('a')).pendingActions, [key + '.level'])
    assert.equal((await state('a')).model[key].attributes.brightness, 128, 'accepted is not a reported change')
    assert.ok(await level('a').isDisabled())
    assert.ok(await power('a').isDisabled())
    assert.match(await detail('a').innerText(), /Updating brightness/)
    await inert('a', level('a'))
    await inert('a', power('a'))

    // Display B still has its own live controls: the gateway owns contention.
    await level('b').press('ArrowRight')
    assert.deepEqual(statuses(await exchange('b', [], [[key + '.level', { percent: 51 }]]), 'b'), ['rejected'])
    assert.equal((await state('b')).feedback.reason, 'rejected')
    await power('b').tap()
    assert.deepEqual(statuses(await exchange('b', [], [[key + '.set', { on: false }]]), 'b'), ['rejected'])
    assert.equal((await state('b')).model[key].state, 'on')
    assert.deepEqual((await state('b')).pendingActions, [])
    assert.deepEqual(statuses(await exchange('a', ['deliver']), 'a'), ['confirmed'])
    await reported(true, tapped)
    assert.equal(await level('a').inputValue(), String(tapped))
    assert.equal(await level('b').inputValue(), String(tapped))
    assert.match(await detail('c').innerText(), new RegExp(tapped + '%'))
    assert.ok(await level('a').isEnabled())

    // Room-tile power also waits for the observed state and updates open sheets.
    await back('a')
    await quick('a').tap()
    calls++
    assert.deepEqual(statuses(await exchange('a', [], [[key + '.set', { on: false }]]), 'a'), ['accepted'])
    assert.equal(await quick('a').getAttribute('aria-busy'), 'true')
    assert.equal(await quick('a').getAttribute('aria-pressed'), 'true')
    await inert('a', quick('a'))
    assert.deepEqual(statuses(await exchange('a', ['deliver']), 'a'), ['confirmed'])
    await reported(false, tapped)
    assert.equal(await quick('a').getAttribute('aria-busy'), 'false')
    assert.equal(await quick('a').getAttribute('aria-pressed'), 'false')
    // A range clamps its DOM value to min=1 while off; its live reading must
    // still say Off rather than suggest that the light is outputting 1%.
    assert.equal(await level('b').getAttribute('aria-valuetext'), 'Off')
    assert.equal(await detail('b').locator('.meter-caption strong').innerText(), 'Off')

    // Lose upstream with an accepted command in flight. Keep readings, revoke
    // actions, and never replay that command when a newer recovery epoch arrives.
    const epochs = {}
    for (const id of ids) epochs[id] = (await state(id)).epoch
    await power('b').tap()
    calls++
    assert.deepEqual(statuses(await exchange('b', [], [[key + '.set', { on: true }]]), 'b'), ['accepted'])
    await exchange('a', ['outage'])
    for (const id of ids) {
      const snapshot = await state(id)
      assert.equal(snapshot.available, false, id + ': upstream marked unavailable')
      assert.equal(snapshot.controlsEnabled, false)
      assert.deepEqual(snapshot.grants ?? [], [], id + ': outage clears authority')
      assert.equal(snapshot.model[key].state, 'off', id + ': retained last reported reading')
      assert.deepEqual(snapshot.pendingActions, [])
    }
    assert.equal((await state('b')).feedback.reason, 'unavailable')
    await inert('a', quick('a'))
    await inert('b', level('b'))
    await inert('b', power('b'))
    await reject('a', key + '.level', { percent: 80 }, null, 'error')
    await quiet()
    await exchange('a', ['resume'])
    for (const id of ids) {
      const snapshot = await state(id)
      assert.equal(snapshot.available, true)
      assert.equal(snapshot.phase, 'live')
      assert.deepEqual([...(snapshot.grants ?? [])].sort(), expectedGrants(id), id + ': grants restored by gateway')
      assert.equal(snapshot.stale, false)
      assert.ok(snapshot.epoch > epochs[id], id + ': recovery replaces the stale epoch')
      assert.deepEqual(snapshot.pendingActions, [])
    }
    await reported(false, tapped)
    assert.ok(await quick('a').isEnabled())
    assert.ok(await power('b').isEnabled())
    assert.equal(await power('c').count(), 0)
    await reject('a', key + '.set', { on: true }, epochs.a)
    await reject('c', key + '.set', { on: true })
    // Leaving the room during a gesture destroys its handles. Coming back
    // needs a new, scoped snapshot. An older reply cannot restore a handle.
    const prior = (await state('a')).epoch
    const press = await quick('a').boundingBox()
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart',
      touchPoints: [{ x: press.x + press.width / 2, y: press.y + press.height / 2 }] })
    await pages.a.evaluate(() => window.driver.visit('home'))
    await exchange('a')
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await exchange('a')
    assert.equal((await state('a')).viewId, 'home')
    assert.deepEqual((await state('a')).grants ?? [], [], 'no room grants on Home')
    assert.equal(await quick('a').count(), 0)
    await pages.a.evaluate(() => window.driver.visit('rooms/kitchen-dining'))
    const returned = await exchange('a')
    const fresh = returned.frames.a.find(frame => frame.type === 'snapshot' && frame.available)
    assert.ok(fresh && fresh.epoch > prior)
    assert.ok(await quick('a').isEnabled())
    await pages.a.evaluate(frame => window.driver.receive([frame]), { ...fresh, grants: [other + '.set'] })
    assert.deepEqual((await state('a')).grants ?? [], [], 'replayed grants never reach a device')
    assert.equal(await quick('a', other).count(), 0)
    assert.equal(await quick('a').count(), 0)
    await quiet()
    // Advancing time expires feedback and would reveal an accidental retry.
    for (const id of ids) await pages[id].clock.runFor(1000)
    await quiet()
    assert.equal(calls, 3)
    assert.deepEqual(faults, [])
    completed = true
    console.log('Full Room/Detail: three offline displays, exact level/power calls, cross-display contention, spectator permissions and outage recovery without retries.')
  } finally {
    peer.stdin.end()
    await browser.close()
    try {
      const result = await bounded(exit, 'pilot peer exit')
      if (completed) assert.deepEqual(result, [0, null])
    } catch (error) {
      if (peer.exitCode === null && peer.signalCode === null) peer.kill()
      if (completed) throw error
    }
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })
