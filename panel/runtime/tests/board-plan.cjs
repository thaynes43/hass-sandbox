// Production client -> HTTPS/LAN runtime -> gateway -> the real program that keeps the board (board/), with a made-up day.
// What the family does with the Board once that program has it: what hangs there and what comes, each key, a message that
// waits, the quiet hours. A viewer sees the same and can do nothing, and nobody sees the old queue. No real board is there.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { legible } = require('./legible.cjs')

const button = (scope, name) => scope.getByRole('button', { name, exact: true })
/** What only the controller of AppDaemon has: its queue, its automations, and a second list beside the new one. */
const OLD = /Up next|Upcoming automations|Queue ·|NeverShow|Pending|Fallback|Then stay until replaced/

async function run() {
  const proc = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/browser_server.py'], {
    env: {
      PATH: process.env.PATH, HOME: process.env.HOME, PYTHONPATH: '.:panel/gateway', PANEL_ADMISSION: 'lan',
      PANEL_TEST_CONTROLS: '1', PANEL_TEST_WEEK: '1', PANEL_TEST_BOARDKEEPER: '1',
      ...(process.env.PANEL_TEST_DIST_DIR && { PANEL_TEST_DIST_DIR: process.env.PANEL_TEST_DIST_DIR }),
    },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exited = once(proc, 'exit')
  const lines = createInterface({ input: proc.stdout })[Symbol.asyncIterator]()
  const read = async () => JSON.parse((await lines.next()).value)
  /** What the program itself says, after its clock went on if that is asked for. */
  const keeper = async (command = 'stats') => { proc.stdin.write(`keeper ${command}\n`); return (await read()).board }
  const { origin, controls } = await read()
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  let look = async () => ({})
  try {
    async function display(userAgent, [width, height]) {
      const context = await browser.newContext({
        ignoreHTTPSErrors: true, hasTouch: true, reducedMotion: 'reduce', userAgent, viewport: { width, height }, timezoneId: 'America/New_York',
      })
      await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort())
      const page = await context.newPage()
      page.setDefaultTimeout(9_000)
      const faults = [], asked = [], id = name => page.getByTestId(name)
      page.on('pageerror', error => faults.push(error.message))
      page.on('request', request => { if (request.url().endsWith('/assets/card-actions')) asked.push(request.postDataJSON()) })
      // The day of the program. It stays the time at which the popup is opened: a display whose clock jumps begins anew.
      await page.clock.setFixedTime(new Date((await keeper()).at))
      await page.goto(`${origin}/`)
      await id('group-weather').waitFor()
      await id('group-board').tap()
      await id('board-studio').or(id('board-plan')).first().waitFor()
      const plan = id('board-plan'), row = name => plan.getByRole('button', { name })
      return {
        page, id, faults, asked, row,
        tab: async name => { await page.waitForTimeout(400); await button(id('board-tabs'), name).tap() },
        /** One tap of its own: not the second of a double tap. */
        async tap(key) { await page.waitForTimeout(1100); await key.tap() },
        says: words => id('board-detail').getByRole('status').getByText(words, { exact: true }).waitFor(),
        names: () => plan.getByRole('button').evaluateAll(rows => rows.map(one => one.firstChild.textContent)),
        hangs: words => id('board-detail').getByRole('heading', { name: words, exact: true }).waitFor(),
        notOld: async () => assert.doesNotMatch(await page.locator('body').innerText(), OLD),
      }
    }

    const viewer = await display(controls.spectatorAgent, [1920, 1080])
    const wall = await display(controls.wallAgent, [1280, 720])
    const seen = async one => (await one.id('detail').innerText().catch(String)).replace(/\n+/g, ' | ')
    look = async () => ({ wall: await seen(wall), viewer: await seen(viewer), faults: wall.faults, asked: wall.asked.map(call => JSON.stringify(call).slice(0, 160)) })
    const { id, page, tap, tab, says, row, names, hangs } = wall
    const panel = id('board-detail'), key = name => button(panel, name), can = async name => key(name).isEnabled()

    // The first level: pictures for a child, and one line that says what hangs there and what comes.
    await id('board-note').getByText('School day, until 8:00 AM. Then Weather').waitFor()
    await wall.notOld()
    await button(id('board-studio'), 'Dinosaur').tap()
    await tap(button(id('board-compose'), 'Send to board'))
    await id('board-note').getByText('It is on the board now.').waitFor()
    assert.equal((await keeper()).shown, 'A picture')

    // Everybody sees it, with why it hangs there and what comes back after it. Only the wall has keys.
    await tab('Queue')
    for (const [{ id, notOld, hangs }, name, why] of [[wall, 'A picture', ' · Somebody sent it'], [viewer, 'A message', '']]) {
      await hangs(name)
      assert.match(await id('board-detail').innerText(), new RegExp(`On the board now${why}\\n[\\s\\S]*8:01 AM · 30 min left[\\s\\S]*Coming\\sup\\s[\\s\\S]*Weather\\s+Continues at 8:01 AM`))
      await notOld()
      assert.deepEqual(await legible(id('board-detail')), [], 'the Board with what comes')
    }
    assert.deepEqual(await viewer.page.getByTestId('board-detail').locator('button:enabled').allInnerTexts(), ['More info'])
    assert.deepEqual(viewer.asked, [], 'a viewer asks the program for nothing')
    // It reads what kinds of cards come. Whose birthday it is stands only where somebody can do something about it.
    assert.ok((await names()).includes('Robo\u2019s 7th birthday') && (await viewer.names()).includes('Family: birthday'))
    assert.doesNotMatch(await viewer.page.locator('body').innerText(), /Robo|Somebody sent it|Tap a card/)

    // No key below the list does anything until one is chosen, and then only what it can.
    const below = ['Show it now', 'Sooner', 'Later', 'Remove']
    for (const name of below) assert.equal(await can(name), false, name)
    await row('Weather').tap()
    assert.deepEqual(await Promise.all(below.map(can)), [true, false, false, true])
    await tap(key('Show it now'))
    await says('It is on the board now.')
    for (const { hangs } of [wall, viewer]) await hangs('Weather')
    assert.deepEqual(await Promise.all(below.map(can)), [false, false, false, false], 'the chosen one is no longer in the list')

    // Whoever taps on and on takes one card off, not each that comes under the finger.
    const before = await names(), sent = () => wall.asked.filter(({ body }) => body.op === 'plan').length, count = sent()
    await page.waitForTimeout(1100)
    const place = await key('Skip this one').boundingBox()
    for (let taps = 0; taps < 4; taps++) await page.touchscreen.tap(place.x + place.width / 2, place.y + place.height / 2)
    await says('It is skipped.')
    await page.waitForTimeout(500)
    assert.deepEqual([sent(), (await keeper()).shown], [count + 1, 'A picture'], before.join())

    // Three messages that wait. Their order is that of the family.
    await tab('Words')
    await button(id('board-compose'), 'Time on the board: 30 min').tap()
    await tap(id('board-timing').getByRole('switch', { name: 'After this one' }))
    await wall.notOld()
    for (const words of ['Made up one', 'Made up two', 'Made up three']) {
      await id('board-text').fill(words)
      await tap(button(id('board-compose'), 'Send to board'))
      await id('board-note').getByText(/^It shows at \d+:\d\d AM\.$/).waitFor()
    }
    await tab('Queue')
    const order = async wanted => {
      await page.waitForFunction(wanted => [...document.querySelectorAll('[data-testid=board-plan] button')].map(one => one.firstChild.textContent).filter(name => /^MADE/.test(name)).join() === wanted, wanted)
      assert.deepEqual((await keeper()).line, wanted.split(','))
    }
    await order('MADE UP ONE,MADE UP TWO,MADE UP THREE')
    await tap(row('MADE UP THREE'))
    await tap(key('Sooner'))
    await order('MADE UP ONE,MADE UP THREE,MADE UP TWO')
    await tap(key('Sooner'))
    await order('MADE UP THREE,MADE UP ONE,MADE UP TWO')
    assert.deepEqual([await can('Sooner'), await can('Later')], [false, true], 'the first one can only go back')
    await tap(key('Later'))
    await order('MADE UP ONE,MADE UP THREE,MADE UP TWO')
    await tap(key('Remove'))
    await says('It is removed.')
    await order('MADE UP ONE,MADE UP TWO')

    // Somebody else was faster, between the tap and its request. Nothing is done, and nothing is said to be.
    await row('MADE UP TWO').tap()
    await page.route('**/assets/card-actions', async route => { await keeper('go 40'); await route.continue() }, { times: 1 })
    await tap(key('Sooner'))
    await says('This changed since you opened it. Check it and try again.')
    assert.equal((await keeper()).shown, 'MADE UP ONE', 'the other one was not there to wait any more')

    // All that waits goes only after a question.
    await tap(key('Clear the queue'))
    assert.deepEqual((await keeper()).line, ['MADE UP TWO'])
    await tap(key('Remove all that waits?'))
    await says('All that waited is removed.')
    const { shown, line, interrupted } = await keeper()
    assert.deepEqual([shown, line, interrupted], ['MADE UP ONE', [], []])
    assert.equal(await can('Clear the queue'), false)

    // No school today, and back.
    await tap(key('No school today'))
    await tap(key('No school today?'))
    await says('Noted: no school today.')
    assert.equal((await keeper()).no_school, true)
    await tap(key('There is school today'))
    await tap(key('Is there school today?'))
    await says('Noted: there is school today.')
    assert.equal((await keeper()).no_school, false)

    // Quiet hours and the kinds of cards have the form of the automations.
    await tab('Automations')
    const autos = id('board-automations'), note = id('board-note')
    assert.deepEqual((await autos.getByRole('heading').allInnerTexts()).slice(0, 3), ['Quiet hours', 'Clock', 'Quote of the day'])
    await wall.notOld()
    await button(autos, 'Quiet hours settings').tap()
    await autos.getByLabel('From').fill('20:30')
    await tap(button(autos, 'Save settings'))
    await note.getByText('Quiet hours settings saved.').waitFor()
    await autos.getByText('The board sleeps from 8:30 PM to 6:00 AM.').waitFor()
    assert.deepEqual((await keeper()).quiet, ['20:30', '06:00'])
    await tap(button(autos, 'Turn off Quiet hours'))
    await tap(button(autos, 'Turn off?'))
    await note.getByText('Quiet hours is off.').waitFor()
    await autos.getByText('The board never sleeps.').waitFor()
    await tap(button(autos, 'Turn on Quiet hours'))
    await note.getByText('Quiet hours is on.').waitFor()
    assert.deepEqual((await keeper()).quiet, ['20:30', '06:00'])
    await tap(button(autos, 'Riddle: Show 1 min'))
    await tap(button(autos, 'Replace the board now?'))
    await note.getByText('It is on the board for a minute.').waitFor()

    // What the row names is what comes up, also of a source with several cards. The viewer reads only of which kind it is.
    await keeper('go 9:45')
    await tab('Queue')
    await row('Chores: what comes').waitFor({ timeout: 15_000 })
    await tap(row('Family: what comes'))
    await tap(key('Show it now'))
    await says('It is on the board for a minute.')
    await hangs('Family: what comes')
    assert.equal((await keeper()).shown, 'Family: what comes')
    await viewer.hangs('Family')
    await tap(key('Skip this one'))
    await says(/^It is skipped\./)
    // That is about this moment, and later it is not true any more. So it goes by itself.
    await id('board-detail').getByRole('status').getByText('Tap a card to change it', { exact: true }).waitFor({ timeout: 25_000 })

    // The board sleeps: it says until when, and a message says when it shows.
    await keeper('go 20:31')
    await tab('Pictures')
    await id('board-compose').getByText('The board is asleep. It will not change until it wakes.').waitFor({ timeout: 15_000 })
    await tap(id('board-timing').getByRole('switch', { name: 'After this one' }))
    await button(id('board-studio'), 'Rocket').tap()
    await tap(button(id('board-compose'), 'Send to board'))
    await id('board-note').getByText('The board sleeps. It shows Tue at 6:00 AM.').waitFor()
    await tab('Queue')
    await hangs('The board sleeps')
    assert.equal(await can('Skip this one'), false)
    assert.deepEqual(await legible(id('board-detail')), [], 'the Board at night')

    // Without the program nobody pretends to know, and the old list does not come back.
    await keeper('away')
    await tap(row('A picture'))
    await tap(key('Remove'))
    await says('Not sent. The board does not answer.')
    await wall.notOld()
    await keeper('back')
    await tap(key('Remove'))
    await says('It is removed.')
    assert.deepEqual([...wall.faults, ...viewer.faults], [])
    console.log(JSON.stringify({ requests: wall.asked.length, plan: sent() }))
  } catch (error) {
    console.error(await look())
    throw error
  } finally {
    await browser.close()
    proc.stdin.write('finish\n')
    await Promise.race([exited, new Promise(resolve => setTimeout(resolve, 5_000))])
    proc.kill()
  }
}

run().then(() => console.log('board plan ok')).catch(error => {
  console.error(error)
  process.exitCode = 1
})
