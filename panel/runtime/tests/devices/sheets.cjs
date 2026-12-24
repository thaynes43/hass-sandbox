// Every kind of device sheet, in the width that the room gives it: whole words, and no key over another.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { legible } = require('../legible.cjs')
const { script } = require('../test-bundle.cjs')
const { stage } = require('./stage.cjs')

const effects = ['blink', 'breathe', 'candle', 'channel_change', 'colorloop', 'cosmos', 'enchant', 'finish_effect', 'fireplace', 'glisten',
  'none', 'okay', 'opal', 'prism', 'sparkle', 'stop_effect', 'sunbeam', 'sunrise', 'sunset', 'underwater']
const lamp = (modes, more) => ({
  device: 'lamp', s: 'on',
  a: { supported_color_modes: modes, color_mode: modes[0], brightness: 255, color_temp_kelvin: null, hs_color: null, supported_features: 0, effect_list: [], ...more },
})
const some = names => ({ supported_features: 44, effect_list: names })
const warm = { color_temp_kelvin: 2703 }, blue = { hs_color: [220, 60] }
const LAMPS = {
  'on and off': lamp(['onoff'], { brightness: null }),
  brightness: lamp(['brightness']),
  warmth: lamp(['color_temp'], warm),
  color: lamp(['hs'], blue),
  'color and warmth': lamp(['color_temp', 'xy'], { color_mode: 'xy', ...blue }),
  effects: lamp(['color_temp', 'xy'], { ...warm, hs_color: [28, 65], ...some(effects) }),
  'a group': lamp(['color_temp', 'xy'], { ...warm, ...blue, ...some(['none', 'candle']), entity_id: ['light.synthetic_one', 'light.synthetic_two'] }),
}
const cover = '/api/media_player_proxy/media_player.synthetic_speaker?token=synthetic&cache=0123456789abcdef'

/** `look` may photograph each of them. */
async function check({ page, id, detail, quiet, places, open, back }, look) {
  const sheet = page.locator('.detail')
  async function reads(name) {
    assert.deepEqual(await legible(sheet), [], `${name} at ${page.viewportSize().width}`)
    await look?.(name)
  }
  for (const [name, reported] of Object.entries(LAMPS)) {
    await quiet([reported])
    await open('lamp')
    assert.equal(await detail.locator('[aria-expanded]').count(), name === 'effects' ? 1 : 0)
    // A light that is only switched has no brightness to show, and its tile and sheet offer none.
    const plain = name === 'on and off'
    assert.equal(await detail.locator('.meter').count(), plain ? 0 : 1, name)
    assert.equal(/Brightness/.test(await detail.innerText()), !plain)
    const wheel = await id('device-color').count()
    assert.equal(wheel, /color|effects|group/.test(name) ? 1 : 0, name)
    // Beside a full brightness slide and keys, the wheel stays as large as the original's.
    if (wheel) assert.ok((await id('device-color').boundingBox()).width >= 319, name)
    await reads(name)
    if (name === 'effects') {
      const beside = () => detail.locator('.meter, .colors').evaluateAll(all => all.map(el => el.getBoundingClientRect().height))
      const before = await beside()
      await detail.locator('[aria-expanded]').tap()
      await reads('effects open')
      // The list may be longer than the display. The wheel and the brightness beside it stay in view.
      const [meter, colors] = await beside(), end = await sheet.evaluate(el => el.getBoundingClientRect().bottom)
      assert.ok(meter <= 480 && colors === before[1], 'they do not grow with the list')
      for (const part of ['.meter', '.colors']) {
        const { y, height } = await detail.locator(part).boundingBox()
        assert.ok(y >= 0 && y + height <= end, part + ' is on show')
      }
    }
    await quiet([{ device: 'lamp', s: 'off' }])
    await reads(name + ', off')
    await quiet([{ device: 'lamp', s: 'unavailable' }])
    await reads(name + ', gone')
    await back()
  }

  await open('speaker')
  await reads('a speaker')
  // The cover's place is there without one, with the speaker's drawing in it, so a cover that comes, fails or goes moves no key.
  const steady = await places()
  assert.equal(await detail.locator('.sleeve svg').count(), 1)
  await quiet([{ device: 'speaker', a: { entity_picture: cover } }])
  assert.equal(await detail.locator('.sleeve svg').count(), 1)
  assert.deepEqual(await places(), steady)
  await reads('a speaker with a cover')
  await quiet([{ device: 'speaker', s: 'unavailable' }])
  assert.equal(await detail.locator('.sleeve svg').count(), 1)
  await reads('a speaker, gone')
  await back()

  for (const name of ['tv', 'fan', 'shade']) {
    await open(name)
    await reads(name)
    const list = detail.locator('[aria-expanded]')
    if (await list.count()) {
      await list.tap()
      await reads(name + ' open')
    }
    await quiet([{ device: name, s: 'unavailable' }])
    await reads(name + ', gone')
    await back()
  }
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    for (const [width, height] of [[1920, 1080], [1280, 720]]) await stage(browser, bundle, { width, height }, check)
    console.log('Every device sheet reads in whole words, and no key covers another.')
  } finally { await browser.close() }
}
module.exports = { check, main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
