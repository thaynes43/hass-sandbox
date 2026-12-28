// Production client -> HTTPS/LAN runtime -> gateway -> simulated HA WebSocket.
// Svelte hears most events at the root of the page, and only those it was told of. A name that is
// missing there gives a control that does nothing. So every sheet is opened first after a fresh
// load, and each kind of event that its controls wait for is made with a finger, a mouse or a key.
// Recorders stand in for the handlers meanwhile, so no gesture sends anything.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { setTimeout: delay } = require('node:timers/promises')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { calendarPage, hours } = require('./calendar-page.cjs')
const { chosenAgain, installKeys } = require('./chosen-again.cjs')
const countdownForm = require('../../client/tests/countdown/form.json')

const hex = (letter, length = 24) => letter.repeat(length)
const day = n => new Date(Date.now() + n * 864e5).toLocaleDateString('en-CA', { timeZone: 'America/New_York' })
const weekday = new Date(day(0)).getUTCDay()
const frame = Array.from({ length: 132 }, (_, i) => i % 3 ? 'A' : ' ').join('')
const style = { size: 50, titleSize: 24, color: '#ffd24a', position: 70, titlePosition: 8, shadow: true }
const film = { key: hex('e'), category: 'in_theaters', title: 'Paper Birds', year: '2026', liked: true }
let model = {}
// Ready-made things for the board: two drawings, a message, and what AI can be asked for.
const ideas = {
  pictures: ['Duck', 'Boat'].map((name, at) => [name, frame, `data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 22 6'><path d='M${at} 0h9v6z'/></svg>`]),
  words: [['Good night', 'GOOD NIGHT', 'f', 'M4 4h9v9z']], ideas: { picture: [['AI surprise', 'M4 4h9v9z']], message: [['A joke', 'M4 4h9v9z']] },
}

// AI answers at once here, with the same picture for everybody.
const asked = [{ id: 'synthetic1', idea: 'Winter trees', busy: false, frame }]
const kept = { picture: { 'Winter trees': true }, message: { 'A riddle': false } }

// What the gateway's card actions would answer: enough for every field and button to be on show.
const answers = {
  board: ({ op, category, page, id, kind, idea, on, auto }) => op === 'make' ? { requested: !!asked.push({ id, busy: false, frame }) }
    : op === 'keep' ? { requested: on ? !!(kept[kind] = { ...kept[kind], [idea]: auto }) : delete kept[kind][idea] } : op === 'ideas' ? ideas : op === 'library'
    ? { category, page, pages: 3, items: [0, 1, 2].map(n => ({ item: hex('abc'[n]), name: `Saved item ${n}`, rating: n, frame, words: { text: 'SAVED', border: '' }, live: null })) }
    : {
        board: { rev: hex('a'), source: 'clock', frame, sleeping: false, manual: false }, library: { message: 14, art: 9 },
        grants: ['send', 'library', 'schedule'], ai: {
          picture: { asked, kept: kept.picture }, message: { asked, kept: kept.message },
        },
        autos: [{ auto: 'weather', name: 'Weather', show: 'Show 30 s', off: 'Turn off and remove?', rev: hex('c'), on: true, next: 0, settings: { time_list: ['07:30', '12:00'], ttl_minutes: 15, should_expire: true },
          fields: [{ key: 'time_list', label: 'Show at' }, { key: 'ttl_minutes', label: 'Time on the board', min: 1, max: 1440, unit: 'min' }, { key: 'should_expire', label: 'Leave the board when time ends' }] }],
      },
  countdown: () => ({ ...countdownForm, revision: hex('a'), seconds: 30, canAdd: true, rows: [
    { key: hex('b'), draft: { title: 'Day trip', subtitle: 'Bring boots', target: `${+day(0).slice(0, 4) + 1}-06-02T09:15`, prompt: 'A lake at dawn', style }, remaining: '160D 2H 3M', expired: false, generating: false, art: null },
  ] }),
  timer: () => ({ slots: [
    { slot: 1, state: 'paused', episode: hex('c', 32), actions: ['add', 'cancel'] }, { slot: 2, state: 'idle', episode: null, actions: [] }, { slot: 3, state: 'idle', episode: null, actions: [] },
  ] }),
  notice: () => ({ paused: false, notice: { text: 'Recycling day', token: hex('d', 32), dismissible: true } }),
  movie: ({ op }) => op === 'detail'
    ? { key: film.key, facts: { summary: 'A test screening.' }, showtimes: { note: '', days: [{ date: day(1), theaters: [{ name: 'Local cinema', times: ['6:15 PM'] }] }] } }
    : { titles: [film], hidden: [{ ...film, key: hex('f'), title: 'The Jetty', liked: false }], updated: null, actions: ['detail', 'like', 'dismiss', 'restore', 'refresh'] },
  calendar: ({ view = 'month' } = {}) => calendarPage({
    view, ...(view === 'week' ? { start: day(-weekday), end: day(7 - weekday), hours: hours(5, 24), label: 'This week' }
      : { start: `${day(0).slice(0, 8)}01`, end: day(31).slice(0, 8) + '01' }), today: day(0), fresh: day(0), into: [['family', 'Family'], ['tub', 'Hot tub']],
    scopes: [['one', 'Only this one', 'Deletes this date only.', 'Delete this one', 'Changes this date only.'], ['future', 'This and later', 'Deletes the rest.', 'Delete this and later', 'Changes the rest.']],
    repeats: [['', 'Never'], ['WEEKLY', 'Weekly', 'weeks']], weekdays: ['SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'].map(name => [name, name]), ends: [['', 'Never'], ['until', 'On a date'], ['count', 'After']],
    calendars: [
      { source: 'family', label: 'Family', available: true, create: true, revision: hex('a', 32), replaces: 'Saving replaces the event.', events: [{
        title: 'Family picnic', location: 'North field', notes: 'Bring chairs', start: day(0), end: day(1), day: day(0), when: 'All day', times: ['', ''], rank: 0,
        recurring: true, repeat: 'Every week', rule: 'WEEKLY 1   ', revision: hex('b', 32), edit: true, remove: true,
      }] },
      { source: 'tub', label: 'Hot tub', available: true, create: true, revision: hex('c', 32), events: [] },
    ],
  }),
  lunch: ({ op }) => ({ revision: hex('a', 32), months: [{ title: 'North', month: day(0).slice(0, 7), previous: true, next: false }],
    ...(op === 'settings' && { choices: [{ title: 'North', selected: true }, { title: 'East', selected: false }] }) }),
  music: () => ({ launcher: 'https://music.test/', players: [{ home: Object.keys(model).find(key => model[key].group === 'music'), id: `item_${hex('a')}`, revision: hex('1', 32), label: 'Kitchen', state: 'playing',
    title: 'Paper Sails', artist: 'Test Artist', percent: 25, muted: false, actions: ['volume', 'pause', 'off'] }] }),
}
const photos = {
  revision: 'r1', viewer: { paused: false, interval: 20, resume: 60 }, status: 'idle', active: 0, people: ['Ann', 'Ben'], albums: ['Lake'], empty: [], fetched: { at: null, text: '' },
  config: { num_photos: 40, update_interval_minutes: 60, people_cutoff: 5, show_favorite_people_only: false, favorite_people: ['Ann'], download_quality: 'preview',
    location_aliases: { Home: { city: 'Springfield', state: 'MA', country: 'United States' } },
    filters: [{ name: 'Sea', selection: 'search', search_query: 'sea', search_pool_size: 200, people: ['Ann'], recurring_date_ranges: [{ start: '12-01', end: '12-31' }], favorites_only: true, rating: 4 }] },
}

// What a thermostat offers, as the gateway says it. The fixture's thermostats report none of it, and no display may set them.
const thermostat = {
  keys: [
    { op: 'mode', name: 'Mode', now: null, all: [['off', 'Off'], ['heat', 'Heat'], ['heat_cool', 'Heat/Cool']] },
    { op: 'fan', name: 'Fan', now: 'auto', all: [['auto', 'Auto'], ['on', 'On']] },
  ],
  target: { min: 45, max: 95, step: 0.5, one: true, two: true }, rows: [['Can be set to', '45° to 95°']],
}
function withThermostats(message) {
  const found = Object.entries(message.model).filter(([, item]) => item.group === 'climate' && item.kind === 'climate')
  assert.ok(found.length, 'Home shows a thermostat')
  // Only a key of this form can be granted, and the fixture's own are plain words.
  const keys = found.map(([key, item], n) => {
    delete message.model[key]
    message.model[`item_${hex(String(n))}`] = { ...item, details: { ...item.details, ...thermostat } } // what the gateway says of it stays
    return `item_${hex(String(n))}.temperature`
  })
  message.cards = [...message.cards ?? [], 'climate']
  message.grants = [...message.grants ?? [], ...keys]
}

/** In the page: finds the handlers that Svelte keeps on the elements, and listens in their place. */
function installProbe() {
  const heardAtRoot = new Set()
  const listen = document.addEventListener
  document.addEventListener = function (name, handler, options) {
    // Svelte alone passes only the question whether a listener may hold back scrolling.
    if (options && Object.keys(options).join() === 'passive') heardAtRoot.add(name)
    return listen.call(this, name, handler, options)
  }
  const handlers = node => node[Object.getOwnPropertySymbols(node).find(symbol => symbol.description === 'events')]
  const fields = 'button, input, select, textarea, a[href], [tabindex]'
  let restore = () => {}
  let tap
  listen.call(window, 'click', event => { tap = event }, true)
  window.__probe = {
    root: () => [...heardAtRoot].sort(),
    /** Each tap here is one of its own. Soon after the last one and close to it, it would be the second of a double tap (core/opening.ts). */
    single: ({ x, y }) => !tap || Math.hypot(x - tap.clientX, y - tap.clientY) > 40 || performance.now() > tap.timeStamp + 350,
    names: scope => [...new Set([...document.querySelectorAll(`${scope}, ${scope} *`)].flatMap(node => Object.keys(handlers(node) ?? {})))].sort(),
    /** Puts recorders in the place of the handlers under one control that waits for this event. */
    take(scope, name) {
      for (const node of document.querySelectorAll(`${scope}, ${scope} *`)) {
        if (!handlers(node)?.[name] || node.closest(':disabled')) continue
        const typed = ['input', 'change', 'keydown', 'keyup', 'focusin'].includes(name)
        const target = typed && !node.matches(fields) ? node.querySelector(fields) : node
        if (!target) continue
        target.scrollIntoView({ block: 'center', inline: 'center' })
        const box = target.getBoundingClientRect(), x = box.x + box.width / 2, y = box.y + box.height / 2
        const hit = document.elementFromPoint(x, y)
        // A check box can lie under the label that is tapped in its place.
        if (!hit || !target.contains(hit) && !hit.closest('label')?.contains(target)) continue
        const heard = this.heard = [], undo = [], under = new Set()
        for (let at of [hit, target]) for (; at; at = at.parentElement) under.add(at)
        for (const at of under) {
          const own = handlers(at)
          if (!own) continue
          const kept = { ...own }
          undo.push(() => Object.assign(own, kept))
          for (const key of Object.keys(own)) own[key] = event => {
            if (at !== node) return
            heard.push(event.type)
            event.stopPropagation()
          }
        }
        const stay = event => { if (event.target.closest('a')) event.preventDefault() }
        listen.call(document, 'click', stay, true)
        restore = () => { document.removeEventListener('click', stay, true); undo.forEach(put => put()); target.blur() }
        if (typed) { document.activeElement?.blur(); target.focus({ preventScroll: true }) }
        return { x, y, kind: target.type ?? target.tagName.toLowerCase() }
      }
    },
    done() { restore(); return this.heard },
  }
}

