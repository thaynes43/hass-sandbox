// Synthetic image data crosses only the child's stdout and a disconnected browser context.
const { execFileSync } = require('node:child_process')
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function run() {
  const python = process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python'
  const { frames, cpuMs, peakKiB } = JSON.parse(execFileSync(python, ['panel/runtime/tests/media/frames.py'], {
    env: { PATH: process.env.PATH, PYTHONPATH: 'panel/gateway' },
    maxBuffer: 4_000_000,
  }))
  assert.equal(new Set(frames).size, 9)
  console.log('Nine synthetic stills, including generation and encoding', { cpuMs, peakKiB })
  const bundle = await script('camera-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    assert.match(browser.version(), /^134[.]/)
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true, offline: true })
    const faults = []
    page.setDefaultTimeout(5000)
    page.on('request', r => { if (!r.url().startsWith('blob:')) faults.push('unexpected request') })
    page.on('websocket', () => faults.push('unexpected socket'))
    page.on('pageerror', e => faults.push(e.message))
    await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
    await page.clock.pauseAt(new Date('2031-01-01T00:01:00Z'))
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    await page.evaluate(data => window.startGrid(data), frames)
    const audit = () => page.evaluate(() => window.audit())
    const tile = i => page.getByTestId('camera-feed' + i)
    const back = page.getByTestId('camera-back')
    await tile(8).waitFor()
    assert.equal(await page.locator('[data-testid^="camera-feed"]').count(), 9)
    for (let i = 0; i < 8; i++) {
      const img = tile(i).locator('img')
      await img.waitFor()
      await img.evaluate(el => el.decode())
      assert.deepEqual(await img.evaluate(el => [el.naturalWidth, el.naturalHeight]), [1920, 1080])
    }
    assert.equal((await audit()).calls.length, 9)
    await page.clock.fastForward(4999)
    assert.equal((await audit()).calls.length, 9)
    await page.clock.fastForward(1)
    await tile(8).locator('img').waitFor()
    await tile(8).locator('img').evaluate(el => el.decode())
    await tile(0).tap()
    await back.waitFor()
    await back.tap()
    await tile(1).tap()
    await back.waitFor()
    await page.clock.fastForward(60000)
    await back.waitFor({ state: 'hidden' })
    const snapshot = await audit()
    assert.deepEqual(snapshot.selected, ['feed0', null, 'feed1', null])
    assert.equal(snapshot.maxBusy, 1)
    assert.equal(snapshot.exits, 0)
    await page.clock.fastForward(60000)
    assert.equal((await audit()).exits, 1)
    await page.evaluate(() => window.stopGrid())
    const done = await audit()
    const last = new Map()
    for (const [id, time] of done.calls) {
      if (last.has(id)) assert.ok(time - last.get(id) >= 5000, 'camera refreshed early')
      last.set(id, time)
    }
    assert.equal(last.size, 9)
    assert.equal(done.urls, 0)
    await page.clock.fastForward(60000)
    assert.deepEqual(await audit(), done)
    assert.deepEqual(faults, [])
    console.log('Camera stills passed. Nine sources, refresh, recovery, selection and idle exit.')

    const photoAudit = () => page.evaluate(() => window.photoAudit())
    const photos = (idle, corrupt = false) => page.evaluate(
      args => window.showPhotos(...args), [frames.slice(0, 3), idle, corrupt],
    )
    async function seePhoto(index) {
      const image = page.locator('[data-testid="frame-photo"][data-photo="photo' + index + '"]')
      await image.waitFor()
      await image.evaluate(el => el.decode())
      // Verify actual content, independently of the displayed ID or generated URL.
      const red = await image.evaluate(el => {
        const ctx = document.createElement('canvas').getContext('2d')
        ctx.drawImage(el, 10, 10, 1, 1, 0, 0, 1, 1)
        return ctx.getImageData(0, 0, 1, 1).data[0]
      })
      assert.ok(Math.abs(red - (20 + 10 * index)) < 4, 'unexpected photo')
    }
    async function closePhotos() {
      await page.evaluate(() => window.stopPhotos())
      const end = await photoAudit()
      assert.equal(end.peak, 2)
      assert.equal(end.urls, 0)
      await page.clock.fastForward(60000)
      assert.deepEqual(await photoAudit(), end)
    }
    await photos(false)
    await seePhoto(0)
    assert.deepEqual((await photoAudit()).requested, ['photo0', 'photo1'])
    const old = await page.getByTestId('frame-photo').elementHandle()
    await page.clock.fastForward(14999)
    await seePhoto(0)
    await page.clock.fastForward(1)
    await seePhoto(1)
    await old.evaluate(el => el.dispatchEvent(new Event('error')))
    await old.dispose()
    await seePhoto(1)
    await page.getByTestId('frame-previous').tap()
    await seePhoto(0)
    await page.getByTestId('frame-next').tap()
    await seePhoto(1)
    await closePhotos()

    await photos(false, true)
    await seePhoto(0)
    await page.getByTestId('frame-next').tap()
    await page.getByTestId('frame-status').waitFor()
    assert.equal(await page.getByTestId('frame-photo').count(), 0)
    await page.getByTestId('frame-next').tap()
    await seePhoto(2)
    await closePhotos()

    await photos(true)
    await seePhoto(0)
    assert.equal(await page.getByTestId('frame-next').count(), 0)
    await page.touchscreen.tap(40, 40)
    const target = page.getByTestId('home-target')
    await target.waitFor()
    await page.clock.fastForward(500)
    assert.equal((await photoAudit()).wakes, 1)
    assert.equal((await photoAudit()).taps, 0)
    assert.equal((await photoAudit()).urls, 0)
    await page.touchscreen.tap(40, 40)
    assert.equal((await photoAudit()).taps, 1, 'the next tap does reach Home')
    await closePhotos()
    assert.deepEqual(faults, [])
    console.log('Photo frame passed. Bounded preload, rotation, navigation, corrupt input, wake and cleanup.')
  } finally {
    await browser.close()
  }
}

run().catch(e => { console.error(e.stack); process.exitCode = 1 })
