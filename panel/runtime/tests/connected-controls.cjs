// Production client -> HTTPS/LAN runtime -> gateway -> simulated HA WebSocket.
// Admission and WebSocket commands use the runtime. Playwright intercepts the
// optional photo editor and Home card HTTP endpoints in their own checks.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { EventEmitter, once } = require('node:events')
const { createInterface } = require('node:readline')
const { setTimeout: delay } = require('node:timers/promises')
const { chromium } = require('playwright')
const { arrowsStand } = require('./arrows-stand.cjs')
const { chime, flickCloses, flickKeeps, homeScenes, makers, musicRoot, newWords, ownDrafts, secondTaps, single, speaker, unwritten } = require('./home-card-controls.cjs')
const { tapsAgain, tapsInForms, tapsInRoom, tapsOnClose, tapsOnDock, tapsOnFilm, tapsOnHome, tapsOnRepairs, tapsOnRings } = require('./double-tap.cjs')
const { garageStop } = require('./garage-stop.cjs')
const { linkLost, telling } = require('./link-lost.cjs')
const { lockRetry } = require('./lock-retry.cjs')
const { movingClock } = require('./page-clock.cjs')
const { speakerRoom } = require('./speaker-room.cjs')

async function bounded(promise, label, timeout = 10_000) {
  let timer
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('timeout: ' + label)), timeout) }),
    ])
  } finally { clearTimeout(timer) }
}

function trace(page, origin, musicFixture) {
  const frames = [], errors = [], consoleErrors = [], requests = [], sockets = []
  let lastCommandAt = -Infinity
  const events = new EventEmitter()
  page.on('pageerror', error => errors.push(error.stack || error.message))
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text().slice(0, 500)) })
  page.on('request', request => requests.push(request.url()))
  page.on('websocket', socket => {
    sockets.push(socket.url())
    for (const [event, direction] of [['framesent', 'sent'], ['framereceived', 'received']]) {
      socket.on(event, ({ payload }) => {
        const frame = { direction, message: JSON.parse(String(payload)) }
        if (direction === 'sent' && frame.message.type === 'command') lastCommandAt = performance.now()
        frames.push(frame)
        events.emit('frame')
      })
    }
  })
  const messages = (direction, type) => frames.filter(frame => frame.direction === direction && frame.message.type === type).map(frame => frame.message)
  async function wait(direction, test, label) {
    const find = () => frames.find(frame => frame.direction === direction && test(frame.message))?.message
    let listener
    try {
      return find() || await bounded(new Promise(resolve => {
        listener = () => { const match = find(); if (match) resolve(match) }
        events.on('frame', listener)
        listener()
      }), label)
    } finally { if (listener) events.off('frame', listener) }
  }
  return {
    messages, wait,
    async pace() {
      // Real admission limits apply to deliberate denied probes too. Passive
      // spacing from the actual outbound frame keeps this synthetic test below 2/s.
      await delay(Math.max(0, lastCommandAt + 550 - performance.now()))
    },
    current: () => messages('received', 'snapshot').filter(message => message.available).at(-1),
    diagnostics() {
      return {
        errors: errors.slice(-8), consoleErrors: consoleErrors.slice(-8), sockets: sockets.length,
        nonHttpRequests: requests.filter(url => !url.startsWith(origin + '/')).slice(-8),
        snapshots: messages('received', 'snapshot').slice(-2).map(message => ({
          view: message.viewId, epoch: message.epoch, available: message.available, grants: message.grants,
          items: Object.entries(message.model).slice(0, 24).map(([key, value]) => ({
            key, kind: value.kind, group: value.group, state: value.state, roomOrder: value.roomOrder,
          })),
        })),
        results: messages('received', 'result').slice(-8),
        intents: messages('sent', 'command').slice(-8).map(({ actionId, args }) => ({ actionId, args })),
      }
    },
    /** `cuts`: how often a scene has cut this display's link. Each brings one new connection, and nothing else may. */
    audit(cuts = 0) {
      assert.deepEqual(errors, [])
      assert.deepEqual(sockets, Array(cuts + 1).fill(origin.replace('https:', 'wss:') + '/ws'))
      assert.deepEqual(requests.filter(url => !url.startsWith(origin + '/') && !url.startsWith('blob:' + origin + '/')),
        musicFixture ? [musicRoot, musicRoot] : [], 'only the wall may request the intercepted music frame, once for each launch')
      assert.ok(frames.every(frame => !/light\.fixture_|light\.downstairs_|fan\.fixture_|media_player\.kitchen|synthetic-controls-|access_token/.test(JSON.stringify(frame.message))), 'HA target and contexts stay server-side')
    },
  }
}

async function closeDetail(display) {
  await display.id('detail').getByTestId('back').tap()
  await display.id('detail').waitFor({ state: 'detached' })
  await display.page.locator('.sheet-exit').waitFor({ state: 'detached' })
}

async function display(browser, origin, agent, musicFixture = false, clock = false) {
  const context = await browser.newContext({
    ignoreHTTPSErrors: true, userAgent: agent, hasTouch: true,
    viewport: { width: 1920, height: 1080 }, timezoneId: 'America/New_York',
  })
  // Deny all external HTTP. The music test installs a higher-priority page
  // interceptor for its exact synthetic frame immediately before the tap.
  await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort())
  const page = await context.newPage()
  if (musicFixture) {
    // This peer deliberately omits live Home actions and their extra speaker
    // subscription. Pin the same mock destination as the intercepted read.
    await page.route(origin + '/', async route => {
      const response = await route.fetch({ maxRedirects: 0 })
      const headers = response.headers()
      const csp = headers['content-security-policy'].split(';').map(rule => rule.trim())
      headers['content-security-policy'] = csp.filter(rule => rule !== "frame-src 'none'")
        .concat('frame-src ' + new URL(musicRoot).origin).join('; ')
      await route.fulfill({ response, headers })
    }, { times: 1 })
  }
  page.setDefaultTimeout(6500)
  // Time still passes on this clock, but a check can also move it on.
  if (clock) await movingClock(page)
  // Keep a handle solely for deliberate hostile wire probes on this same socket.
  // Normal navigation and writes still originate in the unmodified built client.
  await page.addInitScript(() => {
    const NativeWebSocket = window.WebSocket
    window.WebSocket = class extends NativeWebSocket {
      constructor(...args) { super(...args); window.__controlsTestSocket = this }
    }
  })
  // When the last tap came. `single` waits by it.
  await page.addInitScript(() => addEventListener('click', event => { window.__tapped = event.timeStamp }, true))
  // What became of the last touches, on the page's own clock. A key that takes none for a while is told by that.
  if (clock) await page.addInitScript(() => {
    const touches = window.__touches = []
    for (const type of ['touchstart', 'touchend', 'touchcancel', 'pointercancel', 'contextmenu', 'click', 'scroll']) {
      addEventListener(type, ({ target }) => {
        const key = target.closest?.('button')
        touches.push(`${Math.round(performance.now())} ${type} ${key ? key.innerText.trim() : target.className || target.nodeName} ${target.scrollTop || ''}`)
        if (touches.length > 40) touches.shift()
      }, { capture: true, passive: true })
    }
  })
  const observed = trace(page, origin, musicFixture)
  const id = value => page.getByTestId(value)
  await page.goto(origin + '/')
  await id('panel-home').waitFor()
  await observed.wait('received', message => message.type === 'snapshot' && message.available && message.viewId === 'home', 'live Home')
  return {
    page, context, observed, id,
    async visit(view) {
      const previous = observed.current()?.epoch ?? 0
      if (await id('detail').count()) await closeDetail({ id, page })
      if (observed.current()?.viewId !== 'home') {
        await id('panel-room').getByTestId('back').tap()
        await id('panel-room').waitFor({ state: 'detached' })
        await page.locator('.sheet-exit').waitFor({ state: 'detached' })
      }
      if (view !== 'home') await id('nav-' + view.split('/')[1]).tap()
      if (view === 'home') await id('panel-home').waitFor()
      else await page.locator(`[data-testid="panel-room"][data-room="${view.split('/')[1]}"]`).waitFor()
      await observed.wait('received', message => message.type === 'snapshot' && message.available && message.viewId === view && message.epoch > previous, 'live ' + view)
      assert.equal(observed.current().viewId, view)
      // A room takes no press for a moment after it opens, and a finger placed by position does not wait for that.
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    },
    async forge(actionId, args, requestId) {
      const command = { type: 'command', requestId, epoch: observed.current().epoch, actionId, args }
      await observed.pace()
      await page.evaluate(command => window.__controlsTestSocket.send(JSON.stringify(command)), command)
      return observed.wait('received', message => message.type === 'result' && message.requestId === requestId, 'forged command rejection')
    },
  }
}

async function roomTileAlignment(display, room, keys, extra = {}) {
  const popup = display.page.locator(`[data-testid="panel-room"][data-room="${room.split('/')[1]}"]`)
  const tiles = []
  for (const key of keys) {
    const detail = popup.getByTestId('entry-' + key)
    await detail.scrollIntoViewIfNeeded()
    tiles.push(await detail.evaluate(button => {
      const tile = button.closest('.device-tile')
      const icon = tile?.querySelector('[data-device-icon]')
      const caption = tile?.querySelector('.caption')
      if (!tile || !icon || !caption) return null
      const frame = tile.getBoundingClientRect()
      const glyph = icon.getBoundingClientRect()
      const text = caption.getBoundingClientRect()
      // A word on two lines, in the name or in any state. The states that are not there now are put in by hand.
      const broken = []
      const walk = document.createTreeWalker(caption, window.NodeFilter.SHOW_TEXT)
      while (walk.nextNode()) {
        const node = walk.currentNode, now = node.data
        for (const words of node.parentElement.className.includes('value') ? [now, 'Opening', 'Unavailable'] : [now]) {
          node.data = words
          for (const { 0: word, index } of words.matchAll(/\S+/g)) {
            const range = document.createRange()
            range.setStart(node, index)
            range.setEnd(node, index + word.length)
            if (new Set([...range.getClientRects()].map(rect => rect.top)).size > 1) broken.push(word)
          }
        }
        node.data = now
      }
      return {
        broken,
        split: !!tile.querySelector('.power'),
        controls: [...tile.querySelectorAll('.control')].map(control => control.dataset.testid),
        iconX: glyph.x + glyph.width / 2 - frame.x,
        iconY: glyph.y + glyph.height / 2 - (frame.y + frame.height / 2),
        captionX: text.x - frame.x,
        captionY: text.y + text.height / 2 - (frame.y + frame.height / 2),
        targets: [...tile.querySelectorAll('button')].map(target => {
          const rect = target.getBoundingClientRect()
          return {
            width: rect.width, height: rect.height,
            left: rect.left - frame.left, right: rect.right - frame.left,
            top: rect.top - frame.top, bottom: rect.bottom - frame.top,
            hit: document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2)?.closest('button') === target,
          }
        }),
        width: frame.width, height: frame.height,
      }
    }))
  }
  assert.ok(tiles.every(Boolean), 'every fixture room entry must render an icon and caption in a device tile')
  assert.deepEqual(tiles.map(tile => tile.split), keys.map((_, index) => index === 0), 'the same popup must mix split and whole tiles')
  const tolerance = 1 // CSS pixel: tolerate fractional grid rounding, not separate icon tracks.
  const reference = tiles[0]
  for (const [index, tile] of tiles.entries()) {
    const label = 'room tile ' + keys[index]
    assert.ok(Math.abs(tile.iconX - reference.iconX) <= tolerance, label + ' shares the icon center inset')
    assert.ok(Math.abs(tile.iconY) <= tolerance, label + ' vertically centers its icon')
    assert.ok(Math.abs(tile.captionX - reference.captionX) <= tolerance, label + ' shares the caption inset')
    assert.ok(Math.abs(tile.captionY) <= tolerance, label + ' vertically centers the label and status')
    assert.deepEqual(tile.broken, [], label + ' breaks no word')
    const controls = (extra[keys[index]] ?? []).map(id => 'entry-' + keys[index] + '-' + id)
    assert.deepEqual(tile.controls, controls, label + ' offers exactly the controls the display may use, in order')
    assert.equal(tile.targets.length, (tile.split ? 2 : 1) + controls.length, label + ' keeps separate power and detail targets')
    for (const target of tile.targets) {
      assert.ok(target.width >= 48 && target.height >= 48, label + ' preserves a 48px touch target')
      assert.ok(target.left >= -tolerance && target.right <= tile.width + tolerance &&
        target.top >= -tolerance && target.bottom <= tile.height + tolerance, label + ' contains its touch targets')
      assert.ok(target.hit, label + ' leaves its touch target unobscured')
    }
    for (const [at, target] of tile.targets.slice(1).entries()) {
      assert.ok(tile.targets[at].right <= target.left + tolerance, label + ' keeps its targets from overlapping')
    }
  }
}

async function roomTileLevel(display, key, percent) {
  const level = display.id('level-' + key)
  if (percent === null) {
    assert.equal(await level.count(), 0, 'a tile without an active level must not show a fill: ' + key)
    return
  }
  await level.waitFor()
  const geometry = await level.evaluate(layer => {
    const tile = layer.parentElement
    const fill = layer.querySelector(':scope > span')
    if (!tile?.classList.contains('device-tile') || !fill) return null
    const frame = tile.getBoundingClientRect()
    const track = layer.getBoundingClientRect()
    const amount = fill.getBoundingClientRect()
    return {
      hidden: layer.getAttribute('aria-hidden'),
      pointerEvents: getComputedStyle(layer).pointerEvents,
      frame: { x: frame.x, y: frame.y, width: frame.width, height: frame.height },
      track: { x: track.x, y: track.y, width: track.width, height: track.height },
      fill: { x: amount.x, y: amount.y, width: amount.width, height: amount.height },
    }
  })
  assert.ok(geometry, 'level fill belongs directly to the tile, outside its buttons')
  assert.equal(geometry.hidden, 'true', 'level fill is decorative')
  assert.equal(geometry.pointerEvents, 'none', 'level fill leaves the controls touchable')
  for (const axis of ['x', 'y', 'width', 'height']) {
    assert.ok(Math.abs(geometry.track[axis] - geometry.frame[axis]) <= 1, 'level track covers the tile: ' + axis)
  }
  for (const axis of ['x', 'y', 'height']) {
    assert.ok(Math.abs(geometry.fill[axis] - geometry.track[axis]) <= 1, 'level fill spans the tile height: ' + axis)
  }
  assert.ok(Math.abs(geometry.fill.width - geometry.track.width * percent / 100) <= 1,
    'tile background shows the confirmed ' + percent + '% level')
}

async function assertPhotoReadings(display) {
  const detail = display.id('detail')
  const frame = detail.getByTestId('detail-frame')
  await frame.getByText('Playing', { exact: true }).waitFor()
  await frame.getByText('Sea & Sky', { exact: true }).waitFor()
  // Home's one-line reading is also called .fact. A sheet's card must still wrap its text.
  assert.deepEqual(await frame.evaluate(card => [card.className.includes('card fact'), window.getComputedStyle(card).whiteSpace]), [true, 'normal'])
  await display.page.waitForFunction(() => {
    const image = document.querySelector('[data-testid="detail"] .portrait .deck-slide[aria-hidden="false"] img')
    return image?.complete && image.naturalWidth > 0 && image.naturalHeight > 0 && image.checkVisibility()
  })
  const fetcher = detail.getByTestId('detail-fetcher')
  for (const text of ['Idle', 'Last fetch', 'Next fetch', 'Photos fetched', '12']) {
    await fetcher.getByText(text, { exact: true }).waitFor()
  }
  assert.equal(await display.id('photo-settings').count(), 0)
  assert.doesNotMatch(await detail.innerText(), /Manage Immich|NeverShow/)
}

async function readOnlyPhotos(display, status) {
  const pattern = '**/assets/photo-settings'
  const asked = []
  const count = response => { if (response.url().endsWith('/assets/photo-settings')) asked.push([response.request().method(), response.status()]) }
  // The fixture has no editor opt-in (real 404). Simulate the denial of an enabled gateway.
  if (status === 403) await display.page.route(pattern, route => route.fulfill({ status, body: '' }))
  display.page.on('response', count)
  await display.id('group-photos').getByTitle('Photo settings').tap()
  await assertPhotoReadings(display)
  // A clear no is not asked for again, which would come after two to three seconds.
  if (status === 403) await display.page.waitForTimeout(3200)
  assert.deepEqual(asked, status ? [['GET', status]] : [])
  assert.equal(await display.id('first-read').count(), 0)
  display.page.off('response', count)
  await display.page.unroute(pattern)
  await closeDetail(display)
}

async function photoEditor(wall, form) {
  const pattern = '**/assets/photo-settings'
  const synthetic = {
    revision: 'a'.repeat(64), status: 'idle', active: 0, empty: [],
    viewer: { paused: false, interval: 30, resume: 600 },
    form, people: ['Synthetic person'], albums: ['Synthetic album'],
    fetched: { at: '2026-11-03T17:15:20Z', text: '12 photos' }, // the time Home reports, so it is not read again
    config: {
      filters: [{ name: 'Synthetic filter', selection: 'all_photos', rating: 4 }],
      num_photos: 10, update_interval_minutes: 60, download_quality: 'original',
      location_aliases: {}, favorite_people: [], people_cutoff: 5, show_favorite_people_only: false,
    },
  }
  const requests = [], posts = []
  let down = true
  const intercept = async route => {
    const request = route.request()
    requests.push({ method: request.method(), epoch: request.headers()['x-panel-epoch'] })
    if (request.method() === 'GET') {
      if (posts.length) await new Promise(resolve => setTimeout(resolve, 300))
      await route.fulfill(down
        ? { status: 503, headers: { 'Cache-Control': 'no-store' }, body: '' }
        : { status: 200, contentType: 'application/json', headers: { 'Cache-Control': 'no-store' }, body: JSON.stringify(synthetic) })
    } else if (request.method() === 'POST') {
      const body = request.postDataJSON()
      posts.push(body)
      await route.fulfill(posts.length <= 2
        ? { status: posts.length === 1 ? 503 : 409, headers: { 'Cache-Control': 'no-store' }, body: '' }
        : { status: 200, contentType: 'application/json', headers: { 'Cache-Control': 'no-store' }, body: JSON.stringify({ ...synthetic, revision: 'b'.repeat(64), config: body.config }) })
    } else await route.fulfill({ status: 400, body: '' })
  }
  await wall.page.route(pattern, intercept)
  try {
    await wall.id('group-photos').getByTitle('Photo settings').tap()
    const detail = wall.id('detail')
    const unavailable = 'Photo settings are unavailable.'
    await detail.getByText(unavailable + ' The panel tries again by itself.', { exact: true }).waitFor()
    await assertPhotoReadings(wall)
    down = false
    const editor = wall.id('photo-settings')
    await editor.getByText('Last fetch: 12 photos', { exact: true }).waitFor()
    await editor.getByTestId('photo-edit-0').tap()
    assert.equal(await detail.getByTestId('detail-frame').count(), 0)
    const name = editor.getByLabel('Filter name', { exact: true })
    await name.fill('Synthetic renamed')
    await editor.getByRole('button', { name: 'Save changes', exact: true }).tap()
    await editor.getByText(unavailable + ' Reload to check the frame.', { exact: true }).waitFor()
    assert.equal(await name.inputValue(), 'Synthetic renamed', 'a failed save must retain the unsaved draft')
    await editor.getByRole('button', { name: 'Save changes', exact: true }).tap()
    await editor.getByText('Settings changed elsewhere. Reload before saving.', { exact: true }).waitFor()
    assert.equal(await name.inputValue(), 'Synthetic renamed', 'conflict must retain the unsaved draft')
    await editor.getByRole('button', { name: 'Save changes', exact: true }).tap()
    await editor.getByText('Saved', { exact: true }).waitFor()
    const expected = { ...synthetic.config, filters: [{ ...synthetic.config.filters[0], name: 'Synthetic renamed' }] }
    assert.deepEqual(posts, [1, 2, 3].map(() => ({ op: 'save', revision: synthetic.revision, config: expected })))
    assert.ok(posts.every(body => body.config.download_quality === 'original' && body.config.filters[0].rating === 4), 'saving must preserve hidden quality and rating')
    const epoch = String(wall.observed.current().epoch)
    assert.ok(requests.length >= 5, 'the first read failed, and was repeated')
    assert.deepEqual(requests, requests.map((_, at) => ({ method: at < requests.length - 3 ? 'GET' : 'POST', epoch })), 'changes are not')
    await wall.page.locator('main > .scrim').tap({ position: { x: 8, y: 8 } })
    await editor.waitFor({ state: 'detached' })
    await wall.id('detail').waitFor({ state: 'detached' })
    await wall.page.locator('.sheet-exit').waitFor({ state: 'detached' })
    // The sheet waits for a slow answer, and then shows its photo. The read-only layout never shows,
    // nor loads a photo to throw away.
    const photos = []
    const count = request => { if (request.url().includes('/assets/frame/')) photos.push(request.url().split('/').at(-1)) }
    wall.page.on('request', count)
    await wall.page.evaluate(() => {
      window.readOnlySeen = false
      new MutationObserver(() => { window.readOnlySeen ||= !!document.querySelector('[data-testid="detail-frame"]') })
        .observe(document.body, { childList: true, subtree: true })
    })
    try {
      await wall.id('group-photos').getByTitle('Photo settings').tap()
      await editor.locator('.deck-slide[aria-hidden="false"] img').waitFor()
      assert.equal(await wall.page.evaluate(() => window.readOnlySeen), false, 'the read-only layout never shows')
      // None when this size is still here from the last time. On a slow machine a neighbor may already
      // follow. The same photo in two sizes is the fault.
      const names = photos.map(photo => photo.split('-')[0])
      assert.equal(new Set(names).size, names.length, 'opening the editor loads its photo once: ' + photos.join(' '))
    } finally {
      wall.page.off('request', count)
    }
    // Free space closes Photos by a swipe, unless that would lose a change. Its first page has
    // number boxes and no other field, so the form itself says what is not saved.
    const every = editor.getByLabel('Change photo every', { exact: true })
    await every.fill('45')
    await editor.getByText('Resume after pause', { exact: true }).tap()
    await flickKeeps(wall, every, '45', 'a number that is not set yet is kept')
    await every.fill('30')
    const rename = async to => {
      await editor.getByTestId('photo-edit-0').tap()
      await name.fill(to)
      await editor.getByRole('button', { name: /^Filters/ }).tap()
      await every.waitFor()
    }
    await rename('Synthetic change')
    await flickKeeps(wall, every, '30', 'a changed filter is kept, with no field of it on the page')
    await editor.getByTestId('photo-edit-0').filter({ hasText: 'Synthetic change' }).waitFor()
    await rename('Synthetic filter')
    // A choice on its own, with nothing typed, is kept on both pages that have one.
    await editor.getByTestId('photo-edit-0').tap()
    const from = editor.getByLabel(/^Choose photos from/)
    await from.selectOption('search')
    await flickKeeps(wall, from, 'search', 'a choice of a filter is kept')
    await from.selectOption('all_photos')
    await editor.getByRole('button', { name: /^Filters/ }).tap()
    await editor.getByRole('button', { name: /^Preferences/ }).tap()
    const favorite = editor.getByLabel(/^Add a favorite person/)
    await favorite.selectOption('Synthetic person')
    await flickKeeps(wall, favorite, 'Synthetic person', 'a person who is not added yet is kept')
    await favorite.selectOption('')
    await editor.getByRole('button', { name: /^Filters/ }).tap()
    await every.waitFor()
    await flickCloses(wall)
  } finally {
    await wall.page.unroute(pattern, intercept)
  }
}

// The fixture gateway has no photo settings, so the frame's answers are played here. The real
// commands, their admission and their order are covered by the gateway's own tests.
async function photoPlayback(wall, spectator, send) {
  const pattern = '**/assets/photo-settings'
  const card = wall.id('group-photos'), posts = []
  const button = name => card.getByRole('button', { name, exact: true })
  let slow
  const intercept = async route => {
    const request = route.request()
    assert.equal(request.method(), 'POST')
    assert.equal(request.headers()['x-panel-epoch'], String(wall.observed.current().epoch))
    posts.push(request.postDataJSON())
    await slow
    await route.fulfill({ status: posts.length === 1 ? 503 : 200, contentType: 'application/json', body: '{}' })
  }
  for (const name of ['Previous', 'Next', 'Pause', 'Play']) {
    assert.equal(await spectator.id('group-photos').getByRole('button', { name, exact: true }).count(), 0)
  }
  await wall.page.route(pattern, intercept)
  try {
    // A refused command says so and puts the button back.
    await button('Pause').tap()
    await card.getByText('No answer. Try again.', { exact: true }).waitFor()
    await button('Pause').tap()
    await button('Play').waitFor()
    await button('Pause').waitFor()
    // A step names the neighbor, so a repeated or late request cannot skip a photo.
    await button('Next').tap()
    await button('Play').waitFor()
    await button('Pause').waitFor()
    await button('Previous').tap()
    await button('Pause').waitFor()
    const steps = posts.splice(2)
    assert.deepEqual(posts, [{ op: 'pause', paused: true }, { op: 'pause', paused: true }])
    assert.deepEqual(steps.map(({ op }) => op), ['show', 'show'])
    assert.ok(steps.every(({ photo }) => /^[0-9a-f]{24}$/.test(photo)) && steps[0].photo !== steps[1].photo)
    // Play, then Pause, while Next is still on its way. The frame must end as the card says.
    let answer
    slow = new Promise(resolve => { answer = resolve })
    await button('Next').tap()
    await button('Play').tap()
    await single(button('Pause'))
    await button('Play').waitFor()
    answer()
    await button('Pause').waitFor()
    assert.deepEqual(posts.slice(2).map(({ op, paused }) => [op, paused]), [['show', undefined], ['pause', true]])
    await wall.id('detail').waitFor({ state: 'detached' })
  } finally {
    await wall.page.unroute(pattern, intercept)
  }
}

/** One display that may act and one that only looks. When a check fails, this prints what both of them had. */
async function both(browser, { origin, controls: { wallAgent, spectatorAgent } }, send, musicFixture, checks) {
  const wall = await display(browser, origin, wallAgent, musicFixture)
  let spectator
  try {
    spectator = await display(browser, origin, spectatorAgent)
    await checks(wall, spectator)
  } catch (error) {
    const diagnostics = { displays: [], upstream: null }
    for (const display of [wall, spectator].filter(Boolean)) {
      let dom
      try {
        dom = await bounded(display.page.evaluate(() => ({
          route: location.hash,
          room: document.querySelector('[data-testid="panel-room"]')?.getAttribute('data-room'),
          controls: [...document.querySelectorAll('[data-testid]')].filter(element =>
            /^(entry-|device-|temperature-|media-|volume-|room-edit|room-arrange)/.test(element.getAttribute('data-testid')))
            .slice(0, 64).map(element => ({
              id: element.getAttribute('data-testid'), visible: !!element.getClientRects().length,
              disabled: element.matches(':disabled'), text: element.textContent?.trim().slice(0, 80),
            })),
        })), 'failure DOM summary', 1200)
      } catch (failure) { dom = { unavailable: String(failure).slice(0, 180) } }
      diagnostics.displays.push({ ...display.observed.diagnostics(), dom })
    }
    try { diagnostics.upstream = await bounded(send('controls stats'), 'failure HA summary', 1200) }
    catch (failure) { diagnostics.upstream = { unavailable: String(failure).slice(0, 180) } }
    console.error('Synthetic controls diagnostics:', JSON.stringify(diagnostics).slice(0, 16_000))
    throw error
  } finally {
    await spectator?.context.close()
    await wall.context.close()
  }
}

/** The read-only cameras and photos of Home stay as they are in the controls profile. */
async function pictures(wall, spectator, send, { photoForm }) {
  await send('week new_album')
  for (const display of [wall, spectator]) {
    await display.page.waitForFunction(() => {
      const image = document.querySelector('[data-testid="group-photos"] .deck-slide[aria-hidden="false"] img')
      return image && image.complete && image.naturalWidth > 0
    })
    const still = display.page.waitForResponse(response =>
      new URL(response.url()).pathname.startsWith('/media/cameras/') && response.status() === 200)
    await display.id('group-cameras').tap()
    await bounded(still, 'authorized camera still for ' + display.observed.current().viewId)
    await display.page.waitForFunction(() => [...document.querySelectorAll('[data-testid="cameras"] img')].some(image => image.complete && image.naturalWidth > 0))
    await closeDetail(display)
  }
  await readOnlyPhotos(spectator)
  await readOnlyPhotos(wall, 403)
  await readOnlyPhotos(wall, 404)
  await photoEditor(wall, photoForm)
  await photoPlayback(wall, spectator, send)
}

const SCENES = { pictures, ...homeScenes }
/**
 * CI does the scenes of Home in two halves side by side, each with displays and a gateway of its own. A half does them in
 * this order. A new scene goes to the half that ends first: each says how long its scenes took.
 */
const HALVES = [
  ['pictures', 'board', 'shelves', 'faultyBoard', 'countdown', 'timer', 'alarm', 'notices', 'lateNotice', 'leaving'],
  ['movies', 'calendar', 'calendarLate', 'calendarBreak', 'lunch', 'schedule', 'music', 'musicViewer', 'health'],
]
assert.deepEqual(HALVES.flat().toSorted(), Object.keys(SCENES).toSorted(), 'each scene of Home is in exactly one half')

const home = half => async (browser, fixture, send) => {
  const { origin, controls: { wallAgent, room, key } } = fixture, names = HALVES[half], music = names.includes('music'), took = []
  const timed = async (name, scene) => {
    const start = performance.now()
    const result = await scene()
    took.push(`${name} ${Math.round((performance.now() - start) / 1000)}`)
    return result
  }
  // The speaker card is untouched only on a page that has done nothing else yet.
  if (music) await timed('speaker', async () => {
    const untouched = await display(browser, origin, wallAgent, true)
    try {
      await speaker(untouched)
      untouched.observed.audit()
    } finally {
      await untouched.context.close()
    }
  })
  await both(browser, fixture, send, music, async (wall, spectator) => {
    let cuts = 0
    for (const name of names) cuts += await timed(name, () => SCENES[name](wall, spectator, send, fixture.controls)) ?? 0
    // After all these sheets, and in one half a link that was cut, both displays still open a room.
    for (const each of [wall, spectator]) {
      await each.visit(room)
      await each.id('entry-' + key).waitFor()
      assert.deepEqual(each.observed.messages('sent', 'command'), [])
      each.observed.audit(cuts)
    }
    assert.deepEqual((await send('controls stats')).controlCalls, [], 'the cards of Home must never write here')
  })
  console.log(`Intercepted Home sheets passed, half ${half + 1} of ${HALVES.length}, in seconds: ${took.join(', ')}.`)
}

/** Lights, shades, a thermostat, a fan and media in the rooms, then the entries of Home. */
async function check(browser, fixture, send) {
  const { controls: { room, otherRoom, entity, key, otherKey, ungrantedKey, shade, thermostat, fan, media, detailed, entries } } = fixture
  const onTile = { [shade.key]: ['shade_open', 'shade_stop', 'shade_close'] }
  await both(browser, fixture, send, false, async (wall, spectator) => {
    const homeGrants = entries.flatMap(entry => (entry.group === 'locks' ? ['lock', 'unlock'] : ['open_door', 'close_door', 'stop_door']).map(action => entry.key + '.' + action)).sort()
    assert.deepEqual([...wall.observed.current().grants].sort(), homeGrants)
    assert.equal(spectator.observed.current().grants, undefined)
    await wall.visit(room) // Spectator still in Home: exercise the real shared scope union.
    await wall.id('entry-' + key + '-power').waitFor()
    await roomTileAlignment(wall, room, [key, shade.key], onTile)
    await roomTileLevel(wall, key, null)
    await roomTileLevel(wall, shade.key, null)
    assert.match(await wall.id('entry-' + shade.key).locator('.value').innerText(), /^Closed · 0%$/, 'closed shade keeps its numeric position')
    await spectator.visit(room)
    await spectator.id('entry-' + key).waitFor()
    assert.deepEqual([...wall.observed.current().grants].sort(), [
      ...['level', 'set', 'warmth', 'color', 'key_effect'].map(action => key + '.' + action), thermostat.key + '.temperature',
      ...['shade_open', 'shade_close', 'shade_stop', 'position', 'tilt', 'key_tilt_open', 'key_tilt_close'].map(action => shade.key + '.' + action),
      ...['play', 'pause', 'volume', 'key_next', 'key_previous', 'key_mute', 'key_off', 'key_louder', 'key_quieter', 'key_toggle', 'key_shuffle', 'key_repeat', 'key_source'].map(action => media.key + '.' + action),
    ].sort())
    assert.equal(spectator.observed.current().grants, undefined)
    assert.equal(await spectator.id('entry-' + key + '-power').count(), 0)
    assert.equal(await wall.id('entry-' + ungrantedKey + '-power').count(), 0)
    await spectator.id('entry-' + key).tap()
    await spectator.id('detail').waitFor()
    assert.equal(await spectator.id('device-power').count(), 0)
    assert.equal(await spectator.id('device-level').count(), 0)
    assert.deepEqual(wall.observed.messages('sent', 'command'), [])
    assert.deepEqual(spectator.observed.messages('sent', 'command'), [])
    assert.deepEqual((await send('controls stats')).controlCalls, [], 'landing, navigation and detail must never write')

    assert.equal((await spectator.forge(key + '.set', { on: true }, 'spectator-power')).status, 'rejected')
    assert.equal((await spectator.forge(key + '.level', { percent: 75 }, 'spectator-level')).status, 'rejected')
    assert.deepEqual((await send('controls stats')).controlCalls, [], 'spectator cannot bypass absent UI controls')

    await wall.observed.pace()
    await wall.id('entry-' + key + '-power').tap()
    const power = await wall.observed.wait('sent', message => message.type === 'command', 'explicit power intent')
    assert.deepEqual([power.actionId, power.args], [key + '.set', { on: true }])
    let stats = await send('controls wait 1')
    const { id: powerCallId, ...powerCall } = stats.controlCalls[0]
    assert.ok(Number.isSafeInteger(powerCallId))
    assert.deepEqual(powerCall, { type: 'call_service', domain: 'light', service: 'turn_on', target: { entity_id: entity } })
    await wall.observed.wait('received', message => message.type === 'result' && message.requestId === power.requestId && message.status === 'accepted', 'power service acknowledgement')
    await wall.page.locator(`[data-testid="entry-${key}-power"][aria-busy="true"][aria-pressed="false"]:disabled`).waitFor()
    // As on the original: the name switched it. A second tap meanwhile sends nothing.
    const name = wall.id('entry-' + key + '-power').locator('.name')
    assert.equal(await wall.id('entry-' + key).locator('.name').count(), 0, 'the icon alone opens details')
    await wall.id('entry-' + key + '-power').getByText('Turning on…').waitFor()
    const again = await name.boundingBox()
    await wall.page.touchscreen.tap(again.x + again.width / 2, again.y + again.height / 2)
    assert.equal(wall.observed.messages('sent', 'command').length, 1, 'a double tap is one command')
    assert.equal(stats.controlState, 'off', 'service ACK must not change the authoritative state')
    assert.equal(stats.controlBrightness, 128, 'the off lamp retains a 50% reading')
    await roomTileLevel(wall, key, null)
    assert.equal(stats.controlPending, 1)
    assert.equal(wall.observed.messages('received', 'result').some(message => message.requestId === power.requestId && message.status === 'confirmed'), false)
    await send('controls confirm')
    await wall.observed.wait('received', message => message.type === 'result' && message.requestId === power.requestId && message.status === 'confirmed', 'power HA event confirmation')
    await wall.page.locator(`[data-testid="entry-${key}-power"][aria-busy="false"][aria-pressed="true"]:enabled`).waitFor()
    await spectator.id('entry-' + key).getByText(/On/).waitFor()
    // Background brightness must preserve the same icon and caption tracks.
    await roomTileLevel(wall, key, 50)
    await roomTileAlignment(wall, room, [key, shade.key], onTile)
    await wall.page.setViewportSize({ width: 1280, height: 720 })
    await roomTileLevel(wall, key, 50)
    await roomTileAlignment(wall, room, [key, shade.key], onTile)
    await wall.page.setViewportSize({ width: 1920, height: 1080 })

    await wall.id('entry-' + key).tap()
    await wall.id('device-detail').waitFor()
    const slider = wall.id('device-level')
    assert.equal(await slider.getAttribute('aria-valuetext'), '50%')
    await slider.focus()
    await wall.page.keyboard.down('End')
    stats = await send('controls stats')
    assert.equal(stats.controlCalls.length, 1, 'keyboard preview must not write before release')
    assert.equal(wall.observed.messages('sent', 'command').length, 1)
    await wall.observed.pace()
    await wall.page.keyboard.up('End')
    const level = await wall.observed.wait('sent', message => message.type === 'command' && message.actionId === key + '.level', 'explicit level intent')
    assert.deepEqual(level.args, { percent: 100 })
    stats = await send('controls wait 2')
    const { id: levelCallId, ...levelCall } = stats.controlCalls[1]
    assert.ok(Number.isSafeInteger(levelCallId) && levelCallId > powerCallId)
    assert.deepEqual(levelCall, {
      type: 'call_service', domain: 'light', service: 'turn_on',
      target: { entity_id: entity }, service_data: { brightness: 255 },
    })
    await wall.observed.wait('received', message => message.type === 'result' && message.requestId === level.requestId && message.status === 'accepted', 'level service acknowledgement')
    await wall.page.locator('[data-testid="device-level"][aria-valuetext="50%"]:disabled').waitFor()
    assert.equal(await slider.getAttribute('aria-valuetext'), '50%', 'ACK must retain the HA level')
    assert.equal(stats.controlBrightness, 128)
    assert.equal(wall.observed.messages('received', 'result').some(message => message.requestId === level.requestId && message.status === 'confirmed'), false)
    await send('controls confirm')
    await wall.observed.wait('received', message => message.type === 'result' && message.requestId === level.requestId && message.status === 'confirmed', 'level HA event confirmation')
    await wall.page.locator('[data-testid="device-level"][aria-valuetext="100%"]:enabled').waitFor()

    await closeDetail(wall)
    await roomTileLevel(wall, key, 100)
    await wall.visit(otherRoom)
    await wall.id('entry-' + otherKey).waitFor()
    assert.equal(wall.observed.current().grants, undefined)
    assert.equal(await wall.id('entry-' + otherKey + '-power').count(), 0)
    assert.equal((await wall.forge(key + '.set', { on: false }, 'other-room-power')).status, 'rejected')
    assert.equal((await wall.forge(key + '.level', { percent: 10 }, 'other-room-level')).status, 'rejected')
    stats = await send('controls stats')
    assert.equal(stats.controlCalls.length, 2, 'other-room probes must never reach HA')
    assert.equal(stats.controlPending, 0)
    assert.equal(stats.controlState, 'on')
    assert.equal(stats.controlBrightness, 255)

    let calls = 2
    async function perform(actionId, args, exactCall, invoke, pending, confirmed) {
      const before = wall.observed.messages('sent', 'command').length
      const used = new Set(wall.observed.messages('sent', 'command').map(message => message.requestId))
      await wall.observed.pace()
      await invoke()
      const command = await wall.observed.wait('sent', message => message.type === 'command' && message.actionId === actionId && !used.has(message.requestId), actionId + ' intent')
      assert.equal(wall.observed.messages('sent', 'command').length, before + 1)
      assert.deepEqual(command.args, args)
      const state = await send('controls wait ' + ++calls)
      assert.equal(state.controlCalls.length, calls)
      const { id, ...call } = state.controlCalls.at(-1)
      assert.ok(Number.isSafeInteger(id))
      assert.deepEqual(call, { type: 'call_service', ...exactCall })
      await wall.observed.wait('received', message => message.type === 'result' && message.requestId === command.requestId && message.status === 'accepted', actionId + ' ACK')
      assert.equal(wall.observed.messages('received', 'result').some(message => message.requestId === command.requestId && message.status === 'confirmed'), false)
      await pending(state)
      await send('controls confirm')
      await wall.observed.wait('received', message => message.type === 'result' && message.requestId === command.requestId && message.status === 'confirmed', actionId + ' event confirmation')
      await confirmed()
    }

    await wall.visit(room)
    // Start on nested text. Real touch capture moves from that span to the
    // button on drag, which a mouse or a synthetic pointer event won't test.
    const tile = wall.id('entry-' + key + '-power')
    await tile.scrollIntoViewIfNeeded()
    const touch = await wall.context.newCDPSession(wall.page)
    const finger = (type, x, y) => touch.send('Input.dispatchTouchEvent', {
      type, touchPoints: x === undefined ? [] : [{ id: 1, x, y }],
    })
    const caption = await tile.locator('.name').boundingBox()
    const x = caption.x + 5
    const y = caption.y + caption.height / 2
    await finger('touchStart', x, y)
    await wall.id('device-detail').waitFor()
    await finger('touchEnd')
    assert.equal((await send('controls stats')).controlCalls.length, calls, 'a hold only opens details')
    await closeDetail(wall)
    await wall.id('device-detail').waitFor({ state: 'hidden' })
    await tile.scrollIntoViewIfNeeded()
    const box = await tile.locator('..').boundingBox()
    await perform(key + '.level', { percent: 80 }, {
      domain: 'light', service: 'turn_on', target: { entity_id: entity }, service_data: { brightness: 204 },
    }, async () => {
      await finger('touchStart', x, y)
      await finger('touchMove', x + 22, y)
      await finger('touchMove', box.x + box.width * 0.8, y)
      await tile.getByText('Release for 80%').waitFor()
      await delay(140) // settle at the chosen level before releasing
      assert.equal((await send('controls stats')).controlCalls.length, calls, 'a drag waits for release')
      await finger('touchEnd')
    }, async state => {
      assert.equal(state.controlBrightness, 255)
    }, async () => {
      await tile.getByText(/On.*80%/).waitFor()
      assert.equal(await wall.id('device-detail').count(), 0, 'release must not open details')
    })
    // Chromium suppresses the click immediately following a swipe.
    await wall.observed.pace()
    await touch.detach()
    await wall.id('entry-' + shade.key).tap()
    await wall.id('device-detail').waitFor()
    await perform(shade.key + '.shade_open', {}, {
      domain: 'cover', service: 'open_cover', target: { entity_id: shade.entity },
    }, () => wall.id('device-open').tap(), async state => {
      assert.equal(state.controlReadings[shade.entity].s, 'closed')
      await wall.page.locator('[data-testid="device-open"]:disabled').waitFor()
    }, () => wall.page.locator('[data-testid="device-close"]:enabled').waitFor())
    await closeDetail(wall)
    await roomTileLevel(wall, shade.key, 100)
    assert.match(await wall.id('entry-' + shade.key).locator('.value').innerText(), /^Open · 100%$/, 'open shade keeps its numeric position beside the fill')
    await perform(shade.key + '.shade_close', {}, {
      domain: 'cover', service: 'close_cover', target: { entity_id: shade.entity },
    }, () => wall.id('entry-' + shade.key + '-shade_close').tap(), async state => {
      assert.equal(state.controlReadings[shade.entity].s, 'open')
      await wall.page.locator(`[data-testid="entry-${shade.key}-shade_close"][aria-busy="true"]`).waitFor()
    }, () => wall.id('entry-' + shade.key).getByText('Closed · 0%').waitFor())
    assert.equal(await wall.id('device-detail').count(), 0, 'a button on the tile must not open details')
    await roomTileLevel(wall, shade.key, null)
    assert.equal(await spectator.page.locator('.device-tile .control').count(), 0, 'a display without grants gets no buttons')

    // What `PANEL_ROOM_DETAILS` adds, as the shipped client makes it of the gateway's own grants and readings.
    await wall.visit(detailed.view)
    const lift = action => wall.id(`entry-${detailed.shade}-${action}`)
    await lift('key_tilt_open').waitFor()
    assert.deepEqual([await lift('key_tilt_open').isEnabled(), await lift('key_tilt_close').isEnabled()], [true, true], 'up, either key brings it down')
    for (const [width, height] of [[1280, 720], [1920, 1080]]) {
      await wall.page.setViewportSize({ width, height })
      for (const action of ['shade_open', 'shade_stop', 'shade_close', 'key_tilt_open', 'key_tilt_close']) {
        const box = await lift(action).boundingBox()
        assert.ok(box.width >= 48 && box.height >= 48, `${action} is a full touch target at ${height}`)
      }
    }
    await perform(detailed.shade + '.key_tilt_open', {}, {
      domain: 'cover', service: 'open_cover_tilt', target: { entity_id: detailed.shadeEntity },
    }, () => lift('key_tilt_open').tap(), async () => {
      await wall.page.locator(`[data-testid="entry-${detailed.shade}-key_tilt_open"][aria-busy="true"]`).waitFor()
    }, () => wall.id('entry-' + detailed.shade).getByText('Closed · Tilt 98%').waitFor())
    await wall.id('entry-' + detailed.tv).tap()
    await wall.id('device-detail').waitFor()
    assert.equal(await wall.id('device-volume').count(), 0, 'a TV on a sound bar takes no level')
    await perform(detailed.tv + '.key_mute', { on: true }, {
      domain: 'media_player', service: 'volume_mute', target: { entity_id: detailed.tvEntity }, service_data: { is_volume_muted: true },
    }, () => wall.id('key_mute').tap(), async () => {}, () => wall.page.locator('[data-testid="key_mute"][aria-pressed="true"]:enabled').waitFor())
    await perform(detailed.tv + '.key_off', {}, {
      domain: 'media_player', service: 'turn_off', target: { entity_id: detailed.tvEntity },
    }, () => wall.id('key_off').tap(), async () => {}, () => wall.id('device-detail').getByText('Off', { exact: true }).first().waitFor())
    await closeDetail(wall)
    await wall.visit(room)
    // Synthetic non-curated readings are intentionally hidden by the production
    // room layout. Make that reading visible through the actual local editor.
    if (!await wall.id('entry-' + thermostat.key).count()) {
      await wall.id('room-arrange').tap()
      const editor = wall.id('room-edit')
      await editor.getByTestId('room-edit-visibility-' + thermostat.key).tap()
      await editor.getByTestId('room-edit-save').tap()
    }
    await wall.id('entry-' + thermostat.key).tap()
    await wall.id('device-detail').waitFor()
    await perform(thermostat.key + '.temperature', { step: 21 }, {
      domain: 'climate', service: 'set_temperature', target: { entity_id: thermostat.entity },
      service_data: { temperature: 70.5 },
    }, () => wall.id('temperature-up').tap(), async state => {
      assert.equal(state.controlReadings[thermostat.entity].a.temperature, 70)
      await wall.page.locator('[data-testid="temperature-up"]:disabled').waitFor()
    }, () => wall.id('device-detail').getByText('70.5°', { exact: true }).waitFor())
    await closeDetail(wall)

    await wall.id('entry-' + media.key).tap()
    const player = wall.id('detail-' + media.key)
    await player.getByTestId('play').waitFor()
    await perform(media.key + '.play', {}, {
      domain: 'media_player', service: 'media_play', target: { entity_id: media.entity },
    }, () => player.getByTestId('play').tap(), async state => {
      assert.equal(state.controlReadings[media.entity].s, 'paused')
      await player.locator('[data-testid="play"]:disabled').waitFor()
    }, () => player.locator('[data-testid="pause"]:enabled').waitFor())
    await perform(media.key + '.volume', { percent: 30 }, {
      domain: 'media_player', service: 'volume_set', target: { entity_id: media.entity },
      service_data: { volume_level: 0.3 },
    }, () => player.getByTestId('volume-up').tap(), async state => {
      assert.equal(state.controlReadings[media.entity].a.volume_level, 0.25)
      await player.locator('[data-testid="volume-up"]:disabled').waitFor()
      assert.match(await player.locator('p.volume').innerText(), /25%/)
    }, () => player.locator('p.volume').filter({ hasText: '30%' }).waitFor())
    await perform(media.key + '.pause', {}, {
      domain: 'media_player', service: 'media_pause', target: { entity_id: media.entity },
    }, () => player.getByTestId('pause').tap(), async state => {
      assert.equal(state.controlReadings[media.entity].s, 'playing')
      await player.locator('[data-testid="pause"]:disabled').waitFor()
    }, () => player.locator('[data-testid="play"]:enabled').waitFor())
    await closeDetail(wall)

    // The same player from its tile: play, then its volume by a real slide.
    const speaker = 'entry-' + media.key
    await perform(media.key + '.play', {}, {
      domain: 'media_player', service: 'media_play', target: { entity_id: media.entity },
    }, () => wall.id(speaker + '-playback').tap(), async () => {
      await wall.page.locator(`[data-testid="${speaker}-playback"][aria-busy="true"]`).waitFor()
    }, () => wall.page.locator(`[data-testid="${speaker}-playback"][aria-label^="Pause"]:enabled`).waitFor())
    await wall.id(speaker + '-volume').tap()
    await wall.id(speaker).getByText('Volume 30%').waitFor()
    const strip = await wall.page.locator('.device-tile', { has: wall.id(speaker) }).boundingBox()
    const hand = await wall.context.newCDPSession(wall.page)
    const swipe = (type, at) => hand.send('Input.dispatchTouchEvent', {
      type, touchPoints: at === undefined ? [] : [{ id: 1, x: strip.x + strip.width * at, y: strip.y + strip.height / 2 }],
    })
    // Chromium takes a quick slide that nobody claims for a fling, and then the next tap, on any
    // button, for the finger that stops it: down and up arrive, and no click.
    await wall.page.evaluate(() => addEventListener('touchmove', event => { window.slideClaimed = event.defaultPrevented }))
    await perform(media.key + '.volume', { percent: 60 }, {
      domain: 'media_player', service: 'volume_set', target: { entity_id: media.entity }, service_data: { volume_level: 0.6 },
    }, async () => {
      await swipe('touchStart', 0.3)
      await swipe('touchMove', 0.4)
      await swipe('touchMove', 0.6)
      await wall.id(speaker).getByText('Release for 60%').waitFor()
      await delay(140)
      assert.equal((await send('controls stats')).controlCalls.length, calls, 'a volume slide waits for release')
      assert.equal(await wall.page.evaluate(() => window.slideClaimed), true, 'a slide must not cost the next tap')
      await swipe('touchEnd')
    }, async () => {}, () => wall.id(speaker).getByText('Volume 60%').waitFor())
    await hand.detach()
    await wall.id(speaker + '-volume').tap()
    await wall.id(speaker).getByText('Volume 60%').waitFor({ state: 'detached' })
    assert.equal(await wall.id('device-detail').count(), 0)

    await wall.visit(fan.view)
    await wall.id('entry-' + fan.key).tap()
    await wall.id('device-detail').waitFor()
    const fanSlider = wall.id('device-level')
    await wall.id('detail').evaluate(async node => { await Promise.allSettled(node.getAnimations().map(a => a.finished)) })
    let oldPercent = 16
    for (const [width, height, keyName, percent] of [[1280, 720, 'End', 100], [1920, 1080, 'Home', 16]]) {
      await wall.page.setViewportSize({ width, height })
      const box = await fanSlider.boundingBox()
      assert.ok(box.width > 0 && box.height > 0 && box.x >= 0 && box.y >= 0 && box.x + box.width <= width + 1 && box.y + box.height <= height + 1, 'fan slider must fit ' + width + '×' + height)
      await fanSlider.focus()
      await wall.page.keyboard.down(keyName)
      assert.equal((await send('controls stats')).controlCalls.length, calls, 'fan preview must not dispatch')
      await perform(fan.key + '.level', { percent }, {
        domain: 'fan', service: 'set_percentage', target: { entity_id: fan.entity }, service_data: { percentage: percent },
      }, () => wall.page.keyboard.up(keyName), async state => {
        assert.equal(state.controlReadings[fan.entity].a.percentage, oldPercent)
        await wall.page.locator(`[data-testid="device-level"][aria-valuetext="${oldPercent}%"]:disabled`).waitFor()
      }, () => wall.page.locator(`[data-testid="device-level"][aria-valuetext="${percent}%"]:enabled`).waitFor())
      oldPercent = percent
    }
    await closeDetail(wall)
    await wall.visit('home')
    await closeDetail(spectator)
    await spectator.visit('home')
    for (const entry of entries) {
      await wall.id('group-' + entry.group).tap()
      await spectator.id('group-' + entry.group).tap()
      const row = wall.id('detail-' + entry.key)
      const spectatorRow = spectator.id('detail-' + entry.key)
      await row.waitFor()
      await spectatorRow.waitFor()
      assert.equal(await spectatorRow.getByTestId('entry-action').count(), 0)
      const before = wall.observed.messages('sent', 'command').length
      await wall.id('detail').evaluate(async node => { await Promise.allSettled(node.getAnimations().map(a => a.finished)) })
      await row.getByTestId('entry-action').scrollIntoViewIfNeeded()
      const opener = await row.getByTestId('entry-action').boundingBox()
      await row.getByTestId('entry-action').tap()
      await row.getByTestId('entry-confirm').waitFor()
      assert.equal(await row.locator('[aria-busy="true"]').count(), 0, 'arming is not movement')
      if (entry.group === 'garage') {
        await row.getByRole('status').filter({ hasText: 'Open Garage door?' }).waitFor()
        await row.getByRole('button', { name: 'Confirm open', exact: true }).waitFor()
        assert.equal(await row.getByTestId('entry-action').count(), 0)
      }
      assert.equal(wall.observed.messages('sent', 'command').length, before, 'first entry press only asks for confirmation')
      assert.equal((await send('controls stats')).controlCalls.length, calls)
      const cancel = await row.getByTestId('entry-cancel').boundingBox()
      const confirm = await row.getByTestId('entry-confirm').boundingBox()
      const x = opener.x + opener.width / 2
      const y = opener.y + opener.height / 2
      assert.ok(x >= cancel.x && x <= cancel.x + cancel.width && y >= cancel.y && y <= cancel.y + cancel.height,
        'a repeat tap must land on Cancel')
      // A lock's Confirm stands beside the key that was pressed, a garage door's above the row.
      assert.ok(opener.x + opener.width <= confirm.x || opener.x >= confirm.x + confirm.width || confirm.y + confirm.height <= opener.y,
        'Confirm must not overlap any part of the opener')
      await wall.page.touchscreen.tap(x, y)
      await row.getByTestId('entry-action').waitFor()
      assert.equal(wall.observed.messages('sent', 'command').length, before, 'cancel must not send a command')
      assert.equal((await send('controls stats')).controlCalls.length, calls)
      await row.getByTestId('entry-action').tap()
      await row.getByTestId('entry-confirm').waitFor()
      if (entry.group === 'garage') await delay(450) // its Confirm takes no tap at first
      await perform(entry.key + '.' + entry.action, {}, {
        domain: entry.domain, service: entry.service, target: { entity_id: entry.entity },
      }, () => row.getByTestId('entry-confirm').tap(), async state => {
        assert.notEqual(state.controlReadings[entry.entity].s, entry.state)
        const pending = row.locator(`button[data-op="${entry.action}"][aria-busy="true"]:disabled`)
        await pending.waitFor()
        assert.equal(await wall.id('detail').locator('button[aria-busy="true"]').count(), 1, 'only the requested operation pulses')
        assert.equal(await pending.evaluate(button => getComputedStyle(button).animationDuration), '1s')
        await wall.page.emulateMedia({ reducedMotion: 'reduce' })
        assert.equal(await pending.evaluate(button => getComputedStyle(button).animationName), 'none')
        await wall.page.emulateMedia({ reducedMotion: 'no-preference' })
      }, async () => {
        await wall.page.locator(`[data-testid="detail-${entry.key}"][data-status="${entry.state}"]`).waitFor()
        await row.locator('button[aria-busy="true"]').waitFor({ state: 'detached' })
      })
      await closeDetail(wall)
      await closeDetail(spectator)
    }
    assert.equal((await send('controls stats')).controlCalls.length, 18)
    wall.observed.audit()
    spectator.observed.audit()
  })
  console.log('LAN controls: privileged + spectator, exact light/shade/thermostat/fan/media calls, 720p/1080p fan level confirmation, other-room denial, lock/garage confirmation and cancellation.')
}

/**
 * The door and lock keys, on a clock that is moved on: on the garage card, or in the room and on the lock.
 * `door all` runs every pattern at every pace.
 */
const keys = card => async (browser, { origin, controls: { wallAgent, garage, entries } }, send) => {
  const wall = await display(browser, origin, wallAgent, false, true)
  try {
    const lock = entries.find(entry => entry.group === 'locks')
    if (!card) {
      await linksLost(wall, garage, lock, send)
      await lockRetry(wall, lock, send)
    }
    const taps = await garageStop(wall, garage, lock, send, { card, all: process.argv[3] === 'all' })
    assert.deepEqual(wall.observed.diagnostics().errors, [])
    console.log(`Door keys ${card ? 'on the garage card' : 'in the room, and the lock\'s'}: one Stop per confirmation on a door that reports every 0.5 s, at both sizes; every other question closes as before; ${taps} hammered taps through an arrival start nothing.`)
  } catch (error) {
    const page = await bounded(wall.page.evaluate(() => ({
      time: Math.round(performance.now()), touches: window.__touches,
      rows: [...document.querySelectorAll('.entry-ask, .entry-buttons')].map(row => row.innerText.replace(/\s+/g, ' ')),
      off: [...document.querySelectorAll('.entry-ask button, .entry-buttons button')]
        .filter(key => key.disabled || key.getAttribute('aria-disabled') === 'true').map(key => key.innerText.trim()),
    })), 'the keys at the failure', 1200).catch(String)
    console.error('Door keys at the failure:', JSON.stringify({ page, ...wall.observed.diagnostics() }).slice(0, 12_000))
    throw error
  } finally { await wall.context.close() }
}

