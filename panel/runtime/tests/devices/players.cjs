// A TV and a speaker in a room: off, the volume in steps, and keys that keep their place.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { stage } = require('./stage.cjs')

async function check({ page, id, detail, keys: items, exchange, quiet, places, tap, open, back }) {
  const tv = (a, s) => ({ device: 'tv', ...(a && { a }), ...(s && { s }) })

  await open('tv')
  const up = id('key_louder'), down = id('key_quieter'), off = id('key_off')
  assert.equal(await id('device-volume').count(), 0, 'HA refuses a level for a TV on a sound bar, so there is none to slide')
  assert.equal(await detail.getByRole('group', { name: 'Synthetic Tv', exact: true }).getByRole('button', { name: 'Turn off' }).count(), 1)
  // The step before this one is reported while the finger is already on the key again.
  for (const [now, next] of [[0.28, 0.29], [0.29, 0.3], [0.3, 0.31]]) {
    await tap(up, { meanwhile: [tv({ volume_level: next })], command: ['key_louder', {}], call: ['volume_up', null], answers: ['accepted', 'confirmed'] })
    assert.match(await detail.innerText(), new RegExp(`Volume\\s+${Math.round(next * 100)}%`), `from ${now}`)
  }
  await tap(down, { command: ['key_quieter', {}], call: ['volume_down', null], answers: ['accepted', 'confirmed'] })
  await quiet([tv({ volume_level: 1 })])
  assert.deepEqual([await up.isEnabled(), await down.isEnabled()], [false, true])
  // Without a number, too, it can be made louder and quieter.
  await quiet([tv({ volume_level: null })])
  assert.deepEqual([await up.isEnabled(), await down.isEnabled()], [true, true])
  assert.equal(await detail.locator('.slide').count(), 0)
  await quiet([tv({ volume_level: 0.3 })])
  await tap(id('key_mute'), { command: ['key_mute', { on: true }], call: ['volume_mute', { is_volume_muted: true }], then: tv({ is_volume_muted: true }) })

  await tap(id('key_toggle'), { command: ['key_toggle', {}], call: ['media_play_pause', null], answers: ['accepted', 'confirmed'] })

  // Its own speakers take a level, also from an HDMI input.
  await quiet([tv({ supported_features: 24381, is_volume_muted: false })])
  const slider = id('device-volume')
  assert.equal(await detail.locator('.slide i').evaluate(el => getComputedStyle(el, '::after').content), '""', 'what a finger moves has one')
  await slider.press('ArrowRight')
  const { commands, calls } = await exchange()
  assert.deepEqual({ commands, calls }, { commands: [['volume', { percent: 31 }]], calls: [['volume_set', { volume_level: 0.31 }]] })
  assert.deepEqual((await exchange([{ ...tv({ volume_level: 0.31 }), ours: true }])).results, ['confirmed'])

  // Between two apps, and while one starts, the keys stay where they are.
  const keys = await places()
  for (const state of ['idle', 'on', 'buffering', 'playing', 'paused', 'on']) {
    await quiet([tv(undefined, state)])
    assert.deepEqual(await places(), keys, state)
  }
  // An app that starts under the finger does not take the press back. Off, HA soon loses the TV.
  await tap(off, { meanwhile: [tv(undefined, 'playing')], command: ['key_off', {}], call: ['turn_off', null] })
  assert.deepEqual((await exchange([{ ...tv(undefined, 'unavailable'), ours: true }])).results, ['confirmed'])
  assert.equal(await detail.getAttribute('data-available'), 'false')
  assert.equal(await detail.locator('button:enabled:not([aria-expanded])').count(), 0, 'no key turns a TV off twice, and its list of sources still opens')
  // On a sound bar all of its keys come from the gateway. They keep their place while it does not answer.
  await quiet([tv({ supported_features: 24377 }, 'on')])
  const steady = await places()
  await quiet([tv(undefined, 'unavailable')])
  assert.deepEqual([await places(), await detail.locator('button:enabled:not([aria-expanded])').count()], [steady, 0])
  await quiet([tv(undefined, 'on')])
  await back()

  await open('speaker')
  assert.equal(await off.count(), 0, 'a speaker that cannot be switched off has no such key')
  await back()

  // A tile that fills a gap below it takes two rows. Its keys then stand below the title, not beside it over both.
  await quiet([{ device: 'shade', a: { supported_features: 15, current_tilt_position: null } }])
  const tile = page.locator('.device-tile').filter({ has: id('entry-' + items.shade) })
  const [whole, title, ...lower] = await tile.evaluate(el => [el, el.querySelector('.whole'), ...el.querySelectorAll('.control')].map(each => {
    const { x, y, width, height } = each.getBoundingClientRect()
    return { x, y, width, height }
  }))
  assert.equal(lower.length, 3)
  assert.ok(title.width >= whole.width - 1 && title.height < whole.height * .6, 'the title has the whole width')
  for (const key of lower) assert.ok(key.y >= title.y + title.height - 1 && key.width > whole.width * .25 && key.height >= 48, JSON.stringify(key))
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    for (const [width, height] of [[1920, 1080], [1280, 720]]) await stage(browser, bundle, { width, height }, check)
    console.log('Every press on a TV landed once, and no key moved with one.')
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