/** How long an answer takes while the chosen keys are tapped, and what asks for one without changing anything. */
const ANSWER_MS = 150
const READS = ['read', 'detail', 'library', 'month', 'settings', 'ideas']

async function gesture(page, name, { x, y, kind }) {
  if (['click', 'pointerdown', 'pointerup'].includes(name)) return page.touchscreen.tap(x, y)
  if (name === 'contextmenu') return page.mouse.click(x, y, { button: 'right' })
  if (name === 'pointermove') {
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 3, y)
    return page.mouse.up()
  }
  if (name === 'focusin') return
  if (name === 'keydown' || name === 'keyup') return page.keyboard.press('Shift')
  assert.ok(['input', 'change'].includes(name), `no gesture for ${name}`)
  if (kind === 'checkbox' || kind === 'radio') await page.keyboard.press('Space')
  else if (['range', 'date', 'time', 'datetime-local', 'select-one'].includes(kind)) for (const key of ['ArrowDown', 'ArrowUp', 'ArrowUp']) await page.keyboard.press(key)
  else await page.keyboard.press('1')
  if (name === 'change') await page.evaluate(() => document.activeElement?.blur())
}

/**
 * What a touch began on can leave the page before the finger does. The sheet still knows how the touch ended: the next
 * tap works at once, and a pull neither stays halfway nor is forgotten. The touches are real ones.
 */
async function leftUnderTheFinger(page, id, button, open) {
  const cdp = await page.context().newCDPSession(page)
  const touch = (type, x, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: x === undefined ? [] : [{ x, y }] })
  const move = async (x, y, dx, dy) => { for (let part = 1; part <= 8; part += 1) await touch('touchMove', x + dx * part / 8, y + dy * part / 8) }
  const card = id('calendar-list').locator('article'), back = page.locator('#calendar-return')
  /** Opens today and puts the finger on the edge of its only card, which is free space of the sheet. */
  async function press() {
    await id(`calendar-day-${day(0)}`).tap()
    await card.waitFor()
    const box = await card.boundingBox(), at = [box.x + box.width - 8, box.y + 14]
    await touch('touchStart', ...at)
    return at
  }
  const shift = () => id('detail').evaluate(sheet => new DOMMatrixReadOnly(getComputedStyle(sheet).transform).m42)
  try {
    let at = await press()
    // The last day of a month has no next one here.
    await move(...at, await button('Next day').isEnabled() ? -260 : 260, 0)
    await touch('touchEnd')
    await card.waitFor({ state: 'detached' })
    await back.tap()
    await back.waitFor({ state: 'detached' })

    at = await press()
    await move(...at, 0, 60)
    assert.equal(await shift(), 60, 'the sheet follows the finger')
    await card.evaluate(gone => gone.remove())
    await move(at[0], at[1] + 60, 0, 40)
    assert.equal(await shift(), 100, 'also without the card')
    await touch('touchCancel')
    assert.equal(await shift(), 0, 'a touch that is taken away puts the sheet back')
    await back.tap()

    at = await press()
    await move(...at, 0, 60)
    await card.evaluate(gone => gone.remove())
    await move(at[0], at[1] + 60, 0, 200)
    await touch('touchEnd')
    await id('detail').waitFor({ state: 'detached' })

    // A swipe is held back from the browser, so that no fling takes the next tap. A finger that goes up still scrolls
    // the hours, which are more than fit at this size.
    await page.setViewportSize({ width: 1280, height: 720 })
    await open()
    await button('Week').tap()
    const hours = page.locator('.week')
    await hours.waitFor()
    const { x, y, width, height } = await hours.boundingBox(), from = await hours.evaluate(week => week.scrollTop)
    await touch('touchStart', x + width / 2, y + height * .8)
    await move(x + width / 2, y + height * .8, 30, -height * .5)
    await touch('touchEnd')
    await page.waitForFunction(from => document.querySelector('.week').scrollTop > from + 60, from)
  } finally {
    await cdp.detach()
  }
}

