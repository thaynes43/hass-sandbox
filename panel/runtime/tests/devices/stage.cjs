// One page with the real tiles, sheet and session, and the real gateway behind it on stdio. Synthetic state, no network.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { legible } = require('../legible.cjs')

/** Opens the room of `moving_peer.py` and hands the page to `check`. */
async function stage(browser, bundle, { width, height }, check) {
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/devices/moving_peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel', PATH: process.env.PATH }, stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  const page = await browser.newPage({ viewport: { width, height }, hasTouch: true, offline: true })
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    const next = async () => {
      const { done, value } = await stream.next()
      assert.ok(!done, 'moving peer closed')
      return JSON.parse(value)
    }
    const { room, keys, grants } = await next()
    page.setDefaultTimeout(5000)
    const faults = []
    page.on('pageerror', error => faults.push(error.message))
    page.on('request', () => faults.push('network request'))
    await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
    await page.clock.pauseAt(new Date('2031-01-01T00:01:00Z'))
    await page.evaluate(data => Object.assign(window, data) && true, { startRoom: room })
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    const id = name => page.getByTestId(name)
    const detail = id('device-detail')

    // One round trip. `reports` reach the display after what it sent has reached the gateway.
    async function exchange(reports = []) {
      const batch = await page.evaluate(() => window.driver.drain())
      peer.stdin.write(JSON.stringify([...batch, ...reports]) + '\n')
      const { frames, calls } = await next()
      await page.evaluate(frames => window.driver.receive(frames), frames)
      assert.deepEqual(faults, [])
      return { commands: batch.filter(f => f.type === 'command').map(f => [f.actionId.split('.')[1], f.args]), calls,
        results: frames.filter(f => f.type === 'result').map(f => f.status) }
    }
    const quiet = async (reports, why) => assert.deepEqual((await exchange(reports)).commands, [], why)
    const cdp = await page.context().newCDPSession(page)
    const touch = (type, point) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: point ? [point] : [] })
    async function open(name) {
      await id('entry-' + keys[name]).tap()
      await detail.waitFor()
      await quiet()
      assert.deepEqual(await legible(page.locator('.detail')), [], name)
    }
    async function back() {
      await id('back').tap()
      await detail.waitFor({ state: 'hidden' })
      await quiet()
    }
    /** The place of every key and slider on show: in the sheet while it is open, or else in the room. */
    const places = () => page.locator('.room').evaluate(room => [...(room.querySelector('[data-testid="device-detail"]') ?? room).querySelectorAll('button, .slide')]
      .map(el => { const { x, y, width, height } = el.getBoundingClientRect(); return [x, y, width, height] }))
    /** One real tap. The device reports `meanwhile`, under the finger, and `then` once the command has left. */
    async function tap(locator, { meanwhile = [], command, call, answers = ['accepted'], then }) {
      const box = await locator.boundingBox()
      assert.ok(box && box.width >= 48 && box.height >= 48, 'a full touch target')
      const before = await places()
      await touch('touchStart', { x: box.x + box.width / 2, y: box.y + box.height / 2 })
      await quiet(meanwhile, 'nothing is sent before the release')
      await touch('touchEnd')
      const { commands, calls, results } = await exchange()
      assert.deepEqual({ commands, calls, results }, { commands: [command], calls: [call], results: answers })
      assert.deepEqual(await places(), before, 'no key moves with a press')
      if (then) assert.deepEqual((await exchange([{ ...then, ours: true }])).results, ['confirmed'])
    }
    await exchange()
    const result = await check({ page, id, detail, keys, grants, exchange, quiet, touch, places, tap, open, back })
    assert.deepEqual(faults, [])
    return result
  } finally {
    peer.stdin.end()
    await page.close()
    await exit
  }
}
module.exports = { stage }
if (require.main === module) throw new Error('This file only helps other checks. It runs nothing by itself.')
