// Production client -> HTTPS/LAN runtime -> gateway -> simulated HA WebSocket.
// The keys of an open sheet must come by themselves: when their first read fails, and when the gateway restarts
// under the sheet, as every rollout does. Nobody touches the sheet in between. The last part looks at the page's
// own reload for a new version, which must not take a half-typed form away. All data is made up.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { movingClock } = require('./page-clock.cjs')
const countdownForm = require('../../client/tests/countdown/form.json')

const hex = (letter, length = 24) => letter.repeat(length)
const day = ahead => new Date(Date.now() + ahead * 864e5).toLocaleDateString('en-CA', { timeZone: 'America/New_York' })
const month = day(0).slice(0, 7), tomorrow = day(1)
const film = { key: hex('e'), category: 'in_theaters', title: 'Paper Birds', year: '2026', liked: true }
const episode = hex('c', 32)
const ASLEEP = 'Synthetic: the board is asleep.'
let model = {}, onBoard, asleep = false
const answers = {
  countdown: () => ({ ...countdownForm, revision: hex('a'), seconds: 30, canAdd: true, rows: [{ key: hex('b'), remaining: '160D 2H 3M', expired: false, generating: false, art: null, draft: {
    title: 'Day trip', subtitle: '', target: `${Number(month.slice(0, 4)) + 1}-06-02T09:15`, prompt: '',
    style: { size: 50, titleSize: 24, position: 70, titlePosition: 8, color: '#ffd24a', shadow: true },
  } }] }),
  notice: () => ({ paused: false, notice: { text: 'Recycling day', token: hex('d', 32), dismissible: true } }),
  lunch: ({ op }) => ({ revision: hex('a', 32), months: [{ title: 'North', month, previous: true, next: false }],
    ...(op === 'settings' && { choices: [...['West', 'Selected school 1'].map(title => ({ title, selected: true })), { title: 'East', selected: false }] }) }),
  health: ({ op }) => op === 'read' ? { actions: ['recheck'], repairs: { Printer: 'power-cycle the printer' } } : { confirmed: true },
  movie: ({ op }) => op === 'detail'
    ? { key: film.key, facts: { summary: 'A test screening.' }, showtimes: { note: '', days: [{ date: tomorrow, theaters: [{ name: 'Local cinema', times: ['6:15 PM'] }] }] } }
    // A like is answered with other lists, so that a late answer shows if it counts.
    : { titles: op === 'like' ? [] : [film], hidden: [{ ...film, key: hex('f'), title: 'The Jetty', liked: false }], updated: null,
        actions: ['detail', 'like', 'dismiss', 'restore', 'refresh'] },
  timer: () => ({ slots: [
    { slot: 1, state: 'paused', episode, actions: ['add', 'cancel'] }, { slot: 2, state: 'idle', episode: null, actions: [] }, { slot: 3, state: 'idle', episode: null, actions: [] },
  ] }),
  board: ({ op, frame }) => op === 'send' ? { requested: !!(onBoard = frame) } : {
    board: { rev: hex('a'), source: onBoard ? 'user' : 'clock', frame: onBoard ?? ' '.repeat(132), sleeping: asleep, manual: !!onBoard, warn: asleep ? ASLEEP : '', done: 'It is on the board now.' },
    grants: ['send'], autos: [], ai: { picture: { asked: [], kept: {} }, message: { asked: [], kept: {} } },
  },
  music: () => ({ launcher: 'https://music.test/', players: [{ home: Object.keys(model).find(key => model[key].group === 'music'), id: `item_${hex('a')}`, revision: hex('1', 32), label: 'Kitchen', state: 'playing',
    title: 'Paper Sails', artist: 'Test Artist', percent: 25, muted: false, actions: ['volume', 'pause', 'off'] }] }),
}
/**
 * The sheets whose keys wait for a read: the card, the group that opens it, one of its keys, and its name in the line.
 * `goes`: while the link is down its keys are grey or gone. The others stay, and a tap says that it is not available.
 */
const sheets = [
  ['countdown', 'timers', '[data-testid="countdown-manage"]', 'Countdown settings', 'goes'],
  ['notice', 'notifications', '[data-testid="notice-dismiss"]', 'Notice buttons'],
  ['lunch', 'lunch', '[data-testid^="lunch-settings-"]', 'Lunch settings', 'goes'],
  ['health', 'health', '[data-testid="health-recheck"]', 'Health buttons'],
  ['movie', 'movies', '[data-testid="movie-refresh"]', 'Movie buttons'],
  ['board', 'board', '[data-testid="board-tabs"] button:nth-child(2)', 'Board controls'],
]

async function run() {
  const proc = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/browser_server.py'], {
    env: {
      PATH: process.env.PATH, HOME: process.env.HOME, PYTHONPATH: '.:panel/gateway', PANEL_ADMISSION: 'lan',
      PANEL_TEST_CONTROLS: '1', PANEL_TEST_WEEK: '1', PANEL_TEST_CAMERAS: '1', PANEL_CAMERA_STILLS: '1',
      ...(process.env.PANEL_TEST_DIST_DIR && { PANEL_TEST_DIST_DIR: process.env.PANEL_TEST_DIST_DIR }),
    },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exited = once(proc, 'exit')
  const lines = createInterface({ input: proc.stdout })[Symbol.asyncIterator]()
  const read = async () => JSON.parse((await lines.next()).value)
  const send = command => { proc.stdin.write(command + '\n'); return read() }
  const { origin, controls } = await read()
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  let shown = async () => ({})
  try {
    /** A wall that may act. `asked` holds every request of a card, `fail` the answers that come before the good ones. */
    async function wall(prepare = () => {}) {
      const context = await browser.newContext({
        ignoreHTTPSErrors: true, hasTouch: true, reducedMotion: 'reduce', userAgent: controls.wallAgent,
        viewport: { width: 1920, height: 1080 }, timezoneId: 'America/New_York',
      })
      await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort())
      const page = await context.newPage()
      page.setDefaultTimeout(12_000)
      const asked = [], fail = [], faults = [], slow = {}
      let epoch = 0, frame = ''
      page.on('pageerror', error => faults.push(error.message))
      page.on('websocket', socket => socket.on('framereceived', ({ payload }) => {
        frame = String(payload)
        const message = JSON.parse(frame)
        if (message.type !== 'snapshot' || !message.available) return
        epoch = message.epoch
        if (message.viewId === 'home') model = message.model
      }))
      await page.route('**/assets/card-actions', async route => {
        const { name, body } = route.request().postDataJSON()
        // The Board asks for its ready-made things beside its readings.
        if (body.op === 'ideas') return route.fulfill({ json: { pictures: [], words: [], ideas: { picture: [], message: [] } } })
        // The speaker card on Home reads by itself.
        if (name !== 'music') asked.push({ name, op: body.op, epoch: Number(route.request().headers()['x-panel-epoch']), at: Date.now() })
        await slow[body.op]
        const status = name === 'music' ? undefined : fail.shift()
        return route.fulfill(status ? { status, body: '' } : answers[name] ? { json: answers[name](body) } : { status: 403, body: '' })
      })
      await prepare(page)
      await page.goto(`${origin}/`)
      const id = name => page.getByTestId(name)
      await id('group-weather').waitFor()
      return {
        context, page, id, asked, fail, faults, slow, epoch: () => epoch,
        async open(group) {
          asked.length = 0
          await (group === 'movies' ? id('group-movies').getByRole('button', { name: 'All movies and shows' })
            : id('group-' + group)).tap()
          await id('detail').waitFor()
        },
        async close() {
          await id('back').tap()
          await id('detail').waitFor({ state: 'detached' })
          await page.locator('.sheet-exit').waitFor({ state: 'detached' })
        },
        /**
         * The gateway goes away under the open sheet and comes back. `away` looks at the sheet meanwhile. Without it
         * the link is back at once, and a request that was under way can still be answered.
         */
        async restart(away) {
          const before = epoch
          await id('detail').evaluate(sheet => { sheet.dataset.opened = 'once' })
          if (away) await context.setOffline(true)
          await send('disconnect')
          if (away) {
            await away()
            assert.equal(epoch, before, 'the link is still down')
            await context.setOffline(false)
          }
          for (let n = 0; epoch === before && n < 120; n++) await page.waitForTimeout(100)
          assert.notEqual(epoch, before, 'a new session')
        },
        still: () => page.locator('[data-testid="detail"][data-opened="once"]').count(),
        /** Another outdoor temperature arrives, as readings do all day. */
        async reading(degrees) {
          await send('delta ' + degrees)
          await this.hears(`"${degrees}"`)
        },
        async hears(words) {
          for (let n = 0; !frame.includes(words) && n < 120; n++) await page.waitForTimeout(100)
          assert.ok(frame.includes(words), words + ' reached the page')
        },
      }
    }

    const display = await wall()
    const report = wall => async () => ({ asked: wall.asked, left: wall.fail, faults: wall.faults, text: await wall.id('detail').innerText({ timeout: 500 }).catch(() => 'no sheet') })
    shown = report(display)
    const { page, id, asked, fail } = display
    const reads = name => asked.map(call => [call.name, call.op]).filter(([card]) => card === name)
    for (const [name, group, selector, words, goes] of sheets) {
      const key = page.locator(selector + ':enabled')
      const line = id('first-read')
      // The first read fails. The sheet says so and asks again by itself.
      fail.push(503)
      await display.open(group)
      await line.filter({ hasText: `${words} are unavailable. The panel tries again by itself.` }).waitFor()
      assert.ok(asked.length, `${name}: the gateway is asked at once, before the sheet says that it failed`)
      assert.equal(await key.count(), 0, `${name}: no key works before the answer`)
      await key.waitFor()
      assert.equal(await line.count(), 0, `${name}: the line goes with the answer`)
      assert.deepEqual(reads(name), [[name, 'read'], [name, 'read']], `${name}: two reads and nothing else`)
      assert.ok(asked[1].at - asked[0].at > 1900, `${name}: about two seconds apart`)
      await display.restart(async () => {
        if (goes) await key.waitFor({ state: 'detached' })
        else assert.equal(await key.count(), 1)
      })
      for (let n = 0; asked.at(-1).epoch !== display.epoch() && n < 60; n++) await page.waitForTimeout(100)
      await key.waitFor()
      assert.equal(await display.still(), 1, `${name}: the sheet stayed open and was not touched`)
      assert.deepEqual(reads(name).length, 3, `${name}: one read for the new session`)
      assert.equal(asked.at(-1).epoch, display.epoch(), `${name}: it was asked in the new session`)
      await display.close()
    }

    // The gateway goes away while the chosen schools are being saved. The sheet says that it does not know, and an
    // answer from the session that is over, good or bad, changes nothing any more.
    for (const status of [undefined, 504]) {
      let answer
      display.slow.save = new Promise(resolve => { answer = resolve })
      await display.open('lunch')
      const lunch = id('detail')
      await lunch.locator('[data-testid^="lunch-settings-"]:enabled').tap()
      await lunch.getByRole('checkbox', { name: 'East' }).tap()
      await lunch.locator('[data-testid^="lunch-save-"]:enabled').tap()
      await lunch.getByText('Saving schools…').waitFor()
      await display.restart()
      await lunch.locator('[data-testid^="lunch-settings-"]:enabled').waitFor()
      const unknown = lunch.getByText('Could not confirm your school selection.', { exact: true })
      await unknown.waitFor()
      const before = asked.length
      if (status) fail.push(status)
      answer()
      await page.waitForTimeout(1000)
      assert.deepEqual([await unknown.count(), asked.length, fail.length], [1, before, 0], 'an old answer changes nothing')
      assert.equal(await lunch.locator('[data-testid^="lunch-settings-"]:enabled').count(), 1)
      await display.close()
      display.slow.save = undefined
    }

    // A clear no is not asked again.
    fail.push(403)
    await display.open('timers')
    await id('countdown-manage').waitFor({ state: 'detached' })
    await page.waitForTimeout(4000)
    assert.deepEqual([asked.length, await id('first-read').count(), await id('countdown-manage').count()], [1, 0, 0])
    await display.close()

    // Something is on the stove. The keys of a running timer need no read, only the session.
    await send('week pause')
    await id('group-timers').locator('[data-status="paused"]').waitFor()
    await display.open('timers')
    const cancel = page.locator('[data-testid="timer1-cancel"]:enabled')
    await cancel.waitFor()
    await display.restart(async () => {
      await id('detail').getByText('The timer buttons come back with the connection.').waitFor()
      assert.equal(await id('timer-view-only').count(), 0, 'a display that may act never says view only')
      assert.equal(await cancel.count(), 0)
    })
    await cancel.waitFor()
    assert.equal(await display.still(), 1)
    assert.equal(await id('timer-view-only').count(), 0)
    await cancel.tap()
    await id('timer1-note').filter({ hasText: 'Tap again to cancel' }).waitFor()
    await page.waitForTimeout(400) // the question takes no answer for 350 ms
    await cancel.tap()
    for (let n = 0; !asked.some(call => call.op === 'cancel') && n < 60; n++) await page.waitForTimeout(100)
    assert.deepEqual(asked.filter(call => call.op === 'cancel').map(call => call.epoch), [display.epoch()], 'a tap acts in the new session, once')
    await display.close()

    // Movies keeps the open title and the place in its lists. What only a display with rights may see, and what was
    // asked or under way, ends with the session.
    const cinema = () => id('movie-showtimes').getByText('Local cinema', { exact: true })
    const stays = async () => {
      assert.deepEqual([await display.still(), await id('movie-title').getByRole('heading', { name: 'Paper Birds' }).count(),
        await page.locator('[data-testid="movie-shelf-in_theaters"][data-opened="once"]').count()], [1, 1, 1], 'the title and the lists stay')
    }
    await display.open('movies')
    await id('movie-shelf-in_theaters').getByText('Paper Birds', { exact: true }).tap()
    await id('movie-shelf-in_theaters').evaluate(shelf => { shelf.dataset.opened = 'once' })
    await cinema().waitFor()
    await id('movie-dismiss').tap()
    await id('movie-dismiss-yes').waitFor()
    await display.restart(async () => {})
    await id('movie-dismiss').waitFor()
    await cinema().waitFor()
    assert.equal(await id('movie-dismiss-yes').count(), 0, 'an open question ends with its session')
    await stays()

    // A dismissal waits for no details. When its session goes before the answer, the sheet does not call it done, and
    // nothing sends it again.
    let details, dismissed
    display.slow.detail = new Promise(resolve => { details = resolve })
    display.slow.dismiss = new Promise(resolve => { dismissed = resolve })
    asked.length = 0
    await display.restart(async () => {})
    for (let n = 0; !asked.some(call => call.op === 'detail') && n < 60; n++) await page.waitForTimeout(100)
    await id('movie-dismiss').tap()
    await id('movie-dismiss-yes').tap()
    await id('movie-tools').getByText('Sending…').waitFor()
    for (let n = 0; !asked.some(call => call.op === 'dismiss') && n < 60; n++) await page.waitForTimeout(100)
    assert.deepEqual(asked.filter(call => call.op === 'dismiss').map(call => call.epoch), [display.epoch()], 'it leaves while the details load')
    await display.restart()
    details()
    dismissed()
    await id('movie-tools').getByText('Not confirmed. Check the list before trying again.').waitFor()
    await cinema().waitFor()
    await stays()

    let late
    display.slow.like = new Promise(resolve => { late = resolve })
    await id('movie-like').tap()
    await id('movie-tools').getByText('Sending…').waitFor()
    await display.restart()
    await page.locator('[data-testid="movie-like"]:enabled').waitFor()
    await cinema().waitFor()
    const known = asked.length
    late()
    await page.waitForTimeout(1000)
    await id('movie-tools').getByText('Not confirmed. Check the list before trying again.').waitFor()
    assert.deepEqual([await id('movie-like').count(), asked.length], [1, known], 'an old answer changes nothing')
    await stays()

    await id('movie-hidden').waitFor()
    const devtools = await display.context.newCDPSession(page)
    await display.restart(() => devtools.send('Emulation.setUserAgentOverride', { userAgent: controls.spectatorAgent }))
    await id('movie-like').waitFor({ state: 'detached' })
    assert.deepEqual([await id('movie-hidden').count(), await id('movie-showtimes').count(), await id('movie-refresh').count(), await id('first-read').count()], [0, 0, 0, 0],
      'a display that comes back as a viewer sees none of it')
    await stays()
    await page.waitForTimeout(3000)
    assert.equal(asked.length, known, 'and asks for nothing')
    assert.deepEqual(asked.map(call => call.op).filter(op => !['read', 'detail'].includes(op)), ['dismiss', 'like'], 'nothing was sent twice')
    assert.deepEqual(display.faults, [])
    await display.context.close()

    // What is typed for the board outlives the gateway, nothing is sent by itself, and nothing twice. A restarted gateway
    // counts from 1 again, so here each connection does.
    const writer = await wall(page => page.addInitScript(() => {
      const { get } = Object.getOwnPropertyDescriptor(MessageEvent.prototype, 'data')
      const links = new WeakMap()
      Object.defineProperty(MessageEvent.prototype, 'data', { get() {
        const data = get.call(this)
        if (typeof data !== 'string') return data
        const epochs = links.get(this.target) ?? []
        links.set(this.target, epochs)
        return data.replace(/"epoch":(\d+)/, (_, epoch) => {
          if (!epochs.includes(epoch)) epochs.push(epoch)
          return `"epoch":${epochs.indexOf(epoch) + 1}`
        })
      } })
    }))
    shown = report(writer)
    {
      const { id, asked, page, slow } = writer
      const words = id('board-text'), note = id('board-note')
      const key = id('board-compose').getByRole('button', { name: 'Send to board' })
      const able = key.and(page.locator(':enabled')), sends = () => asked.filter(call => call.op === 'send').length
      const hold = op => {
        let release
        const mine = slow[op] = new Promise(resolve => { release = resolve })
        return () => { if (slow[op] === mine) slow[op] = undefined; release() }
      }
      const reads = async more => { for (let n = 0; asked.length < more && n < 60; n++) await page.waitForTimeout(100) }
      await writer.open('board')
      await id('board-tabs').getByRole('button', { name: 'Words' }).tap()
      await words.fill('Half a')
      await able.waitFor()
      let release
      await writer.restart(async () => {
        await note.getByText('Offline. Changes are paused.').waitFor()
        assert.ok(await key.isDisabled())
        await words.fill('Half a message')
        asked.length = 0
        asleep = true
        release = hold('read')
      })
      await reads(1)
      const waits = async () => {
        await page.waitForTimeout(300)
        assert.deepEqual([await key.isDisabled(), await note.innerText()], [true, 'Not on the board yet'], 'the new session has not answered yet')
      }
      await waits()
      // The editors read again by themselves. What frees the keys is the answer to the sheet's own read, a second later.
      const next = hold('read')
      release()
      await reads(2)
      await waits()
      // That answer comes when yet another session has begun, and says nothing about that one.
      release = hold('read')
      await writer.restart()
      await reads(3)
      next()
      await waits()
      release()
      await able.waitFor()
      await id('board-compose').getByText(ASLEEP).waitFor()
      asleep = false
      assert.deepEqual([await words.inputValue(), await writer.still(), sends()], ['Half a message', 1, 0], 'the text is still there, and nothing went out by itself')

      // It still waits its turn behind another change when its session ends. Then it is never sent.
      release = hold('make')
      asked.length = 0
      await id('board-tabs').getByRole('button', { name: 'Pictures' }).tap()
      await id('board-studio').getByLabel('Picture subject').fill('A made-up tree')
      await id('board-studio').getByRole('button', { name: 'Draw it' }).tap()
      await id('board-tabs').getByRole('button', { name: 'Words' }).tap()
      await able.tap()
      await note.getByText('Sending…').waitFor()
      const before = asked.length
      await writer.restart()
      await reads(before + 1)
      release()
      await note.getByText('Not sent. Try again.').waitFor()
      await able.waitFor()
      assert.deepEqual([sends(), await words.inputValue(), onBoard], [0, 'Half a message', undefined], 'a send of the session before')

      // It waits for no reading, however long one takes. The session ends while it is being sent. The next one sees it on the board.
      const late = hold('read')
      await id('board-tabs').getByRole('button', { name: 'Paint' }).tap()
      await id('board-tabs').getByRole('button', { name: 'Words' }).tap()
      release = hold('send')
      await able.tap()
      await note.getByText('Sending…').waitFor()
      for (let n = 0; !sends() && n < 20; n++) await page.waitForTimeout(100)
      assert.equal(sends(), 1, 'it leaves while the board is being read')
      slow.read = undefined
      await writer.restart()
      late()
      release()
      await note.getByText('It is on the board now.').waitFor()
      assert.deepEqual([sends(), onBoard.trim()], [1, 'HALF A MESSAGE'], 'sent once')

      // This time the gateway is back before Home Assistant is, and has no reading to show.
      await words.fill('Another message')
      let house
      await writer.restart(async () => {
        await send('outage')
        house = writer.hears('"available":false').then(async () => {
          await page.waitForTimeout(500)
          assert.deepEqual([await words.inputValue(), await key.isDisabled()], ['Another message', true])
          await send('resume')
        })
      })
      await house
      await able.waitFor()
      assert.deepEqual([await words.inputValue(), sends()], ['Another message', 1])

      // What was typed does not stay on a display that may only look.
      const tools = await writer.context.newCDPSession(page)
      await writer.restart(() => tools.send('Emulation.setUserAgentOverride', { userAgent: controls.spectatorAgent }))
      await words.waitFor({ state: 'detached' })
      await id('board-detail').waitFor()
      assert.deepEqual([await id('board-tabs').count(), await writer.still(), sends()], [0, 1, 1])
      assert.deepEqual(writer.faults, [])
      await writer.context.close()
    }

    // Both at once, as in a rollout: the file of a sheet is gone, and the link drops too. The sheet that says so waits.
    // The page loads anew before the link is back, and the first session after that opens this sheet, once.
    const SCRIPTS = '**/assets/*.js', VERSION = '**/version.json*'
    const gone = route => route.abort('internetdisconnected')
    const walls = await Promise.all([
      // A display, a card, its title, its content, and whether the frame that all sheets share has come. Without it the
      // words stand over Home.
      ['movies', 'Media & Movies', 'movie-shelf-in_theaters', true],
      ['garage', 'Garage Doors', 'access-detail', true],
      ['calendar', 'Family Calendar', 'calendar-browser', false],
    ].map(async ([group, title, content, framed]) => {
      const both = await wall(async page => {
        await page.addInitScript(() => {
          // This link stays down over a new page, while files still come.
          const Link = window.WebSocket
          window.WebSocket = class extends Link {
            constructor(url, ...rest) { super(window.sessionStorage.getItem('down') ? 'wss://127.0.0.1:9' : url, ...rest) }
          }
          window.sheets = 0
          new MutationObserver(changes => {
            for (const { addedNodes } of changes) for (const node of addedNodes) if (node.dataset?.testid === 'detail') window.sheets += 1
          }).observe(document, { childList: true, subtree: true })
        })
      })
      const lost = both.page.locator(framed ? '[data-testid="detail"] .lost' : '.home > .lost').filter({ hasText: `${title.split(' ').at(-1)} is unavailable` })
      return { ...both, group, title, content, framed, lost, opened: () => both.page.evaluate(() => window.sheets) }
    }))
    const each = act => Promise.all(walls.map(act))
    shown = async () => Promise.all(walls.map(wall => report(wall)()))
    /** The gateway drops every display, and each comes back with a new session. */
    const drop = async () => {
      const before = walls.map(wall => wall.epoch())
      await send('disconnect')
      await each(async ({ page, epoch }, at) => {
        for (let n = 0; epoch() === before[at] && n < 120; n++) await page.waitForTimeout(100)
        assert.notEqual(epoch(), before[at], 'a new session')
      })
    }
    await each(async ({ page, id, group, framed, lost, open, close }) => {
      if (framed) {
        await open('schedule')
        await close()
      }
      await page.route(SCRIPTS, gone)
      await page.route(VERSION, gone)
      await (group === 'movies' ? id('group-movies').getByRole('button', { name: 'All movies and shows' }) : id('group-' + group)).tap()
      await lost.waitFor()
    })
    await drop()
    await each(async ({ page, group, lost }) => {
      await page.waitForTimeout(500)
      assert.equal(await lost.count(), 1, `${group}: the words outlast the session`)
    })
    await each(({ page }) => page.evaluate(() => window.sessionStorage.setItem('down', 'yes')))
    await send('disconnect')
    await each(async ({ page, group, opened }) => {
      const loaded = page.waitForEvent('load', { timeout: 16_000 })
      await page.unroute(SCRIPTS, gone)
      await page.unroute(VERSION, gone)
      await loaded
      await page.waitForTimeout(1000)
      assert.equal(await opened(), 0, `${group}: nothing opens without a session`)
    })
    await each(async ({ page, id, title, content }) => {
      await page.evaluate(() => {
        window.sessionStorage.removeItem('down')
        window.dispatchEvent(new Event('online'))
      })
      await id('detail').getByTestId(content).first().waitFor()
      // The keys of the calendar stand in the place of its title. The sheet keeps the name.
      assert.equal(await id('detail').getAttribute('aria-label'), title)
    })
    // The next loss is an ordinary one. Every sheet stays, and none opens again.
    await drop()
    await each(async ({ context, page, id, group, opened, faults }) => {
      await page.waitForTimeout(1000)
      assert.deepEqual([await id('detail').count(), await opened()], [1, 1], `${group}: opened once`)
      await page.reload()
      await id('group-weather').waitFor()
      await page.waitForTimeout(1000)
      assert.equal(await opened(), 0, `${group}: a later page does not open it`)
      assert.deepEqual(faults, [])
      await context.close()
    })

    // A file that is only late comes to a sheet of the session before, and fills it for the live one.
    const waits = await wall(page => page.addInitScript(() => {
      const set = window.setTimeout
      window.setTimeout = (run, wait, ...rest) => set(run, wait === 10_000 ? 1500 : wait, ...rest)
    }))
    shown = report(waits)
    await waits.open('board')
    await waits.close()
    for (const [group, content] of [['garage', 'access-detail'], ['calendar', 'calendar-browser']]) {
      const held = [], hold = route => void held.push(route)
      await waits.page.route(VERSION, gone)
      await waits.page.route(SCRIPTS, hold)
      await waits.open(group)
      await waits.id('detail').locator('.lost').waitFor()
      await waits.restart()
      assert.deepEqual([await waits.still(), held.length > 0], [1, true])
      await waits.page.unroute(SCRIPTS, hold)
      await Promise.all(held.map(route => route.continue()))
      await waits.id(content).waitFor()
      assert.equal(await waits.still(), 1, group + ' is the same sheet')
      await waits.close()
    }
    assert.deepEqual(waits.faults, [])
    await waits.context.close()

    // Here the page's clock stands still but for `pass`, so no question lapses and nothing asks again by itself.
    const calm = await wall(movingClock)
    shown = report(calm)
    const at = calm.id, sheet = at('detail')
    const pass = ms => calm.page.clock.runFor(ms)
    await calm.page.clock.pauseAt(Date.now() + 5000)
    // A reading of something else arrives between the first and the second tap. The question must still stand.
    let degrees = 40
    async function twice(group, op, first, question, second) {
      if (!await sheet.count()) await calm.open(group)
      await pass(500)
      await first()
      await question().waitFor()
      await calm.reading(++degrees)
      await pass(600)
      assert.equal(await question().count(), 1, `${op}: the question stands after a reading of something else`)
      await second()
      for (let n = 0; calm.asked.filter(call => call.op === op).length < 1 && n < 60; n++) {
        await pass(100)
        await calm.page.waitForTimeout(50)
      }
      assert.equal(calm.asked.filter(call => call.op === op).length, 1, `${op}: sent once`)
    }
    const leave = async () => {
      await at('back').tap()
      for (let n = 0; await sheet.count() + await calm.page.locator('.sheet-exit').count() && n < 60; n++) {
        await pass(100)
        await calm.page.waitForTimeout(50)
      }
    }
    const key = name => at(name).and(calm.page.locator(':enabled'))
    await twice('timers', 'cancel', () => key('timer1-cancel').tap(),
      () => at('timer1-note').filter({ hasText: 'Tap again to cancel' }), () => key('timer1-cancel').tap())
    calm.asked.length = 0
    calm.fail.push(503)
    await sheet.getByRole('button', { name: 'Countdown', exact: true }).tap()
    await at('first-read').waitFor()
    await pass(500)
    assert.equal(calm.asked.length, 1)
    await at('first-read').getByRole('button', { name: 'Try again' }).tap()
    await key('countdown-manage').waitFor()
    assert.equal(calm.asked.length, 2, '"Try again" asks at once')
    await twice('timers', 'delete', async () => {
      await key('countdown-manage').tap()
      await key('countdown-remove').tap()
    }, () => at('countdown-confirm-delete'), () => key('countdown-confirm-delete').tap())
    await leave()
    await twice('notifications', 'clear', () => key('notice-dismiss').tap(),
      () => at('notice-confirm'), () => key('notice-dismiss-confirm').tap())
    await leave()
    await send('week beat')
    await twice('health', 'repair', async () => {
      await sheet.getByRole('button', { name: 'Printer', exact: true }).tap()
      await key('health-repair').tap()
    }, () => at('health-repair').filter({ hasText: 'Tap again to power-cycle the printer' }), () => key('health-repair').tap())
    await leave()
    await twice('movies', 'dismiss', async () => {
      await at('movie-shelf-in_theaters').getByText('Paper Birds', { exact: true }).tap()
      await key('movie-dismiss').tap()
    }, () => at('movie-dismiss-yes'), () => key('movie-dismiss-yes').tap())
    await leave()
    const east = () => sheet.getByRole('checkbox', { name: 'East', checked: true })
    await twice('lunch', 'save', async () => {
      await sheet.locator('[data-testid^="lunch-settings-"]:enabled').tap()
      await sheet.getByRole('checkbox', { name: 'East' }).tap()
    }, east, () => sheet.locator('[data-testid^="lunch-save-"]:enabled').tap())
    assert.deepEqual(calm.faults, [])
    await calm.context.close()

    // The page reloads itself for a new version after a quiet minute. The browser's clock jumps, so nobody waits.
    const minute = 60_000
    async function versioned(group, act, served = route => route.fulfill({ json: { version: 'next-build' } })) {
      const old = await wall(async page => {
        await movingClock(page)
        await page.route(VERSION, served)
      })
      shown = report(old)
      const reloaded = () => old.page.url().includes('panelVersion=')
      /** Lets the minutes pass, and then the few seconds after which a held reload looks again. */
      const quiet = async ms => {
        for (const step of [ms, 6000]) {
          await old.page.clock.fastForward(step)
          await old.page.waitForTimeout(250)
        }
      }
      if (group) await old.open(group)
      await act(old, { quiet, reloaded, arrives: () => old.page.waitForURL(/panelVersion=/) })
      await old.context.close()
    }
    const type = async ({ id }) => {
      await id('board-tabs').getByRole('button', { name: 'Words' }).tap()
      await id('board-text').fill('Half a message')
    }
    await versioned('board', async (old, { quiet, reloaded, arrives }) => {
      await type(old)
      await quiet(5 * minute)
      assert.equal(reloaded(), false, 'typed, and five quiet minutes')
      await quiet(5 * minute)
      await arrives()
    })
    await versioned('board', async (old, { quiet, reloaded, arrives }) => {
      await type(old)
      await quiet(2 * minute)
      assert.equal(reloaded(), false)
      await old.close()
      await quiet(minute)
      await arrives()
    })
    await versioned('board', async (old, { quiet, arrives }) => {
      await quiet(minute)
      await arrives()
    })
    // The same build, but a file of it is missing. That waits for what is typed too, and for no minute after it.
    await versioned('board', async (old, { quiet, reloaded, arrives }) => {
      await type(old)
      await old.page.evaluate(() => import(new URL('assets/gone.js', document.baseURI).href).catch(() => {}))
      await quiet(5 * minute)
      assert.equal(reloaded(), false, 'typed, with a missing file')
      await old.close()
      await quiet(3000)
      await arrives()
    }, route => route.continue())
    // A light's slider acts at once, so there is nothing to lose. This light is made up too.
    await versioned('', async ({ page, id }, { quiet, arrives }) => {
      const level = shown => page.locator(`[data-testid="device-level"][aria-valuetext="${shown}"]:enabled`)
      await id('nav-' + controls.room.split('/')[1]).tap()
      await id(`entry-${controls.key}-power`).tap()
      await send('controls wait 1')
      await send('controls confirm')
      await id('entry-' + controls.key).tap()
      await level('50%').press('End')
      await send('controls wait 2')
      await send('controls confirm')
      await level('100%').waitFor()
      await quiet(minute)
      await arrives()
    })
    console.log(`Open sheets: ${sheets.length} ask again after a failed first read, keys return after a gateway restart without a touch, a sheet whose file was lost with the link opens once in the next page, a question outlasts other readings, and a half-typed form holds a new version for ten minutes.`)
  } catch (error) {
    console.error('At the failure:', JSON.stringify(await shown()).slice(0, 2000))
    throw error
  } finally {
    await browser.close()
    proc.stdin.end('finish\n')
    const [code] = await exited
    assert.equal(code, 0)
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })
