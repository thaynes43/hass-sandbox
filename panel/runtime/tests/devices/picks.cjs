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
    assert.ok(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height + 0.5, 'the key can be reached')
  }

  const mark = name => zlib.crc32(name) % 101
  /** The device reports `news` while a finger is on the key. The key it landed on goes out, and the room refuses it aloud. */
  async function changed(testid, news, command, where = detail) {
    await id(testid).scrollIntoViewIfNeeded()
    const box = await id(testid).boundingBox()
    await touch('touchStart', { x: box.x + box.width / 2, y: box.y + box.height / 2 })
    await quiet([news], 'nothing is sent before the release')
    await touch('touchEnd')
    const { commands, calls, results } = await exchange()
    assert.deepEqual({ commands, calls, results }, { commands: [command], calls: [], results: ['rejected'] }, 'the key under the finger, and nothing else')
    assert.match(await where.getByRole('status').innerText(), /Changed meanwhile · Try again$/)
  }
  /** How far each edge is inside the part of the sheet that can be seen without scrolling, and the room above it. */
  const margins = locator => locator.evaluate(el => {
    let sheet = el.parentElement
    while (getComputedStyle(sheet).overflowY === 'visible') sheet = sheet.parentElement
    const box = el.getBoundingClientRect(), seen = sheet.getBoundingClientRect()
    return { top: box.top - seen.top, bottom: seen.bottom - box.bottom, above: box.top - (el.previousElementSibling?.getBoundingClientRect().bottom ?? 0) }
  })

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
  // A refused press says so where the title was, however long that is: the tile does not grow, and none below it moves.
  await quiet([says('speaker', { media_title: 'Synthetic Song With a Rather Long Name' })])
  await page.clock.runFor(1000)
  // As small as in a full room on the smaller display.
  const style = await tile.evaluate(el => {
    const before = el.style.cssText
    el.style.cssText += '; align-self: start; width: 300px; --snap-step: 58px; --span: 1'
    return before
  })
  const [calm, height] = [await places(), (await tile.boundingBox()).height]
  await changed(`entry-${keys.speaker}-key_mute`, says('speaker', { is_volume_muted: true }), ['key_mute', { on: true }], tile)
  assert.deepEqual([await places(), (await tile.boundingBox()).height], [calm, height])
  assert.doesNotMatch(await tile.innerText(), /Synthetic Song/)
  for (let second = 0; second < 7; second++) {
    await page.clock.runFor(1000)
    await quiet()
  }
  assert.match(await tile.innerText(), /Synthetic Song With a Rather Long Name · Nobody/, 'and then the title is back')
  await quiet([says('speaker', { is_volume_muted: false }, 'playing')])
  // Another key of the same speaker works: the old note is no word on it, and the new title shows at once.
  await changed(`entry-${keys.speaker}-key_mute`, says('speaker', { is_volume_muted: true }), ['key_mute', { on: true }], tile)
  await page.clock.runFor(300)
  await tap(key('key_next'), { command: ['key_next', {}], call: ['media_next_track', null], then: says('speaker', { media_title: 'Third' }) })
  assert.match(await tile.innerText(), /Third · Nobody/)
  assert.doesNotMatch(await tile.innerText(), /Changed meanwhile/)
  await tile.evaluate((el, style) => { el.style.cssText = style }, style)
  await quiet([says('speaker', { is_volume_muted: false })])

  // The same for a light, a fan and a shade: one that does not do it says so, and the tile keeps its height.
  // The TV reports meanwhile, as something always does in a room: without any news the connection would count as lost.
  const second = async at => {
    await page.clock.runFor(1000)
    await quiet([says('tv', { volume_level: at % 2 ? 0.29 : 0.28 })])
  }
  for (const [device, part] of [['lamp', '-power'], ['fan', '-power'], ['shade', '-shade_open']]) {
    const small = page.locator('.device-tile').filter({ has: id('entry-' + keys[device]) })
    await small.evaluate(el => { el.style.cssText += '; align-self: start; width: 230px; --snap-step: 58px; --span: 1' })
    await second(0)
    const [calm, height, name] = [await places(), (await small.boundingBox()).height, await small.locator('.name').innerText()]
    await id(`entry-${keys[device]}${part}`).tap()
    assert.equal((await exchange()).calls.length, 1)
    for (let at = 1; at < 12 && !await small.getByRole('status').count(); at++) await second(at)
    assert.match(await small.getByRole('status').innerText(), /^No confirmation$/)
    assert.equal(await small.innerText().then(text => text.split(name).length - 1), 1, 'its name is there once')
    assert.deepEqual([await places(), (await small.boundingBox()).height], [calm, height], device + ' keeps its height')
    for (let at = 0; at < 6; at++) await second(at)
    assert.equal(await small.getByRole('status').count(), 0)
    await small.evaluate(el => { el.style.cssText = '' })
  }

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
  const note = await margins(detail.getByRole('status'))
  assert.ok(note.bottom >= 0 && note.above >= 4, `the whole note can be read, clear of the row above it: ${JSON.stringify(note)}`)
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
  /**
   * Opens it, or closes it. Its line stays under the finger, also where the sheet was only as high as its keys. The clock
   * stands still here, so a tap right after another one never counts. The keyboard always does.
   */
  async function unfold(open = true, keyboard = !open, end = false) {
    const line = list.locator('[aria-expanded]')
    if (end) await line.evaluate(line => { const sheet = line.closest('.device-sheet'); sheet.scrollTop = sheet.scrollHeight })
    const { y } = await line.boundingBox()
    if (keyboard) await line.press('Enter')
    else await line.tap()
    await list.locator('div').waitFor({ state: open ? 'visible' : 'detached' })
    const moved = (await line.boundingBox()).y - y
    assert.ok(Math.abs(moved) < 1, `the line of ${open ? 'an opened' : 'a closed'} list moved by ${moved}`)
    // The sheet stays on the display: from --sheet-edge at its top to the same at its lower edge.
    const { top, below, edge } = await line.evaluate(line => {
      const { top, bottom } = line.closest('.detail').getBoundingClientRect()
      return { top, below: innerHeight - bottom, edge: Math.min(36, Math.max(20, innerHeight * 0.03)) }
    })
    assert.ok(top > edge - 1 && below > edge - 1, `after its list was ${open ? 'opened' : 'closed'} the sheet stands ${top} from the top and ${below} from the lower edge`)
  }
  assert.match(await list.locator('[aria-expanded]').innerText(), /Source\s*Input 1/)
  assert.ok((await list.boundingBox()).y > (await detail.getByRole('status').boundingBox()).y, 'what happened is said above the list')
  assert.ok((await list.locator('[aria-expanded]').boundingBox()).height >= 48)
  assert.equal(await id('key_source-Input 2').isVisible(), false)
  await unfold()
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
  // The sheet is short without its list, and was scrolled to its end with it.
  await unfold(false, true, true)
  await unfold(true, true)
  await unfold(false)
  await back()

  // Home Assistant took it: more is not known of a light that never says what it shows.
  await open('lamp')
  const effects = ['blink', 'breathe', 'candle', 'channel_change', 'fireplace', 'none', 'sparkle', 'sunset']
  // With its colors and a few more names there is more room above its line than below, and on the smaller display not
  // enough there either: the list takes all of it, up to the note, and scrolls.
  const more = [...effects, 'cosmos', 'glisten', 'opal', 'prism', 'underwater']
  await quiet([says('lamp', { supported_color_modes: ['color_temp', 'hs'], color_mode: 'hs', hs_color: [220, 60], effect_list: more })])
  await unfold()
  const names = await list.locator('div').evaluate(names => {
    const sheet = names.closest('.device-sheet').getBoundingClientRect(), { top, bottom } = names.getBoundingClientRect()
    return { free: top - sheet.top, below: sheet.bottom - bottom, cut: names.scrollHeight - names.clientHeight }
  })
  assert.ok(names.free >= 0 && names.below >= 52 && (names.cut < 1 || names.free < 50), `an opened list shows its names: ${JSON.stringify(names)}`)
  await inside(id('key_effect-underwater'))
  await inside(id('key_effect-blink'))
  await inside(id('key_effect-candle'))
  await id('key_effect-candle').tap()
  const effect = await exchange()
  assert.deepEqual([effect.calls, effect.results], [[['turn_on', { effect: 'candle' }]], ['accepted', 'confirmed']])
  await changed('key_effect-breathe', says('lamp', { effect_list: more.toReversed() }), ['key_effect', { at: 1, mark: mark('breathe') }])
  await unfold(false)

  // The sheet is short, and stays as long as its content: a row that comes later makes it longer, with the list open or
  // closed, and a list that the device takes away while it is open leaves nothing out of view.
  const whole = async why => assert.equal(await page.locator('.device-sheet').evaluate(sheet => sheet.scrollHeight - sheet.clientHeight), 0, why)
  const mode = name => quiet([says('lamp', { supported_color_modes: [name], color_mode: name, color_temp_kelvin: 2703, effect_list: effects })])
  for (const opened of [true, false]) {
    await mode('brightness')
    await unfold(opened, true)
    await mode('color_temp')
    const [sheet, line] = [await page.locator('.device-sheet').boundingBox(), await list.locator('[aria-expanded]').boundingBox()]
    assert.ok(line.y + line.height <= sheet.y + sheet.height, 'a new row leaves the line in view')
    if (!opened) await whole('the sheet has room for a new row')
  }
  for (const end of [false, true]) {
    await unfold(true, true, end)
    await unfold(false, true, true)
  }
  await unfold(true, true)
  await quiet([says('lamp', { effect_list: [] })])
  await list.waitFor({ state: 'detached' })
  await whole('the sheet is as long as what is left')
  // The device brings it back, for example a lamp that was off for a moment. It has been closed since.
  await quiet([says('lamp', { effect_list: effects })])
  await list.locator('[aria-expanded="false"]').waitFor()
  await whole('the sheet is as long as its content again')
  await back()
}

async function main() {
  const bundle = await script('device-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    for (const [width, height] of [[1920, 1080], [1280, 720]]) await stage(browser, bundle, { width, height }, check)
  } finally { await browser.close() }
}
module.exports = { main }
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1 })
