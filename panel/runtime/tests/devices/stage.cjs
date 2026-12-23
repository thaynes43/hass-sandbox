// One page with the real tiles, sheet and session, and the real gateway behind it on stdio. Synthetic state, no network.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')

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
    await page.evaluate(data => Object.assign(window, data) && true, { levels: grants, startRoom: room })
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
    }
    async function back() {
      await id('back').tap()
      await detail.waitFor({ state: 'hidden' })
      await quiet()
    }
    await exchange()
    const result = await check({ page, id, detail, keys, grants, exchange, quiet, touch, open, back })
    assert.deepEqual(faults, [])
    return result
  } finally {
    peer.stdin.end()
    await page.close()
    await exit
  }
}
module.exports = { stage }