/**
 * Opens every sheet and its parts. As it is, each kind of event is made on them. With `chosen`, on a gateway and in a
 * browser of its own, what is chosen there already is tapped again, and the handlers do what they do.
 */
async function run(chosen) {
  const proc = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/browser_server.py'], {
    env: {
      PATH: process.env.PATH, HOME: process.env.HOME, PYTHONPATH: '.:panel/gateway', PANEL_ADMISSION: 'lan',
      PANEL_TEST_CONTROLS: '1', PANEL_TEST_WEEK: '1', PANEL_TEST_CAMERAS: '1', PANEL_CAMERA_STILLS: '1',
      ...(chosen && { PANEL_ROOM_DETAILS: '1' }),
      ...(process.env.PANEL_TEST_DIST_DIR && { PANEL_TEST_DIST_DIR: process.env.PANEL_TEST_DIST_DIR }),
    },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exited = once(proc, 'exit')
  const { value } = await createInterface({ input: proc.stdout })[Symbol.asyncIterator]().next()
  const { origin, controls } = JSON.parse(value)
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    const context = await browser.newContext({
      ignoreHTTPSErrors: true, hasTouch: true, reducedMotion: 'reduce', userAgent: controls.wallAgent,
      viewport: { width: 1920, height: 1080 }, timezoneId: 'America/New_York',
    })
    await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort())
    await context.addInitScript(chosen ? installKeys : installProbe)
    const page = await context.newPage()
    page.setDefaultTimeout(6500)
    const faults = []
    let sent = 0
    page.on('pageerror', error => faults.push(error.message))
    await page.routeWebSocket(/\/ws$/, socket => {
      const server = socket.connectToServer()
      server.onMessage(text => {
        const message = JSON.parse(String(text))
        if (message.type !== 'snapshot' || !message.available || message.viewId !== 'home') return socket.send(text)
        withThermostats(message)
        model = message.model
        socket.send(JSON.stringify(message))
      })
      socket.onMessage(text => {
        const { type, requestId } = JSON.parse(String(text))
        if (type !== 'command') return server.send(text)
        if (!chosen) return faults.push('a gesture sent a command')
        sent++
        setTimeout(() => socket.send(JSON.stringify({ type: 'result', requestId, status: 'rejected' })), ANSWER_MS)
      })
    })
    /** A second tap falls before the answer to the first. */
    async function answered(route, reads, answer) {
      if (chosen && !reads) sent++
      if (chosen) await delay(ANSWER_MS)
      return route.fulfill(answer)
    }
    await page.route('**/assets/card-actions', route => {
      const { name, body } = route.request().postDataJSON()
      return answered(route, READS.includes(body.op), answers[name] ? { json: answers[name](body) } : { status: 403, body: '' })
    })
    await page.route('**/assets/photo-settings', route => answered(route, !route.request().postDataJSON()?.op, { json: { ...photos, form: controls.photoForm } }))
    await page.route('**/assets/calendar-view', route => route.fulfill({ json: answers.calendar() }))

    const id = name => page.getByTestId(name)
    const button = name => page.getByRole('button', { name, exact: true })
    const heard = new Map(), covered = [], failed = []
    let atRoot
    const again = chosen && chosenAgain(page, () => sent)
    const press = key => again ? again.open(key) : key.tap()
    /** Makes every kind of event that the controls of this scope wait for. */
    async function exercise(scene, scope, walked) {
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
      if (again) return again.walk(scene, scope, walked)
      const names = await page.evaluate(scope => window.__probe.names(scope), scope)
      for (const name of names) {
        const place = await page.evaluate(([scope, name]) => window.__probe.take(scope, name), [scope, name])
        if (!place) { covered.push(`${scene} ${name}`); continue }
        await page.waitForFunction(place => window.__probe.single(place), place)
        await gesture(page, name, place)
        const events = await page.evaluate(() => window.__probe.done())
        if (events.includes(name)) heard.set(name, [...heard.get(name) ?? [], scene])
        else failed.push(`${scene}: ${name} on a ${place.kind} arrived as ${events.join() || 'nothing'}`)
      }
      const added = (await page.evaluate(() => window.__probe.root())).filter(name => !atRoot.includes(name))
      if (added.length) failed.push(`${scene}: only this sheet brings ${added.join()} to the root`)
    }
    async function fresh() {
      await page.goto('about:blank')
      await page.goto(`${origin}/`)
      await id('group-weather').waitFor()
      if (chosen) return
      const names = await page.evaluate(() => window.__probe.root())
      assert.deepEqual(names, atRoot ??= names)
    }
    const sheets = [
      ['weather'], ['notifications', ['dismiss', () => id('notice-dismiss').tap()]], ['schedule'], ['health'], ['climate'], ['cameras'], ['garage'], ['locks'],
      ['lunch', ['schools', () => page.locator('[data-testid^="lunch-settings-"]').first().tap()]],
      ['calendar', ['range', () => button('Date range').tap()], ['day', () => id(`calendar-day-${day(0)}`).tap()],
        ['event', () => id('calendar-list').getByRole('button', { name: 'Family picnic' }).tap()], ['change', () => button('Edit').tap()],
        ['repeat', async () => { for (const name of ['This and later', 'On a date']) await button(name).tap() }],
        ['copy', async () => { await button('Cancel').tap(); await button('Copy…').tap() }], ['delete', async () => { await button('Cancel').tap(); await button('Delete…').tap() }],
        ['add', async () => {
          await button('Cancel').tap()
          await page.waitForTimeout(400) // the next key comes up in its place
          for (const name of ['Back to dates', '+ Add event', 'Hot tub', 'Weekly', 'All day on']) await button(name).tap()
          await id('calendar-editor').getByLabel('Title').fill('Concert')
        }]],
      ['music'], ['movies', ['title', () => id('movie-shelf-in_theaters').getByText('Paper Birds', { exact: true }).tap()]],
      ['photos', ['filter', () => page.locator('[data-testid^="photo-edit-"]').first().tap()], ['settings', () => page.getByRole('button', { name: /Preferences|Settings/ }).first().tap()]],
      ['board', ['picture', () => button('Duck').tap()], ['idea', () => button('Winter trees').tap()],
        ['message', async () => { await id('board-tabs').getByRole('button', { name: 'Words' }).tap(); await id('board-text').fill('Hello') }],
        ['time', () => button(/^Time on the board/).tap()], ['art', () => id('board-tabs').getByRole('button', { name: 'Paint' }).tap()], ['letters', () => button('Letters and black').tap()],
        ['library', async () => { await id('board-tabs').getByRole('button', { name: 'Library' }).tap(); await id('board-library').locator('button').first().tap() }],
        ['schedule', async () => { await id('board-tabs').getByRole('button', { name: 'Automations' }).tap(); await button('Weather settings').tap() }]],
      ['timers', ['manage', () => id('countdown-manage').tap()], ['edit', () => id('countdown-edit').first().tap()]],
    ]
    const opens = {
      // A row of this card opens its day. The rest of the card opens the month.
      calendar: () => id('calendar-open'),
      movies: () => id('group-movies').getByRole('button', { name: 'All movies and shows' }),
      music: () => id('music-glance').locator('.track'),
    }
    await fresh()
    const cards = await page.locator('[data-testid="panel-home"] [data-slot^="home."]').evaluateAll(cards => cards.map(card => card.dataset.slot.slice(5)))
    assert.ok(cards.length, 'the cards of Home are found')
    assert.deepEqual(cards.filter(card => !sheets.some(([group]) => group === card)), [], 'the sheet of every card is opened here')
    await exercise('Home', chosen ? 'body' : '[data-testid="panel-home"]') // with the keys around it
    for (const [group, ...parts] of sheets) {
      const show = async () => {
        await fresh()
        await press(opens[group]?.() ?? id(`group-${group}`))
        await id('detail').waitFor()
      }
      await show()
      const opened = [], walked = new Set()
      for (const [name, open] of [['', () => {}], ...parts]) {
        const scene = `${group} ${name}`.trim()
        try {
          await open()
          opened.push(open)
          await page.waitForTimeout(300)
          if (await exercise(scene, '[data-testid="detail"]', walked) && opened.length <= parts.length) {
            // It stands at other dates now. The next part starts from where this one did.
            await show()
            for (const open of opened) await open()
          }
        } catch (error) {
          failed.push(`${scene}: ${error.message.split('\n')[0]}`)
          break
        }
      }
    }
    for (const room of chosen ? [] : ['kitchen-dining', 'front-yard']) {
      await fresh()
      await id(`nav-${room}`).tap()
      await id('room-scroll').waitFor()
      await exercise(room, '[data-testid="panel-room"]')
    }
    if (again) {
      // The rooms with the keys around them, and the pages of their devices.
      const { shade, media, detailed } = controls
      for (const [room, ...devices] of [['kitchen-dining', shade.key, media.key], ['primary', detailed.shade, detailed.tv], ['front-yard']]) {
        for (const device of ['', ...devices]) {
          await fresh()
          await press(id(`nav-${room}`))
          await id('room-scroll').waitFor()
          if (device) {
            // The room takes no press for a moment from when it is there, which on a slow machine is long after the tap.
            await page.locator('.sheet-exit').waitFor({ state: 'detached' })
            await press(id(`entry-${device}`))
            await id('device-detail').waitFor().catch(async cause => {
              throw new Error(`${room}: ${device} stayed closed after two taps. They landed on: ${await page.evaluate(() => window.__chosen.report())}`, { cause })
            })
          }
          await exercise(`${room} ${device && await id('device-detail').getAttribute('data-kind')}`.trim(), device ? '[data-testid="detail"]' : 'body')
        }
      }
      // Where the first tap ends something, another key comes back under the finger.
      await fresh()
      // Reset comes up at the place of Arrange, and Theme comes back at the place of Done.
      await again.leave(id('arrange'))
      await again.leave(id('arrange'))
      await fresh()
      await press(id('group-notifications'))
      await again.leave(id('notice-hold'))
      if (await id('notice-live').count()) await again.leave(id('notice-live')) // without it, the line above has failed
      // The row goes on, and its neighbor comes under the finger with the same key.
      await fresh()
      await press(id('nav-primary'))
      await id('room-arrange').tap()
      const down = id('room-edit').getByRole('button', { name: /^Move .* down$/, disabled: false }).nth(1)
      const moved = (await down.getAttribute('aria-label')).replace(/^Move (.*) down$/, '$1 moved down.')
      await press(down)
      assert.equal(await id('room-edit').getByRole('status').innerText(), moved, 'two taps on a row move that row only')
      // How much of a series goes is chosen where Delete… was.
      await fresh()
      await press(id('calendar-open'))
      await id(`calendar-day-${day(0)}`).tap()
      await id('calendar-list').getByRole('button', { name: 'Family picnic' }).tap()
      await again.leave(button('Delete…'))
      // A label of the form comes up under the lower part of Edit. It would hand the second tap to its field, and with it the keyboard.
      const size = page.viewportSize()
      for (const [width, height] of [[1920, 1080], [1280, 720]]) {
        await page.setViewportSize({ width, height })
        const picnic = async () => {
          await fresh()
          await press(id('calendar-open'))
          await id(`calendar-day-${day(0)}`).tap()
          await id('calendar-list').getByRole('button', { name: 'Family picnic' }).tap()
        }
        const editor = id('calendar-editor')
        await picnic()
        const key = await button('Edit').boundingBox()
        await button('Edit').tap()
        await editor.getByLabel('Title').waitFor()
        // Away from every field and key: a touch close to one of them goes to it.
        const spot = await editor.evaluate((form, key) => {
          const others = Array.from(form.querySelectorAll('input, select, textarea, button'), other => other.getBoundingClientRect())
          for (let y = key.y + key.height - 3; y > key.y; y -= 2) for (let x = key.x + 3; x < key.x + key.width; x += 2) {
            const away = others.every(box => Math.hypot(Math.max(box.x - x, x - box.right, 0), Math.max(box.y - y, y - box.bottom, 0)) > 14)
            if (away && document.elementFromPoint(x, y)?.closest('label')) return { x, y }
          }
        }, key)
        assert.ok(spot, 'a label comes up under Edit at ' + width)
        await picnic()
        await page.touchscreen.tap(spot.x, spot.y)
        await editor.getByLabel('Title').waitFor()
        await page.touchscreen.tap(spot.x, spot.y)
        await page.waitForTimeout(400) // a field that takes the focus has it by then
        if (await page.evaluate(() => document.activeElement.matches('input, select, textarea'))) failed.push(`two taps on Edit at ${width} put the cursor in a field`)
      }
      await page.setViewportSize(size)
      // The first change in the photo settings brings a row with Save, which may come under the finger.
      await fresh()
      await press(id('group-photos'))
      await page.locator('[data-testid^="photo-edit-"]').first().tap()
      const saved = sent
      await press(button('Pause filter'))
      await button('Save changes').waitFor()
      assert.deepEqual([sent - saved, await button('Resume filter').count()], [0, 1], 'the second tap after the first change does nothing')
      // A key that asks first does not take the second tap of a double tap for the answer. The timers: home-card-controls.cjs.
      await fresh()
      await press(id('group-board'))
      await id('board-tabs').getByRole('button', { name: 'Automations' }).tap()
      const before = sent
      await press(page.getByRole('button', { name: /: Show 30 s$/ }).first())
      assert.deepEqual([sent - before, await button('Replace the board now?').count()], [0, 1], 'two taps on a key of the board that asks')
      await button('Replace the board now?').tap()
      for (let n = 0; sent === before && n < 60; n++) await page.waitForTimeout(50)
      assert.equal(sent - before, 1, 'a tap after that answers')
      for (const end of ['room-edit-save', 'room-edit-cancel']) {
        await fresh()
        await press(id('nav-primary'))
        await id('room-arrange').tap()
        await again.leave(id(end))
      }
      await fresh()
      await id('theme-open').tap()
      await exercise('theme', '[data-testid="theme"]')
      console.log(`${again.tapped()} taps on what was chosen already\n${again.found.join('\n')}`)
      return assert.deepEqual([...failed, ...again.failed, ...faults], [])
    }
    const month = async () => { await fresh(); await opens.calendar().tap() }
    await month()
    await leftUnderTheFinger(page, id, button, month)
    for (const [name, scenes] of [...heard].sort()) console.log(name.padEnd(12), scenes.length, scenes.join(', '))
    console.log('at the root ', atRoot.join(', '))
    if (covered.length) console.log('no control within reach:', covered.join(', '))
    assert.deepEqual(failed, [])
    assert.deepEqual(faults, [])
    assert.ok(heard.get('input')?.includes('climate'), 'the slide of a thermostat is on show')
    assert.deepEqual([...heard.keys()].sort(), atRoot, 'each name at the root is one that a control needs')
    // A finger on Home moves often. The root may hear that once, and never through a listener that holds back scrolling.
    assert.deepEqual(atRoot.filter(name => /move|^touch|wheel|scroll/.test(name)), ['pointermove'])
  } finally {
    await browser.close()
    proc.stdin.end('finish\n')
    const [code] = await exited
    assert.equal(code, 0)
  }
}

// Each on its own, so they can run side by side. A name runs one alone.
const passes = { events: false, chosen: true }
assert.ok(!process.argv[2] || Object.hasOwn(passes, process.argv[2]), 'name a part: ' + Object.keys(passes).join(', '))
void Promise.all(Object.entries(passes).filter(([name]) => (process.argv[2] ?? name) === name)
  .map(([name, chosen]) => run(chosen).catch(error => { console.error(name, error); process.exitCode = 1 })))
