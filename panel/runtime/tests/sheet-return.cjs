// Production client -> HTTPS/LAN runtime -> gateway -> simulated HA WebSocket.
// The keys of an open sheet must come by themselves: when their first read fails, and when the gateway restarts
// under the sheet, as every rollout does. Nobody touches the sheet in between. The last part looks at the page's
// own reload for a new version, which must not take a half-typed form away. All data is made up.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')

const hex = (letter, length = 24) => letter.repeat(length)
const month = new Date().toLocaleDateString('en-CA', { timeZone: 'America/New_York' }).slice(0, 7)
const film = { key: hex('e'), category: 'in_theaters', title: 'Paper Birds', year: '2026', liked: true }
const episode = hex('c', 32)
let model = {}
const answers = {
  countdown: () => ({ revision: hex('a'), seconds: 30, canAdd: true, rows: [] }),
  notice: () => ({ paused: false, notice: { text: 'Recycling day', token: hex('d', 32), dismissible: true } }),
  lunch: () => ({ revision: hex('a', 32), months: [{ title: 'North', month, previous: true, next: false }] }),
  health: () => ({ actions: ['recheck'], repairs: {} }),
  movie: () => ({ titles: [film], hidden: [], updated: null, actions: ['detail', 'like', 'dismiss', 'restore', 'refresh'] }),
  timer: () => ({ slots: [
    { slot: 1, state: 'paused', episode, actions: ['add', 'cancel'] }, { slot: 2, state: 'idle', episode: null, actions: [] }, { slot: 3, state: 'idle', episode: null, actions: [] },
  ] }),
  board: () => ({
    board: { rev: hex('a'), source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false },
    grants: ['send', 'message'], autos: [],
  }),
  music: () => ({ launcher: 'https://music.test/', players: [{ home: Object.keys(model).find(key => model[key].group === 'music'), id: `item_${hex('a')}`, revision: hex('1', 32), label: 'Kitchen', state: 'playing',
    title: 'Paper Sails', artist: 'Test Artist', percent: 25, muted: false, actions: ['volume', 'pause', 'off'] }] }),
}
/** The sheets whose keys wait for a read: the card, the group that opens it, one of its keys, and its name in the line. */
const sheets = [
  ['countdown', 'timers', '[data-testid="countdown-manage"]', 'Countdown settings'],
  ['notice', 'notifications', '[data-testid="notice-dismiss"]', 'Notice buttons'],
  ['lunch', 'lunch', '[data-testid^="lunch-settings-"]', 'Lunch settings'],
  ['health', 'health', '[data-testid="health-recheck"]', 'Health buttons'],
  ['movie', 'movies', '[data-testid="movie-refresh"]', 'Movie buttons'],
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
      const asked = [], fail = [], faults = []
      let epoch = 0
      page.on('pageerror', error => faults.push(error.message))
      page.on('websocket', socket => socket.on('framereceived', ({ payload }) => {
        const message = JSON.parse(String(payload))
        if (message.type !== 'snapshot' || !message.available) return
        epoch = message.epoch
        if (message.viewId === 'home') model = message.model
      }))
      await page.route('**/assets/card-actions', route => {
        const { name, body } = route.request().postDataJSON()
        // The speaker card on Home reads by itself.
        if (name !== 'music') asked.push({ name, op: body.op, epoch: Number(route.request().headers()['x-panel-epoch']), at: Date.now() })
        const status = name === 'music' ? undefined : fail.shift()
        return route.fulfill(status ? { status, body: '' } : answers[name] ? { json: answers[name](body) } : { status: 403, body: '' })
      })
      await prepare(page)
      await page.goto(`${origin}/`)
      const id = name => page.getByTestId(name)
      await id('group-weather').waitFor()
      return {
        context, page, id, asked, fail, faults, epoch: () => epoch,
        async open(group) {
          asked.length = 0
          await (group === 'movies' ? id('group-movies').getByRole('button', { name: 'All movies and shows' })
            : group === 'music' ? id('music-glance').locator('.track') : id('group-' + group)).tap()
          await id('detail').waitFor()
        },
        async close() {
          await id('back').tap()
          await id('detail').waitFor({ state: 'detached' })
          await page.locator('.sheet-exit').waitFor({ state: 'detached' })
        },
        /** The gateway goes away under the open sheet and comes back. `away` looks at the sheet meanwhile. */
        async restart(away) {
          const before = epoch
          await id('detail').evaluate(sheet => { sheet.dataset.opened = 'once' })
          await context.setOffline(true)
          await send('disconnect')
          await away()
          assert.equal(epoch, before, 'the link is still down')
          await context.setOffline(false)
          for (let n = 0; epoch === before && n < 120; n++) await page.waitForTimeout(100)
          assert.notEqual(epoch, before, 'a new session')
        },
        still: () => page.locator('[data-testid="detail"][data-opened="once"]').count(),
      }
    }

    const display = await wall()
    const { page, id, asked, fail } = display
    const reads = name => asked.map(call => [call.name, call.op]).filter(([card]) => card === name)
    for (const [name, group, selector, words] of sheets) {
      const key = page.locator(selector + ':enabled')
      const line = id('first-read')
      // The first read fails. The sheet says so and asks again by itself.
      fail.push(503)
      await display.open(group)
      await line.filter({ hasText: `${words} are unavailable. The panel tries again by itself.` }).waitFor()
      assert.equal(await key.count(), 0, `${name}: no key works before the answer`)
      await key.waitFor()
      assert.equal(await line.count(), 0, `${name}: the line goes with the answer`)
      assert.deepEqual(reads(name), [[name, 'read'], [name, 'read']], `${name}: two reads and nothing else`)
      assert.ok(asked[1].at - asked[0].at > 1900, `${name}: about two seconds apart`)
      // A new gateway belongs to a new sheet of movies: it closes, as it did before.
      if (name === 'movie') {
        await display.close()
        continue
      }
      await display.restart(() => key.waitFor({ state: 'detached' }))
      await key.waitFor()
      assert.equal(await display.still(), 1, `${name}: the sheet stayed open and was not touched`)
      assert.deepEqual(reads(name).length, 3, `${name}: one read for the new session`)
      assert.equal(asked.at(-1).epoch, display.epoch(), `${name}: it was asked in the new session`)
      await display.close()
    }

    // A clear no is not asked again.
    fail.push(403)
    await display.open('timers')
    await id('countdown-manage').waitFor({ state: 'detached' })
    await page.waitForTimeout(4000)
    assert.deepEqual([asked.length, await id('first-read').count(), await id('countdown-manage').count()], [1, 0, 0])
    // "Try again" asks at once.
    await display.close()
    fail.push(503)
    await display.open('timers')
    await id('first-read').getByRole('button', { name: 'Try again' }).tap()
    await page.locator('[data-testid="countdown-manage"]:enabled').waitFor()
    assert.ok(asked[1].at - asked[0].at < 1900, 'nobody has to wait who does not want to')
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
    await cancel.tap()
    for (let n = 0; !asked.some(call => call.op === 'cancel') && n < 60; n++) await page.waitForTimeout(100)
    assert.deepEqual(asked.filter(call => call.op === 'cancel').map(call => call.epoch), [display.epoch()], 'a tap acts in the new session, once')
    assert.deepEqual(display.faults, [])
    await display.context.close()

    // The page reloads itself for a new version after a quiet minute. The browser's clock jumps, so nobody waits.
    const minute = 60_000
    async function versioned(group, act) {
      const old = await wall(async page => {
        await page.clock.install()
        await page.route('**/version.json*', route => route.fulfill({ json: { version: 'next-build' } }))
      })
      const reloaded = () => old.page.url().includes('panelVersion=')
      /** Lets the minutes pass, and then the few seconds after which a held reload looks again. */
      const quiet = async ms => {
        for (const step of [ms, 6000]) {
          await old.page.clock.fastForward(step)
          await old.page.waitForTimeout(250)
        }
      }
      await old.open(group)
      await act(old, { quiet, reloaded, arrives: () => old.page.waitForURL(/panelVersion=next-build/) })
      await old.context.close()
    }
    const type = async ({ id }) => {
      await id('board-tabs').getByRole('button', { name: 'Message' }).tap()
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
    // The volume acts at once, so there is nothing to lose.
    await versioned('music', async (old, { quiet, arrives }) => {
      await old.id('detail').locator('input[type="range"]:enabled').first().press('ArrowRight')
      await quiet(minute)
      await arrives()
    })
    console.log(`Open sheets: ${sheets.length} ask again after a failed first read, keys return after a gateway restart without a touch, and a half-typed form holds a new version for ten minutes.`)
  } finally {
    await browser.close()
    proc.stdin.end('finish\n')
    const [code] = await exited
    assert.equal(code, 0)
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })
