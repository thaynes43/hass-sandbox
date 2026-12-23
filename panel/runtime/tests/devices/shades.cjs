// The tilt keys of one shade, on its tile and in its sheet.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { stage } = require('./stage.cjs')

async function check({ page, id, detail, keys, quiet, places, tap, open, back }) {
  const stands = (s, current_position, current_tilt_position) => ({ device: 'shade', s, a: { current_position, current_tilt_position } })
  const key = name => id(`entry-${keys.shade}-${name}`)
  const tile = page.locator('.device-tile', { has: id('entry-' + keys.shade) })
  const enabled = async (...all) => Promise.all(all.map(locator => locator.isEnabled()))
  const onTile = [key('key_tilt_open'), key('key_tilt_close')]

  // Up, it comes down to tilt, as the original's key has it. A reading under the finger does not take the press back.
  await quiet([stands('open', 40, 0)])
  assert.deepEqual(await enabled(...onTile), [true, true], 'up, either key brings it down')
  assert.deepEqual(await Promise.all(onTile.map(async locator => (await locator.innerText()).trim())), ['Tilt Open', 'Tilt Close'])
  await tap(key('key_tilt_open'), { meanwhile: [stands('open', 41, 0)], command: ['key_tilt_open', {}], call: ['open_cover_tilt', null], then: stands('open', 41, 100) })
  // HA may say only the new tilt while the cloth is still on its way, so the tile says it until another place is reported.
  assert.match(await tile.innerText(), /Coming down to tilt…/)
  await quiet([stands('open', 41, 0)])
  assert.match(await tile.innerText(), /Coming down to tilt…/)
  assert.equal(await key('shade_stop').isEnabled(), true)
  await quiet([stands('closing', 41, 0)])
  assert.doesNotMatch(await tile.innerText(), /Coming down/)
  // Down, the tile says how far the slats are open, and the other key is what is left to do.
  await quiet([stands('closed', 0, 98)])
  assert.match(await tile.innerText(), /Closed · Tilt 98%/)
  assert.deepEqual(await enabled(...onTile), [false, true])
  await tap(key('key_tilt_close'), { command: ['key_tilt_close', {}], call: ['close_cover_tilt', null], then: stands('closed', 0, 0) })
  assert.match(await tile.innerText(), /Closed · 0%/, 'down, there is nothing to say of its way')

  // The words fit, and a shade that does not answer keeps every key where it was.
  for (const locator of onTile) assert.ok(await locator.evaluate(el => el.scrollWidth <= el.clientWidth), 'the words fit')
  const before = await places()
  await quiet([{ device: 'shade', s: 'unavailable' }])
  assert.deepEqual(await places(), before)
  assert.deepEqual(await enabled(...onTile), [false, false])
  await quiet([stands('closed', 0, 50)])

  await open('shade')
  const edge = await detail.locator('.slide.upright i').evaluate(el => { const { width, height } = getComputedStyle(el, '::after'); return [parseFloat(width), parseFloat(height)] })
  assert.ok(edge[0] >= 30 && edge[1] === 5, `the bright edge lies along the cloth: ${edge}`)
  const inSheet = [id('key_tilt_open'), id('key_tilt_close')]
  assert.deepEqual(await enabled(...inSheet), [true, true])
  await tap(inSheet[0], { command: ['key_tilt_open', {}], call: ['open_cover_tilt', null], then: stands('closed', 0, 99) })
  assert.equal(await id('device-tilt').inputValue(), '99')
  assert.equal(await detail.getByText(/^Not sent/).count(), 0)
  await back()
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    for (const [width, height] of [[1920, 1080], [1280, 720]]) await stage(browser, bundle, { width, height }, check)
    console.log('Tilt Open and Tilt Close of a single shade: one call each, and its keys keep their place.')
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
