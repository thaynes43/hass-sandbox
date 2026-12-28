// Two quick taps on the line of a long list, in a speaker's room and in Home's Music sheet, and on the keys of two forms
// that go away with the first tap. Made-up speakers, sources and settings.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')
const { checkCard, musicRoot } = require('./home-card-controls.cjs')

const SPEAKERS = [...'abcdefghi']
/** The row of a house full of speakers. It is folded, as the gateway sends every long one. */
const group = joined => ({ op: 'key_group', name: 'Group', now: null, fold: true, all: SPEAKERS.map((letter, at) =>
  [letter, 'Living room ' + at, { with: { at, on: !joined.has(at) }, on: joined.has(at) }]) })

/**
 * Two taps on the line `name` of a long list in `sheet`, to open it and to close it. The line stays under the finger, so
 * a quick second tap reaches nothing, and one half a second later the line again. `sent` counts the commands: none.
 */
async function tapsTwice({ page }, sheet, name, sent) {
  const line = sheet.locator('section > [aria-expanded]', { hasText: name })
  const says = open => line.and(page.locator(`[aria-expanded="${open}"]`)).waitFor()
  const bars = () => sheet.locator('input[type="range"]').evaluateAll(all => all.map(bar => Number(bar.value)))
  /** The line, what of its list can be seen, and how much of it there is to see without a scroll in the list. */
  const look = () => line.evaluate(line => {
    const { top, left, width, height } = line.getBoundingClientRect(), list = line.nextElementSibling?.getBoundingClientRect()
    const view = line.closest('.device-sheet, .board').getBoundingClientRect(), card = line.closest('.device-sheet')?.parentElement.getBoundingClientRect()
    // A room's sheet stays between --sheet-edge at its top and at its lower edge.
    const edge = Math.min(36, Math.max(20, innerHeight * 0.03)), out = card && Math.max(edge - card.top, edge - innerHeight + card.bottom)
    return { top, x: left + width * 0.3, y: top + height / 2, out: out > 1 && Math.round(out), list: list && {
      height: list.height, hidden: Math.max(0, view.top - list.top, list.bottom - view.bottom), over: list.top < top + height && list.bottom > top } }
  })
  const cdp = await page.context().newCDPSession(page)
  await page.locator('.sheet-exit').waitFor({ state: 'detached' }) // what has just opened takes no press
  try {
    const scrolls = await line.evaluate(line => !!line.closest('.device-sheet'))
    for (const end of scrolls ? [false, true] : [false]) for (const open of [true, false]) for (const gap of [80, 520]) {
      const why = `two taps ${gap} ms apart that ${open ? 'open' : 'close'} ${name}${end ? ', from the end of the sheet' : ''}`
      // The keyboard always counts, so nothing has to wait for the time after a tap to pass.
      if (await line.getAttribute('aria-expanded') === String(open)) await line.press('Enter')
      await says(!open)
      await line.evaluate((line, end) => {
        const view = line.closest('.device-sheet')
        if (view) view.scrollTop = end ? view.scrollHeight : 0
        line.scrollIntoView({ block: 'nearest' })
      }, end)
      const { top, x, y } = await look()
      const tap = async at => {
        for (const type of ['touchStart', 'touchEnd']) {
          await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }], timestamp: at / 1000 })
        }
      }
      const before = [sent(), await bars()]
      const first = Date.now()
      await tap(first)
      await says(open)
      const after = await look()
      assert.ok(Math.abs(after.top - top) < 1, `${why}: the line went from ${top} to ${after.top}`)
      assert.ok(!after.out, `${why}: the sheet stands ${after.out} px too far out`)
      if (open) assert.ok(after.list.height > 100 && after.list.hidden < 1 && !after.list.over, `${why}: ${JSON.stringify(after.list)}`)
      // A tap has the time at which the finger came, so a busy machine cannot turn a quick one into a slow one, nor the reverse.
      const second = gap < 350 ? first + gap : Date.now() + gap
      await delay(second - Date.now())
      await tap(second)
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
      await says(gap < 350 ? open : !open)
      const last = await look()
      assert.ok(Math.abs(last.top - top) < 1, `${why}: the line went from ${top} to ${last.top}`)
      assert.equal(sent(), before[0], why)
      const now = await bars()
      // A track runs on meanwhile, by a second or so.
      assert.ok(now.every((value, at) => Math.abs(value - before[1][at]) <= 3), `${why}: ${before[1]} became ${now}`)
    }
  } finally {
    await cdp.detach()
  }
}

/** With both long lists open in a room, a swipe reaches every name of both, and one tap closes each where it stands. */
async function bothOpen({ page }, sheet) {
  const lines = ['Group', 'Source'].map(name => sheet.locator('section > [aria-expanded]', { hasText: name }))
  const top = line => line.evaluate(line => line.getBoundingClientRect().top)
  for (const [at, line] of lines.entries()) {
    for (const each of lines) if (await each.getAttribute('aria-expanded') === 'false') await each.press('Enter')
    assert.equal(await sheet.locator('section > [aria-expanded="true"]').count(), 2)
    for (const each of lines) for (const place of ['first', 'last']) {
      const key = each.locator('xpath=following-sibling::div').locator('button')[place]()
      await key.scrollIntoViewIfNeeded()
      assert.equal(await key.evaluate(key => {
        const { left, top, width, height } = key.getBoundingClientRect()
        return key.contains(document.elementFromPoint(left + width / 2, top + height / 2))
      }), true, `the ${place} name of a list can be pressed with both lists open`)
    }
    await line.scrollIntoViewIfNeeded()
    // What the keyboard did just now makes the next tap an early one.
    await delay(400)
    const from = await top(line)
    await line.tap()
    await line.and(page.locator('[aria-expanded="false"]')).waitFor()
    assert.ok(Math.abs(await top(line) - from) < 1, 'it closes where it stands')
    assert.equal(await lines[1 - at].getAttribute('aria-expanded'), 'true', 'the other one stays open')
  }
}

/** After a station comes a song with a title of two lines and a length, so a slide appears above the keys. The browser holds a
 *  scrolled sheet in place then, also right after a list was closed. */
async function longTitle({ page }, sheet, next) {
  const line = sheet.locator('section > [aria-expanded]', { hasText: 'Group' }), view = page.locator('.device-sheet')
  const frames = () => page.evaluate(() => new Promise(done => { requestAnimationFrame(() => requestAnimationFrame(done)) }))
  if (await line.getAttribute('aria-expanded') === 'false') await line.press('Enter')
  await line.evaluate(line => line.scrollIntoView({ block: 'start' }))
  await line.press('Enter')
  await frames()
  const place = () => line.evaluate(line => line.getBoundingClientRect().top), from = await place()
  const height = await view.evaluate(view => view.scrollHeight)
  await next()
  await page.waitForFunction(height => document.querySelector('.device-sheet').scrollHeight > height + 10, height)
  await frames()
  assert.ok(Math.abs(await place() - from) < 1, `a longer title and a slide move the keys below it from ${from} to ${await place()}`)
}

/** A speaker in its room, through the real gateway. Only who plays along is made longer here. */
async function tapsInRoom(wall, media, send) {
  const { page, id } = wall
  const features = 1 << 19 | 1 | 2 | 4 | 8 | 16 | 32 | 2048 | 32768 | 262144
  const report = attributes => send(`controls speaker kitchen playing ${JSON.stringify(attributes)}`)
  await report({
    media_title: 'Test Radio', media_duration: null, group_members: [], is_volume_muted: false, shuffle: false, repeat: 'off',
    supported_features: features,
  })
  await wall.visit('rooms/kitchen-dining')
  const real = page.waitForResponse(answer => answer.ok() && answer.url().endsWith('/assets/card-actions') && answer.request().postDataJSON().body.op === 'read')
  await id('entry-' + media.key).tap()
  const { players: [player], ...others } = await (await real).json()
  const joined = new Set()
  let alone = false
  await page.route('**/assets/card-actions', route => {
    const { body } = route.request().postDataJSON()
    if (body.op !== 'read') {
      assert.equal(body.op, 'key_group')
      joined.add(body.args.at)
      return route.fulfill({ json: { sent: true } })
    }
    return route.fulfill({ json: { ...others, players: [{
      ...player, revision: String(joined.size).repeat(32), keys: [...player.keys.filter(row => row.op !== 'key_group'), ...alone ? [] : [group(joined)]],
    }] } })
  })
  const sheet = id('detail-' + media.key).getByTestId('device-detail')
  const inputs = ['TV', 'Line-in', 'Queue', ...[1, 2, 3, 4, 5, 6].map(at => 'Input ' + at)]
  await report({ source_list: inputs, source: 'TV', volume_level: 0.25 })
  await sheet.locator('section > [aria-expanded="false"]').nth(1).waitFor()
  await page.evaluate(async () => {
    await Promise.allSettled(document.getAnimations().filter(each => each.effect?.getTiming().iterations !== Infinity).map(each => each.finished))
  })
  const sent = () => joined.size + wall.observed.messages('sent', 'command').length
  // The second list is tapped once with the first closed and once with it open: it stands above that one.
  for (const name of ['Group', 'Source', 'Group']) await tapsTwice(wall, sheet, name, sent)
  await bothOpen(wall, sheet)
  assert.equal(sent(), 0)
  // The large display has room for the whole sheet.
  if (page.viewportSize().height === 720) await longTitle(wall, sheet, () => report({
    media_title: 'A title that is long enough for two lines of the sheet on the small display',
    media_position: 3, media_duration: 245,
  }))
  // A speaker that does nothing, and with no other one to join, has a sheet that the large display shows whole. Its last
  // 24 hours stand below the list, so with the list open there is something to scroll to.
  alone = true
  await page.keyboard.press('Escape')
  await sheet.waitFor({ state: 'detached' })
  await send(`controls speaker kitchen idle ${JSON.stringify({ media_title: null, volume_level: null, supported_features: 2048, source_list: [...inputs, ...inputs.map(name => 'Second ' + name)], source: 'TV' })}`)
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await id('entry-' + media.key).tap()
  // It still knows the rows of the last time until it has read them again.
  const lines = sheet.locator('section > [aria-expanded="false"]')
  await lines.filter({ hasText: 'Source' }).waitFor()
  await lines.filter({ hasText: 'Group' }).waitFor({ state: 'detached' })
  await page.evaluate(async () => {
    await Promise.allSettled(document.getAnimations().filter(each => each.effect?.getTiming().iterations !== Infinity).map(each => each.finished))
  })
  await tapsTwice(wall, sheet, 'Source', sent)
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
      { op: 'key_source', name: 'Source', now: 'TV', fold: true, all: ['TV', 'Line-in', 'Queue', ...SPEAKERS].map((name, at) => [name, name, { with: { at, mark: 7 } }]) },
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
    await detail.locator('section > [aria-expanded="false"]').nth(1).waitFor()
    await detail.evaluate(async sheet => { await Promise.allSettled(sheet.getAnimations().map(each => each.finished)) })
    // Both lists open in the same place, one at a time. The other one may be open at the first tap.
    for (const name of ['Group', 'Source', 'Group']) await tapsTwice(wall, detail, name, () => calls().filter(body => body.op !== 'read').length)
  })
}

/** From now on `window.__through` names every press that gets through to anything but `own` and the shield. */
const gets = (page, own) => page.evaluate(own => {
  window.__own = own
  if (!window.__through) for (const type of ['pointerdown', 'click']) document.body.addEventListener(type, ({ target }) => {
    if (!target.closest(window.__own + ', .sheet-exit')) window.__through.push(`${type} on ${target.tagName} ${target.className}`)
  }, true)
  window.__through = []
}, own)

/** A finger on the middle of `key`, which has to count at once. Playwright's own tap would wait until the key can be pressed. */
async function finger(page, key) {
  const { x, y, width, height } = await key.boundingBox()
  await page.touchscreen.tap(x + width / 2, y + height / 2)
}

/**
 * Quick taps on an entry of the dock open its room once. The room comes up above the dock, so all but the first one meet
 * something else: a tile, or the backdrop that closes the room again. The rooms here have few devices, so what counts is
 * that no press gets through to anything but the entry and the shield.
 */
async function tapsOnDock({ page, id, observed }) {
  const cdp = await page.context().newCDPSession(page)
  const dock = id('rail').getByRole('link'), all = await dock.count()
  assert.equal(all, 12)
  const sent = () => observed.messages('sent', 'command').length, before = sent()
  const state = () => page.evaluate(() => ({ hash: location.hash, way: history.length, sheets: document.querySelectorAll('[role="dialog"]').length }))
  for (let at = 0; at < all; at++) {
    await gets(page, '[data-testid="rail"]') // from here on, without the finger that closed the room before
    // Soon after the first tap the entry still lies there, a little later the room does. A child taps on.
    const [taps, gap] = [[2, 120], [2, 300], [4, 300], [6, 150]][at % 4], why = `${taps} taps ${gap} ms apart on `
    const link = dock.nth(at), href = await link.getAttribute('href'), { way } = await state()
    const { x, y } = await link.evaluate(link => {
      const { left, top, width, height } = link.getBoundingClientRect()
      return { x: left + width / 2, y: top + height / 2 }
    })
    const first = Date.now()
    for (let n = 0; n < taps; n++) {
      await delay(Math.max(0, first + n * gap - Date.now()))
      for (const type of ['touchStart', 'touchEnd']) {
        await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }], timestamp: (first + n * gap) / 1000 })
      }
    }
    await page.locator(`[data-testid="panel-room"][data-room="${href.split('/').pop()}"]`).waitFor()
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    assert.deepEqual(await page.evaluate(() => window.__through), [], why + href)
    // The room is a dialog itself.
    assert.deepEqual([await state(), sent()], [{ hash: href, way: way + 1, sheets: 1 }, before], why + href)
    // The room takes a tap as soon as nothing lies over it any more.
    await finger(page, id('panel-room').getByTestId('back'))
    await id('panel-room').waitFor({ state: 'detached' })
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  }
  await cdp.detach()
}

/**
 * "Close" twice or more: the sheet takes 280 ms to leave, and no tap after the first reaches anything of Home, before that and after. The
 * next tap somewhere else counts at once: it opens the sheet of the next case.
 */
async function tapsOnClose({ page, id }) {
  const cdp = await page.context().newCDPSession(page)
  const weather = [id('group-weather'), id('detail')], room = [id('nav-primary'), id('panel-room')]
  // With reduced motion the sheet is gone at once.
  for (const [[open, sheet], gap, taps, reducedMotion] of [
    [weather, 280, 2], [weather, 400, 2], [room, 320, 2], [room, 520, 2], [weather, 300, 4], [room, 300, 6], [weather, 120, 2, 'reduce'], [weather, 150, 4, 'reduce'],
  ]) {
    await page.emulateMedia({ reducedMotion: reducedMotion ?? null })
    await gets(page, 'body')
    await finger(page, open)
    await sheet.evaluate(sheet => Promise.allSettled(sheet.getAnimations().map(each => each.finished)))
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    const { x, y, width, height } = await sheet.getByTestId('back').boundingBox()
    await gets(page, '[data-testid="back"]')
    const first = Date.now()
    for (let n = 0; n < taps; n++) {
      await delay(first + n * gap - Date.now())
      for (const type of ['touchStart', 'touchEnd']) {
        await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x: x + width / 2, y: y + height / 2 }], timestamp: (first + n * gap) / 1000 })
      }
    }
    await sheet.waitFor({ state: 'detached' })
    await delay(100)
    assert.deepEqual(await page.evaluate(() => [window.__through, document.querySelectorAll('[role="dialog"]').length]), [[], 0], `Close, ${taps} taps ${gap} ms apart`)
  }
  await page.emulateMedia({ reducedMotion: null })
  await cdp.detach()
}

/**
 * Quick taps on `key`, `gap` ms apart, `across` and `down` from its corner. Each one after the first has the time at which a
 * finger comes, however busy the machine is, also when it waits for `between`: that gets the place.
 */
async function quick({ page }, key, { taps = 2, gap = 120, across = 0.5, down = 0.5, between = () => {} } = {}) {
  // Before and after it a tap at the same place counts again, and what moved stands still.
  const settled = () => delay(400)
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  await key.evaluate(key => key.scrollIntoView({ block: 'nearest' }))
  await settled()
  const { x, y, width, height } = await key.boundingBox()
  const cdp = await page.context().newCDPSession(page)
  try {
    const first = Date.now()
    for (let at = first; at < first + taps * gap; at += gap) {
      await delay(at - Date.now())
      for (const type of ['touchStart', 'touchEnd']) {
        await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x: x + width * across, y: y + height * down }], timestamp: at / 1000 })
      }
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
      if (at === first) await between([x + width * across, y + height * down])
    }
    await settled()
  } finally {
    await cdp.detach()
  }
}
const twice = (wall, key, options) => quick(wall, key, { ...options, taps: 2 })
/** How a child taps: this often, one every so many ms. press-shield.test.ts has more of them. */
const BURSTS = [{ taps: 3, gap: 300 }, { taps: 4, gap: 150 }, { taps: 6, gap: 300 }]

/** Photo settings: a key that is gone after the first tap leaves its place to one that does something else. */
async function tapsInPhotos(wall, form) {
  const { id, page } = wall
  const people = ['Ada', 'Ben', 'Cleo', 'Dora', 'Emil'], posts = []
  const settings = {
    revision: 'a'.repeat(64), status: 'idle', active: 0, empty: [], viewer: { paused: false, interval: 30, resume: 600 }, form, people, albums: [],
    fetched: { at: '2026-11-03T17:15:20Z', text: '12 photos' },
    config: {
      filters: ['Beach', 'Lake', 'Snow'].map(name => ({ name, selection: 'all_photos' })), num_photos: 10, update_interval_minutes: 60,
      download_quality: 'original', location_aliases: {}, favorite_people: people, people_cutoff: 5, show_favorite_people_only: false,
    },
  }
  const pattern = '**/assets/photo-settings'
  await page.route(pattern, route => {
    if (route.request().method() === 'POST') posts.push(route.request().postDataJSON().op)
    return route.fulfill({ json: settings })
  })
  await id('group-photos').getByTitle('Photo settings').tap()
  const editor = id('photo-settings'), key = name => editor.getByRole('button', { name, exact: true })
  const unsaved = async (is, why) => assert.equal(await editor.and(page.locator('[data-unsaved]')).count(), is ? 1 : 0, why)
  await id('photo-edit-0').waitFor()
  await twice(wall, id('photo-edit-0'))
  await key('Pause filter').waitFor()
  await unsaved(false, 'a filter that opens takes no second tap')
  await key('Pause filter').tap()
  // "Revert" and "Save changes" come up where "Cancel" was.
  for (const burst of [{}, ...BURSTS]) {
    await key('Remove').tap()
    await quick(wall, key('Cancel'), burst)
    await key('Remove').waitFor()
    await unsaved(true, `Cancel keeps the change made before: ${JSON.stringify(burst)}`)
    assert.equal(await key('Resume filter').count(), 1)
    assert.deepEqual(posts, [], 'and does not save it')
  }
  await key('Preferences').tap()
  await twice(wall, key('Remove Ada from favorites'))
  const left = await editor.getByRole('button', { name: / from favorites$/ }).evaluateAll(all => all.map(each => each.getAttribute('aria-label').split(' ')[1]))
  assert.deepEqual(left, people.slice(1), 'only the person who was tapped is removed')
  await twice(wall, key('Revert'))
  await id('photo-edit-2').waitFor()
  await unsaved(false, 'Revert twice changes nothing else')
  // The name of a room comes up where "Discard" closed the sheet.
  await id('photo-edit-0').tap()
  await delay(400) // the keys of the filter came up under this tap
  await twice(wall, key('Move down'))
  assert.equal(await key('Move down').isDisabled(), true, 'Move down twice moves the first of three to the end, also with the first change of all')
  await key('Pause filter').tap()
  await page.locator('#detail-back').tap()
  await twice(wall, key('Discard'))
  await id('detail').waitFor({ state: 'detached' })
  assert.equal(await id('panel-room').count(), 0, 'Discard twice opens no room')
  assert.deepEqual(posts, [])
  await page.unroute(pattern)
}

/** The settings of an automation on the Board. */
async function tapsOnBoard(wall) {
  const rev = 'a'.repeat(24), sent = []
  await checkCard(wall, 'board', 'board', ({ op }) => (op === 'read' || sent.push(op), {
    board: { rev, source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false }, library: null, creators: ['Guest'], ai: { off: 'Synthetic: no AI here.' }, grants: ['schedule'],
    autos: ['Weather', 'Art library', 'Rotation', 'Lunch', 'Quotes', 'Birthdays'].map(name => ({
      auto: name.toLowerCase().replace(' ', '-'), name, about: 'Made-up words.', show: 'Show 30 s', off: 'Turn off and remove?', frame: 'TEST'.padEnd(132), rev, on: sent.length % 2 === 0, next: 0,
      settings: { time_list: ['07:30', '12:00', '18:45'], ttl_minutes: 15 },
      fields: [{ key: 'time_list', label: 'Show at' }, { key: 'ttl_minutes', label: 'Time on the board', min: 1, max: 1440, unit: 'min' }],
    })),
  }), async () => {
    const autos = wall.id('board-automations'), times = autos.locator('input[type="time"]')
    const key = name => autos.getByRole('button', { name, exact: true })
    await wall.id('board-tabs').getByRole('button', { name: 'Automations', exact: true }).tap()
    await autos.waitFor()
    // A key that asks first. Only a tap after a pause is an answer.
    for (const burst of BURSTS) {
      const before = sent.length
      await quick(wall, key('Turn off Weather'), burst)
      assert.equal(sent.length, before, `Turn off does not answer its own question: ${JSON.stringify(burst)}`)
      await key('Turn off and remove?').tap()
      await key('Turn on Weather').tap()
      await key('Turn off Weather').and(wall.page.locator(':enabled')).waitFor()
      assert.deepEqual(sent.slice(before), ['toggle', 'toggle'], 'a slow tap answers it')
    }
    sent.length = 0
    // On the small display its own keys, in the last row, come up under the upper edge of its "Discard changes".
    for (const name of ['Weather', 'Quotes']) {
      const before = await autos.getByRole('button').allInnerTexts()
      await twice(wall, key(name + ' settings'))
      assert.equal(await times.count(), 3, 'settings that open take no second tap')
      await twice(wall, key('Remove time 1'))
      assert.deepEqual(await times.evaluateAll(all => all.map(each => each.value)), ['12:00', '18:45'], 'only the time that was tapped is removed')
      await twice(wall, key('Discard changes'), { down: 0.15 })
      assert.deepEqual(await autos.getByRole('button').allInnerTexts(), before, 'Discard changes twice asks for nothing else')
    }
    assert.deepEqual(sent, [], 'nothing else is sent')
  })
}

/**
 * A row that goes with the tap on its own key makes room for the next one, whose key does the same to that row. The house
 * answers at once here: this waits until `left` rows are there, and the next one lies at the place of the first tap.
 */
const nextRow = ({ page }, keys, left) => async place => {
  await keys.nth(left).waitFor({ state: 'detached' })
  await keys.first().and(page.locator(':enabled')).waitFor()
  assert.ok(await keys.evaluateAll((keys, [x, y]) => keys.some(key => key.contains(document.elementFromPoint(x, y))), place), 'the next row comes under the finger')
}

/** Three timers ring on Home. None has a name, so only their numbers tell them apart. */
async function tapsOnRings(wall, send) {
  const { id, page } = wall
  const stopped = []
  const slots = () => [1, 2, 3].map(slot => stopped.includes(slot) ? { slot, state: 'idle', episode: null, actions: [] }
    : { slot, state: 'ringing', episode: String(slot).repeat(32), actions: ['stop'] })
  const pattern = '**/assets/card-actions', answer = async route => {
    const { name, body } = route.request().postDataJSON()
    if (body.op === 'stop') {
      stopped.push(body.slot)
      await send('week silence ' + body.slot)
    }
    return route.fulfill({ json: name === 'timer' ? { confirmed: true, slots: slots() } : { players: [] } })
  }
  await page.route(pattern, answer)
  for (const slot of [1, 2, 3]) {
    await send('week unnamed ' + slot)
    await send('week ring ' + slot)
  }
  const stops = id('group-timers').locator('[data-op="stop"]')
  await stops.nth(2).waitFor()
  // Nobody silences the next timer without having seen it: that takes a tap after a pause.
  for (const [left, burst] of [[2, { taps: 6, gap: 300 }], [1, { taps: 4, gap: 150 }]]) {
    await quick(wall, stops.first(), { ...burst, between: nextRow(wall, stops, left) })
    assert.deepEqual([stopped, await stops.count()], [[1, 2, 3].slice(0, 3 - left), left], `Stop stops one of three timers without a name: ${JSON.stringify(burst)}`)
  }
  await page.unroute(pattern, answer)
  await send('week silence 3')
}

/** Two checks wait for their repair, and each row has a "Cancel". */
async function tapsOnRepairs(wall, send) {
  const { id } = wall, cancelled = []
  await send('week beat') // without a pulse no check says anything
  await send('week repair_due printer spa')
  await checkCard(wall, 'health', 'health', async body => {
    if (body.op === 'read') return { actions: [], repairs: { Printer: 'power-cycle the printer', Spa: 'power-cycle the tub' } }
    cancelled.push(body)
    await send('week repair_off ' + body.checker.toLowerCase())
    return { confirmed: true }
  }, async () => {
    const keys = id('health-cancel')
    await keys.nth(1).waitFor()
    await twice(wall, keys.first(), { between: nextRow(wall, keys, 1) })
    assert.deepEqual([cancelled.map(({ op }) => op), await keys.count()], [['cancel'], 1], 'Cancel twice cancels one of two repairs')
  })
}

/** The question about a film comes up where its "Dismiss" was. Under the end of that key lies the one that answers with yes. */
async function tapsOnFilm(wall) {
  const { id } = wall
  const film = { key: 'e'.repeat(24), category: 'in_theaters', title: 'Paper Birds', year: '2026', liked: false }
  await checkCard(wall, 'movie', 'movies', ({ op }) => op === 'detail' ? { key: film.key, facts: {}, showtimes: { note: '', days: [] } }
    : { titles: op === 'dismiss' ? [] : [film], hidden: [], updated: null, actions: ['detail', 'like', 'dismiss'] }, async calls => {
    await id('movie-shelf-in_theaters').getByText(film.title, { exact: true }).tap()
    const yes = id('movie-dismiss-yes')
    await twice(wall, id('movie-dismiss'), { across: 0.995, between: () => yes.waitFor() })
    assert.deepEqual([calls().map(({ op }) => op).filter(op => op === 'dismiss'), await yes.count()], [[], 1], 'Dismiss twice only asks')
    await id('movie-keep').tap()
    await id('movie-back').tap()
  })
}

async function tapsInForms(wall, send, photoForm) {
  await send('week new_album') // the card of photos comes with an album
  await tapsInPhotos(wall, photoForm)
  await tapsOnBoard(wall)
}

/**
 * Keys that somebody presses quickly on purpose get both of two quick taps. A key that means something else after the first
 * one gets one, and does not look pressed for the second. `key` and `room` are a lamp and its room, `shade` a shade there,
 * all on the real gateway.
 */
