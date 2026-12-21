// Real client and gateway, invented bindings, no listener and no household commands.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function bounded(promise, task) {
  let timer
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('timeout during ' + task)), 10000)
      }),
    ])
  } finally {
    clearTimeout(timer)
  }
}

async function run() {
  const bundle = await script('room-level-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/room_levels/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  let completed = false
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    async function next() {
      const { done, value } = await bounded(stream.next(), 'level peer read')
      assert.ok(!done, 'level peer closed')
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
    const slider = key => page.getByTestId('level-' + key)
    const status = (key, phase) => page.locator('[data-testid="level-' + key + '"][data-status="' + phase + '"]').waitFor()
    const outside = (key, percent) => ({ type: 'outside', key, percent })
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
    const cdp = await page.context().newCDPSession(page)
    const touch = (type, box, percent) => cdp.send('Input.dispatchTouchEvent', {
      type,
      touchPoints: box ? [{ x: box.x + box.width * percent / 100, y: box.y + box.height / 2 }] : [],
    })
    const startDrag = async (key, from, to) => {
      const box = await slider(key).boundingBox()
      assert.ok(box.height >= 64 && box.width >= 64)
      await touch('touchStart', box, from)
      await touch('touchMove', box, to)
    }
    async function expectChange(key, percent) {
      calls++
      assert.deepEqual(await exchange([], [key + '.level', { percent }]), ['accepted'])
      await status(key, 'pending')
      if (calls === 1) {
        // A second display can report the intended level before this request
        // takes effect. Neither that nor a wrong level in our context confirms.
        assert.deepEqual(await exchange([outside(key, percent)]), [])
        assert.equal((await state()).model[key].attributes.brightness, Math.round(255 * percent / 100))
        await status(key, 'pending')
        assert.deepEqual(await exchange(['mismatch']), [])
        assert.equal((await state()).model[key].attributes.brightness, Math.round(255 * 12 / 100))
        await status(key, 'pending')
      }
      assert.deepEqual(await exchange(['deliver']), ['confirmed'])
      await status(key, 'confirmed')
      assert.equal(await slider(key).getAttribute('aria-valuenow'), String(percent))
    }
    const setLevel = async (key, percent) => {
      await startDrag(key, 10, percent)
      await exchange() // A preview must never be sent to the gateway.
      await touch('touchEnd')
      await expectChange(key, percent)
    }
    const deniedOnWire = async key => {
      await page.evaluate(key => window.driver.tryAction(key), key)
      assert.deepEqual(await exchange([], [key + '.level', { percent: 50 }]), ['rejected'])
    }

    await visit(views[0])
    const [light, denied, fan] = keys[views[0]]
    await status(light, 'ready')
    await status(denied, 'disabled')
    assert.ok(await slider(denied).isDisabled())
    await slider(denied).dispatchEvent('keydown', { key: 'ArrowRight' })
    await slider(denied).dispatchEvent('keyup', { key: 'ArrowRight' })
    await exchange()
    // Touch at compact and full viewport sizes still needs a usable, readable track.
    for (const [width, height] of [[1280, 720], [1728, 1072], [1920, 1080]]) {
      await page.setViewportSize({ width, height })
      const dimensions = await slider(light).evaluate(el => {
        const box = el.getBoundingClientRect()
        return { height: box.height, right: box.right, overflow: el.scrollWidth - el.clientWidth }
      })
      assert.ok(dimensions.height >= 64 && dimensions.right <= width + 1 && dimensions.overflow <= 1)
      assert.equal(await slider(light).getAttribute('role'), 'slider')
    }
    const epoch = (await state()).epoch
    for (const [index, args] of [{ percent: 101 }, { percent: 40, extra: true }].entries()) {
      assert.deepEqual(await exchange([{
        type: 'command', actionId: light + '.level', args, requestId: 'invalid-' + index, epoch,
      }]), ['rejected'])
    }
    await deniedOnWire(denied)
    await deniedOnWire(keys[views[1]][0])
    await startDrag(denied, 20, 70)
    await touch('touchEnd')
    await exchange()
    await startDrag(light, 10, 60)
    await touch('touchCancel')
    await exchange()
    await startDrag(light, 10, 80)
    assert.equal(await slider(light).getAttribute('data-preview'), '80')
    assert.equal(await slider(light).getAttribute('aria-valuenow'), '0')
    const before = (await state()).seq
    await exchange([outside(light, 45)])
    assert.equal((await state()).model[light].attributes.brightness, 115)
    await exchange([outside(light, 0)])
    assert.equal((await state()).seq, before + 2)
    assert.equal((await state()).model[light].state, 'off')
    await touch('touchEnd')
    await exchange()
    assert.equal(await slider(light).getAttribute('aria-valuenow'), '0')
    await startDrag(fan, 15, 60)
    await page.evaluate(() => window.driver.allow([]))
    await status(fan, 'disabled')
    await page.evaluate(ids => window.driver.allow(ids), capabilities)
    await status(fan, 'ready')
    await touch('touchEnd')
    await exchange()
    await startDrag(light, 10, 55)
    await visit(views[1])
    await status(keys[views[1]][0], 'ready')
    await touch('touchEnd')
    await exchange()
    assert.equal(await slider(light).count(), 0)
    await visit(views[0])
    assert.ok((await state()).epoch > epoch)
    assert.deepEqual(await exchange([{
      type: 'command', actionId: light + '.level', args: { percent: 45 }, requestId: 'old-epoch', epoch,
    }]), ['rejected'])
    await exchange([outside(fan, null)])
    await status(fan, 'unavailable')
    await deniedOnWire(fan)
    await exchange([outside(fan, 0)])
    await status(fan, 'ready')
    for (const [index, view] of views.entries()) {
      if (index) await visit(view)
      const [lamp, other, ceiling] = keys[view]
      await status(other, 'disabled')
      await setLevel(lamp, 30 + index)
      await setLevel(ceiling, 75)
    }
    await visit(views[0])
    await status(light, 'ready')
    assert.equal(await slider(light).getAttribute('aria-valuenow'), '30')
    await slider(light).press('ArrowRight')
    await expectChange(light, 31)
    await slider(fan).press('Home')
    await expectChange(fan, 0)
    await visit('home')
    assert.equal(await page.getByRole('slider').count(), 0)
    await deniedOnWire(light)
    assert.equal(calls, 26)
    assert.deepEqual(faults, [])
    completed = true
  } finally {
    peer.stdin.end()
    await browser.close()
    try {
      const result = await bounded(exit, 'level peer exit')
      if (completed) assert.deepEqual(result, [0, null])
    } catch (error) {
      if (peer.exitCode === null && peer.signalCode === null) peer.kill()
      if (completed) throw error
    }
  }
  console.log('12 rooms, 26 confirmed level changes. No commands on drag preview, cancellation or revoked access.')
}
run().catch(error => { console.error(error); process.exitCode = 1 })
