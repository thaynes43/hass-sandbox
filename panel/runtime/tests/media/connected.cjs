// The camera route is mounted only by the synthetic peer on loopback.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function check() {
  const bundle = await script('camera-connected.ts')
  const python = process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python'
  const child = spawn(python, ['panel/runtime/tests/media/peer.py'], {
    env: { PATH: process.env.PATH, PYTHONPATH: 'panel/gateway' },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(child, 'exit')
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]()
  async function read() {
    const { value, done } = await lines.next()
    assert(!done, 'camera peer closed')
    return JSON.parse(value)
  }
  async function audit() {
    child.stdin.write('audit\n')
    return read()
  }
  let browser
  try {
    const { origin } = await read()
    assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/)
    browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
    assert.match(browser.version(), /^134[.]/)
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true })
    const failures = [], fetched = new Set()
    page.setDefaultTimeout(8000)
    page.on('pageerror', () => failures.push('page error'))
    page.on('websocket', ws => {
      if (ws.url() !== origin.replace('http:', 'ws:') + '/ws') failures.push('unexpected socket')
      ws.on('framesent', ({ payload }) => {
        if (!['hello', 'view', 'heartbeat'].includes(JSON.parse(String(payload)).type)) failures.push('unexpected message')
      })
    })
    await page.route('**/*', route => {
      const url = route.request().url()
      if (url === origin + '/' || url.startsWith(origin + '/media/cameras')) return route.continue()
      failures.push('external request')
      return route.abort()
    })
    page.on('response', response => {
      if (!response.url().startsWith(origin + '/media/cameras')) return
      if (!response.headers()['cache-control']?.includes('no-store')) failures.push('cacheable response')
      if (response.status() === 200) {
        if (response.headers()['content-type'] !== 'image/jpeg') failures.push('unexpected type')
        fetched.add(response.url())
      }
    })
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 })
    await page.goto(origin + '/')
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    const first = await page.evaluate(async () => {
      const socket = new WebSocket(location.origin.replace('http:', 'ws:') + '/ws')
      window.socket = socket
      const snapshot = new Promise((resolve, reject) => {
        socket.onclose = () => reject(Error('closed before snapshot'))
        socket.onmessage = event => {
          const data = JSON.parse(event.data)
          if (data.type === 'heartbeat') socket.send(event.data)
          if (data.type === 'snapshot' && data.available) resolve(data)
        }
      })
      socket.onopen = () => socket.send(JSON.stringify({ type: 'hello', version: 1, viewId: 'home', requestId: 'grid' }))
      const { epoch, model } = await snapshot
      const cameras = Object.entries(model).filter(([, e]) => e.group === 'cameras' && e.kind === 'camera')
        .map(([id, e]) => ({ id, label: e.label }))
      window.gridInput = { epoch, cameras }
      return { count: cameras.length, clean: !JSON.stringify(model).includes('camera.synthetic_') }
    })
    assert.deepEqual(first, { count: 9, clean: true })
    const denied = async () => {
      const result = await page.evaluate(async () => {
        const res = await fetch('/media/cameras/feed0', { headers: { 'X-Panel-Epoch': String(window.gridInput.epoch) } })
        return { status: res.status, type: res.headers.get('content-type') }
      })
      assert.ok(result.status >= 400 && result.status < 500 && result.type !== 'image/jpeg')
    }
    await denied()
    assert.equal((await audit()).reads, 0)
    await page.evaluate(async () => {
      const { epoch, cameras } = window.gridInput
      window.stopGrid = await window.openCameras(document.body, epoch, cameras, () => {})
    })
    for (let i = 0; i < 9; i++) {
      const image = page.getByTestId('camera-feed' + i).locator('img')
      await image.waitFor()
      const result = await image.evaluate(async el => {
        await el.decode()
        const ctx = document.createElement('canvas').getContext('2d')
        ctx.drawImage(el, 10, 10, 1, 1, 0, 0, 1, 1)
        return [el.naturalWidth, el.naturalHeight, ctx.getImageData(0, 0, 1, 1).data[0]]
      })
      assert.deepEqual(result.slice(0, 2), [1920, 1080])
      assert.ok(Math.abs(result[2] - (20 + 10 * i)) < 4)
    }
    assert.equal(fetched.size, 9)
    const live = await audit()
    assert.equal(live.scope, 9)
    assert.equal(live.sessions, 1)
    assert.ok(live.reads >= 9)
    await page.getByTestId('camera-feed3').tap()
    await page.getByTestId('cameras-expanded').locator('img').waitFor()
    await page.getByTestId('camera-back').tap()
    await page.evaluate(async () => { await window.stopGrid(); await window.stopGrid() })
    assert.equal(await page.getByTestId('cameras').count(), 0)
    await denied()
    const done = await audit()
    assert.equal(done.scope, 0)
    assert.equal(done.commands, 0)
    assert.deepEqual(failures, [])
    // A disconnect must release an active subscription on its own, before
    // any subsequent request can cause a scope refresh.
    const subscribe = () => page.evaluate(async () => {
      const res = await fetch('/media/cameras', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ epoch: window.gridInput.epoch, keys: ['feed0'] }),
      })
      return res.status
    })
    assert.equal(await subscribe(), 204)
    assert.equal((await audit()).scope, 1)
    await page.evaluate(() => new Promise(resolve => {
      window.socket.onclose = () => resolve()
      window.socket.close()
    }))
    const closed = await audit()
    assert.equal(closed.scope, 0)
    assert.equal(await subscribe(), 403)
    await denied()
    const after = await audit()
    assert.equal(after.scope, 0)
    assert.equal(after.commands, 0)
    assert.equal(after.reads, done.reads)
    assert.deepEqual(failures, [])
    console.log('Scoped grid passed in Chromium 134', { tiles: fetched.size, reads: done.reads, commands: done.commands })
  } finally {
    if (child.exitCode === null && child.stdin.writable) child.stdin.end('finish\n')
    if (browser) await browser.close()
    const [code] = await exit
    assert.equal(code, 0, 'camera peer exit')
  }
}
check().catch(error => { console.error(error.stack); process.exitCode = 1 })
