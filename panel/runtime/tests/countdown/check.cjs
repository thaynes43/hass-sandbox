// Two isolated touch clients and one disposable store. All traffic is in memory or stdin.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')
const { movingClock } = require('../page-clock.cjs')

async function check(browser, bundle, transact) {
  const faults = []
  const results = []
  async function open() {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true, offline: true })
    page.setDefaultTimeout(5000)
    page.on('request', () => faults.push('network request'))
    page.on('websocket', () => faults.push('socket'))
    page.on('pageerror', error => faults.push(error.message))
    await page.exposeFunction('exchange', async edit => {
      const reply = await transact(edit)
      results.push(reply.result)
      return reply
    })
    await page.evaluate(model => { window.initial = model }, (await transact(null)).model)
    await page.addStyleTag({ content: 'body { margin: 0; }' + bundle.css })
    await page.addScriptTag({ content: bundle.js })
    const id = name => page.getByTestId(name)
    await id('new').waitFor()
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    return {
      page, id, tap: name => id(name).tap(),
      revision: rev => page.waitForFunction(value => window.shownRevision() === value, rev),
    }
  }

  const a = await open()
  await a.tap('new')
  assert.ok(await a.id('save').isDisabled())
  await a.id('title').fill('  Camp  ')
  await a.id('subtitle').fill('First evening')
  await a.id('target').fill('2031-06-12T18:15')
  await a.tap('save')
  await a.revision(1)
  const [row] = (await transact(null)).model.countdowns
  assert.equal(row.title, 'Camp')
  assert.equal(row.subtitle, 'First evening')
  assert.equal(row.target_datetime, '2031-06-12T18:15')
  const edit = 'edit-' + row.id
  const remove = 'delete-' + row.id
  const b = await open()
  await b.tap(edit)
  assert.equal(await b.id('target').inputValue(), row.target_datetime)
  await b.id('title').fill('Stale draft')
  await a.tap(edit)
  await a.id('title').fill('Summer camp')
  await a.tap('save')
  await a.revision(2)
  await b.tap('save')
  await b.revision(2)
  assert.deepEqual(results, ['saved', 'saved', 'conflict'])
  assert.equal((await transact(null)).model.countdowns[0].title, 'Summer camp')
  await b.id('stale').waitFor()
  assert.equal(await b.id('title').inputValue(), 'Stale draft')
  assert.ok(await b.id('save').isDisabled())
  await b.tap('cancel')
  await b.tap(remove)
  await b.id('confirm-delete').waitFor()

  await a.id('rotation').fill('42')
  await a.tap('apply-rotation')
  await a.revision(3)
  // A model refresh while the confirmation is open invalidates that intent.
  await b.page.evaluate(model => window.refreshModel(model), (await transact(null)).model)
  await b.id('stale').waitFor()
  assert.ok(await b.id('confirm-delete').isDisabled())
  await b.tap('cancel')
  await b.page.close()
  await a.page.close()
  const fresh = await open()
  assert.equal(await fresh.id('rotation').inputValue(), '42')
  await fresh.tap(remove)
  await fresh.id('confirm-delete').waitFor()
  assert.equal((await transact(null)).model.revision, 3)
  await fresh.tap('confirm-delete')
  await fresh.revision(4)
  await fresh.id(edit).waitFor({ state: 'detached' })
  assert.deepEqual((await transact(null)).model, {
    revision: 4, active_index: 0, rotation_interval_s: 42, countdowns: [],
  })
  assert.deepEqual(results, ['saved', 'saved', 'conflict', 'saved', 'saved'])
  assert.deepEqual(faults, [])
  console.log('Countdown edits, stale draft, reopen, rotation and delete matched the checked-in publisher offline')
}

/** The panel's own editor: what cannot be shown or edited can still be deleted, by a name that tells nothing. */
async function deletions(browser, bundle) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, hasTouch: true, offline: true })
  page.setDefaultTimeout(5000)
  const faults = []
  page.on('request', () => faults.push('network request'))
  page.on('pageerror', error => faults.push(error.message))
  await movingClock(page)
  await page.addStyleTag({ content: bundle.css })
  await page.addScriptTag({ content: bundle.js })
  const id = name => page.getByTestId(name)
  const names = () => page.locator('.item .title').allTextContents()
  const heading = () => page.locator('.confirm h2').textContent()
  const sent = () => page.evaluate(() => window.sent())
  const keep = page.getByRole('button', { name: 'Keep countdown' })
  assert.deepEqual(await names(), ['Meadow walk', 'Countdown 2', 'Countdown 3', 'Boat trip'])
  assert.deepEqual(await page.locator('.item').evaluateAll(items => items.map(item => item.querySelector('button').disabled)), [false, true, true, true])
  assert.deepEqual(await page.locator('.item').evaluateAll(items => items.map(item => item.querySelector('button').lastElementChild.textContent)),
    ['Edit', 'Cannot be shown here', 'Too long to edit here', 'Too long to edit here'])

  // A web address in the image prompt is no reason to lock a countdown.
  await id('countdown-edit').first().tap()
  assert.equal(await page.getByLabel('Image prompt').inputValue(), 'Like https://example.invalid/lake.jpg at dusk')
  await page.getByRole('button', { name: 'Cancel' }).tap()

  // Keeping a locked one leads back to the list, never to a form with its text missing.
  await page.getByRole('button', { name: 'Delete Countdown 2' }).tap()
  assert.equal(await heading(), 'Delete “Countdown 2” and its image?')
  assert.match(await page.locator('.confirm p').textContent(), /^June 12 · This cannot be undone\.$/)
  assert.equal(await id('countdown-save').count(), 0)
  await keep.tap()
  assert.equal(await page.locator('.fields').count(), 0)
  assert.deepEqual([await sent(), (await names()).length], [[], 4])

  for (const [name, digit, left] of [['Countdown 2', '2', 3], ['Countdown 2', '3', 2], ['Meadow walk', '1', 1]]) {
    await page.getByRole('button', { name: 'Delete ' + name }).tap()
    assert.equal(await heading(), `Delete “${name}” and its image?`)
    if (digit === '3') assert.equal(await page.locator('.confirm p').textContent(), 'This cannot be undone.')
    await id('countdown-confirm-delete').tap()
    await page.getByText('Countdown removed.').waitFor()
    assert.deepEqual(await sent(), [{ op: 'delete', key: digit.repeat(24), confirm: true }])
    assert.equal((await names()).length, left)
  }

  // Unanswered, the question stays, the button is off and the form still does not open.
  await page.getByRole('button', { name: 'Delete Boat trip' }).tap()
  await id('countdown-confirm-delete').tap()
  await page.clock.runFor(2500)
  await page.getByText('Change not confirmed.').waitFor()
  assert.equal(await heading(), 'Delete “Boat trip” and its image?')
  assert.ok(await id('countdown-confirm-delete').isDisabled())
  assert.deepEqual([await page.locator('.fields').count(), await id('countdown-save').count(), (await sent()).length], [0, 0, 1])
  assert.deepEqual(faults, [])
  await page.close()
  console.log('Locked countdowns were deleted by touch, each after its confirmation, and none could be opened')
}

/**
 * The title, its second line and the time stand where the household put them, and move only as far as they must to
 * be whole inside the card. A title of more lines than the card can hold gets smaller letters.
 */