/**
 * The way to the gateway stands still right after Confirm on the garage card. The command then lies on that way and
 * arrives late. How old it is, each end reads on its own clock, so this scene waits in real time.
 * `stall 8,11,14` runs it for as many seconds, one after the other.
 */
async function stalled(browser, { origin, controls: { wallAgent, garage } }, send, proc) {
  const wall = await display(browser, origin, wallAgent), told = []
  const sheet = wall.id('detail-' + garage.key), key = op => sheet.locator(`button[data-op="${op}"]:enabled`)
  const lost = sheet.getByRole('status').filter({ hasText: 'Close · Connection lost' })
  const commands = () => wall.observed.messages('sent', 'command').length
  const calls = async () => (await send('controls stats')).controlCalls
  try {
    await wall.id('group-garage').tap()
    for (const seconds of (process.argv[2] === 'stall' && process.argv[3] || '11').split(',').map(Number)) {
      await send('controls door open 100')
      await key('close_door').waitFor()
      await delay(1600) // the keys take no press for a moment after a report has changed them
      const { epoch } = wall.observed.current(), [asked, reached] = [commands(), await calls()]
      await key('close_door').tap()
      await sheet.getByTestId('entry-confirm').waitFor()
      await delay(600)
      let moved
      proc.kill('SIGSTOP')
      try {
        await sheet.getByTestId('entry-confirm').tap()
        await delay(seconds * 1000)
        assert.equal(commands(), asked + 1, 'the command has left the display')
        moved = send('controls door opening 70') // what the door does by the time the gateway goes on
      } finally { proc.kill('SIGCONT') }
      await moved
      await key('stop_door').waitFor()
      const from = performance.now()
      for (; await lost.count(); await delay(100)) {
        told[seconds] = Math.round(performance.now() - from)
        assert.ok(await sheet.getByText('Opening', { exact: true }).isVisible(), 'the fresh state stands beside the words')
        assert.ok(told[seconds] < 8000, 'the words go again')
      }
      assert.ok(told[seconds] >= 4000, `after ${seconds} s the words stood for ${told[seconds]} ms on the new link`)
      assert.ok(wall.observed.current().epoch > epoch)
      assert.deepEqual([commands(), await calls()], [asked + 1, reached], 'nothing reaches the door, and nothing is sent again')
    }
    assert.deepEqual(wall.observed.diagnostics().errors, [])
    console.log('Stalled right after Confirm: the garage sheet stays, nothing reaches the door, and "Connection lost" stands beside its fresh state for '
      + Object.entries(told).map(([seconds, ms]) => `${ms} ms after ${seconds} s`).join(', ') + '.')
  } catch (error) {
    console.error('Stalled:', JSON.stringify({ told, text: await sheet.innerText({ timeout: 500 }).catch(String), ...wall.observed.diagnostics() }).slice(0, 8000))
    throw error
  } finally { await wall.context.close() }
}

/** Everything that shows a door or a lock: the two sheets on Home, a room, and the sheet of its door. */
async function linksLost(wall, garage, lock, send) {
  const door = { from: 'Closed', to: 'Open', move: () => send('controls door open 100'), back: () => send('controls door closed 0') }
  const sheet = wall.id('detail'), room = wall.id('panel-room')
  const settled = () => sheet.evaluate(node => Promise.allSettled(node.getAnimations().map(each => each.finished)))
  await wall.id('group-locks').tap()
  await wall.id('access-detail').waitFor()
  await settled()
  const shown = await telling(sheet)
  assert.ok(shown.includes('ok'), 'a locked door is told by its color while the link is there, not by ' + shown)
  await linkLost(wall, sheet, {
    name: 'the locks', from: 'Locked', to: 'Unlocked', move: () => send('controls lock unlocked'), back: () => send('controls lock locked'),
  }, send)
  await closeDetail(wall)
  await wall.id('group-garage').tap()
  await settled()
  await linkLost(wall, sheet, { name: 'the garage', ...door }, send)
  await closeDetail(wall)
  await wall.visit(garage.room)
  await linkLost(wall, room, { name: 'a room with a door', ...door }, send)
  await wall.id('entry-' + garage.roomKey).tap()
  await settled()
  // This synthetic room has no order of its own, so a device without grants gets a plain card.
  await linkLost(wall, sheet, { name: 'the door of a room', ...door, moves: true }, send)
  await closeDetail(wall)
  await wall.visit('home')
  console.log('Lost link: a door or a lock that moves meanwhile is "Last known" from the cut to the first new reading, in the sheets of the locks, the garage and one door, and in its room.')
}

/** The kitchen display sounds a ring from the start, at whatever address its tracker names. */
async function cards(browser, { origin, controls: { wallAgent, spectatorAgent, media } }, send) {
  const wall = await display(browser, origin, wallAgent)
  const spectator = await display(browser, origin, spectatorAgent)
  await speakerRoom(wall, spectator, media, send)
  for (const each of [wall, spectator]) await each.visit('home')
  await chime(wall, spectator, send)
  for (const { observed } of [wall, spectator]) assert.deepEqual(observed.diagnostics().errors, [])
}

/** What AI makes for the Board, on a clock that is moved on. */
const wishes = scene => async (browser, { origin, controls: { wallAgent, garage } }, send) => {
  const wall = await display(browser, origin, wallAgent, false, true)
  const reports = () => wall.observed.messages('received', 'diff').length
  /** The panel gives up a link that is silent for eight seconds, so the door reports before and after each step. */
  const report = async () => {
    const seen = reports(), { controlReadings: { [garage.entity]: { s, a } } } = await send('controls stats')
    await send(`controls door ${s} ${a.current_position ^ 1}`)
    for (const end = performance.now() + 5000; reports() === seen && performance.now() < end;) await delay(5)
    await wall.page.evaluate(() => {})
  }
  const pass = async ms => {
    await report()
    for (let left = ms; left > 0; left -= 4000) {
      await wall.page.clock.runFor(Math.min(left, 4000))
      await report()
    }
  }
  await scene(wall, pass, send)
  assert.deepEqual(wall.observed.diagnostics().errors, [])
}

/** Two quick taps where a long list opens or closes and in the forms of Home, and many on one arrow, at one size of display. */
const taps = (size, where) => async (browser, { origin, controls }, send) => {
  const wall = await display(browser, origin, controls.wallAgent)
  await wall.page.setViewportSize(size)
  if (where === 'room') await arrowsStand(wall, send), await tapsInRoom(wall, controls.media, send)
  else if (where === 'dock') await tapsOnDock(wall), await tapsOnClose(wall), await tapsAgain(wall, controls, send)
  else await tapsOnHome(wall), await tapsInForms(wall, send, controls.photoForm), await tapsOnFilm(wall), await tapsOnRings(wall, send), await tapsOnRepairs(wall, send)
  assert.deepEqual(wall.observed.diagnostics().errors, [])
}

/** Runs one part against a server and a browser of its own. */
async function serve(part, env = {}) {
  const proc = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/browser_server.py'], {
    env: {
      PATH: process.env.PATH, HOME: process.env.HOME,
      PYTHONPATH: '.:panel/gateway', PANEL_ADMISSION: 'lan', PANEL_TEST_CONTROLS: '1', PANEL_ROOM_DETAILS: '1',
      PANEL_GARAGE_STOP: '1', PANEL_TEST_WEEK: '1', PANEL_TEST_CAMERAS: '1', PANEL_CAMERA_STILLS: '1', ...env,
      ...(process.env.PANEL_TEST_DIST_DIR && { PANEL_TEST_DIST_DIR: process.env.PANEL_TEST_DIST_DIR }),
    },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exited = once(proc, 'exit')
  const lines = createInterface({ input: proc.stdout })[Symbol.asyncIterator]()
  const read = async limit => {
    const { done, value } = await bounded(lines.next(), 'runtime response', limit)
    assert.ok(!done, 'runtime closed')
    return JSON.parse(value)
  }
  const send = command => { proc.stdin.write(command + '\n'); return read() }
  let browser, completed = false
  try {
    const fixture = await read(30_000) // a busy machine takes a while to start Python
    assert.ok(fixture.origin.startsWith('https://127.0.0.1:'))
    browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
    await part(browser, fixture, send, proc)
    completed = true
  } finally {
    await browser?.close()
    if (proc.exitCode === null && proc.signalCode === null) proc.stdin.end('finish\n')
    try {
      const result = await bounded(exited, 'runtime exit')
      if (completed) assert.deepEqual(result, [0, null])
    } catch (error) {
      if (proc.exitCode === null && proc.signalCode === null) proc.kill()
      if (completed) throw error
    }
  }
}

const beside = (parts, env) => () => Promise.allSettled(parts.map(part => serve(part, env))).then(ended => {
  const failed = ended.filter(part => part.status === 'rejected').map(part => part.reason)
  if (failed.length) throw failed.length > 1 ? new AggregateError(failed, 'more than one part failed') : failed[0]
})

/** What CI runs, one step each. The checks of a part mostly wait, so they run side by side. */
const PARTS = {
  rooms: beside([check, keys(true), keys(false), stalled]),
  home: beside(HALVES.map((_, half) => home(half))),
  // The gateway names a chime, and a speaker in its room, only with the Home card actions, which `rooms` and `home` leave off.
  cards: beside([cards, wishes(makers), wishes(newWords), wishes(unwritten), wishes(secondTaps), wishes(ownDrafts)], { PANEL_CARD_ACTIONS: '1' }),
  taps: beside(['room', 'home', 'dock'].flatMap(where => [[1280, 720], [1920, 1080]].map(([width, height]) => taps({ width, height }, where))), { PANEL_CARD_ACTIONS: '1' }),
}

/** Without a name: all of CI's parts in turn. `door` runs the keys of `rooms` alone, and `stall` its commands that come late. */
async function run() {
  const { [process.argv[2]]: named } = { ...PARTS, door: beside([keys(true), keys(false)]), stall: () => serve(stalled) }
  assert.ok(named || !process.argv[2], 'no part ' + process.argv[2])
  for (const part of named ? [named] : Object.values(PARTS)) await part()
}

run().catch(error => { console.error(error); process.exitCode = 1 })
