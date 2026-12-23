// Slides on devices that report on their own meanwhile: a moving shade, a fading light, a volume changed elsewhere.
// Real tiles, sheet, session and gateway, real touches, synthetic state over stdio.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function run(width, height, bundle, browser) {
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
    let sent = 0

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
    /** Where a value is on a slider, or on a tile. */
    async function point(locator, percent) {
      const box = await locator.boundingBox()
      assert.ok(box, 'nothing to slide')
      const upright = await locator.evaluate(el => getComputedStyle(el).writingMode.startsWith('vertical'))
      return upright ? { x: box.x + box.width / 2, y: box.y + 8 + (box.height - 16) * (1 - percent / 100) }
        : { x: box.x + 8 + (box.width - 16) * percent / 100, y: box.y + box.height / 2 }
    }
    /** Slides through `path`. After each step the devices report, which must not touch what the finger shows. */
    async function slide(locator, path, reports, reading) {
      await touch('touchStart', await point(locator, path[0]))
      let held
      for (const [i, report] of reports.entries()) {
        await touch('touchMove', await point(locator, path[Math.min(i + 1, path.length - 1)]))
        held = await reading()
        await quiet([report].flat(), 'nothing is sent before the release')
        assert.equal(await reading(), held, `report ${i + 1} must not touch the slide`)
      }
      // The finger rests before it lets go. Let go in motion, Chromium flings and swallows the next tap.
      await new Promise(resolve => setTimeout(resolve, 80))
      return held
    }
    /** Lets go: one command with what the finger showed, one call to HA, and the device then follows it. */
    async function lands(op, args, call, proof) {
      await touch('touchEnd')
      const { commands, calls, results } = await exchange()
      assert.deepEqual({ commands, calls, results }, { commands: [[op, args]], calls: [call], results: ['accepted'] })
      sent++
      assert.deepEqual((await exchange([{ ...proof, ours: true }])).results, ['confirmed'])
      assert.equal(await page.getByText(/^Not sent/).count(), 0)
    }
    async function dropped(words) {
      await page.getByText(words, { exact: true }).waitFor()
      await touch('touchEnd')
      await quiet([], 'a dropped slide sends nothing')
      await page.getByText(words, { exact: true }).waitFor()
    }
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
    const at = (current_position, s) => ({ device: 'shade', a: { current_position }, ...(s && { s }) })
    const lit = (brightness, s) => ({ device: 'lamp', a: { brightness }, ...(s && { s }) })
    const loud = (volume_level, s) => ({ device: 'speaker', a: { volume_level }, ...(s && { s }) })
    const number = locator => async () => Number(await locator.inputValue())
    await exchange()

    // A shade on its way: every report is another position, and it can also arrive while the finger is down.
    const position = id('device-position')
    await open('shade')
    for (const [way, first, then] of [['opening', 32, [34, 37, 41]], ['closing', 68, [66, 61, 57]]]) {
      await quiet([at(first, way)])
      const held = await slide(position, [first, 50, 75, 82], then.map(p => at(p)), number(position))
      assert.match(await detail.innerText(), new RegExp(`${held}%\\s+Release to move`))
      await lands('position', { percent: held }, ['set_cover_position', { position: held }], at(held, 'opening'))
      await quiet([at(held - 9)])
      assert.equal(await position.inputValue(), String(held - 9), 'the shade shows its own way there')
      await quiet([at(held, 'open')])
      assert.equal(await position.inputValue(), String(held))
    }
    // It starts, turns and stops under the finger.
    let held = await slide(position, [80, 40, 25], [at(80, 'closing'), at(70, 'opening'), at(72, 'open')], number(position))
    await lands('position', { percent: held }, ['set_cover_position', { position: held }], at(held, 'open'))
    // Back to where the slide began, which is no longer where the shade is.
    held = await slide(position, [held, 60, held], [at(30, 'closing'), at(24)], number(position))
    await lands('position', { percent: held }, ['set_cover_position', { position: held }], { device: 'shade', s: 'opening' })
    // Let go exactly where a moving shade is now: that is where it is to stay.
    held = await slide(position, [20, 50, 50], [at(40, 'opening'), at(45)], number(position))
    await quiet([at(held)])
    await lands('position', { percent: held }, ['set_cover_position', { position: held }], at(held, 'open'))
    // At rest that is no change, and nothing is sent.
    await slide(position, [held, held], [at(held)], number(position))
    await touch('touchEnd')
    await quiet([], 'no change sends nothing')

    // As PowerView shades report: the goal at once, and the old tilt until they are read again.
    const stands = (state, current_position, current_tilt_position) => ({ device: 'shade', s: state, a: { current_position, current_tilt_position } })
    const tilt = id('device-tilt')
    const raised = detail.getByText('Close the shade to tilt', { exact: true })
    async function tilts(ready, state, height, angle) {
      await quiet([stands(state, height, angle)])
      const name = `${state} ${height}/${angle}`
      assert.equal(await tilt.isEnabled(), ready, name)
      assert.equal(await raised.count(), ready ? 0 : 1, name)
      assert.equal(await position.isEnabled(), true, name + ' keeps its position')
      if (ready) return
      await touch('touchStart', await point(tilt, 20))
      await touch('touchMove', await point(tilt, 70))
      await touch('touchEnd')
      await quiet([], name + ' sends no tilt')
    }
    await tilts(false, 'open', 40, 0)
    await tilts(false, 'open', 100, 0)
    await tilts(false, 'opening', 100, 98)
    await tilts(true, 'open', 50, 100)
    await tilts(true, 'closing', 0, 0)
    await tilts(true, 'closed', 0, 98)
    await tilts(true, 'closed', 0, 0)
    held = await slide(tilt, [10, 40, 70], [stands('closed', 0, 5), stands('closed', 0, 12)], number(tilt))
    await lands('tilt', { percent: held }, ['set_cover_tilt_position', { tilt_position: held }], stands('closed', 0, held))
    // Somebody opens it under the finger: that tilt would run it down again.
    await slide(tilt, [20, 60], [stands('closed', 0, 98)], number(tilt))
    await quiet([stands('opening', 100, 98)])
    await dropped('Not sent · Close the shade to tilt')
    // The same place again while it goes there, then Stop at rest.
    const middle = page.getByRole('button', { name: / to 50 percent open$/ })
    const tap = async locator => {
      const box = await locator.boundingBox()
      await touch('touchStart', { x: box.x + box.width / 2, y: box.y + box.height / 2 })
    }
    await quiet([stands('open', 80, 0)])
    await tap(middle)
    await lands('position', { percent: 50 }, ['set_cover_position', { position: 50 }], stands('opening', 50, 0))
    await tap(middle)
    await lands('position', { percent: 50 }, ['set_cover_position', { position: 50 }], stands('open', 50, 0))
    assert.equal(await middle.isEnabled(), false, 'a shade at rest at 50 is there')
    await tap(id('device-stop'))
    await touch('touchEnd')
    const { commands, calls, results } = await exchange()
    assert.deepEqual({ commands, calls, results }, { commands: [['shade_stop', {}]], calls: [['stop_cover', null]], results: ['accepted', 'confirmed'] }, 'at rest a Stop is done at once')
    sent++

    // A report that lands while the finger is on a button does not take the press back.
    async function pressed(testid, op, call, proof) {
      await quiet([at(31, 'opening')])
      const box = await id(testid).boundingBox()
      await touch('touchStart', { x: box.x + box.width / 2, y: box.y + box.height / 2 })
      await quiet([at(34)], 'nothing is sent before the release')
      await lands(op, {}, call, proof)
    }
    await pressed('device-stop', 'shade_stop', ['stop_cover', null], at(35, 'open'))
    await pressed('device-close', 'shade_close', ['close_cover', null], { device: 'shade', s: 'closing' })

    // The key of the very place it is passing keeps the shade there.
    await quiet([at(50, 'opening')])
    assert.equal(await middle.isEnabled(), true, 'a passing shade can be kept at 50')
    await tap(middle)
    await quiet([], 'nothing is sent before the release')
    await lands('position', { percent: 50 }, ['set_cover_position', { position: 50 }], at(50, 'open'))

    // Only a real reason drops a slide, and the sheet says which.
    await quiet([at(40, 'opening')])
    await slide(position, [40, 80], [at(44)], number(position))
    await quiet([{ device: 'shade', s: 'unavailable' }])
    await dropped('Not sent · Unavailable')
    await quiet([at(40, 'open')])
    await slide(position, [40, 80], [at(44)], number(position))
    assert.equal(await page.getByText(/^Not sent/).count(), 0, 'the next slide clears the words')
    await page.evaluate(() => window.driver.allow([]))
    await page.getByText('Not sent · Not allowed here', { exact: true }).waitFor()
    await page.evaluate(ids => window.driver.allow(ids), grants)
    await dropped('Not sent · Not allowed here')
    await slide(position, [40, 80], [at(47)], number(position))
    await touch('touchCancel')
    await page.getByText('Not sent · Try again', { exact: true }).waitFor()
    await quiet([], 'a slide that was cut off sends nothing')
    await back()

    // A light that fades, down to off, and one that a scene turns on under the finger.
    const level = id('device-level')
    await open('lamp')
    held = await slide(level, [50, 70, 85], [lit(110), lit(70), lit(20)], number(level))
    assert.match(await detail.innerText(), new RegExp(`${held}%\\s+Release to set`))
    const bright = percent => Math.floor((510 * percent + 100) / 200)
    await lands('level', { percent: held }, ['turn_on', { brightness: bright(held) }], lit(bright(held)))
    held = await slide(level, [85, 40, 30], [lit(90), { device: 'lamp', s: 'off' }], number(level))
    await lands('level', { percent: held }, ['turn_on', { brightness: bright(held) }], lit(bright(held), 'on'))
    const warmth = id('device-warmth')
    held = await slide(warmth, [20, 60, 80], [lit(100), { device: 'lamp', a: { color_temp_kelvin: 3003 } }, lit(120)], number(warmth))
    await lands('warmth', { step: held }, ['turn_on', { color_temp_kelvin: 2000 + held * 50 }], { device: 'lamp', a: { color_temp_kelvin: 2000 + held * 50 } })
    await back()

    // A volume that somebody changes elsewhere, and a player that stops meanwhile.
    const volume = id('device-volume')
    await open('speaker')
    held = await slide(volume, [30, 50, 62], [loud(0.4), loud(0.55, 'paused'), loud(0.1)], number(volume))
    await lands('volume', { percent: held }, ['volume_set', { volume_level: held / 100 }], loud(held / 100))
    await slide(volume, [60, 20], [loud(0.5)], number(volume))
    await quiet([{ device: 'speaker', s: 'off' }])
    await dropped('Not sent · Unavailable')
    await quiet([loud(0.5, 'playing')])
    await back()

    // The same slides on the tiles of the room.
    const shown = name => async () => /Release for (\d+)%/.exec(await id('entry-' + keys[name] + '-power').or(id('entry-' + keys[name])).last().locator('xpath=ancestor-or-self::div[contains(@class,"device-tile")]').innerText())?.[1]
    const tile = name => page.locator('.device-tile', { has: id('entry-' + keys[name]) })
    await quiet([lit(128, 'on')])
    held = Number(await slide(tile('lamp'), [30, 60, 80], [lit(100), lit(60), lit(30)], shown('lamp')))
    await lands('level', { percent: held }, ['turn_on', { brightness: bright(held) }], lit(bright(held)))
    held = Number(await slide(tile('lamp'), [30, 60, 40], [lit(100), { device: 'lamp', s: 'off' }], shown('lamp')))
    await lands('level', { percent: held }, ['turn_on', { brightness: bright(held) }], lit(bright(held), 'on'))
    await id(`entry-${keys.speaker}-volume`).tap()
    held = Number(await slide(tile('speaker'), [20, 40, 55], [loud(0.45), loud(0.7, 'paused')], shown('speaker')))
    await lands('volume', { percent: held }, ['volume_set', { volume_level: held / 100 }], loud(held / 100))
    await pressed(`entry-${keys.shade}-shade_stop`, 'shade_stop', ['stop_cover', null], at(35, 'open'))
    await slide(tile('lamp'), [30, 60], [lit(90)], shown('lamp'))
    await quiet([{ device: 'lamp', s: 'unavailable' }])
    await dropped('Not sent · Unavailable')
    await quiet([lit(128, 'on')])

    // The link goes in the middle of a slide.
    await open('shade')
    await slide(position, [40, 80], [at(51)], number(position))
    await page.evaluate(() => window.driver.drop())
    await page.getByText('Not sent · Connection lost', { exact: true }).waitFor()
    await touch('touchEnd')
    assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
    assert.deepEqual(faults, [])
    return sent
  } finally {
    peer.stdin.end()
    await page.close()
    await exit
  }
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    let sent = 0
    for (const [width, height] of [[1920, 1080], [1280, 720]]) sent += await run(width, height, bundle, browser)
    console.log(`${sent} slides and presses landed once each on devices that moved meanwhile; no reading touched one and every dropped slide said why.`)
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
