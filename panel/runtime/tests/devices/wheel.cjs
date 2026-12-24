// The color wheel of one light, under a finger. Synthetic state over stdio only.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { stage } = require('./stage.cjs')

async function check({ page, id, detail, exchange, quiet, touch, places, tap, open, back }) {
  const lamp = (hs_color, more) => ({ device: 'lamp', a: { supported_color_modes: ['color_temp', 'hs'], color_mode: 'hs', hs_color, ...more } })
  await quiet([lamp([220, 60])])
  await open('lamp')
  const wheel = id('device-color'), knob = wheel.locator('i')
  const box = await wheel.boundingBox(), { width, height } = page.viewportSize()
  assert.ok(box.width >= 250 && Math.abs(box.width - box.height) < 1, `a round wheel that a finger can aim on: ${JSON.stringify(box)}`)
  assert.ok(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= height, 'all of it is on show')
  /** The place `far` of the way to the edge, clockwise from the top. */
  const at = (degrees, far) => {
    const turn = degrees * Math.PI / 180, reach = far * box.width / 2
    return { x: box.x + box.width / 2 + Math.sin(turn) * reach, y: box.y + box.height / 2 - Math.cos(turn) * reach }
  }
  const shows = () => wheel.getAttribute('aria-valuetext')
  /** How far the middle of the mark is from the finger. */
  const off = async ({ x, y }) => {
    // The mark is drawn by ::after, which has no box of its own. Its place follows from the same numbers.
    const [turn, far] = await knob.evaluate(el => [parseFloat(el.style.rotate), Number(el.style.getPropertyValue('--far'))])
    const spot = at(turn, far)
    return Math.hypot(spot.x - x, spot.y - y)
  }
  /** What one lift of the finger sends, and the lamp's answer. */
  async function lift(hs_color) {
    const before = await places()
    await touch('touchEnd')
    const { commands, calls } = await exchange()
    assert.deepEqual([commands.length, calls], [1, [['turn_on', { hs_color }]]], 'one lift is one command')
    assert.deepEqual((await exchange([{ ...lamp(hs_color), ours: true }])).results, ['confirmed'])
    assert.deepEqual(await places(), before, 'nothing moves')
  }

  // A tap is one color. It goes out when the finger lifts, once.
  await touch('touchStart', at(90, .7))
  await quiet([], 'nothing is sent before the release')
  assert.ok(await off(at(90, .7)) < 8, 'the mark is under the finger')
  await lift([90, 60])
  await page.clock.runFor(1000)
  await quiet([], 'and nothing after it')

  // A slide shows every color on the way and sends the last one, so the lamp does not flicker through the others.
  await touch('touchStart', at(90, .7))
  const seen = new Set()
  for (let turn = 100; turn <= 200; turn += 10) {
    await touch('touchMove', at(turn, .7))
    await quiet([], 'a slide sends nothing on its way')
    seen.add(await shows())
  }
  assert.equal(seen.size, 11, 'the mark follows the finger')
  // Off the wheel it goes on along the edge, also far down the sheet: the sheet stays, and the slide with it.
  for (const [turn, far] of [[210, 1.2], [180, 1.6], [150, 1.4]]) {
    await touch('touchMove', at(turn, far))
    await quiet()
    assert.equal(await shows(), `Hue ${turn} degrees, strength 100%`)
    assert.ok(await off(at(turn, 1)) < 1, 'the mark stays on the edge')
  }
  assert.ok(await detail.isVisible())
  // A report meanwhile waits: the mark stays with the finger.
  await quiet([lamp([10, 20])])
  assert.equal(await shows(), 'Hue 150 degrees, strength 100%')
  await lift([150, 100])
  await page.clock.runFor(1000)
  await quiet()

  // The middle is white and as wide as a key: anywhere within 24 px of it, whatever the direction.
  for (let turn = 0; turn < 360; turn += 45) {
    await touch('touchStart', at(turn, 0))
    const { x, y } = at(turn, 0), rad = turn * Math.PI / 180
    await touch('touchMove', { x: x + Math.sin(rad) * 24, y: y - Math.cos(rad) * 24 })
    assert.match(await shows(), /strength 0%$/, `24 px off the middle, towards ${turn}`)
    assert.equal(await knob.evaluate(el => el.style.getPropertyValue('--far')), '0', 'the mark is in the middle')
    await touch('touchMove', at(150, 1))
    await touch('touchEnd')
    await quiet([], 'back where the lamp already is, there is nothing to send')
    await page.clock.runFor(500)
    await quiet()
  }
  // Right beside the middle it is a color again, the palest there is.
  await touch('touchStart', at(60, .25))
  assert.equal(await shows(), 'Hue 60 degrees, strength 10%')
  await touch('touchMove', at(60, .05))
  await lift([60, 0])
  await page.clock.runFor(1000)
  await quiet()

  // The lamp goes away under the finger: nothing is sent, and the sheet says so.
  await touch('touchStart', at(300, .7))
  await quiet([{ device: 'lamp', s: 'unavailable' }])
  assert.match(await detail.getByRole('status').innerText(), /^Not sent/)
  await touch('touchMove', at(320, .7))
  await touch('touchEnd')
  await quiet([], 'what was cut off never goes out')
  assert.equal(await wheel.getAttribute('aria-disabled'), 'true')
  await quiet([{ device: 'lamp', s: 'on' }, lamp([60, 0])])
  await page.clock.runFor(1000)
  await quiet()

  // By the keyboard as well: the arrows turn it and make it stronger, and the key's release sends.
  await wheel.focus()
  await page.keyboard.down('ArrowUp')
  assert.equal(await shows(), 'Hue 60 degrees, strength 10%')
  await quiet()
  await page.keyboard.up('ArrowUp')
  assert.deepEqual((await exchange()).calls, [['turn_on', { hs_color: [60, 10] }]])
  await exchange([{ ...lamp([60, 10]), ours: true }])

  // A color that the lamp never shows says so, and the mark goes back to where the lamp is.
  const swatch = detail.getByRole('group', { name: 'Favorite colors' }).getByRole('button')
  for (const box of await swatch.evaluateAll(all => all.map(el => { const { width, height } = el.getBoundingClientRect(); return [width, height] }))) {
    assert.ok(Math.min(...box) >= 48, 'a favorite is a full touch target')
  }
  await touch('touchStart', at(0, .9))
  await touch('touchEnd')
  assert.equal((await exchange()).calls.length, 1)
  assert.equal(await wheel.getAttribute('aria-disabled'), 'true', 'one at a time')
  const told = () => detail.getByRole('status').innerText()
  assert.equal(await told(), 'Updating…')
  for (let second = 0; second < 12 && await told() === 'Updating…'; second++) {
    await page.clock.runFor(1000)
    await quiet()
  }
  assert.match(await told(), /^No confirmation$/)
  assert.equal(await shows(), 'Hue 60 degrees, strength 10%')
  await back()
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    for (const [width, height] of [[1920, 1080], [1280, 720]]) await stage(browser, bundle, { width, height }, check)
    console.log('The color wheel followed the finger past its edge and sent one color per lift.')
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
