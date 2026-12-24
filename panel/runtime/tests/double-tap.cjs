// Two quick taps on the line of a long list, in a speaker's room and in Home's Music sheet. Made-up speakers and sources.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')
const { checkCard, musicRoot } = require('./home-card-controls.cjs')

const SPEAKERS = [...'abcdefghi']
/** The row of a house full of speakers. It is folded, as the gateway sends every long one. */
const group = joined => ({ op: 'key_group', name: 'Group', now: null, fold: true, all: SPEAKERS.map((letter, at) =>
  [letter, 'Living room ' + at, { with: { at, on: !joined.has(at) }, on: joined.has(at) }]) })

/**
 * Two taps on the line `name` of a long list in `sheet`, to open it and to close it. The line moves with the list, so
 * something else comes under the finger: one of its keys, or a bar, which already starts with the press. A quick second
 * tap reaches nothing, one half a second later what stands there by then. `sent` counts the commands, and `answer` lets
 * the device report what was asked of it. The result says what came under the finger, first opening and then closing.
 */
async function tapsTwice({ page }, sheet, name, sent, answer = async () => {}) {
  const line = sheet.locator('section > [aria-expanded]', { hasText: name })
  const says = open => line.and(page.locator(`[aria-expanded="${open}"]`)).waitFor()
  /** Opens the list, or closes it. The keyboard always counts, so nothing has to wait for the time after a tap to pass. */
  const toggled = async open => {
    await line.press('Enter')
    await says(open)
  }
  const bars = () => sheet.locator('input[type="range"]').evaluateAll(all => all.map(bar => Number(bar.value)))
  const cdp = await page.context().newCDPSession(page)
  const over = []
  await page.locator('.sheet-exit').waitFor({ state: 'detached' }) // what has just opened takes no press
  try {
    for (const open of [true, false]) {
      // Where on the line something will stand that a tap sets off. Between two keys there is nothing to press, and what is
      // chosen already sends nothing.
      await line.scrollIntoViewIfNeeded()
      const old = await line.boundingBox()
      await toggled(open)
      const spot = await line.evaluate((line, { x, y, width, height }) => {
        for (const right of [0.3, 0.85]) for (let down = 4; down < height - 4; down += 4) {
          const at = document.elementFromPoint(x + width * right, y + down)?.closest('button:not([aria-expanded], [aria-pressed="true"]), input, [role="slider"]')
          if (at) return { right, down, under: at.dataset.testid }
        }
      }, old)
      over.push(spot?.under)
      await toggled(!open)
      for (const gap of [80, 200, 300, ...spot ? [520] : []]) {
        await line.scrollIntoViewIfNeeded()
        const box = await line.boundingBox()
        const x = box.x + box.width * (spot?.right ?? 0.3), y = box.y + (spot?.down ?? box.height / 2)
        const tap = async at => {
          for (const type of ['touchStart', 'touchEnd']) {
            await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }], timestamp: at / 1000 })
          }
        }
        const before = [sent(), await bars()]
        const first = Date.now()
        await tap(first)
        await says(open)
        // A tap has the time at which the finger came, so a busy machine cannot turn a quick one into a slow one, nor the reverse.
        const second = gap < 350 ? first + gap : Date.now() + gap
        await delay(second - Date.now())
        const under = await page.evaluate(([x, y]) => document.elementFromPoint(x, y).closest('button, input, [role="slider"]')?.dataset.testid, [x, y])
        if (spot) assert.equal(under, spot.under)
        await tap(second)
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
        const why = `two taps ${gap} ms apart that ${open ? 'open' : 'close'} ${name}, over ${under}`
        if (gap < 350) {
          assert.equal(sent(), before[0], why)
          const now = await bars()
          // A track runs on meanwhile, by a second or so.
          assert.ok(now.every((value, at) => Math.abs(value - before[1][at]) <= 3), `${why}: ${before[1]} became ${now}`)
        }
        else {
          assert.equal(sent(), before[0] + 1, why)
          await answer(under)
        }
        await says(open)
        await toggled(!open)
      }
      await toggled(open)
    }
  } finally {
    await cdp.detach()
  }
  return over
}

