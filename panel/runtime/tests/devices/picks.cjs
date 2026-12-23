// The original's other settings: a fan's direction and breeze, effects, sources, shuffle, repeat, and a speaker's own tile.
const assert = require('node:assert/strict')
const zlib = require('node:zlib')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { stage } = require('./stage.cjs')

async function check({ page, id, detail, keys, exchange, quiet, touch, places, tap, open, back }) {
  const says = (device, a, s) => ({ device, ...(a && { a }), ...(s && { s }) })
  const pressed = async testid => [await id(testid).getAttribute('aria-pressed'), await id(testid).isEnabled()]
  const inside = async locator => {
    await locator.scrollIntoViewIfNeeded()
    const box = await locator.boundingBox(), { width, height } = page.viewportSize()
    assert.ok(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height, 'the key can be reached')
  }

  const mark = name => zlib.crc32(name) % 101
  /** The device reports `news` while a finger is on the key. The key it landed on goes out, and the room refuses it aloud. */
  async function changed(testid, news, command) {
    await id(testid).scrollIntoViewIfNeeded()
    const box = await id(testid).boundingBox()
    await touch('touchStart', { x: box.x + box.width / 2, y: box.y + box.height / 2 })
    await quiet([news], 'nothing is sent before the release')
    await touch('touchEnd')
    const { commands, calls, results } = await exchange()
    assert.deepEqual({ commands, calls, results }, { commands: [command], calls: [], results: ['rejected'] }, 'the key under the finger, and nothing else')
    assert.match(await detail.getByRole('status').innerText(), /Changed meanwhile · Try again$/)
  }

  // The speaker's own tile says what plays, and skips and mutes without the sheet.
  const tile = page.locator('.device-tile').filter({ has: id('entry-' + keys.speaker) })
  const key = name => id(`entry-${keys.speaker}-${name}`)
  assert.match(await tile.innerText(), /Synthetic Song With a Rather Long Name · Nobody/)
  const drawn = await tile.locator('button.control svg').evaluateAll(all => all.map(svg => svg.innerHTML))
  assert.deepEqual([drawn.length, new Set(drawn).size], [5, 5], 'volume and mute do not look the same')
  await tap(key('key_next'), { command: ['key_next', {}], call: ['media_next_track', null], then: says('speaker', { media_title: 'Second' }) })
  assert.match(await tile.innerText(), /Second · Nobody/)
  await tap(key('key_previous'), { command: ['key_previous', {}], call: ['media_previous_track', null], then: says('speaker', { media_title: 'First' }) })
  await tap(key('key_mute'), { command: ['key_mute', { on: true }], call: ['volume_mute', { is_volume_muted: true }], then: says('speaker', { is_volume_muted: true }) })
  assert.equal(await key('key_mute').getAttribute('aria-pressed'), 'true')
  await page.clock.runFor(300) // Another key of the tile waits 250 ms, so that one touch presses only one.
  await tap(key('pause'), { command: ['pause', {}], call: ['media_pause', null], then: says('speaker', undefined, 'paused') })
  assert.match(await tile.innerText(), /Paused · First · Nobody/)
  // The key that paused it now plays. A double tap must not undo itself.
  const still = await places()
  await key('play').tap()
  await quiet([], 'the second tap of a double tap')
  await page.clock.runFor(1000)
  await tap(key('play'), { command: ['play', {}], call: ['media_play', null], then: says('speaker', undefined, 'playing') })
  assert.deepEqual(await places(), still)
  await quiet([says('speaker', undefined, 'idle')])
  assert.deepEqual(await places(), still, 'nothing moves when the music ends')
  assert.deepEqual([await key('key_next').isEnabled(), await key('play').isEnabled()], [false, true])
  await quiet([says('speaker', { is_volume_muted: false }, 'playing')])

  await open('speaker')
  await tap(id('key_shuffle'), { command: ['key_shuffle', { on: true }], call: ['shuffle_set', { shuffle: true }], then: says('speaker', { shuffle: true }) })
  assert.deepEqual(await pressed('key_shuffle'), ['true', true])
  await tap(id('key_repeat'), { command: ['key_repeat', { at: 1 }], call: ['repeat_set', { repeat: 'all' }], then: says('speaker', { repeat: 'all' }) })
  await tap(id('key_repeat'), { command: ['key_repeat', { at: 2 }], call: ['repeat_set', { repeat: 'one' }], then: says('speaker', { repeat: 'one' }) })
  assert.match(await id('key_repeat').innerText(), /Repeat one/)
  // What it plays from now sends nothing, and the asked one shows at once.
  await id('key_source-TV').tap()
  await quiet([])
  await id('key_source-Line-in').tap()
  const asked = await exchange()
  assert.deepEqual([asked.commands.map(([op, { at }]) => [op, at]), asked.calls], [[['key_source', 1]], [['select_source', { source: 'Line-in' }]]])
  assert.deepEqual([await id('key_source-Line-in').getAttribute('aria-busy'), await id('key_source-TV').getAttribute('aria-pressed')], ['true', 'false'])
  assert.deepEqual((await exchange([{ ...says('speaker', { source: 'Line-in' }), ours: true }])).results, ['confirmed'])
  assert.equal(await id('key_source-Line-in').getAttribute('aria-pressed'), 'true')
  // Another display presses first, under this finger: what was read when it landed goes out, never the opposite.
  await changed('key_shuffle', says('speaker', { shuffle: false }), ['key_shuffle', { on: false }])
  await changed('pause', says('speaker', undefined, 'paused'), ['pause', {}])
  await quiet([says('speaker', { shuffle: true }, 'playing')])
  await back()

  await open('fan')
  await id('key_mode-breeze').tap()
  assert.deepEqual((await exchange()).calls, [['set_preset_mode', { preset_mode: 'breeze' }]])
  assert.deepEqual((await exchange([{ ...says('fan', { preset_mode: 'breeze' }), ours: true }])).results, ['confirmed'])
  assert.equal(await id('key_mode-breeze').getAttribute('aria-pressed'), 'true')
  await tap(id('key_direction-forward'), { command: ['key_direction', { at: 0 }], call: ['set_direction', { direction: 'forward' }], then: says('fan', { direction: 'forward' }) })
  assert.equal(await id('key_direction-forward').getAttribute('aria-pressed'), 'true')
  await back()

  // A long list is one line until it is opened, and every name in it can be reached.
  await open('tv')
  const list = detail.locator('section:has(> [aria-expanded])')
  assert.match(await list.locator('[aria-expanded]').innerText(), /Source\s*Input 1/)
  assert.ok((await list.boundingBox()).y > (await detail.getByRole('status').boundingBox()).y, 'what happened is said above the list')
  assert.ok((await list.locator('[aria-expanded]').boundingBox()).height >= 48)
  assert.equal(await id('key_source-Input 2').isVisible(), false)
  await list.locator('[aria-expanded]').tap()
  assert.equal(await list.getByRole('button').count(), 1 + 36)
  await inside(id('key_source-Synthetic App Number 32'))
  await inside(id('key_source-Input 2'))
  await quiet([says('tv', { volume_level: 0.31 })])
  assert.ok(await id('key_source-Input 2').isVisible(), 'a new reading leaves it open')
  await id('key_source-Input 2').tap()
  assert.deepEqual((await exchange()).calls, [['select_source', { source: 'Input 2' }]])
  assert.deepEqual((await exchange([{ ...says('tv', { source: 'Input 2' }), ours: true }])).results, ['confirmed'])
  assert.match(await list.locator('[aria-expanded]').innerText(), /Input 2/)
  // A new name in front moves every other one on by a place. The finger is still on the one it chose.
  const inputs = (await list.locator('div button').allInnerTexts()).map(name => name.trim())
  await changed('key_source-Input 3', says('tv', { source_list: ['Synthetic New One', ...inputs] }), ['key_source', { at: 2, mark: mark('Input 3') }])
  assert.equal(await list.locator('div button').first().innerText(), 'Synthetic New One')
  await back()

  // Home Assistant took it: more is not known of a light that never says what it shows.
  await open('lamp')
  await list.locator('[aria-expanded]').tap()
  await inside(id('key_effect-candle'))
  await id('key_effect-candle').tap()
  const effect = await exchange()
  assert.deepEqual([effect.calls, effect.results], [[['turn_on', { effect: 'candle' }]], ['accepted', 'confirmed']])
  const effects = ['blink', 'breathe', 'candle', 'channel_change', 'fireplace', 'none', 'sparkle', 'sunset']
  await changed('key_effect-breathe', says('lamp', { effect_list: effects.toReversed() }), ['key_effect', { at: 1, mark: mark('breathe') }])
  await back()
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    for (const [width, height] of [[1920, 1080], [1280, 720]]) await stage(browser, bundle, { width, height }, check)
    console.log('Every choice sent the name the device gave itself, and the speaker was played from its tile.')
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