async function tapsAgain(wall, { key: lamp, room, shade }, send) {
  const { id, observed, page } = wall
  await send('week pause') // a timer that stands
  await send('week new_album')
  const slots = [{ slot: 1, state: 'paused', episode: 'c'.repeat(32), actions: ['add', 'cancel'] }, ...[2, 3].map(slot => ({ slot, state: 'idle', episode: null, actions: [] }))]
  const speaker = {
    home: Object.keys(observed.current().model).find(key => observed.current().model[key].group === 'music'), id: 'item_' + 'a'.repeat(24), revision: '1'.repeat(32),
    label: 'Speaker', state: 'playing', title: 'Paper Sails', artist: 'Test Artist', percent: 40, muted: false, actions: ['previous', 'pause', 'next', 'volume', 'mute'],
  }
  const answers = {
    timer: () => ({ confirmed: true, slots }), music: ({ op }) => op === 'read' ? { launcher: musicRoot, players: [speaker] } : { sent: true },
    notice: () => ({ paused: true, notice: { text: 'Recycling day', token: 'd'.repeat(32), dismissible: true } }),
  }
  let cancelled = 0
  await page.route('**/assets/card-actions', route => {
    const { name, body } = route.request().postDataJSON()
    if (body.op === 'cancel') cancelled++
    return route.fulfill({ json: answers[name](body) })
  })
  await page.route('**/assets/photo-settings', route => route.fulfill({ json: {} }))
  await page.evaluate(() => {
    window.__reached = []
    document.addEventListener('click', ({ target }) => { const key = target.closest('button'); if (key) window.__reached.push(key.ariaLabel || key.textContent.trim()) }, true)
  })
  /** How many of the quick taps reach the key. */
  const reach = async (key, count, burst = {}) => {
    await key.and(page.locator(':enabled')).waitFor()
    await page.evaluate(() => { window.__reached = [] })
    await quick(wall, key, burst)
    const reached = await page.evaluate(() => window.__reached)
    assert.equal(reached.length, count, `quick taps ${JSON.stringify(burst)} reach ${JSON.stringify(reached)}`)
  }
  const button = (scope, name) => scope.getByRole('button', { name, exact: true })
  const closed = async () => {
    await page.keyboard.press('Escape')
    await id('detail').waitFor({ state: 'detached' })
  }
  const [music, notices, timers, photos] = ['music', 'notifications', 'timers', 'photos'].map(group => id('group-' + group))
  for (const [card, ...names] of [
    [music, 'Previous track, Speaker', 'Next track, Speaker', 'Mute Speaker', 'Pause Speaker'], [notices, 'Previous', 'Next'],
    [timers, 'Add 1 minute to Bread'], [photos, 'Previous', 'Next'],
  ]) for (const name of names) await reach(button(card, name), 2)
  // Its name stays the same, so it takes care of that itself: a double tap does not answer its own question.
  const cancel = button(timers, 'Cancel Bread')
  for (const [at, burst] of BURSTS.entries()) {
    await reach(cancel, 1, burst)
    assert.equal(cancelled, at)
    await reach(cancel, 1, { taps: 1 }) // after a pause, and that is the answer
    assert.equal(cancelled, at + 1)
  }
  // All of them count on a key that is made for it.
  for (const burst of BURSTS.slice(1)) await reach(button(music, 'Next track, Speaker'), burst.taps, burst)

  await id('timer-details').tap()
  await reach(id('timer1-add'), 2)
  await reach(id('timer1-cancel'), 1) // "Tap again to cancel"
  await closed()

  await wall.visit(room)
  const power = id('entry-' + lamp + '-power'), sent = () => observed.messages('sent', 'command').length
  await power.and(page.locator('[aria-label^="Turn on"]:enabled')).waitFor()
  await observed.pace()
  const before = sent(), { x, y, width, height } = await power.boundingBox()
  const cdp = await page.context().newCDPSession(page)
  // Near its left end, which no sheet of the room covers.
  const tap = async at => {
    for (const type of ['touchStart', 'touchEnd']) {
      await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x: x + width * 0.3, y: y + height / 2 }], timestamp: at / 1000 })
    }
  }

  // A tap beside a device's sheet closes it, and then the lamp's key lies under the finger. The room stays open meanwhile.
  await id('entry-' + shade.key).tap()
  const sheet = id('detail')
  await sheet.evaluate(sheet => Promise.allSettled(sheet.getAnimations().map(each => each.finished)))
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  assert.ok((await sheet.boundingBox()).x > x + width * 0.3 + 10, 'the tap goes beside the sheet')
  await delay(400) // the place of the tap that opened it counts again
  const closing = Date.now()
  await tap(closing)
  await sheet.waitFor({ state: 'detached' })
  await delay(closing + 320 - Date.now())
  await tap(closing + 320)
  await delay(400)
  assert.deepEqual([sent(), await id('panel-room').count(), await sheet.count()], [before, 1, 0], 'two taps beside a sheet close it and switch no lamp')

  // A child taps the lamp twice, and it stays on. The house answers between the two taps.
  const first = Date.now()
  const lit = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(document.querySelectorAll('button:active, [data-pressed]').length)))))
  await tap(first)
  await send('controls wait 1')
  await send('controls confirm')
  await power.and(page.locator('[aria-label^="Turn off"]:enabled')).waitFor()
  await page.waitForFunction(() => !document.querySelector('button:active'))
  await delay(first + 300 - Date.now()) // not before its time
  await tap(first + 300)
  assert.equal(await lit(), 0, 'a tap that does not count makes no key look pressed')
  await delay(400)
  assert.equal(sent(), before + 1, 'a double tap switches a lamp once')
  await tap(Date.now())
  await send('controls wait 2')
  await send('controls confirm')
  await power.and(page.locator('[aria-label^="Turn on"]:enabled')).waitFor()
  // The house may have the command before this count does. What the key says now comes after both.
  assert.equal(sent(), before + 2, 'the next tap counts')
  await cdp.detach()
}

module.exports = { tapsAgain, tapsInForms, tapsInRoom, tapsOnClose, tapsOnDock, tapsOnFilm, tapsOnHome, tapsOnRepairs, tapsOnRings }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected-controls.cjs taps')