/** A speaker in its room, through the real gateway. Only who plays along is made longer here. */
async function tapsInRoom(wall, media, send) {
  const { page, id } = wall
  const report = attributes => send(`controls speaker kitchen playing ${JSON.stringify(attributes)}`)
  await report({
    media_title: 'Test Radio', media_duration: null, group_members: [], is_volume_muted: false, shuffle: false, repeat: 'off',
    supported_features: 1 << 19 | 1 | 2 | 4 | 8 | 16 | 32 | 2048 | 32768 | 262144,
  })
  await wall.visit('rooms/kitchen-dining')
  const real = page.waitForResponse(answer => answer.ok() && answer.url().endsWith('/assets/card-actions') && answer.request().postDataJSON().body.op === 'read')
  await id('entry-' + media.key).tap()
  const { players: [player], ...others } = await (await real).json()
  const joined = new Set()
  await page.route('**/assets/card-actions', route => {
    const { body } = route.request().postDataJSON()
    if (body.op !== 'read') {
      assert.equal(body.op, 'key_group')
      joined.add(body.args.at)
      return route.fulfill({ json: { sent: true } })
    }
    return route.fulfill({ json: { ...others, players: [{
      ...player, revision: String(joined.size).repeat(32), keys: [...player.keys.filter(row => row.op !== 'key_group'), group(joined)],
    }] } })
  })
  const sheet = id('detail-' + media.key).getByTestId('device-detail')
  const inputs = ['TV', 'Line-in', 'Queue', ...[1, 2, 3, 4, 5, 6].map(at => 'Input ' + at)]
  await report({ source_list: inputs, source: 'TV', volume_level: 0.25 })
  let called = 0
  const answer = async under => {
    if (under.startsWith('key_group')) return
    await send('controls wait ' + ++called)
    await send('controls confirm')
    await sheet.getByTestId('device-volume').and(page.locator(':enabled')).waitFor()
  }
  await sheet.locator('section > [aria-expanded="false"]').nth(1).waitFor()
  await page.evaluate(async () => {
    await Promise.allSettled(document.getAnimations().filter(each => each.effect?.getTiming().iterations !== Infinity).map(each => each.finished))
  })
  const sent = () => joined.size + wall.observed.messages('sent', 'command').length
  const over = []
  for (const name of ['Group', 'Source']) over.push(await tapsTwice(wall, sheet, name, sent, answer))
  if (page.viewportSize().height === 720) assert.deepEqual(over, [['key_group-a', undefined], ['key_source-Input 1', 'device-volume']])
}

/** Home's Music sheet, with made-up answers. */
async function tapsOnHome(wall) {
  const { model } = wall.observed.current()
  const home = Object.keys(model).find(key => model[key].group === 'music')
  const joined = new Set()
  let place = 200
  const speaker = () => ({
    home, id: 'item_' + 'a'.repeat(24), revision: String(joined.size).repeat(32), label: 'Kitchen', state: 'paused', title: 'Paper Sails',
    artist: 'Test Artist', percent: 25, muted: false, actions: ['volume', 'pause'], track: { at: place, of: 4000, set: true }, keys: [
      { op: 'key_source', name: 'Source', now: 'TV', all: ['TV', 'Line-in', 'Queue'].map((name, at) => [name, name, { with: { at, mark: 7 } }]) },
      { all: [['key_shuffle', 'Shuffle', { with: { on: true }, on: false }], ['key_repeat', 'Repeat', { with: { at: 1 }, on: false }]] },
      group(joined),
    ],
  })
  await checkCard(wall, 'music', 'music', body => {
    if (body.op === 'read') return { launcher: musicRoot, players: [speaker()] }
    if (body.op === 'key_group') joined.add(body.args.at)
    if (body.op === 'seek') place = body.seconds
    return { sent: true }
  }, async calls => {
    const detail = wall.id('detail')
    await detail.locator('section > [aria-expanded="false"]').waitFor()
    await detail.evaluate(async sheet => { await Promise.allSettled(sheet.getAnimations().map(each => each.finished)) })
    const over = await tapsTwice(wall, detail, 'Group', () => calls().filter(body => body.op !== 'read').length)
    assert.match(over[0], /^key_group-/)
    if (wall.page.viewportSize().height === 720) assert.equal(over[1], 'music-track')
  })
}

module.exports = { tapsInRoom, tapsOnHome }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected-controls.cjs taps')