async function words(browser, bundle) {
  const page = await browser.newPage({ offline: true })
  const faults = []
  page.on('pageerror', error => faults.push(error.message))
  await page.addStyleTag({ content: 'body { margin: 0; }' + bundle.css })
  await page.addScriptTag({ content: bundle.js })
  const long = 'The whole family drives to the snowy mountains and stays there for the holidays!'
  const titles = [['Trip'], ['Winter trip to the snowy mountains'], ['Winter trip to the snowy mountains', 'With everyone'], [long, 'With everyone'],
    // The editor takes no more than 255 characters for each.
    [Array(4).fill(long).join(' ').slice(0, 255), Array(4).fill(long).join(' ').slice(0, 255)], ['Donaudampfschifffahrtsgesellschaftskapitaen']]
  let moved = 0, stayed = 0, smaller = 0
  // Home at both sizes, and the editor's preview.
  for (const [width, height] of [[459, 269], [306, 136], [806, 471]]) {
    const unit = Math.min(width / 440, height / 247.5)
    for (const [title, subtitle] of titles) for (const titleSize of [10, 24, 40]) for (const at of [0, 8, 50, 92, 100, undefined]) for (const size of [20, 80]) {
      const style = { size, titleSize, color: '#ffd24a', position: at ?? 70, ...(at !== undefined && { titlePosition: at }), shadow: true }
      const seen = await page.evaluate(async ([row, box]) => {
        window.show(row, box)
        await new Promise(done => setTimeout(done))
        const home = document.querySelector('.words').getBoundingClientRect()
        const of = selector => {
          const node = document.querySelector(selector), range = document.createRange()
          const { top, height } = node.getBoundingClientRect()
          range.selectNodeContents(node)
          const letters = [...range.getClientRects()].filter(rect => rect.width)
          return {
            top: top - home.top, height, font: parseFloat(getComputedStyle(node).fontSize),
            out: Math.max(...letters.flatMap(rect => [home.top - rect.top, rect.bottom - home.bottom, home.left - rect.left, rect.right - home.right])),
          }
        }
        return { title: of('.scene-title'), time: of('.scene-left') }
      }, [{ title, subtitle, text: '160D 2H 1M', style }, [width, height]])
      const label = JSON.stringify([width, title, titleSize, at, size, seen])
      // These are the boxes of the lines. Capitals and figures begin and end .2 em inside them, so nothing is cut here.
      assert.ok(seen.title.out <= 1.5, 'the title is whole: ' + label)
      // An accent on a capital reaches up to the top of its line.
      assert.ok(seen.title.top > -.1, 'so are its accents: ' + label)
      // The dots of Home are in the last 11 pixels.
      const room = height - seen.title.top - seen.title.height
      assert.ok(room > 11 || seen.title.top < .1, 'the title is clear of the dots, unless it fills the card: ' + label)
      assert.ok(seen.time.out <= .2 * seen.time.font, 'the time is whole: ' + label)
      const full = Math.max(13, titleSize * unit)
      if (seen.title.font < full - .1) {
        smaller++
        assert.ok(title.length > 45, 'a title of one or two lines keeps its size: ' + label)
      } else if (at === undefined) assert.ok(Math.abs(seen.title.top - 14 * unit) < 1, 'without a saved place it is at the top: ' + label)
      // The wall card's own rule: the place is the middle of a block with 14 above the words and 10 below.
      const wanted = at === undefined ? 14 * unit : at / 100 * height - seen.title.height / 2 + 2 * unit
      if (wanted > 0 && wanted + seen.title.height < height - 12) {
        stayed++
        assert.ok(Math.abs(seen.title.top - wanted) < 1, 'where it fits it stays: ' + label)
      } else moved++
      const time = style.position / 100 * height - seen.time.height / 2
      if (time > 0 && time + seen.time.height < height - 12) assert.ok(Math.abs(seen.time.top - time) < 1, 'the time stays where it fits: ' + label)
    }
  }
  assert.ok(moved > 50 && stayed > 50 && smaller > 5, JSON.stringify({ moved, stayed, smaller }))
  // A shorter title gets its full size back.
  const font = () => page.locator('.scene-title').evaluate(node => parseFloat(getComputedStyle(node).fontSize))
  const style = { size: 50, titleSize: 40, color: '#ffd24a', position: 70, titlePosition: 8, shadow: true }
  const show = title => page.evaluate(([row, box]) => window.show(row, box), [{ title, text: '3D', style }, [459, 269]])
  await show(long)
  await page.waitForFunction(() => parseFloat(getComputedStyle(document.querySelector('.scene-title')).fontSize) < 40)
  await show('Trip')
  await page.waitForFunction(() => parseFloat(getComputedStyle(document.querySelector('.scene-title')).fontSize) > 41)
  assert.ok(await font() > 41)
  assert.deepEqual(faults, [])
  await page.close()
  console.log(`Countdown words are whole at three card sizes: ${stayed} titles stay where they were put, ${moved} move into the card, ${smaller} get smaller letters`)
}

async function run() {
  const bundle = await script('countdown/driver.ts')
  const own = await script('countdown/settings-driver.ts')
  const caption = await script('countdown/words-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/countdown/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel/features/countdown', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    await check(browser, bundle, async edit => {
      peer.stdin.write(JSON.stringify(edit) + '\n')
      const { value, done } = await stream.next()
      assert.ok(!done, 'countdown peer closed')
      return JSON.parse(value)
    })
    await deletions(browser, own)
    await words(browser, caption)
  } finally {
    peer.stdin.end()
    await browser.close()
    assert.equal((await exit)[0], 0)
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })
