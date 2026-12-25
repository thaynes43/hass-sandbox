// Production client -> HTTPS/LAN runtime -> gateway -> simulated HA WebSocket.
// While a view waits for its first readings it shows its frame and title. That it waits is said after 2.5 seconds, and
// an answer that comes before leaves no word and no empty card, not for a single frame. Every room, every sheet of Home
// and the way back, on a slow display. The page looks at itself in each frame. All data is made up.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { setTimeout: delay } = require('node:timers/promises')
const { chromium } = require('playwright')
const { calendarPage } = require('./calendar-page.cjs')
const countdownForm = require('../../client/tests/countdown/form.json')

const SLOWDOWN = 16
const WORDS_MS = 2500
/** The title of a sheet whose file is late comes after this (kitchen.css), and after the time that this machine needs to draw it.
    The first opening takes longer than the second one, which gives the measure. */
const TITLE_MS = 300
const TITLE_DRAWS = 6
const SOON_MS = 50
/** An answer or a file that takes this long is waited for in words. How long the page needs to draw them depends on the machine. */
const LATE_MS = 4000
const SIZES = {
  wide: { viewport: { width: 1920, height: 1080 }, reducedMotion: 'reduce' },
  small: { viewport: { width: 1280, height: 720 }, reducedMotion: 'no-preference' },
}

const hex = (value, length = 24) => String(value).repeat(length).slice(0, length)
const month = new Date().toLocaleDateString('en-CA', { timeZone: 'America/New_York' }).slice(0, 7)
/** What the gateway answers to the first read of a sheet. It refuses the others. */
const answers = {
  calendar: () => calendarPage({ start: '2028-01-30', end: '2028-03-05', calendars: [{ source: 'family', label: 'Family', available: true, events: [] }] }),
  board: () => ({
    board: { rev: hex('a'), source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false },
    library: { message: 0, art: 0 }, creators: ['Ada', 'Guest'], ai: { off: 'Synthetic: no AI here.' }, grants: ['send', 'library'], autos: [],
  }),
  lunch: () => ({ revision: hex('b', 32), months: [{ title: 'North', month, previous: true, next: false }] }),
  countdown: () => ({ ...countdownForm, revision: hex('c'), seconds: 30, canAdd: true, rows: [] }),
  health: () => ({ actions: ['recheck'], repairs: {} }),
  // A display that may ask for the details of the open title. That is another request, and refused.
  movie: ({ op }) => op === 'read' && ({
    titles: [{ key: hex('d'), category: 'in_theaters', title: 'Paper Birds', year: '2026', liked: false }],
    hidden: [], updated: null, actions: ['detail', 'like', 'dismiss', 'refresh'],
  }),
}
/** What a sheet of Home says when its answer takes long. The others have all they show with Home's readings. */
const SAYS = {
  board: 'Loading board controls…', calendar: 'Loading calendar…', cameras: 'Loading…', garage: 'Loading…', health: 'Loading health buttons…',
  lunch: 'Loading lunch settings…', movies: 'Loading movie buttons…', notifications: 'Loading notice buttons…',
  timers: 'Loading countdown settings…',
}

/** In these nothing below the title moves up or down, neither with the words nor with the keys. */
const STEADY = ['health', 'lunch', 'movies', 'notifications', 'timers']

/** In the page: what a person sees that says it waits, and where the title and Close stand in the front sheet. */
function watch() {
  const says = /^(Connecting|Starting live|Loading\b.*|Opening\b.*…)…?$/
  const seen = element => {
    const { width, height } = element.getBoundingClientRect()
    return width > 0 && height > 0 && element.checkVisibility({ opacityProperty: true, visibilityProperty: true })
  }
  const record = { frames: [], tapped: Infinity, asked: 0 }
  window.record = record
  window.addEventListener('click', event => {
    record.tapped = event.timeStamp
    // What the last tap waits for goes on counting (core/opening.ts), as with a sheet that closes before its pictures came.
    if (!document.querySelector('.wait')) record.asked = event.timeStamp
  }, true)
  requestAnimationFrame(function look() {
    const at = performance.now()
    const words = []
    const walk = document.createTreeWalker(document, NodeFilter.SHOW_TEXT)
    while (walk.nextNode()) {
      const text = walk.currentNode.data.trim()
      if (says.test(text) && seen(walk.currentNode.parentElement)) words.push(text)
    }
    if ([...document.querySelectorAll('[data-testid="panel-state"][data-state="connecting"], .home-layer ~ [aria-busy="true"]')].some(seen)) words.push('a card')
    const sheet = [...document.querySelectorAll(':is(.room, .home > .detail, #theme):not(.sheet-exit)')].at(-1)
    const from = sheet?.getBoundingClientRect()
    const head = [...(sheet?.querySelectorAll(':scope > .line > :is(h1, .chip:first-child)') ?? [])].filter(seen).map(element => {
      const { x, y, height } = element.getBoundingClientRect()
      return [element.textContent.trim(), ...[x - from.x, y - from.y, height].map(Math.round)]
    })
    const places = Object.fromEntries([...sheet?.querySelectorAll(':scope > :not(.line) [data-testid]') ?? []].filter(seen)
      .map(element => [element.dataset.testid, Math.round(element.getBoundingClientRect().y - from.y)]))
    record.frames.push({ at, words, head, places })
    requestAnimationFrame(look)
  })
}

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
  const { origin, controls, slugs, groups } = await read()
  // The card of photos comes with an album.
  proc.stdin.write('week new_album\n')
  await read()
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const wrong = []
  const told = []

  /** A display on Home. From here on its answers and its files take as long as `wait` says. */
  async function hang(size) {
    const context = await browser.newContext({ ignoreHTTPSErrors: true, hasTouch: true, userAgent: controls.wallAgent, timezoneId: 'America/New_York', ...SIZES[size] })
    await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort())
    await context.addInitScript(watch)
    const page = await context.newPage()
    page.setDefaultTimeout(20_000)
    const wait = { link: SOON_MS, answers: SOON_MS, files: 0 }
    const faults = []
    page.on('pageerror', error => faults.push(error.message))
    // In their order, each as long after it came.
    await page.routeWebSocket(/\/ws$/, socket => {
      const server = socket.connectToServer()
      let last = Promise.resolve()
      socket.onMessage(text => server.send(text))
      server.onMessage(text => {
        const due = delay(wait.link)
        last = last.then(() => due).then(() => socket.send(text)).catch(() => {})
      })
    })
    await page.route(url => url.origin === origin && /\/(assets|media)\//.test(url.pathname), async route => {
      const request = route.request()
      const path = new URL(request.url()).pathname
      const { name: card, body } = path.endsWith('/card-actions') ? request.postDataJSON() : {}
      await delay(/\.(js|css|woff2|svg)$/.test(path) ? wait.files : wait.answers)
      const json = answers[card]?.(body)
      const answer = !card ? route.fallback() : route.fulfill(json ? { json } : { status: 403, body: '' })
      return answer.catch(() => {})
    })
    await page.goto(`${origin}/`)
    await page.getByTestId('group-weather').waitFor()
    const cdp = await context.newCDPSession(page)
    const slow = rate => cdp.send('Emulation.setCPUThrottlingRate', { rate })
    await slow(SLOWDOWN)
    return { size, page, slow, wait, faults, id: test => page.getByTestId(test) }
  }

  const tap = async (wall, name, key) => {
    wall.name = name
    await wall.page.evaluate(() => { Object.assign(record, { frames: [], tapped: Infinity }) })
    await key.tap()
  }
  /** Looks at every frame since the tap. `words`: what had to be said in time. A word that stood there before the tap may leave with its view. */
  async function judge({ page, size }, name, words) {
    const { all, before } = await page.evaluate(() => ({
      all: record.frames.map(frame => ({ ...frame, at: Math.round(frame.at - record.tapped) })), before: Math.round(record.tapped - record.asked),
    }))
    const tapped = all.findIndex(({ at }) => at >= 0)
    const stood = all[tapped - 1]?.words.length ? all.findIndex(({ at, words: said }) => at >= 0 && !said.length) : tapped
    const frames = all.slice(stood < 0 ? all.length : stood)
    const early = frames.find(({ at, words: said }) => at + before < WORDS_MS && said.length)
    const first = frames.find(({ words: said }) => said.length)
    // The calendar has a head of its own, which stands there with its first answer.
    const heads = frames.map(({ head }) => head).filter(({ length }) => length === 2)
    const moved = heads.find(head => head.flat().some((value, at) => typeof value === 'string' ? value !== heads[0].flat()[at] : Math.abs(value - heads[0].flat()[at]) > 2))
    told.push(`${size} ${name}: ${frames.length} frames, ${first ? `${first.words.join(', ')} after ${first.at} ms` : 'no word'}`)
    if (!frames.length) wrong.push(`${size} ${name}: no frame`)
    if (early) wrong.push(`${size} ${name}: "${early.words[0]}" after ${early.at} ms`)
    if (moved) wrong.push(`${size} ${name}: the title or Close moved: ${heads[0].join(' ')} -> ${moved.join(' ')}`)
    if (STEADY.includes(name.split(' ')[1])) for (const [key, y] of Object.entries(Object.assign({}, ...frames.map(({ places }) => places).reverse()))) {
      const last = frames.findLast(({ places }) => key in places).places[key]
      if (Math.abs(last - y) > 2) wrong.push(`${size} ${name}: ${key} moved from ${y} to ${last}`)
    }
    if (words && !frames.some(({ at, words: said }) => at <= LATE_MS && said.some(word => word.startsWith(words)))) {
      wrong.push(`${size} ${name}: nothing said "${words}" within ${LATE_MS} ms`)
    }
    return frames
  }
  const isHome = ({ page }) => page.waitForFunction(() => !document.querySelector('[data-sheet], .home-layer[inert], .home > [inert]'))
  async function back(wall, name, close = 'back') {
    await tap(wall, `${name}, and back`, wall.id(close).last())
    await isHome(wall)
    await wall.page.waitForTimeout(200)
    await judge(wall, `${name}, and back`)
  }
  async function visit(wall, late, views) {
    wall.wait.link = wall.wait.answers = late ? LATE_MS : SOON_MS
    for (const view of views) {
      const name = `${late ? 'late' : 'soon'} ${view}`
      const room = slugs.includes(view)
      await isHome(wall)
      const own = view === 'music' ? wall.id('music-glance').locator('.words') : view === 'photos' && wall.id('group-photos').getByTitle('Photo settings')
      await tap(wall, name, own || wall.id((room ? 'nav-' : 'group-') + view))
      await wall.id(room ? 'room-scroll' : 'detail').waitFor()
      await wall.page.waitForTimeout(room ? 200 : wall.wait.answers + 200)
      await judge(wall, name, late && (room ? 'Connecting' : SAYS[view]))
      await back(wall, name)
    }
  }
  /** The files take long as well, so one word takes the place of another. The time does not start again, and no frame between is without one. */
  async function files(wall, view, key, until, words = 'Opening') {
    // A link this slow counts as lost after a while. A room is there before that.
    Object.assign(wall.wait, { link: view === 'room' ? LATE_MS : SOON_MS, answers: LATE_MS, files: LATE_MS })
    // This is about the times that the page keeps, not about a slow display.
    await wall.slow(4)
    await isHome(wall)
    await tap(wall, `files ${view}`, key)
    await until.waitFor()
    const frames = await judge(wall, `files ${view}`, words)
    const framed = frames.find(({ head }) => head.length === 2)?.at
    const said = frames.map(({ words }) => words[0])
    const from = said.findIndex(Boolean)
    // The same sheet once more, with its file: this is how long the machine takes.
    await back(wall, `files ${view}`, view === 'themes' ? 'theme-close' : 'back')
    await tap(wall, `files ${view}, again`, key)
    await until.waitFor()
    const own = (await judge(wall, `files ${view}, again`)).find(({ head }) => head.length === 2)?.at
    if (!(framed < Math.min(TITLE_MS + TITLE_DRAWS * own, frames[from]?.at))) wrong.push(`${wall.size} files ${view}: its title came after ${framed} ms, and with its file after ${own} ms`)
    const gap = said.findIndex((word, at) => at > from && !word)
    const turns = frames.filter(({ words }, at) => !at || words[0] !== said[at - 1])
    told.push(`  title after ${framed} ms, with its file after ${own} ms, ${turns.map(({ at, words }) => `${words[0] ?? 'nothing'} (${at})`).join(', ')}`)
    // The calendar shows its plain values in between, until its own file is there and asks.
    if (view !== 'calendar' && gap >= 0 && said.slice(gap).some(Boolean)) wrong.push(`${wall.size} files ${view}: the words went and came again`)
  }

  const start = Date.now()
  try {
    // The countdown stands in for the timers.
    const all = [...slugs, ...groups.filter(group => group !== 'countdown')]
      .filter(view => !process.env.WAITING_ONLY || process.env.WAITING_ONLY.split(',').includes(view))
    const jobs = []
    for (const [index, size] of Object.keys(SIZES).entries()) {
      if (process.env.WAITING_SIZE && process.env.WAITING_SIZE !== size) continue
      // The first ones once more: a second opening is like the first.
      jobs.push([size, wall => visit(wall, false, [...all, ...all.slice(0, 2)])])
      // A long answer takes its time, so each view has one in one of the sizes, and in both if someone asks for it.
      const late = all.filter((_, at) => process.env.WAITING_SIZE || at % 2 === index)
      for (const part of [0, 1]) jobs.push([size, wall => visit(wall, true, late.filter((_, at) => at % 2 === part))])
      if (process.env.WAITING_ONLY && !process.env.WAITING_ONLY.includes('files')) continue
      jobs.push([size, wall => files(wall, 'room', wall.id('nav-' + slugs[0]), wall.id('room-scroll'))])
      // The calendar's card has a shorter name than its sheet.
      const sheet = ['board', 'calendar'][index]
      jobs.push([size, wall => files(wall, sheet, wall.id('group-' + sheet), wall.page.getByText(SAYS[sheet]))])
      jobs.push([size, wall => files(wall, 'themes', wall.id('theme-open'), wall.id('theme'), 'Loading themes')])
    }
    // The gateway lets one address in four times.
    await Promise.all(Array.from({ length: 4 }, async () => {
      for (let job = jobs.shift(); job; job = jobs.shift()) {
        const [size, act] = job
        const wall = await hang(size)
        await act(wall).catch(error => { throw new Error(`${size} ${wall.name}`, { cause: error }) })
        assert.deepEqual(wall.faults, [])
        await wall.page.context().close()
      }
    }))
    assert.deepEqual(wrong, [])
  } finally {
    console.log(told.join('\n'))
    console.log(`${Math.round((Date.now() - start) / 1000)} s`)
    await browser.close()
    proc.stdin.end('finish\n')
    await exited
  }
  assert.equal(proc.exitCode, 0)
}

run().catch(error => {
  console.error(error)
  process.exitCode = 1
})
