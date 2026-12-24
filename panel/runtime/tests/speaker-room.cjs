// A speaker in its room, through the real gateway: how far its track is, moving within it, and playing together.
// A made-up kitchen and study, and the page's real clock.
const assert = require('node:assert/strict')
const { swipeUp, tapsTwice } = require('./home-card-controls.cjs')
const { legible } = require('./legible.cjs')

const ROOM = 'rooms/kitchen-dining'
const FEATURES = 1 << 19 | 1 | 2 | 4
const song = { media_title: 'Paper Sails', media_artist: 'Test Artist', supported_features: FEATURES, group_members: [] }
const seconds = text => text.split(':').reduce((sum, part) => sum * 60 + Number(part), 0)

async function speakerRoom(wall, spectator, media, send) {
  const { page, id } = wall
  const report = (state, attributes = {}, who = 'kitchen') => send(`controls speaker ${who} ${state} ${JSON.stringify(attributes)}`)
  const calls = async () => (await send('controls stats')).controlCalls
    .filter(call => call.domain === 'media_player').map(call => [call.service, call.target.entity_id.split('.')[1], call.service_data ?? {}])
  /** The calls, once there is one more than before. */
  const next = async before => {
    await send('controls wait ' + (before + 1))
    return calls()
  }
  const parts = display => {
    // What moves the speaker. Its history and details, which every device has, stand below it.
    const sheet = display.id('detail-' + media.key).getByTestId('device-detail'), line = sheet.locator('.track', { has: display.page.locator('.slide') })
    return { sheet, line, times: async () => (await line.locator(':scope > span').allInnerTexts()).map(seconds) }
  }
  const own = parts(wall), other = parts(spectator)
  const track = own.sheet.getByTestId('music-track')
  const note = own.sheet.getByRole('status')
  /** Waits until the line of a display stands at one of these seconds. */
  async function stands(display, from, to = from + 3) {
    for (let last; ; last = (await display.times())[0]) {
      if (last >= from && last <= to) return last
      assert.ok(last === undefined || await display.line.locator(':scope > span').first().evaluate((el, was) => new Promise(resolve => {
        if (el.innerText !== was) return resolve(true)
        const watch = new MutationObserver(() => resolve(true))
        watch.observe(el, { characterData: true, childList: true, subtree: true })
        setTimeout(() => resolve(false), 6000)
      }), last), `between ${from} and ${to} s, not at ${last}`)
    }
  }

  await report('playing', { ...song, media_position: 61, media_duration: 245.4 })
  for (const display of [wall, spectator]) {
    await display.visit(ROOM)
    await display.id('entry-' + media.key).tap()
    await display.id('device-detail').waitFor()
  }
  // It runs by itself on both. Only the one that may move it has something to take hold of.
  await track.waitFor()
  for (const display of [own, other]) {
    const at = await stands(display, 61, 75)
    await stands(display, at + 1, at + 2)
    assert.equal((await display.times())[1], 245)
  }
  assert.equal(await other.sheet.locator('input').count(), 0)
  const grip = display => display.line.locator('.slide i').evaluate(el => getComputedStyle(el, '::after').content)
  assert.deepEqual([await grip(own), await grip(other)], ['""', 'none'])

  /** Nothing that has an end is still moving. */
  const settled = () => page.evaluate(async () => {
    await Promise.allSettled(document.getAnimations().filter(each => each.effect?.getTiming().iterations !== Infinity).map(each => each.finished))
  })
  /** All that moves the speaker is in view without a scroll, and can be read. */
  async function whole(when) {
    assert.deepEqual(await own.sheet.evaluate(el => {
      const sheet = el.closest('[data-testid^="detail-"]'), edge = sheet.getBoundingClientRect(), { top, bottom } = el.getBoundingClientRect()
      return [sheet.scrollTop, top >= edge.top - 1, bottom <= edge.bottom + 1, sheet.scrollWidth <= sheet.clientWidth + 1]
    }), [0, true, true, true], when)
    assert.deepEqual(await legible(own.sheet), [], when)
  }
  const hand = await wall.context.newCDPSession(page)
  let box
  const finger = (type, part) => hand.send('Input.dispatchTouchEvent', {
    type, touchPoints: part === undefined ? [] : [{ id: 1, x: box.x + box.width * part, y: box.y + box.height / 2 }],
  })
  const held = async () => seconds((await track.getAttribute('aria-valuetext')).split(' of ')[0])
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    await settled()
    box = await track.boundingBox()
    assert.ok(box.width >= 200 && box.height >= 48, JSON.stringify(box))
    await whole(`${width}×${height}`)

    const before = (await calls()).length
    await finger('touchStart', 0.3)
    await finger('touchMove', 0.75)
    const wanted = await held()
    assert.ok(Math.abs(wanted - 245 * .75) < 12, String(wanted))
    // Somebody else moves it. Under the finger it stays, and the other display follows.
    await report('playing', { media_position: 20 })
    await stands(other, 20, 26)
    assert.deepEqual([await held(), (await calls()).length], [wanted, before], 'nothing is sent before the release')
    await finger('touchEnd')
    assert.deepEqual((await next(before)).slice(before), [['media_seek', 'kitchen', { seek_position: wanted }]], 'one slide, one command')
    assert.equal(await held(), wanted, 'and it stays where it was let go')
    await note.filter({ hasText: 'Updating…' }).waitFor()
    await send('controls confirm')
    await note.filter({ hasText: /^$/ }).waitFor()
    await stands(own, wanted, wanted + 6)
    await stands(other, wanted, wanted + 6)
  }

  // A swipe up that begins on the bar scrolls the sheet. It moves nothing and says nothing.
  await page.setViewportSize({ width: 1280, height: 720 })
  await settled()
  box = await track.boundingBox()
  const still = (await calls()).length
  const scroller = await own.sheet.evaluateHandle(el => {
    while (el.scrollHeight <= el.clientHeight + 1 || !/auto|scroll/.test(getComputedStyle(el).overflowY)) el = el.parentElement
    return el
  })
  await swipeUp(wall, track, .6)
  await page.waitForFunction(el => el.scrollTop > 40, scroller)
  await scroller.evaluate(el => { el.scrollTop = 0 })
  await settled()
  assert.equal(await note.innerText(), '')
  assert.equal((await calls()).length, still, 'a scroll is no slide')
  box = await track.boundingBox()

  // The speaker loads as the finger lifts, as it may just after a move. It can be told nothing then, and the sheet says so.
  await finger('touchStart', 0.3)
  await finger('touchMove', 0.5)
  const loads = page.waitForResponse(async answer => answer.url().endsWith('/assets/card-actions') &&
    (await answer.json().catch(() => ({}))).players?.[0].state === 'buffering')
  await report('buffering')
  await loads
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  const sent = (await calls()).length
  await finger('touchEnd')
  await note.filter({ hasText: 'Not possible now' }).waitFor()
  assert.equal((await calls()).length, sent)

  // The next song begins under the finger. The slide was meant for the other one. The long name and all keys are more
  // than this sheet can show.
  await page.setViewportSize({ width: 1280, height: 720 })
  await report('playing', {
    supported_features: FEATURES | 8 | 16 | 32 | 2048 | 32768 | 262144, is_volume_muted: false, shuffle: false, repeat: 'off',
    source: 'TV', source_list: ['TV', 'Line-in', 'Queue'],
  })
  await own.sheet.getByTestId('key_shuffle').waitFor()
  await settled()
  await whole('with every row of keys and the cover')
  box = await track.boundingBox()
  const name = 'Concerto for Two Paper Sails and a Very Small Orchestra in the Rain, Third Movement'
  const count = (await calls()).length
  await finger('touchStart', 0.3)
  await finger('touchMove', 0.5)
  const kept = await held()
  await report('playing', { media_title: name, media_position: 0, media_duration: 4000 })
  await own.sheet.getByText(name).waitFor()
  assert.equal(await held(), kept)
  await finger('touchEnd')
  await note.filter({ hasText: 'Player changed · try again' }).waitFor()
  assert.equal((await calls()).length, count)
  await settled()
  assert.deepEqual(await note.evaluate(el => {
    let sheet = el
    while (sheet.scrollHeight <= sheet.clientHeight + 1 || getComputedStyle(sheet).overflowY === 'visible') sheet = sheet.parentElement
    const { left, bottom, top } = el.getBoundingClientRect(), edge = sheet.getBoundingClientRect()
    return [sheet.scrollTop, top > edge.top && bottom <= edge.bottom + 1, el.contains(document.elementFromPoint(left + 20, bottom - 8))]
  }), [0, true, true], 'what went wrong is in view without a scroll')
  // Longer than an hour.
  await stands(own, 0, 12)
  assert.equal(await own.line.locator(':scope > span').last().innerText(), '1:06:40')

  await report('paused', { media_position: 3000 })
  for (const display of [own, other]) await stands(display, 3000, 3000)
  const paused = await page.evaluate(() => Date.now())

  // The other speaker of the house joins, and leaves again.
  const group = own.sheet.getByRole('group', { name: /^Group of / }).getByRole('button')
  await group.waitFor()
  const places = () => own.sheet.locator('button, .slide').evaluateAll(all => all.map(el => {
    const { x, y, width, height } = el.getBoundingClientRect()
    return [x, y, width, height].map(Math.round)
  }))
  const top = async part => (await part.boundingBox()).y
  assert.ok(await top(own.sheet.getByTestId('device-volume')) < await top(group), 'the volume is not pushed away by the speakers')
  // It is the last row, so a tap may first have to bring it into view.
  await group.scrollIntoViewIfNeeded()
  const rest = await places()
  for (const [service, target, data, on] of [['join', 'kitchen', { group_members: ['media_player.study'] }, true], ['unjoin', 'study', {}, false]]) {
    const before = (await calls()).length
    const heard = page.waitForResponse(answer => answer.url().endsWith('/assets/card-actions') && answer.request().postDataJSON().body.op === 'key_group')
    await group.tap()
    assert.deepEqual((await next(before)).slice(before), [[service, target, data]], 'one tap, one command')
    await heard
    // Tapped again before the speaker says so: it is the same wish.
    await group.tap()
    assert.equal(await group.getAttribute('aria-pressed'), String(!on), 'only the speaker itself says that it is so')
    await send('controls confirm')
    await own.sheet.locator(`.keys button[aria-pressed="${on}"][aria-busy="false"]`).filter({ hasText: 'Study' }).waitFor()
    assert.deepEqual(await places(), rest, 'no key moves')
    assert.equal((await calls()).length, before + 1, 'a second tap sends nothing')
  }
  assert.equal(await other.sheet.getByRole('group', { name: /^Group of / }).count(), 0)
  // All that time it stood still: a paused track does not run on, on neither display.
  await page.waitForFunction(since => Date.now() - since > 1500, paused)
  assert.deepEqual([(await own.times())[0], (await other.times())[0]], [3000, 3000])

  // A station has no length: no line, and no gap in its place.
  await report('playing', { media_title: 'Test Radio', media_duration: null })
  for (const display of [own, other]) await display.line.waitFor({ state: 'detached' })

  // A house with nine more speakers: the gateway's own answer, with a longer list.
  const reads = answer => answer.ok() && answer.url().endsWith('/assets/card-actions') && answer.request().postDataJSON().body.op === 'read'
  const real = page.waitForResponse(reads)
  await report('paused')
  const { players: [player], ...others } = await (await real).json()
  const asked = []
  const joined = new Set()
  await page.route('**/assets/card-actions', route => {
    const { body } = route.request().postDataJSON()
    if (body.op !== 'read') {
      asked.push(body.op)
      joined.add(body.args.at)
      return route.fulfill({ json: { sent: true } })
    }
    const keys = [...'abcdefghi'].map((letter, at) => [letter, 'Living room ' + at, { with: { at, on: !joined.has(at) }, on: joined.has(at) }])
    return route.fulfill({ json: { ...others, players: [{
      ...player, revision: String(joined.size).repeat(32),
      keys: [...player.keys.filter(row => row.op !== 'key_group'), { op: 'key_group', name: 'Group', now: null, fold: true, all: keys }],
    }] } })
  })
  const inputs = ['TV', 'Line-in', 'Queue', ...[1, 2, 3, 4, 5, 6].map(at => 'Input ' + at)]
  const commands = () => asked.length + wall.observed.messages('sent', 'command').length
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    for (const name of ['Group', 'Source']) {
      const answer = async source => {
        await report('playing', { source_list: inputs, source, volume_level: 0.25 })
        await own.sheet.getByTestId('device-volume').and(page.locator(':enabled')).waitFor()
      }
      await answer('TV')
      await own.sheet.locator('section > [aria-expanded="false"]').nth(1).waitFor()
      await settled()
      const over = await tapsTwice(wall, own.sheet, name, commands, () => answer('Input 1'))
      if (height === 720) assert.deepEqual(over, name === 'Group' ? ['key_group-a', undefined] : ['key_source-Input 1', 'device-volume'])
    }
  }
  assert.deepEqual(asked.filter(op => op !== 'key_group'), [])
}
module.exports = { speakerRoom }
