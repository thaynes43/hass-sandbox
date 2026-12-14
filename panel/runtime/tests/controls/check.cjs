// The isolated browser is given a test bundle directly. No route or listener is installed.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const { once } = require('node:events')
const { chromium } = require('playwright')
const { resolve } = require('node:path')
const { pathToFileURL } = require('node:url')

async function script() {
  const root = resolve('panel/client')
  const { createRequire } = require('node:module')
  const fromClient = createRequire(resolve(root, 'package.json'))
  const { build } = await import(pathToFileURL(fromClient.resolve('vite')))
  const config = await build({
    root, logLevel: 'error',
    build: {
      write: false, minify: false,
      lib: { entry: resolve(root, 'tests/control-driver.ts'), formats: ['iife'], name: 'lab' },
    },
  })
  const outputs = (Array.isArray(config) ? config : [config]).flatMap((result) => result.output)
  const code = outputs.filter(item => item.type === 'chunk')
  assert.equal(code.length, 1)
  assert.deepEqual(code[0].imports, [])
  return { js: code[0].code, css: outputs.filter(item => item.fileName.endsWith('.css')).map(item => item.source).join('\n') }
}

async function run() {
  const bundle = await script()
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/controls/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  try {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true, offline: true })
    page.setDefaultTimeout(5000)
    const faults = []
    page.on('request', () => faults.push('unexpected request'))
    page.on('websocket', () => faults.push('unexpected socket'))
    page.on('pageerror', e => faults.push(e.message))
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    assert.match(browser.version(), /^134[.]/)
    const state = () => page.evaluate(() => window.driver.state())
    async function exchange(step) {
      const batch = await page.evaluate(() => window.driver.drain())
      if (step) batch.push(step)
      peer.stdin.write(JSON.stringify(batch) + '\n')
      const { done, value } = await stream.next()
      assert.ok(!done, 'test peer closed')
      const { frames, calls } = JSON.parse(value)
      await page.evaluate(data => window.driver.receive(data), frames)
      assert.deepEqual(faults, [])
      return { calls, results: frames.filter(f => f.type === 'result').map(f => f.status) }
    }

    // Gateway deadlines use fake time. Browser timers must not compete with them on busy runners.
    await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
    await page.clock.pauseAt(new Date('2031-01-01T00:00:05Z'))
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    await exchange()
    assert.equal((await state()).viewId, 'rooms/kitchen')
    assert.equal((await state()).controlsEnabled, true)
    await exercise(page, state, exchange)
    assert.deepEqual(faults, [])
  } finally {
    peer.stdin.end()
    await browser.close()
    assert.deepEqual(await exit, [0, null])
  }
}

run().catch(e => { console.error(e.stack); process.exitCode = 1 })

async function exercise(page, state, exchange) {
  const button = key => page.getByTestId('room-control-' + key)
  const status = (key, phase) => page.locator(`[data-control="${key}"][data-status="${phase}"]`).waitFor()
  let calls = 0
  for (const key of ['lamp', 'switch', 'fan', 'scene']) {
    const scene = key === 'scene'
    const action = scene ? 'scene.activate' : key + '.set'
    await status(key, 'ready')
    await button(key).tap()
    await status(key, 'pending')
    assert.equal(await button(key).isDisabled(), true)
    assert.deepEqual((await state()).pendingActions, [action])
    // A second click on the disabled button cannot submit a second command.
    await button(key).evaluate(el => el.click())
    assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
    await status(key, 'pending')
    if (!scene) assert.equal((await state()).model[key].on, false)
    const released = await exchange('deliver')
    if (scene) {
      assert.deepEqual(released, { calls, results: [] })
      await status(key, 'pending')
      assert.deepEqual(await exchange('expire'), { calls, results: ['error'] })
      await status(key, 'fault')
      assert.equal(await button(key).getAttribute('data-reason'), 'error')
    } else {
      assert.deepEqual(released, { calls, results: ['confirmed'] })
      await status(key, 'confirmed')
      assert.equal((await state()).model[key].on, true)
      assert.equal(await button(key).getAttribute('data-on'), 'true')
    }
    assert.deepEqual((await state()).pendingActions, [])
  }
  // Exercise the opposite direction, including the actual resolved service and target.
  await button('lamp').tap()
  assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
  await status('lamp', 'pending')
  assert.deepEqual(await exchange('deliver'), { calls, results: ['confirmed'] })
  await status('lamp', 'confirmed')
  assert.equal(await button('lamp').getAttribute('data-on'), 'false')
  await page.evaluate(() => window.driver.deny())
  assert.deepEqual(await exchange(), { calls: 5, results: ['rejected'] })
  assert.equal((await state()).feedback.reason, 'rejected')
  await page.evaluate(() => window.driver.stop())
  console.log('Room controls passed. Four confirmed power changes, one unconfirmed scene and one rejected intent.')
}
