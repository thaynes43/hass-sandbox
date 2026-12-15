// Real client and gateway, invented bindings, no listener and no household commands.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function run() {
  const bundle = await script('room-power/driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/room_power/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    async function next() {
      const { done, value } = await stream.next()
      assert.ok(!done, 'power peer closed')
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
    await page.evaluate(data => Object.assign(window, data) && true, { powers: capabilities, startRoom: views[0] })
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    let calls = 0
    const state = () => page.evaluate(() => window.driver.state())
    const button = key => page.getByTestId('power-' + key)
    const status = (key, phase) => page.locator('[data-testid="power-' + key + '"][data-status="' + phase + '"]').waitFor()
    const outside = (key, state) => ({ type: 'outside', key, state })
    async function exchange(extra = [], expected = null) {
      const batch = await page.evaluate(() => window.driver.drain())
      const commands = batch.filter(frame => frame.type === 'command')
      assert.deepEqual(commands.map(c => [c.actionId, c.args]), expected ? [expected] : [])
      peer.stdin.write(JSON.stringify([...batch, ...extra]) + '\n')
      const result = await next()
      assert.equal(result.calls, calls)
      await page.evaluate(frames => window.driver.receive(frames), result.frames)
      assert.deepEqual(faults, [])
      return result.frames.filter(frame => frame.type === 'result').map(frame => frame.status)
    }
    async function visit(view) {
      await page.evaluate(view => window.driver.visit(view), view)
      await exchange()
      assert.equal((await state()).viewId, view)
      assert.ok((await state()).controlsEnabled)
    }
    async function press(key, on, gesture = () => button(key).tap()) {
      await gesture()
      calls++
      assert.deepEqual(await exchange([], [key + '.set', { on }]), ['accepted'])
      await status(key, 'pending')
      assert.deepEqual(await exchange(['deliver']), ['confirmed'])
      await status(key, 'confirmed')
      assert.equal(await button(key).getAttribute('data-on'), String(on))
    }

    await visit(views[0])
    const [light, denied, outlet, fan] = keys[views[0]]
    await status(light, 'ready')
    await status(denied, 'disabled')
    assert.ok(await button(denied).isDisabled())
    async function deniedOnWire(key) {
      await page.evaluate(key => window.driver.tryAction(key), key)
      assert.deepEqual(await exchange([], [key + '.set', { on: true }]), ['rejected'])
    }
    const epoch = (await state()).epoch
    assert.deepEqual(await exchange([{
      type: 'command', actionId: light + '.set', args: { on: true, unexpected: true },
      requestId: 'extra-field', epoch,
    }]), ['rejected'])
    await deniedOnWire(denied)
    await deniedOnWire(keys[views[1]][0])
    const point = await button(light).boundingBox()
    const x = point.x + point.width / 2, y = point.y + point.height / 2
    const cdp = await page.context().newCDPSession(page)
    const down = () => cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
    const up = () => cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await down()
    await exchange([outside(light, 'on')])
    assert.equal(await button(light).getAttribute('data-on'), 'true')
    await up()
    await exchange()
    await button(light).focus()
    await page.keyboard.down('Space')
    const before = (await state()).seq
    await exchange([outside(light, 'off'), outside(light, 'on')])
    assert.equal((await state()).seq, before + 2)
    assert.equal((await state()).model[light].state, 'on')
    await page.keyboard.up('Space')
    await exchange()
    await down()
    await page.evaluate(() => window.driver.allow([]))
    await status(light, 'disabled')
    await page.evaluate(ids => window.driver.allow(ids), capabilities)
    await status(light, 'ready')
    await up()
    await exchange()
    await down()
    await visit(views[1])
    await status(keys[views[1]][0], 'ready')
    assert.equal(await button(light).count(), 0)
    await up()
    await exchange()
    await visit(views[0])
    assert.ok((await state()).epoch > epoch)
    assert.deepEqual(await exchange([{
      type: 'command', actionId: light + '.set', args: { on: false },
      requestId: 'old-epoch', epoch,
    }]), ['rejected'])
    await press(light, false, async () => {
      await down()
      await exchange([outside(denied, 'on')])
      await up()
    })
    await press(outlet, true, () => button(outlet).press('Space'))
    await press(fan, true)
    for (const [i, view] of views.entries()) {
      if (i) await visit(view)
      const [key, other] = keys[view]
      await status(other, 'disabled')
      assert.equal(await button(key).getAttribute('data-on'), 'false')
      await press(key, true)
    }
    await visit('home')
    assert.equal(await page.locator('button[data-testid^="power-"]').count(), 0)
    await deniedOnWire(light)
    assert.equal(calls, 15)
    assert.deepEqual(faults, [])
    console.log('12 room routes, 15 exact correlated calls, stale gestures and out-of-scope requests refused')
  } finally {
    peer.stdin.end()
    await browser.close()
    assert.deepEqual(await exit, [0, null])
  }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
