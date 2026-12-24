// Real device tiles, details and gateway; synthetic state over stdio only.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { main: moving } = require('./moving.cjs')
const { main: picks } = require('./picks.cjs')
const { main: players } = require('./players.cjs')
const { main: shades } = require('./shades.cjs')
const { main: sheets } = require('./sheets.cjs')
const { main: wheel } = require('./wheel.cjs')

async function bounded(promise, task) {
  let timer
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('timeout during ' + task)), 10000)
    })])
  } finally { clearTimeout(timer) }
}

async function run() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/devices/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  let completed = false
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    async function next() {
      const { done, value } = await bounded(stream.next(), 'device peer read')
      assert.ok(!done, 'device peer closed')
      return JSON.parse(value)
    }
    const { keys, capabilities } = await next()
    const views = Object.keys(keys)
    assert.equal(views.length, 12)
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true, offline: true })
    page.setDefaultTimeout(5000)
    const faults = []
    page.on('pageerror', err => faults.push(err.message))
    page.on('request', () => faults.push('network request'))
    page.on('websocket', () => faults.push('socket'))
    await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
    await page.clock.pauseAt(new Date('2031-01-01T00:01:00Z'))
    await page.evaluate(data => Object.assign(window, data) && true, { levels: capabilities, startRoom: views[0] })
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    let calls = 0
    const state = () => page.evaluate(() => window.driver.state())
    const quick = key => page.getByTestId('entry-' + key + '-power')
    const entry = key => page.getByTestId('entry-' + key)
    const level = page.getByTestId('device-level')
    const power = page.getByTestId('device-power')
    const detail = page.getByTestId('device-detail')
    const outside = (key, percent) => ({ type: 'outside', key, percent })
    async function exchange(extra = [], expected = null) {
      const batch = await page.evaluate(() => window.driver.drain())
      assert.deepEqual(batch.filter(f => f.type === 'command').map(f => [f.actionId, f.args]), expected ? [expected] : [])
      peer.stdin.write(JSON.stringify([...batch, ...extra]) + '\n')
      const result = await next()
      assert.equal(result.calls, calls)
      await page.evaluate(frames => window.driver.receive(frames), result.frames)
      assert.deepEqual(faults, [])
      return result.frames.filter(f => f.type === 'result').map(f => f.status)
    }
    async function visit(view) {
      await page.evaluate(view => window.driver.visit(view), view)
      await exchange()
      assert.equal((await state()).viewId, view)
      assert.ok((await state()).controlsEnabled)
    }
    async function open(key, kind) {
      await entry(key).tap()
      await detail.waitFor()
      assert.equal(await detail.getAttribute('data-kind'), kind)
      await exchange() // Opening a detail must not switch the device.
    }
    async function back() {
      await page.getByTestId('back').tap()
      await detail.waitFor({ state: 'hidden' })
      await exchange()
    }
    async function target(locator, min = 48) {
      const box = await locator.boundingBox()
      assert.ok(box && box.width >= min && box.height >= min, `usable touch target ${locator} ${JSON.stringify(box)}`)
      assert.ok(box.x >= -1 && box.x + box.width <= page.viewportSize().width + 1, 'target within viewport')
    }
    async function unavailable(locator) {
      if (await locator.count()) {
        assert.ok(await locator.isDisabled())
        await locator.dispatchEvent('click')
        await locator.dispatchEvent('keydown', { key: 'ArrowRight' })
        await locator.dispatchEvent('keyup', { key: 'ArrowRight' })
      }
      await exchange()
    }
    const cdp = await page.context().newCDPSession(page)
    const touch = (type, point) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: point ? [point] : [] })
    async function point(percent) {
      const geometry = await level.evaluate(el => {
        const box = el.getBoundingClientRect()
        return { x: box.x, y: box.y, width: box.width, height: box.height, vertical: getComputedStyle(el).writingMode.startsWith('vertical') }
      })
      assert.ok(geometry.width >= 64 && geometry.height >= 64, 'usable range target')
      const fraction = (percent - 1) / 99
      return geometry.vertical
        ? { x: geometry.x + geometry.width / 2, y: geometry.y + 8 + (geometry.height - 16) * (1 - fraction) }
        : { x: geometry.x + 8 + (geometry.width - 16) * fraction, y: geometry.y + geometry.height / 2 }
    }
    async function drag(from, to) {
      await touch('touchStart', await point(from))
      await touch('touchMove', await point(to))
      const preview = Number(await level.inputValue())
      assert.ok(preview >= 1 && preview <= 100)
      await exchange() // Draft values never reach the gateway.
      return preview
    }
    async function confirmLevel(key, percent) {
      calls++
      assert.deepEqual(await exchange([], [key + '.level', { percent }]), ['accepted'])
      assert.ok(await level.isDisabled())
      await unavailable(level)
      await unavailable(power)
      assert.deepEqual(await exchange(['deliver']), ['confirmed'])
      assert.ok(await level.isEnabled())
      assert.equal(await level.inputValue(), String(percent))
    }
    async function confirmPower(key, on, button) {
      const previous = (await state()).model[key].state
      await button.tap()
      calls++
      assert.deepEqual(await exchange([], [key + '.set', { on }]), ['accepted'])
      assert.equal((await state()).model[key].state, previous)
      assert.equal(await button.getAttribute('aria-busy'), 'true')
      assert.ok(await button.isDisabled())
      await unavailable(button)
      if (await detail.count()) await unavailable(level)
      assert.deepEqual(await exchange(['deliver']), ['confirmed'])
      assert.equal((await state()).model[key].state, on ? 'on' : 'off')
      assert.equal(await button.getAttribute('aria-busy'), 'false')
    }

    await visit(views[0])
    const [light, denied, fan] = keys[views[0]]
    for (const [width, height] of [[1280, 720], [1728, 1072], [1920, 1080]]) {
      await page.setViewportSize({ width, height })
      await target(quick(light))
      await target(entry(light))
      await open(light, 'light')
      await target(level, 64)
      await target(power, 64)
      await target(page.getByTestId('back'))
      await back()
    }
    await unavailable(quick(denied))
    await open(denied, 'light')
    await unavailable(level)
    await unavailable(power)
    await back()
    const epoch = (await state()).epoch
    for (const [index, [actionId, args]] of [
      [denied + '.level', { percent: 50 }],
      [denied + '.set', { on: true }],
      [keys[views[1]][0] + '.level', { percent: 50 }],
      [light + '.level', { percent: 0 }],
      [light + '.level', { percent: 101 }],
      [light + '.set', { on: true, extra: true }],
    ].entries()) {
      assert.deepEqual(await exchange([{ type: 'command', actionId, args, requestId: 'invalid-' + index, epoch }]), ['rejected'])
    }
    await confirmPower(light, true, quick(light))
    await open(light, 'light')
    assert.equal(await level.inputValue(), '100')
    await confirmPower(light, false, power)
    // A real touch tap and drag each commit once; only the reported state confirms.
    await touch('touchStart', await point(35))
    const tapped = Number(await level.inputValue())
    await exchange()
    await touch('touchEnd')
    await confirmLevel(light, tapped)
    const dragged = await drag(tapped, 70)
    assert.notEqual(dragged, tapped)
    await touch('touchEnd')
    await confirmLevel(light, dragged)
    await level.press('ArrowRight')
    await confirmLevel(light, dragged + 1)
    // A new pointer-down must survive blur of the previously focused button.
    const decrease = page.getByRole('button', { name: /^Decrease .* brightness by 5 percent$/ })
    const increase = page.getByRole('button', { name: /^Increase .* brightness by 5 percent$/ })
    await power.focus()
    await decrease.click()
    await confirmLevel(light, dragged - 4)
    await decrease.focus()
    await increase.click()
    await confirmLevel(light, dragged + 1)
    await drag(20, 80)
    await touch('touchCancel')
    await exchange()
    await level.focus()
    await page.keyboard.down('ArrowRight')
    await exchange()
    await page.keyboard.press('Escape')
    await page.keyboard.up('ArrowRight')
    await exchange()
    // A reading that changes under the finger leaves the slide alone, and its release still counts.
    const steady = await drag(20, 80)
    await exchange([outside(light, 45)])
    assert.equal(await level.inputValue(), String(steady))
    await touch('touchEnd')
    await confirmLevel(light, steady)
    await drag(20, 80)
    await page.evaluate(() => window.driver.allow([]))
    await unavailable(level)
    await page.evaluate(ids => window.driver.allow(ids), capabilities)
    await touch('touchEnd')
    await exchange()
    await drag(20, 80)
    await back()
    await touch('touchEnd')
    await exchange()
    await open(light, 'light')
    await drag(20, 80)
    await visit(views[1])
    await touch('touchEnd')
    await exchange()
    assert.equal(await detail.count(), 0)
    await visit(views[0])
    assert.ok((await state()).epoch > epoch)
    assert.deepEqual(await exchange([{ type: 'command', actionId: light + '.level', args: { percent: 45 }, requestId: 'old-epoch', epoch }]), ['rejected'])
    await open(fan, 'fan')
    const speed = await drag(10, 60)
    await touch('touchEnd')
    await confirmLevel(fan, speed)
    await level.press('Home')
    await confirmLevel(fan, 1)
    await exchange([outside(fan, null)])
    assert.equal(await detail.getAttribute('data-available'), 'false')
    await unavailable(level)
    await unavailable(power)
    await exchange([outside(fan, 0)])
    await back()
    // Every room uses its own keys despite repeated device labels.
    for (const [index, view] of views.entries()) {
      if (index) await visit(view)
      const [lamp, other, ceiling] = keys[view]
      await unavailable(quick(other))
      for (const [key, kind] of [[lamp, 'light'], [ceiling, 'fan']]) {
        if (index || key === ceiling) await confirmPower(key, true, quick(key))
        await open(key, kind)
        await target(level, 64)
        await level.press('Home')
        await confirmLevel(key, 1)
        await back()
      }
    }
    await visit('home')
    assert.equal(await page.getByTestId('device-level').count(), 0)
    assert.equal(await quick(light).count(), 0)
    assert.deepEqual(await exchange([{ type: 'command', actionId: light + '.set', args: { on: true }, requestId: 'hidden', epoch: (await state()).epoch }]), ['rejected'])
    assert.deepEqual(faults, [])
    completed = true
    console.log('12 rooms: real device power and level gestures, confirmations, cancellation, permissions and touch targets; no network.')
  } finally {
    peer.stdin.end()
    await browser.close()
    try {
      const result = await bounded(exit, 'device peer exit')
      if (completed) assert.deepEqual(result, [0, null])
    } catch (error) {
      if (peer.exitCode === null && peer.signalCode === null) peer.kill()
      if (completed) throw error
    }
  }
}
run().then(moving).then(players).then(shades).then(picks).then(wheel).then(sheets).catch(error => { console.error(error); process.exitCode = 1 })
