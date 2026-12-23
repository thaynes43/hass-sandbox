// A TV and a speaker in a room: off, the volume in steps, and keys that keep their place.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { stage } = require('./stage.cjs')

async function check({ page, id, detail, exchange, quiet, touch, open, back }) {
  let sent = 0
  const tv = (a, s) => ({ device: 'tv', ...(a && { a }), ...(s && { s }) })
  /** The place of every key and slider of the sheet. */
  const places = () => detail.locator('button, .slide').evaluateAll(all => all.map(el => {
    const { x, y, width, height } = el.getBoundingClientRect()
    return [x, y, width, height]
  }))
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
    sent++
    if (then) assert.deepEqual((await exchange([{ ...then, ours: true }])).results, ['confirmed'])
  }
  const loud = 'Turn off Synthetic Tv'

  await open('tv')
  const up = id('volume-up'), down = id('volume-down'), off = id('media-off')
  assert.equal(await id('device-volume').count(), 0, 'HA refuses a level for a TV on a sound bar, so there is none to slide')
  assert.equal(await off.getAttribute('aria-label'), loud)
  // The step before this one is reported while the finger is already on the key again.
  for (const [now, next] of [[0.28, 0.29], [0.29, 0.3], [0.3, 0.31]]) {
    await tap(up, { meanwhile: [tv({ volume_level: next })], command: ['louder', {}], call: ['volume_up', null], answers: ['accepted', 'confirmed'] })
    assert.match(await detail.innerText(), new RegExp(`Volume\\s+${Math.round(next * 100)}%`), `from ${now}`)
  }
  await tap(down, { command: ['quieter', {}], call: ['volume_down', null], answers: ['accepted', 'confirmed'] })
  await quiet([tv({ volume_level: 1 })])
  assert.deepEqual([await up.isEnabled(), await down.isEnabled()], [false, true])
  // Without a number, too, it can be made louder and quieter.
  await quiet([tv({ volume_level: null })])
  assert.deepEqual([await up.isEnabled(), await down.isEnabled()], [true, true])
  assert.equal(await detail.locator('.slide i').evaluate(el => getComputedStyle(el, '::after').content), 'none', 'a reading has no handle')
  await quiet([tv({ volume_level: 0.3 })])
  await tap(id('media-mute'), { command: ['mute', { on: true }], call: ['volume_mute', { is_volume_muted: true }], then: tv({ is_volume_muted: true }) })

  await tap(id('media-toggle'), { command: ['toggle', {}], call: ['media_play_pause', null], answers: ['accepted', 'confirmed'] })

  // Its own speakers take a level, also from an HDMI input.
  await quiet([tv({ supported_features: 24381, is_volume_muted: false })])
  const slider = id('device-volume')
  assert.equal(await detail.locator('.slide i').evaluate(el => getComputedStyle(el, '::after').content), '""', 'what a finger moves has one')
  await slider.press('ArrowRight')
  const { commands, calls } = await exchange()
  assert.deepEqual({ commands, calls }, { commands: [['volume', { percent: 31 }]], calls: [['volume_set', { volume_level: 0.31 }]] })
  assert.deepEqual((await exchange([{ ...tv({ volume_level: 0.31 }), ours: true }])).results, ['confirmed'])
  sent++

  // Between two apps, and while one starts, the keys stay where they are.
  const keys = await places()
  for (const state of ['idle', 'on', 'buffering', 'playing', 'paused', 'on']) {
    await quiet([tv(undefined, state)])
    assert.deepEqual(await places(), keys, state)
  }
  // An app that starts under the finger does not take the press back. Off, HA soon loses the TV.
  await tap(off, { meanwhile: [tv(undefined, 'playing')], command: ['off', {}], call: ['turn_off', null] })
  assert.deepEqual((await exchange([{ ...tv(undefined, 'unavailable'), ours: true }])).results, ['confirmed'])
  assert.equal(await detail.getAttribute('data-available'), 'false')
  assert.equal(await off.count(), 0, 'no key turns a TV off twice')
  await quiet([tv(undefined, 'on')])
  await back()

  await open('speaker')
  assert.equal(await off.count(), 0, 'a speaker that cannot be switched off has no such key')
  await back()
  return sent
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    let sent = 0
    for (const [width, height] of [[1920, 1080], [1280, 720]]) sent += await stage(browser, bundle, { width, height }, check)
    console.log(`${sent} presses on a TV landed once each, and no key moved with one.`)
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
