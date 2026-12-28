// Exercise the built Home sheets against synthetic replies. The same-origin
// session, snapshot, projected readings and touch gestures are real.
const assert = require('node:assert/strict')
const { legible } = require('./legible.cjs')
const { calendarPage, hours } = require('./calendar-page.cjs')
const countdownForm = require('../../client/tests/countdown/form.json')

const endpoint = '**/assets/card-actions'
const musicRoot = 'https://music.test/'
const read = { op: 'read' }
const button = (scope, name) => scope.getByRole('button', { name, exact: true })

async function back(display) {
  await display.id('detail').getByTestId('back').tap()
  await display.id('detail').waitFor({ state: 'detached' })
  await display.page.locator('.sheet-exit').waitFor({ state: 'detached' })
}

// A short, quick swipe down on the open sheet: on the free space at its edge, or from its handle.
// It says how fast the finger is, so a busy machine cannot make it rest.
async function flick({ id, page }, handle = false) {
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  const sheet = id('detail')
  const box = await (handle ? sheet.locator(':scope > [data-sheet-handle]') : sheet).boundingBox()
  const x = box.x + (handle ? box.width / 2 : 32)
  const y = box.y + (handle ? box.height / 2 : 9)
  const start = Date.now() - 48
  const cdp = await page.context().newCDPSession(page)
  try {
    for (const [type, down, ms] of [['touchStart', 0, 0], ['touchMove', 20, 16], ['touchMove', 40, 32], ['touchEnd', 0, 48]]) {
      await cdp.send('Input.dispatchTouchEvent', {
        type, touchPoints: type === 'touchEnd' ? [] : [{ x, y: y + down }], timestamp: (start + ms) / 1000,
      })
    }
  } finally {
    await cdp.detach()
  }
}
/** A swipe straight up that begins on `target`, at `part` of its width. It stands still for a moment before it lifts: a sheet that glides on takes the next touch only to stop. */
async function swipeUp({ page }, target, part) {
  const box = await target.boundingBox()
  const cdp = await page.context().newCDPSession(page)
  try {
    for (const up of [0, 15, 30, 45, 60, 75, 90, 105, 120, ...Array(8).fill(120)]) {
      await cdp.send('Input.dispatchTouchEvent', {
        type: up ? 'touchMove' : 'touchStart', touchPoints: [{ x: box.x + box.width * part, y: box.y + box.height / 2 - up }],
      })
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)))
    }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  } finally {
    await cdp.detach()
  }
}

async function flickCloses(display, handle) {
  await flick(display, handle)
  await display.id('detail').waitFor({ state: 'detached' })
  await display.page.locator('.sheet-exit').waitFor({ state: 'detached' })
}
async function flickKeeps(display, field, value, why) {
  await flick(display)
  await display.page.waitForTimeout(500)
  assert.equal(await field.inputValue(), value, why)
}

/**
 * A tap of its own. Sooner after the last one and at its place it would be the second of a double tap, and the panel drops
 * that where another key has come up. A finger may tap again at once. Playwright holds back the end of such a tap and waits.
 */
async function single(key) {
  await key.page().waitForFunction(() => performance.now() > window.__tapped + 350)
  await key.tap()
}

/** What the Board can suggest. It asks for it beside its readings, and it is the same for every home. */
const PIXEL = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=='
const SUGGESTED = { pictures: [['Synthetic drawing', 'b'.repeat(3).padEnd(132), PIXEL]], words: [['Synthetic words', 'READY WORDS', '', 'M4 4h9v9z']],
  ideas: { picture: [['A duck', 'M4 4h9v9z']], message: [['A joke', 'M4 4h9v9z']] } }

// Keep the command assertions outside the route callback so failures surface
// directly in the browser runner, even if the UI handles a failed fetch.
async function checkCard(wall, name, group, reply, exercise) {
  const { id, page, observed } = wall
  const epoch = String(observed.current().epoch)
  const calls = []
  const beside = []
  const intercept = async route => {
    const request = route.request()
    const payload = request.postDataJSON()
    // The speaker card on Home reads its controls again each time it is uncovered.
    if (payload.name !== name) {
      beside.push(payload)
      return route.fulfill({ json: { players: [] } })
    }
    if (payload.body.op === 'ideas') return wall.withholds-- > 0 ? route.fulfill({ status: 429, body: '' }) : route.fulfill({ json: wall.suggests ?? SUGGESTED })
    calls.push({ method: request.method(), epoch: request.headers()['x-panel-epoch'], payload })
    const result = await reply(payload.body)
    await route.fulfill(typeof result === 'number' ? { status: result, body: '' } : { json: result })
  }
  await page.route(endpoint, intercept)
  try {
    if (group === 'movies') await id('group-movies').getByRole('button', { name: 'All movies and shows' }).tap()
    // The middle of the speaker card is its launch. Its words open the sheet.
    else if (group === 'music') await id('music-glance').locator('.words').tap()
    // A row of the calendar card opens its day. Its heading opens the month.
    else await id(group === 'calendar' ? 'calendar-open' : 'group-' + group).tap()
    const bodies = () => calls.map(call => call.payload.body)
    await exercise(bodies)
    await back(wall)
    assert.deepEqual(bodies()[0], read, name + ' starts with a read')
    assert.deepEqual(beside, beside.map(() => ({ name: 'music', body: read })), 'no other card acts')
    assert.deepEqual(calls, bodies().map(body => ({ method: 'POST', epoch, payload: { name, body } })))
  } catch (error) {
    console.error('Home card check failed:', name, calls.map(call => call.payload.body.op).slice(-12))
    throw error
  } finally {
    await page.unroute(endpoint, intercept)
  }
}

/** What AI was asked for on the Board: nothing yet. */
const desk = { picture: { asked: [], kept: {} }, message: { asked: [], kept: {} } }

async function board(wall) {
  const { id } = wall
  const rev = 'a'.repeat(24)
  const frame = ' '.repeat(53) + 'TEST' + ' '.repeat(75)
  const kept = { item: 'e'.repeat(24), name: 'Synthetic load', by: 'Guest', rating: 3, note: 'Synthetic', frame,
    words: { text: 'Load [Synthetic load]', border: '' }, live: { every: 5, values: [['Synthetic load', '42%']], note: 'Synthetic live values.' } }
  const drawn = { ...kept, item: 'd'.repeat(24), name: 'Synthetic sun', frame: 'a' + ' '.repeat(131), words: null, live: null }
  let sent = 0
  let away = false
  let typed
  let seen = true
  let settings = { rotation_floor_minutes: 5 }
  await checkCard(wall, 'board', 'board', async body => {
    if (body.op === 'settings') {
      settings = body.set
      return { requested: true }
    }
    if (body.op === 'send') {
      if (away) return 503
      sent++
      return { requested: true }
    }
    if (body.op === 'edit' || body.op === 'save') return { requested: true }
    if (body.op === 'saved') return { saved: seen }
    if (body.op === 'library') return { page: 0, pages: 1, items: [body.category === 'art' ? drawn : kept], filters: [] }
    if (body.op === 'readings') {
      if (body.key === '[Synthetic load]') await typed
      return body.key === '[Synthetic load]' ? { before: body.before + body.key, after: body.after, values: [['Synthetic load', '42%']] }
        : { rows: body.key ? [['', '‹ All', 'Synthetic room'], ['[Synthetic load]', 'Synthetic load', '42%']] : [['Synthetic room', 'Synthetic room', '1']] }
    }
    return {
      board: { rev: 'abc'[sent].repeat(24), source: sent ? 'user' : 'clock',
        frame: sent ? frame : ' '.repeat(132), sleeping: false, manual: sent, done: 'It is on the board now.' },
      grants: ['send', 'schedule', 'library'], ai: desk, creators: ['Guest'], library: { message: 1, art: 0 },
      autos: [{ auto: 'rotation', name: 'Synthetic rotation', about: 'Shows events in turn.', show: 'Show 30 s', off: 'Turn off and remove?', frame: null, rev, on: false, settings,
        fields: [{ key: 'rotation_floor_minutes', label: 'Least time per event', min: 1, max: 60, unit: 'min' }] }],
    }
  }, async calls => {
    await button(id('board-tabs'), 'Paint').tap()
    const drawing = id('board-draw')
    await button(id('board-studio'), 'Red').tap()
    const cell = drawing.locator('[data-testid="board-frame"] > span').first()
    await drawing.tap({ position: { x: 8, y: 8 } })
    assert.equal(await cell.getAttribute('data-color'), 'a', 'a stationary tap must paint one tile')
    await button(id('board-studio'), 'Undo').tap()
    assert.equal(await cell.getAttribute('data-color'), null)
    await button(id('board-tabs'), 'Words').tap()
    const submit = button(id('board-compose'), 'Send to board')
    assert.ok(await submit.isDisabled(), 'an empty frame cannot be sent')
    await id('board-text').fill('Test')
    const [sheet, picture] = await Promise.all([id('board-compose'), id('board-preview').getByTestId('board-frame')].map(part => part.boundingBox()))
    assert.ok(picture.width > sheet.width * .7, `the preview takes the room there is, not ${picture.width} of ${sheet.width}`)
    await button(id('board-compose'), 'Time on the board: 30 min').tap()
    await button(id('board-timing'), '5 min').tap()
    await submit.tap()
    await id('board-note').getByText('It is on the board now.').waitFor()
    assert.deepEqual(calls().filter(body => body.op !== 'read'), [{ op: 'send', rev, frame, minutes: 5, stay: false }])
    assert.deepEqual(calls().at(-1), read, 'the controller must report the new frame')
    // A live value goes in where the cursor is, and the message says what it is made of.
    await id('board-text').fill('Loa')
    await button(id('board-studio'), 'Live value').tap()
    await id('board-readings').getByRole('button', { name: 'Synthetic room' }).tap()
    // A letter typed before the answer is there stays, and the value goes behind it.
    let goOn
    typed = new Promise(resolve => { goOn = resolve })
    const asked = wall.page.waitForRequest(request => request.postDataJSON()?.body?.key === '[Synthetic load]')
    await id('board-readings').getByRole('button', { name: 'Synthetic load' }).tap()
    await asked
    await id('board-text').fill('Load')
    goOn()
    await wall.page.waitForFunction(() => document.querySelector('[data-testid=board-text]').value === 'Load[Synthetic load]')
    // A value whose unit nobody knows now is not written. The sheet says what to do, and the message stays.
    away = true
    await submit.tap()
    await id('board-note').getByText('The board or a live value is not reporting. Try again later, or take the value out.').waitFor()
    away = false
    assert.equal(await id('board-text').inputValue(), 'Load[Synthetic load]')
    const going = wall.page.waitForRequest(request => request.postDataJSON()?.body?.op === 'send')
    await submit.tap()
    const alive = (await going).postDataJSON().body
    assert.deepEqual(alive.live, { text: 'Load[Synthetic load]', every: 5 })
    assert.equal(alive.frame.trim(), 'LOAD42%', 'the cells show the value of now')
    // A saved message keeps its live values through a change, and loses them only when the change takes them out: then it names none.
    for (const [words, live] of [['Now [Synthetic load]', { text: 'Now [Synthetic load]', every: 5 }], ['Plain'], ['Load 42%']]) {
      await button(id('board-tabs'), 'Library').tap()
      await id('board-library').getByRole('button', { name: 'Synthetic load' }).tap()
      await button(id('board-studio'), 'Edit').tap()
      await id('board-text').fill(words)
      const change = wall.page.waitForRequest(request => request.postDataJSON()?.body?.op === 'edit')
      await button(id('board-compose'), 'Save changes').tap()
      const { item, live: said, name, frame: cells } = (await change).postDataJSON().body
      assert.deepEqual({ item, live: said, name }, { item: kept.item, live, name: kept.name })
      assert.equal(cells?.length, 132, 'without cells the change would keep the live values: ' + words)
      await id('board-note').getByText('Library item changed.').waitFor()
    }
    // A save closes its own form when it ends, not one that was opened since, and each form has a name of its own.
    const compose = id('board-compose')
    const naming = compose.getByPlaceholder('Name')
    seen = false
    await button(compose, 'Save…').tap()
    await naming.fill('Synthetic words')
    // It is sent, and the library does not have it yet: meanwhile everything else can be used.
    const slow = wall.page.waitForRequest(request => request.postDataJSON()?.body?.op === 'saved')
    await button(compose, 'Save to library').tap()
    await slow
    await button(id('board-tabs'), 'Library').tap()
    await id('board-library').getByRole('button', { name: 'Synthetic load' }).tap()
    await button(id('board-studio'), 'Edit').tap()
    assert.equal(await naming.inputValue(), kept.name)
    await naming.fill('Synthetic change')
    seen = true
    await id('board-note').getByText('Saved to the library.').waitFor()
    assert.equal(await naming.inputValue(), 'Synthetic change', 'the form that was opened during the save')
    await button(id('board-tabs'), 'Paint').tap()
    await drawing.tap({ position: { x: 8, y: 8 } })
    await button(compose, 'Save…').tap()
    assert.equal(await naming.inputValue(), '', 'a drawing does not start with the name of a message')
    await naming.fill('Synthetic art')
    await button(id('board-tabs'), 'Words').tap()
    assert.equal(await naming.inputValue(), 'Synthetic change', 'a name for a drawing never renames a message')
    await button(id('board-tabs'), 'Paint').tap()
    await button(compose, 'Save to library').tap()
    await id('board-note').getByText('Saved to the library.').waitFor()
    assert.equal(await naming.count(), 0, 'the saved form is closed')
    await button(id('board-tabs'), 'Words').tap()
    await compose.getByText('Changes “Synthetic load” in the library').waitFor()
    assert.equal(await naming.inputValue(), 'Synthetic change')
    // Another item can be changed on its own tab meanwhile. Then each is saved as what it is.
    const library = button(id('board-tabs'), 'Library'), place = await library.boundingBox()
    await library.tap()
    await id('board-live').waitFor()
    assert.deepEqual(await library.boundingBox(), place, 'the small board pushes no tab away')
    await id('board-studio').getByRole('group', { name: 'Library', exact: true }).getByRole('button', { name: 'Artwork' }).tap()
    await id('board-library').getByRole('button', { name: drawn.name }).tap()
    await button(id('board-studio'), 'Edit').tap()
    await compose.getByText('Changes “Synthetic sun” in the library').waitFor()
    for (const [tab, item, name] of [['Words', kept.item, 'Synthetic change'], ['Paint', drawn.item, drawn.name]]) {
      await button(id('board-tabs'), tab).tap()
      const change = wall.page.waitForRequest(request => /^(edit|save)$/.test(request.postDataJSON()?.body?.op))
      await button(compose, 'Save changes').tap()
      const { op, item: which, name: called } = (await change).postDataJSON().body
      assert.deepEqual({ op, which, called }, { op: 'edit', which: item, called: name })
      await id('board-note').getByText('Library item changed.').waitFor()
    }
    // The settings of an automation can be numbers alone. A changed one is not lost to a swipe either.
    await button(id('board-tabs'), 'Automations').tap()
    const automations = id('board-automations')
    await button(automations, 'Synthetic rotation settings').tap()
    const floor = automations.getByLabel('Least time per event')
    await floor.fill('9')
    await flickKeeps(wall, floor, '9', 'a changed automation is kept')
    await button(automations, 'Discard changes').tap()
    // Saved, they stay open: the keys of the next automation would come up in their place.
    await button(automations, 'Synthetic rotation settings').tap()
    await floor.fill('9')
    await button(automations, 'Save settings').tap()
    await id('board-note').getByText('Synthetic rotation settings saved.').waitFor()
    assert.equal(await floor.inputValue(), '9')
    assert.ok(await button(automations, 'Save settings').isDisabled())
  })
}

/**
 * What AI makes: the first picture stays until another one is there, however that ends, and a second tap costs nothing.
 * `pass` moves the clock of the page on.
 */
async function makers(wall, pass) {
  const { id, page } = wall
  /** A finger on the place where a key was. */
  const press = ({ x, y, width, height }) => page.touchscreen.tap(x + width / 2, y + height / 2)
  const board = { rev: 'a'.repeat(24), source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false, done: 'It is on the board now.' }
  const picture = color => color.repeat(3).padEnd(132)
  let asked = [], kept = {}, saves, out, sent
  /** The end of the request that waits, as the app reports it. */
  const end = what => { asked = asked.map(request => request.busy ? { ...request, busy: false, ...what } : request) }
  const of = kind => asked.filter(request => request.kind === kind)
  const reply = body => {
    if (body.op === 'make') {
      asked = [...asked, { id: body.id, kind: body.kind, busy: true }]
      return { requested: true }
    }
    if (body.op === 'keep') saves = () => { kept = { [body.idea]: body.auto } }
    if (body.op === 'send') sent = body.frame
    if (body.op === 'stop' || body.op === 'keep' || body.op === 'send') return { requested: true }
    return { board: sent ? { ...board, rev: 'b'.repeat(24), frame: sent, manual: true } : board, grants: ['send', 'library'], creators: ['Guest'], library: { message: 0, art: 0 }, autos: [],
      ai: { ...desk, picture: { asked: of('picture'), kept, out }, message: { asked: of('message'), kept: {} } } }
  }
  // The gateway has no time for the lists at first.
  wall.withholds = 1
  await checkCard(wall, 'board', 'board', reply, async calls => {
    const note = id('board-note'), compose = id('board-compose'), send = button(compose, 'Send to board')
    const shows = color => page.waitForFunction(color => document.querySelectorAll(`[data-testid=board-preview] [data-color=${color}]`).length === 3, color)
    const told = op => calls().filter(body => body.op === op)
    const studio = id('board-studio'), subject = studio.getByLabel('Picture subject'), draw = button(studio, 'Draw it')
    const tab = name => button(id('board-tabs'), name)
    const paint = () => send.evaluate(key => getComputedStyle(key).backgroundColor), closed = await paint()
    /** Where the keys below the preview stand. The second one says something else at times. */
    const places = () => compose.locator('.foot > button').evaluateAll(keys => keys.map(key => { const { x, width } = key.getBoundingClientRect(); return [Math.round(x), Math.round(width)] }))
    const tiles = () => studio.locator('.tile').allInnerTexts()
    // The lists come by themselves then.
    assert.equal(await studio.locator('.tile').count(), 0)
    await pass(3200)
    await button(studio, 'Synthetic drawing').waitFor()

    await subject.fill(' a  duck')
    await draw.tap()
    await note.getByText('AI is drawing', { exact: true }).waitFor()
    await id('board-preview').getByText('About 10 seconds. You can do something else meanwhile.').waitFor()
    const row = await places()
    end({ frame: picture('c') })
    await shows('c')
    await note.getByText('Not on the board yet').waitFor()
    assert.deepEqual(await places(), row, 'what arrives moves no key')
    assert.ok(await send.isEnabled())
    assert.notEqual(await paint(), closed, 'with nothing to send it has no color that calls for a finger')

    // Two quick taps ask for one, and the second does not stop it.
    const another = button(compose, 'Another one')
    await button(compose, 'Another one').and(page.locator(':enabled')).waitFor()
    const place = await another.boundingBox()
    for (let taps = 0; taps < 2; taps++) await press(place)
    await note.getByText('AI is drawing another one').waitFor()
    await note.getByText('About 10 seconds').waitFor()
    // Asked for once more in another way, it is still the same request.
    await draw.tap()
    await page.waitForTimeout(500)
    assert.deepEqual([told('make').length, told('stop').length], [2, 0])
    assert.deepEqual(told('make').map(body => body.idea), ['a duck', 'a duck'])
    await shows('c')
    assert.ok(await send.isDisabled(), 'the next one could come under the finger')
    end({ frame: picture('e') })
    await shows('e')

    // Stopped, the last one is back, and what still comes changes nothing. A slow second tap asks for no other.
    await another.tap()
    await note.getByText('AI is drawing another one').waitFor()
    await page.waitForTimeout(400) // Stop is where the last tap was
    await button(compose, 'Stop').tap()
    await note.getByText('Not on the board yet').waitFor()
    await page.waitForTimeout(500)
    await press(place)
    assert.equal(told('stop')[0].id, told('make')[2].id)
    end({ frame: picture('d') })
    await page.waitForTimeout(2500)
    await shows('e')
    assert.ok(await send.isEnabled())

    // Without another one the last one stays too, with the reason.
    await another.tap()
    await note.getByText('AI is drawing another one').waitFor()
    end({ why: 'Synthetic reason.', over: true })
    await note.getByText('Synthetic reason.').waitFor()
    await note.getByText('Not on the board yet').waitFor()
    await shows('e')
    assert.ok(await another.isDisabled(), 'it would end the same way today')
    assert.deepEqual(await places(), row, 'nor does what does not arrive')
    assert.ok(await send.isEnabled())

    // The idea is saved, also for somebody who does not wait for it.
    const before = await tiles()
    await button(compose, 'Save idea').tap()
    await tab('Words').tap()
    await note.getByText('Pictures: Saving…').waitFor()
    await button(note, 'See the AI picture').tap()
    await note.getByText('Saving…', { exact: true }).waitFor()
    await tab('Words').tap()
    saves()
    await note.getByText('On the board now').waitFor()
    assert.deepEqual(told('keep'), [{ op: 'keep', kind: 'picture', idea: 'a duck', on: true, auto: false }])
    await tab('Pictures').tap()
    await button(compose, 'Idea saved').waitFor()
    assert.deepEqual(await tiles(), before, 'a ready idea that is saved too is there once')

    // Why there is none is told for ten seconds, and then the board is back. The idea stays where it was typed.
    const why = id('board-preview').getByText('Synthetic no.')
    const fails = async idea => {
      await subject.fill(idea)
      await draw.tap()
      await note.getByText('AI is drawing', { exact: true }).waitFor()
      end({ why: 'Synthetic no.' })
      await note.getByText('That did not work').waitFor()
      await why.waitFor()
    }
    await fails('a cat')
    // The clock runs by itself as well, on a busy machine for seconds between two lines.
    await pass(4000)
    assert.equal(await why.count(), 1, 'there is time to read it')
    await pass(7000)
    await note.getByText('On the board now').waitFor()
    assert.deepEqual([await why.count(), await subject.inputValue()], [0, 'a cat'])

    // Only the board goes back. "Try again" stays under the finger that is on its way, and nothing is sent.
    await button(studio, 'Synthetic drawing').tap()
    await fails('a fox')
    const again = await button(compose, 'Try again').boundingBox(), keys = await places()
    await pass(8000)
    for (const end = Date.now() + 9000; await why.count() && Date.now() < end;) await page.clock.runFor(200)
    await press(again)
    await note.getByText('AI is drawing', { exact: true }).waitFor()
    assert.deepEqual([told('send').length, told('make').at(-1).idea], [0, 'a fox'])
    end({ why: 'Synthetic no.' })
    await why.waitFor()
    await pass(12_000)
    await shows('b')
    assert.deepEqual(await places(), keys)
    assert.ok(await send.isEnabled())
    // Nor does a slow second tap on Stop send what was there before.
    await button(compose, 'Try again').tap()
    await button(compose, 'Stop').and(page.locator(':enabled')).tap()
    await shows('b')
    await page.waitForTimeout(500)
    const asks = told('make').length
    await press(again)
    await page.waitForTimeout(500)
    assert.deepEqual([told('send').length, told('make').length], [0, asks])

    // It takes nothing away that was begun meanwhile: a drawing, words or a painted tile.
    const stays = async () => {
      await pass(12_000)
      await note.getByText('Not on the board yet').waitFor()
    }
    await fails('a dog')
    await button(studio, 'Synthetic drawing').tap()
    await stays()
    await shows('b')
    // Nor does it bring a key: whatever AI answers while something else is chosen, Send to board stays where it is.
    for (const [name, line, ask, ready] of [['Pictures', subject, 'Draw it', 'Synthetic drawing'], ['Words', id('board-text'), 'AI, write this', 'Synthetic words']]) {
      for (const [answer, news] of [[{ why: 'Synthetic no.' }, /^No AI/], [{ frame: picture('d') }, /^See the AI/]]) {
        await tab(name).tap()
        await line.fill('a bee')
        await button(studio, ask).tap()
        await compose.getByText(/^AI is (drawing|writing)$/).waitFor()
        await button(studio, ready).tap()
        await note.getByText('Not on the board yet').waitFor()
        // The key that leads to it keeps its size, so its line and what stands beside it stay too.
        const lead = () => note.getByRole('button', { name: name === 'Words' ? /message$/ : /picture$/ }).boundingBox()
        const keys = await places(), was = await lead()
        assert.equal(keys.length, 2)
        end(answer)
        await note.getByRole('button', { name: news }).waitFor()
        assert.deepEqual([await places(), await lead()], [keys, was], name)
      }
    }
    await tab('Pictures').tap()
    await fails('a cow')
    await tab('Words').tap()
    await button(note, 'No AI picture').waitFor()
    await id('board-text').fill('Synthetic words')
    await stays()
    assert.equal(await id('board-text').inputValue(), 'Synthetic words')
    await tab('Pictures').tap()
    await fails('a hen')
    await tab('Paint').tap()
    await id('board-draw').tap({ position: { x: 8, y: 8 } })
    await stays()
    assert.equal(await id('board-draw').locator('[data-color=a]').count(), 1)

    // The last one of today: the keys that ask AI are closed and say so. The count is new at midnight, while nobody
    // touches the popup, and the next tab has them open again with what was typed.
    out = 'Synthetic: done for today'
    await tab('Pictures').tap()
    await studio.locator('input:disabled').waitFor()
    assert.deepEqual([await subject.inputValue(), await draw.isDisabled(), await studio.locator('.tile:enabled').allInnerTexts()], [out, true, ['Synthetic drawing']])
    out = undefined
    await tab('Words').tap()
    await tab('Pictures').tap()
    await studio.locator('input:enabled').waitFor()
    assert.deepEqual([await subject.inputValue(), await draw.isEnabled(), await studio.locator('.tile:disabled').count()], ['a hen', true, 0])

    // Sent, it is on the board until something else is drawn there.
    await draw.tap()
    await note.getByText('AI is drawing', { exact: true }).waitFor()
    end({ frame: picture('e') })
    await shows('e')
    // Any other idea gets a tile of its own, and moves none.
    await button(compose, 'Save idea').and(page.locator(':enabled')).tap()
    await note.getByText('Saving…', { exact: true }).waitFor()
    saves()
    await button(compose, 'Idea saved').waitFor()
    assert.deepEqual(await tiles(), [...before, 'a hen'])
    await send.tap()
    await note.getByText('It is on the board now.').waitFor()
    await button(studio, 'Synthetic drawing').tap()
    await note.getByText('Not on the board yet').waitFor()
    await button(note, 'See the AI picture').tap()
    await shows('e')
  })
  // Whoever comes back later sees what hangs there now, and not that once more.
  const hangs = async () => {
    await id('board-note').getByText('On the board now').waitFor()
    assert.equal(await button(id('board-note'), 'See the AI picture').count(), 0)
  }
  await checkCard(wall, 'board', 'board', reply, async calls => {
    await hangs()
    // Also after closing the popup at once, before the board has answered.
    await id('board-studio').getByLabel('Picture subject').fill('a pig')
    await button(id('board-studio'), 'Draw it').tap()
    await id('board-note').getByText('AI is drawing', { exact: true }).waitFor()
    end({ frame: picture('f') })
    await button(id('board-compose'), 'Send to board').and(page.locator(':enabled')).tap()
    for (const end = Date.now() + 5000; calls().at(-1).op !== 'send' && Date.now() < end;) await page.waitForTimeout(5)
  })
  assert.equal(sent, picture('f'))
  sent = undefined
  await checkCard(wall, 'board', 'board', reply, hangs)
}

/** What AI or a key brings is a new entry. It never goes over the item that was open for a change, and it is not on the board because something else is. */
async function newWords(wall, pass) {
  const { id, page } = wall
  const item = 'e'.repeat(24), empty = ' '.repeat(132)
  const rule = { item, name: 'Synthetic rule', by: 'Guest', rating: 3, note: '', frame: 'OLD WORDS'.padEnd(132), words: { text: 'OLD WORDS', border: '' }, live: null }
  const joke = { frame: 'MADE UP JOKE'.padEnd(132), words: { text: 'MADE UP JOKE', border: '' }, from: '' }
  let asked = [], kept = {}, sent, sends = 0
  await checkCard(wall, 'board', 'board', body => {
    if (body.op === 'make') asked = [{ id: body.id, busy: false, ...joke }]
    if (body.op === 'send') sent = body.frame, sends++
    if (body.op === 'keep') kept = { [body.idea]: body.auto }
    if (['make', 'send', 'edit', 'save', 'keep'].includes(body.op)) return { requested: true }
    if (body.op === 'saved') return { saved: true }
    if (body.op === 'library') return { page: 0, pages: 1, items: [rule], filters: [] }
    return { board: { rev: `${sends}`.repeat(24), source: 'clock', frame: sent ?? empty, sleeping: false, manual: !!sent, done: 'It is on the board now.' }, grants: ['send', 'library'], creators: ['Guest'],
      library: { message: 1, art: 0 }, autos: [], ai: { ...desk, message: { asked, kept } } }
  }, async calls => {
    const note = id('board-note'), compose = id('board-compose'), studio = id('board-studio'), naming = compose.getByPlaceholder('Name')
    const tab = name => button(id('board-tabs'), name)
    for (const [key, words] of [['A joke', 'MADE UP JOKE'], ['Synthetic words', 'READY WORDS']]) {
      await tab('Library').tap()
      await id('board-library').getByRole('button', { name: rule.name }).tap()
      await button(studio, 'Edit').tap()
      await button(compose, 'Save changes').waitFor()
      await button(studio, key).tap()
      await page.waitForFunction(words => document.querySelector('[data-testid=board-preview]').innerText.replace(/\s/g, '') === words.replace(/\s/g, ''), words)
      assert.deepEqual([await naming.count(), await compose.getByText('Changes “').count()], [0, 0], key)
      await button(compose, 'Save…').tap()
      await naming.fill('Synthetic new ' + key)
      await button(compose, 'Save to library').tap()
      await note.getByText('Saved to the library.').waitFor()
      const { op, frame, name, item: over } = calls().filter(body => body.op === 'edit' || body.op === 'save').at(-1)
      assert.deepEqual([op, frame.replace(/\s/g, ''), name, over], ['save', words.replace(/\s/g, ''), 'Synthetic new ' + key, undefined])
    }

    // A ready idea can be saved as it is. It keeps its one tile, and the popup goes on.
    await button(studio, 'A joke').tap()
    await button(compose, 'Save idea').tap()
    await button(compose, 'Idea saved').waitFor()
    assert.deepEqual(kept, { 'A joke': false })
    assert.equal(await button(studio, 'A joke').count(), 1)
    await tab('Pictures').tap()
    await button(studio, 'Synthetic drawing').tap()
    await note.getByText('Not on the board yet').waitFor()
    await tab('Words').tap()

    // Undo has the item again, and then a save goes over it.
    await tab('Library').tap()
    await id('board-library').getByRole('button', { name: rule.name }).tap()
    await button(studio, 'Edit').tap()
    await button(studio, 'A joke').tap()
    await note.getByText('Not on the board yet').waitFor()
    await button(studio, 'Undo').tap()
    await compose.getByText('Changes “Synthetic rule” in the library').waitFor()
    assert.equal(await id('board-text').inputValue(), 'OLD WORDS')
    await button(compose, 'Save changes').tap()
    await note.getByText('Library item changed.').waitFor()
    assert.equal(calls().filter(body => body.op === 'edit').at(-1).item, item)

    // The border of the words that AI wrote.
    await button(studio, 'A joke').tap()
    await note.getByText('Not on the board yet').waitFor()
    await button(studio, 'Border').tap()
    await button(studio, 'Red').tap()
    await page.waitForFunction(() => document.querySelectorAll('[data-testid=board-preview] [data-color=a]').length > 20)

    // What was sent is on the board, and what is typed after that is not.
    await button(compose, 'Send to board').tap()
    await note.getByText('It is on the board now.').waitFor()
    await id('board-text').fill('SOMETHING ELSE')
    await note.getByText('Not on the board yet').waitFor()
    assert.equal(await note.getByText('It is on the board now.').count(), 0)
    // The news is told for twenty seconds, and by then the flaps are read back. After that the line says what is so then.
    await button(compose, 'Send to board').tap()
    await note.getByText('It is on the board now.').waitFor()
    await pass(18_000)
    assert.equal(await note.getByText('It is on the board now.').count(), 1)
    await pass(4000)
    assert.equal(await note.getByText('It is on the board now.').count(), 0)
  })
}

/**
 * Everything the Board says of what hangs there, while the controller has chosen a frame and the board does not take it. The
 * house tells that to every display, and each reading tells it too. `chosen` is what the controller has, by whom and why it waits.
 */
async function unwritten(wall, pass, send) {
  const { id, observed, page } = wall
  const NONE = 'The board does not answer. It is tried again by itself.', LATER = 'It shows when the board wakes, if its time has not ended.'
  const THERE = 'It is on the board now.', UNSEEN = 'No change seen yet. Check the board before trying again.'
  const others = 'c'.repeat(3).padEnd(132), clock = { rev: 'a'.repeat(24), source: 'clock', frame: others, manual: false, sleeping: false, waits: '', done: THERE }
  let chosen, sends = 0, arrives, held, reads = 0
  const house = async (...words) => { for (const word of words) await send('board ' + word); await pass(0) }
  /** The controller chooses what was sent. */
  const takes = (frame, more) => { chosen = { rev: String(++sends).padStart(24, 'b'), source: 'user', frame, manual: true, sleeping: false, waits: '', done: THERE, ...more } }
  await house('update')
  // The house shows this one from here on, so sending it leaves nothing to tell the preview from the board.
  const { boardFrame: own } = observed.messages('received', 'diff').findLast(({ changes }) => changes.board_status).changes.board_status
  const item = { item: 'e'.repeat(24), name: 'Synthetic rule', by: 'Guest', rating: 3, note: '', frame: own, words: null, live: null }
  const auto = { auto: 'clock', name: 'Synthetic clock', about: 'Shows the time.', show: 'Show 30 s', off: 'Turn off and remove?', frame: null, rev: 'c'.repeat(24), on: true, next: null, settings: {}, fields: [] }
  const reply = body => {
    if (/^s(end|how)/.test(body.op)) return arrives(body) ?? { requested: true }
    if (body.op === 'saved') return { saved: true }
    if (body.op === 'library') return { page: 0, pages: 1, items: [item], filters: [] }
    const now = { board: chosen, grants: ['send', 'library', 'schedule'], creators: ['Guest'], library: { message: 1, art: 0 }, autos: [auto], ai: desk }
    if (!held) return now
    reads++
    return held.then(() => now)
  }
  const note = id('board-note'), compose = id('board-compose'), tab = name => button(id('board-tabs'), name), check = button(note, 'Check again')
  const says = words => note.getByText(words, { exact: true }).waitFor()
  /** What the line says from now on until it says the words. Nothing on the way there may be wrong. */
  const until = async (words, never) => {
    for (let seconds = 0; seconds < 14 && !await note.getByText(words, { exact: true }).count(); seconds++) {
      for (const wrong of never) assert.equal(await page.getByText(wrong, { exact: true }).count(), 0, wrong)
      await pass(1000)
    }
    await says(words)
  }
  const sendOwn = async () => {
    await tab('Library').tap()
    await id('board-library').getByRole('button', { name: item.name }).tap()
    await button(compose, 'Send to board').tap()
  }

  // Ours is the one that waits. The words go by themselves once the board has it, and nobody has to tap for that.
  chosen = clock
  arrives = ({ frame }) => { takes(frame, { waits: NONE }) }
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Library').waitFor()
    await sendOwn()
    await house('trying')
    // A write takes a moment. Only what goes on for longer is a fault.
    await pass(5000)
    await says('Sending…')
    await until(NONE, [THERE, UNSEEN, 'On the board now'])
    assert.equal(await note.locator('.warn').count(), 1)
    chosen = { ...chosen, waits: '' }
    await house('written')
    await says(THERE)
    assert.deepEqual([await check.count(), await note.locator('.warn').count()], [0, 0])
    await pass(22_000)
    await says('On the board now')
  })

  // A look on demand tells what is so then, even if the house is slow to report it.
  chosen = clock
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Library').waitFor()
    await sendOwn()
    await house('trying')
    await until(NONE, [THERE])
    await check.tap()
    await pass(0)
    await says(NONE)
    chosen = { ...chosen, waits: '' }
    await check.tap()
    await says(THERE)
    // Something else is there by then: nothing more is told of the first one.
    chosen = { ...clock, rev: '9'.repeat(24) }
    await house('idle', 'update')
    await tab('Automations').tap()
    await tab('Library').tap()
    await pass(0)
    assert.equal(await page.getByText(THERE).count(), 0)
  })

  // On another tab, in the small board, in Queue and after a new start of the popup it says the same.
  chosen = { ...clock, waits: NONE }
  await checkCard(wall, 'board', 'board', reply, async () => {
    const small = id('board-live')
    await says(NONE)
    await tab('Automations').tap()
    await small.getByText('Not on the board yet').waitFor()
    await tab('Queue').tap()
    await id('board-detail').getByText(NONE).waitFor()
    for (const name of ['Queue', 'Automations', 'Words', 'Library', 'Pictures']) {
      await tab(name).tap()
      await pass(0)
      assert.equal(await page.getByText('On the board now').count(), 0, name)
    }
    chosen = clock
    await house('written')
    await says('On the board now')
    await tab('Automations').tap()
    await small.getByText('On the board now').waitFor()
  })

  // Home Assistant reads the flaps back. Then the popup shows those, and they do hang there. What was sent is told as before.
  chosen = { ...clock, waits: NONE }
  arrives = ({ frame }) => { takes(frame, { waits: NONE }) }
  await house('trying', 'flaps')
  await checkCard(wall, 'board', 'board', reply, async () => {
    await says('On the board now')
    await tab('Automations').tap()
    await id('board-live').getByText('On the board now').waitFor()
    await id('board-live').getByRole('img', { name: 'FLAPS' }).waitFor()
    await sendOwn()
    await until(NONE, [THERE, UNSEEN])
    await id('board-live').getByText('On the board now').waitFor()
    chosen = { ...chosen, waits: '' }
    await house('written')
    await says(THERE)
  })
  await house('blind')

  // An older frame waits and the message was lost, or something else that waits too took its place. Neither is ours to be tried again.
  for (const [why, meets] of [
    ['lost', () => 504],
    ['replaced', ({ frame }) => { takes(frame, { waits: NONE }); setTimeout(() => { chosen = { ...clock, rev: '8'.repeat(24), waits: NONE } }, 0) }],
  ]) {
    chosen = { ...clock, waits: NONE }
    arrives = meets
    await house('trying')
    await checkCard(wall, 'board', 'board', reply, async () => {
      await button(id('board-studio'), 'Synthetic drawing').tap()
      await button(compose, 'Send to board').tap()
      await until(UNSEEN, [THERE, NONE])
      await check.tap()
      await pass(0)
      await says(UNSEEN)
      // It came after all, long after anybody looked for it.
      takes('b'.repeat(3).padEnd(132))
      await check.tap()
      await note.getByText(UNSEEN).waitFor({ state: 'detached' })
      assert.equal(await note.getByText(NONE).count(), 0, why)
    })
  }

  // It falls asleep between the tap and the write. That is no fault, and it is not on the board either.
  chosen = clock
  arrives = ({ frame }) => { takes(frame, { waits: NONE }) }
  await house('written')
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Library').waitFor()
    await sendOwn()
    await house('trying')
    for (let seconds = 0; seconds < 3; seconds++) await pass(1000)
    chosen = { ...chosen, rev: '7'.repeat(24), sleeping: true, waits: LATER }
    await house('asleep')
    await until(LATER, [THERE, NONE])
    assert.equal(await note.locator('.warn').count(), 0)
    await pass(22_000)
    assert.deepEqual([await note.getByText(LATER).count(), await page.getByText('On the board now').count()], [1, 0])
    await house('written')
  })

  // An automation for 30 seconds is told in the same way.
  chosen = clock
  arrives = () => { chosen = { ...clock, rev: '6'.repeat(24), frame: own, waits: NONE } }
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Automations').tap()
    const show = button(id('board-automations'), 'Synthetic clock: Show 30 s')
    await show.tap()
    await pass(1200)
    await button(id('board-automations'), 'Replace the board now?').or(show).tap()
    await until(NONE, [THERE, UNSEEN])
    chosen = { ...chosen, waits: '' }
    await house('trying', 'written')
    await says(THERE)
    // It is not said for longer than it is true, even if the same automation goes on showing.
    await pass(22_000)
    assert.equal(await note.getByText(THERE).count(), 0)
  })

  // An older controller does not tell whether the board has taken a frame. Then nobody says that it hangs there.
  chosen = { ...clock, done: 'Sent. Check the board.' }
  arrives = ({ frame }) => { takes(frame, { done: 'Sent. Check the board.' }) }
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Library').waitFor()
    await sendOwn()
    await until('Sent. Check the board.', [THERE, UNSEEN])
  })

  // A question is about what hangs there. Another reading of the same leaves it, and another message ends it: the answer would replace that one.
  chosen = clock
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Automations').tap()
    const show = button(id('board-automations'), 'Synthetic clock: Show 30 s'), question = button(id('board-automations'), 'Replace the board now?')
    // Each press starts its time anew, so it does not end by itself meanwhile.
    const beat = await page.evaluate(() => setInterval(() => document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })), 200))
    await show.tap()
    await question.waitFor()
    await house('trying')
    await pass(5000)
    assert.equal(await question.count(), 1)
    takes(own)
    await house('written')
    await question.waitFor({ state: 'detached' })
    await show.waitFor()
    await page.evaluate(beat => clearInterval(beat), beat)
  })

  // A reading that nobody answers holds back nothing that somebody taps. When it is answered at last, it tells of the time before.
  const sent = calls => calls().filter(({ op }) => op === 'send').length
  /** Readings are answered from the moment on that the returned key is called, each with what was so when it was asked. */
  const hold = () => { let free; reads = 0; held = new Promise(end => { free = end }); return () => { held = undefined; free() } }
  const pickWhileReading = async () => {
    await button(id('board-studio'), 'Synthetic drawing').waitFor()
    await tab('Words').tap()
    for (let tries = 0; tries < 40 && !reads; tries++) await page.waitForTimeout(25)
    assert.equal(reads, 1, 'or this proves nothing')
    await tab('Pictures').tap()
    await button(id('board-studio'), 'Synthetic drawing').tap()
    await button(compose, 'Send to board').tap()
  }
  chosen = clock
  arrives = ({ frame }) => { takes(frame) }
  await checkCard(wall, 'board', 'board', reply, async calls => {
    await tab('Library').waitFor()
    const free = hold()
    await pickWhileReading()
    await page.waitForTimeout(300)
    assert.equal(sent(calls), 1, 'it leaves at once')
    await pass(6000)
    await says('Sending…')
    const now = chosen
    chosen = clock // the readings after it do not show it yet
    free()
    for (let seconds = 0; seconds < 3; seconds++) {
      await pass(1000)
      assert.equal(await note.innerText(), 'Sending…', 'an old reading says nothing of what was sent after it')
    }
    chosen = now
    await until(THERE, [UNSEEN, NONE])
    assert.equal(sent(calls), 1)
  })

  // Whoever closes the popup right after the tap has sent it all the same.
  let left = 0
  chosen = clock
  arrives = ({ frame }) => { left++; takes(frame) }
  let free
  await checkCard(wall, 'board', 'board', reply, async () => {
    await tab('Library').waitFor()
    free = hold()
    await pickWhileReading()
  })
  await pass(3000)
  free()
  await pass(3000)
  assert.equal(left, 1, 'it is sent once, though the popup is closed')

  // A clear no of the gateway stays one, and nothing is sent again by itself. Mostly another display was quicker, so the board changes just then.
  const BUSY = 'Busy. Try again.'
  let ours
  chosen = clock
  arrives = ({ frame }) => { ours = frame; return 429 }
  await checkCard(wall, 'board', 'board', reply, async calls => {
    await button(id('board-studio'), 'Synthetic drawing').tap()
    await button(compose, 'Send to board').tap()
    await until(BUSY, [THERE, UNSEEN])
    takes('d'.repeat(3).padEnd(132))
    await house('idle', 'update')
    await pass(14_000)
    await says(BUSY)
    assert.equal(sent(calls), 1)
    // Somebody else has put the same there, later or at the same moment. Then there is nothing to try again.
    takes(ours)
    await house('idle', 'update')
    await note.getByText(BUSY).waitFor({ state: 'detached' })
    chosen = clock
    await house('idle', 'update')
    await pass(1000)
    arrives = ({ frame }) => { takes(frame); return 429 }
    await button(compose, 'Send to board').tap()
    await note.getByText('Sending…').waitFor({ state: 'detached' })
    assert.deepEqual([await note.getByText(BUSY).count(), sent(calls)], [0, 2])
  })
}

/**
 * A child taps twice, and the second tap comes later than the panel's own time for a double tap. Whatever the first one has
 * put under the finger takes none in its first second. This is the Board for that, with so many ideas for AI that one lies
 * wherever a key of the library was. `pass` moves the clock of the page on, with a report from the house. Between two taps there is none.
 */
async function tappedAgain(wall, pass, count, exercise) {
  const { id, page } = wall, path = 'M4 4h9v9z'
  const item = (letter, name, words) => ({ item: letter.repeat(24), name, by: 'Guest', rating: 3, note: '', live: null,
    frame: words ? name.toUpperCase().padEnd(132) : 'e'.repeat(3).padEnd(132), words: words ? { text: name, border: '' } : null })
  const list = 'abcdef01'.slice(0, count).split('')
  const items = { message: list.map((letter, at) => item(letter, 'Synthetic rule ' + at, true)), art: list.map((letter, at) => item(letter, 'Synthetic art ' + at)) }
  const auto = { auto: 'clock', name: 'Synthetic clock', about: 'Shows the time.', show: 'Show 30 s', off: 'Turn off and remove?', frame: null, rev: 'c'.repeat(24), on: true, next: null, settings: {}, fields: [] }
  wall.suggests = { ...SUGGESTED, ideas: { ...SUGGESTED.ideas, message: Array.from({ length: 24 }, (_, at) => ['Synthetic idea ' + at, path]) } }
  await checkCard(wall, 'board', 'board', body => body.op === 'library' ? { page: 0, pages: 1, items: items[body.category], filters: [] } : body.op === 'saved' ? { saved: true }
    : body.op !== 'read' ? { requested: true } : { board: { rev: 'a'.repeat(24), source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false },
      grants: ['send', 'library', 'schedule'], creators: ['Guest'], library: { message: count, art: count }, autos: [auto], ai: desk }, calls => {
    const studio = id('board-studio'), tab = name => button(id('board-tabs'), name)
    return exercise({
      studio, tab, compose: id('board-compose'), words: id('board-text'), undo: button(studio, 'Undo'),
      /** What was asked for, once a request of the last tap would be here. */
      async sent() { await pass(0); return calls().map(body => body.op).filter(op => !/^(read|library|saved)$/.test(op)) },
      /** What a finger finds there: the name of a key, and what it is part of. */
      under: place => page.evaluate(([x, y]) => {
        const key = document.elementFromPoint(x, y)?.closest('button')
        return [key?.innerText.replace(/\s+/g, ' ').trim(), key?.parentElement.classList[0]]
      }, place),
      /** Taps a key and says where, so the next finger finds the same place. */
      async first(key, [across, down] = [0.5, 0.5]) {
        const { x, y, width, height } = await key.boundingBox(), place = [x + width * across, y + height * down]
        await page.touchscreen.tap(...place)
        return place
      },
      // In real time: the browser takes some quick taps for double taps of its own and gives no click for them.
      async again(place, after = 700) {
        await page.waitForFunction(after => performance.now() >= window.__tapped + after, after)
        await page.touchscreen.tap(...place)
      },
      async choose(name) {
        await tab('Library').tap()
        await studio.getByRole('group', { name: 'Library', exact: true }).getByRole('button', { name: /art/.test(name) ? 'Artwork' : 'Messages' }).tap()
        return id('board-library').getByRole('button', { name })
      },
    })
  })
  wall.suggests = undefined
}

/** The question of a key, the keys of an item, and the item that comes up where another one was moved away. */
const secondTaps = (wall, pass) => tappedAgain(wall, pass, 8, async ({ studio, tab, words, sent, under, first, again, choose }) => {
  const { id, page } = wall, chosen = button(studio, 'Edit')
  // One draft that is there twice is one step, so no "Undo" does nothing.
  const seen = []
  await tab('Words').tap()
  await words.fill('Own words')
  for (const key of ['Synthetic words', 'Undo', 'Synthetic words', 'Undo', 'Undo', 'Undo', 'Undo']) {
    await button(studio, key).tap()
    seen.push(await words.inputValue())
  }
  assert.deepEqual(seen, Array.from({ length: 7 }, (_, at) => at % 2 ? 'Own words' : 'READY WORDS'))

  // The question is another key than the one that asked it, also when it comes up in its place.
  for (const [width, height, name, key, question, op] of [
    [1920, 1080, 'Library', 'Delete Synthetic rule 1', 'Delete for good?', 'delete'],
    [1920, 1080, 'Automations', 'Synthetic clock: Show 30 s', 'Replace the board now?', 'show'],
    [1280, 720, 'Automations', 'Synthetic clock: Show 30 s', 'Replace the board now?', 'show'],
    [1280, 720, 'Automations', 'Turn off Synthetic clock', 'Turn off and remove?', 'toggle'],
  ]) {
    await page.setViewportSize({ width, height })
    if (name === 'Library') await (await choose('Synthetic rule 1')).tap()
    else await tab(name).tap()
    await pass(1000)
    const before = await sent(), place = await first(button(studio, key)), answer = button(studio, question)
    await answer.waitFor()
    assert.equal((await under(place))[0], question, 'or this proves nothing')
    await again(place)
    const closed = await answer.getAttribute('aria-disabled', { timeout: 500 }).catch(() => 'gone')
    assert.deepEqual([await sent(), closed], [before, 'true'], `${question} takes no answer from a finger that did not read it, and looks closed for as long`)
    await page.clock.runFor(300)
    await answer.and(page.locator(':not([aria-disabled])')).tap()
    await page.waitForFunction(() => !document.querySelector('[data-testid=board-studio] .fail'))
    assert.deepEqual(await sent(), [...before, op], question)
    await id('board-note').getByText(/^(Deleting|Showing|Turning off)…$/).waitFor()
    for (let seconds = 0; seconds < 20 && await id('board-note').getByText('…').count(); seconds++) await pass(500)
  }

  // Whoever taps on and on never answers it, however long. A tap after a pause does.
  for (const [width, height, name, key, question, op, every] of [
    [1920, 1080, 'Library', 'Delete Synthetic rule 1', 'Delete for good?', 'delete', 150],
    [1920, 1080, 'Library', 'Delete Synthetic rule 1', 'Delete for good?', 'delete', 300],
    [1280, 720, 'Automations', 'Synthetic clock: Show 30 s', 'Replace the board now?', 'show', 300],
  ]) {
    await page.setViewportSize({ width, height })
    if (name === 'Library') await (await choose('Synthetic rule 1')).tap()
    else await tab(name).tap()
    await pass(1000)
    const before = await sent(), place = await first(button(studio, key)), answer = button(studio, question)
    await answer.waitFor()
    assert.equal((await under(place))[0], question, 'or this proves nothing')
    // By the clock: the browser gives no click for some of these taps, and each counts from its press.
    const tap = after => page.waitForTimeout(after).then(() => page.touchscreen.tap(...place))
    for (const end = Date.now() + 3000; Date.now() < end;) await tap(every)
    const closed = await answer.getAttribute('aria-disabled', { timeout: 500 }).catch(() => 'gone')
    assert.deepEqual([await sent(), closed], [before, 'true'], `${question} tapped every ${every} ms`)
    await tap(1200)
    assert.deepEqual(await sent(), [...before, op])
    for (let seconds = 0; seconds < 20 && await id('board-note').getByText('…').count(); seconds++) await pass(500)
  }

  // The keys of an item come up over the lower ones.
  const before = await sent(), place = await first(await choose('Synthetic rule 5'), [0.5, 0.3])
  await chosen.waitFor()
  assert.equal((await under(place))[1], 'chosen', 'or this proves nothing')
  await again(place)
  assert.deepEqual([await sent(), await chosen.count(), await studio.locator('.fail').count()], [before, 1, 0], 'the second tap on an item does nothing to it')

  // What was moved is gone from there, and the item that comes up in its place is not chosen by the same finger.
  await (await choose('Synthetic rule 1')).tap()
  await pass(1000)
  const moved = await first(button(studio, 'Move to Artwork'))
  for (let steps = 0; steps < 40 && await chosen.count(); steps++) await pass(100)
  assert.equal((await under(moved))[1], 'items', 'or this proves nothing')
  await page.touchscreen.tap(...moved)
  await sent()
  assert.equal(await chosen.count(), 0, 'the second tap on Move chooses no other item')
  await again(moved, 1100)
  await chosen.waitFor()
  assert.deepEqual(await sent(), [...before, 'move'])
})

/**
 * "Edit" goes to another tab. Whatever lies there would replace the item, or cost something, and "Undo" had somebody's own draft.
 * With one item its keys stand high, over the most keys of the other tab.
 */
const ownDrafts = (wall, pass) => tappedAgain(wall, pass, 1, async ({ studio, tab, compose, words, undo, sent, first, again, choose }) => {
  const { id, page } = wall, canvas = id('board-draw')
  const painted = () => canvas.locator('[data-testid=board-frame] > span').evaluateAll(cells => cells.map(cell => cell.dataset.color ?? ' ').join(''))
  const kinds = {
    words: ['Words', 'Synthetic rule 0', () => words.inputValue(), async at => { await words.fill('Own words ' + at) }],
    painting: ['Paint', 'Synthetic art 0', painted, async at => {
      await button(studio, 'Red').tap()
      await canvas.tap({ position: { x: 12 + 30 * (at % 12), y: at < 12 ? 12 : 150 } })
    }],
  }
  const met = new Set()
  let drafts = 0
  for (const [width, height] of [[1920, 1080], [1280, 720]]) {
    await page.setViewportSize({ width, height })
    for (const [kind, [to, item, draft, make]] of Object.entries(kinds)) for (const name of ['Edit', 'Edit a copy']) {
      let at = [0.5, 0.5]
      for (const after of [0, 450, 700]) {
        await tab(to).tap()
        await make(drafts++)
        const own = await draft(), key = button(studio, name)
        await (await choose(item)).tap()
        await key.waitFor()
        await pass(1000)
        const box = await key.boundingBox(), place = await first(key, at), before = await sent()
        await (kind === 'words' ? words : canvas).waitFor()
        const opened = await draft()
        assert.notEqual(opened, own)
        // Once with one tap: where does another key come up, best of all "Clear"?
        if (!after) {
          const keys = await page.evaluate(({ x, y, width, height }) => [0.1, 0.3, 0.5, 0.7, 0.9].flatMap(down => [0.3, 0.5, 0.7].flatMap(across => {
            const key = document.elementFromPoint(x + width * across, y + height * down)?.closest('button:enabled')
            return key ? [[key.innerText.trim() || key.ariaLabel, [across, down]]] : []
          })), box)
          const [lies, where] = keys.find(([name]) => name === 'Clear') ?? keys[0] ?? []
          if (where) met.add(lies.replace(/ \d+$/, '')), at = where
        } else await again(place, after)
        const said = [width, kind, name, after].join(' ')
        assert.deepEqual([await sent(), await draft()], [before, opened], said)
        // Any other key works at once.
        await undo.tap()
        assert.equal(await draft(), own, said)
      }
    }
  }
  assert.ok(met.has('Synthetic idea') && met.has('Clear'), 'or this proves nothing: ' + [...met])

  // The name that was typed under "Save…" comes back with its words.
  await tab('Words').tap()
  await words.fill('Own words with a name')
  const naming = compose.getByLabel('Name in the library')
  await button(compose, 'Save…').tap()
  await naming.fill('Synthetic name')
  await (await choose('Synthetic rule 0')).tap()
  await button(studio, 'Edit a copy').tap()
  await words.waitFor()
  await undo.tap()
  assert.deepEqual([await words.inputValue(), await naming.inputValue()], ['Own words with a name', 'Synthetic name'])
  await naming.fill('')
  await button(compose, 'Save…').tap()

  // What is tapped on purpose takes them away no more than that: each "Undo" goes one step further back, and round to the first again.
  await tab('Words').tap()
  await words.fill('Own words')
  await (await choose('Synthetic rule 0')).tap()
  await button(studio, 'Edit').tap()
  await button(studio, 'Synthetic idea 0').tap()
  await id('board-note').getByText('AI is writing').waitFor()
  await button(studio, 'Synthetic words').tap()
  await tab('Paint').tap()
  for (const x of [8, 60]) await canvas.tap({ position: { x, y: 100 } })
  await tab('Words').tap()
  const back = []
  while (back.length < 9 && back.at(-1) !== 'Own words') {
    await undo.tap()
    back.push(await words.inputValue())
  }
  assert.deepEqual(back.slice(-2), ['Synthetic rule 0', 'Own words'])
  await compose.getByText('Changes “').waitFor({ state: 'detached' })
})

/** A tap on the list that is shown already never empties it: it goes back to the first page, and the filter stays. */
async function shelves(wall) {
  const { id } = wall
  await checkCard(wall, 'board', 'board', body => body.op === 'library'
    ? { page: body.page, pages: 2, // The last page is the shorter one, as it mostly is.
      items: (body.page ? 'e' : 'efab').split('').map((id, at) => ({ item: id.repeat(24), name: `Synthetic ${body.category} ${body.page + 1} ${at ? `more ${at}` : body.creator || 'Everyone'}`, by: 'Guest', rating: 3, note: '', frame: null, live: null })),
      filters: [{ key: 'creator', label: 'Creator', value: body.creator, options: [['', 'Everyone'], ['Guest', 'Guest']] }] }
    : { board: { rev: 'a'.repeat(24), source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false },
      grants: ['library'], ai: desk, creators: ['Guest'], library: { message: 2, art: 2 }, autos: [] }, async calls => {
    await button(id('board-tabs'), 'Library').tap()
    const studio = id('board-studio'), items = id('board-library').getByRole('button')
    for (const [name, category] of [['Artwork', 'art'], ['Messages', 'message']]) {
      const chosen = studio.getByRole('group', { name: 'Library', exact: true }).getByRole('button', { name })
      await chosen.tap()
      for (const creator of ['', 'Guest']) {
        await studio.getByLabel('Creator', { exact: true }).selectOption(creator)
        const first = items.filter({ hasText: `Synthetic ${category} 1 ${creator || 'Everyone'}` })
        await first.waitFor()
        await chosen.tap()
        assert.equal(await first.count(), 1, `${name} stays, with the filter “${creator}”`)
        const key = button(studio, 'Next'), { y } = await key.boundingBox()
        await key.tap()
        await items.filter({ hasText: `Synthetic ${category} 2` }).waitFor()
        assert.equal((await key.boundingBox()).y, y, '“Next” stays under the finger on a shorter page')
        await chosen.tap()
        await first.waitFor()
        const { page, creator: by } = calls().at(-1)
        assert.deepEqual({ page, by }, { page: 0, by: creator })
        assert.equal(await studio.getByLabel('Creator', { exact: true }).inputValue(), creator)
      }
      await studio.getByLabel('Creator', { exact: true }).selectOption('')
      await items.filter({ hasText: `Synthetic ${category} 1 Everyone` }).waitFor()
    }
  })
}

/** An answer the sheet cannot draw, such as an automation without its fields, costs that sheet its content and nothing else. */
async function faultyBoard(wall) {
  const { id, page } = wall
  const rev = 'a'.repeat(24)
  await checkCard(wall, 'board', 'board', () => ({
    board: { rev, source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false }, grants: ['schedule'], ai: desk,
    autos: [{ auto: 'rotation', name: 'Synthetic rotation', rev, on: false, settings: { rotation_floor_minutes: 5 } }],
  }), async () => {
    // The sheet is drawn beside the cards, inside the same layer.
    const home = page.locator('.home-layer .wide')
    const cards = home.locator('[data-testid^="group-"]')
    const before = await cards.count()
    assert.ok(before > 5, 'Home is behind the sheet')
    await button(id('board-tabs'), 'Automations').tap()
    await button(id('board-automations'), 'Synthetic rotation settings').tap()
    const fault = id('detail').getByRole('alert')
    await fault.getByText('Everything else keeps working.').waitFor()
    assert.equal(await cards.count(), before, 'every card of Home stays')
    assert.equal(await home.getByRole('alert', { includeHidden: true }).count(), 0)
    await fault.getByRole('button', { name: 'Try again' }).tap()
    await button(id('board-tabs'), 'Automations').waitFor()
    assert.equal(await fault.count(), 0)
  })
}

async function countdown(wall) {
  const { id } = wall
  const revision = 'a'.repeat(24)
  let saved = false
  let answer
  const held = new Promise(resolve => { answer = resolve })
  await checkCard(wall, 'countdown', 'timers', async body => {
    await held
    if (body.op === 'interval') saved = true
    return { ...countdownForm, revision: saved ? 'b'.repeat(24) : revision, seconds: saved ? 31 : 30, rows: [], canAdd: true, ...(saved && { said: 'Interval saved.' }) }
  }, async calls => {
    // The button is there before the answer, and the answer moves nothing below it.
    const manage = id('countdown-manage')
    await manage.waitFor()
    assert.ok(await manage.isDisabled(), 'no countdown can be managed before the answer')
    await id('detail').evaluate(async sheet => { await Promise.allSettled(sheet.getAnimations().map(each => each.finished)) })
    const place = () => id('countdown-detail').evaluate(page => page.getBoundingClientRect().y)
    const before = await place()
    answer()
    await wall.page.waitForFunction(() => !document.querySelector('[data-testid=countdown-manage]')?.disabled)
    assert.equal(await place(), before, 'the countdown stays where it opened')
    await manage.tap()
    const editor = id('countdown-editor')
    const save = button(editor, 'Save interval')
    assert.ok(await save.isDisabled())
    await editor.getByRole('slider').press('ArrowRight')
    await save.tap()
    await editor.getByText(/Interval saved/).waitFor()
    assert.ok(await save.isDisabled())
    assert.deepEqual(calls(), [read, read, { op: 'interval', revision, seconds: 31 }])
  })
  // Refused for good. A read that only fails is asked again: see sheet-return.cjs.
  await checkCard(wall, 'countdown', 'timers', () => 403, async () => {
    await id('countdown-detail').waitFor()
    await id('countdown-manage').waitFor({ state: 'detached' })
  })
}

async function timer(wall, spectator, send) {
  const { id } = wall
  const episode = 'c'.repeat(32)
  const slots = [
    { slot: 1, state: 'paused', episode, actions: ['add', 'cancel'] },
    ...[2, 3].map(slot => ({ slot, state: 'idle', episode: null, actions: [] })),
  ]
  await homeTimer(wall, slots, () => send('week pause'))
  for (const display of [wall, spectator]) {
    await display.id('group-timers').locator('[data-status="paused"]').waitFor()
  }
  const viewerRequests = []
  const deny = route => {
    viewerRequests.push(route.request().method())
    return route.fulfill({ status: 403, body: '' })
  }
  await spectator.page.route(endpoint, deny)
  try {
    await spectator.id('group-timers').tap()
    await spectator.id('timer-view-only').waitFor()
    assert.equal(await spectator.id('timer1-cancel').count(), 0)
    await back(spectator)
    assert.deepEqual(viewerRequests, [], 'a viewer never asks for timer grants')
  } finally {
    await spectator.page.unroute(endpoint, deny)
  }

  await checkCard(wall, 'timer', 'timers', body => body.op === 'read' ? { slots } : 409, async calls => {
    // The second tap of a double tap does not answer the question. One half a second later does.
    await wall.page.locator('.sheet-exit').waitFor({ state: 'detached' })
    const { x, y, width, height } = await id('timer1-cancel').boundingBox()
    for (let taps = 0; taps < 2; taps++) await wall.page.touchscreen.tap(x + width / 2, y + height / 2)
    await id('timer1-note').filter({ hasText: 'Tap again to cancel' }).waitFor()
    await wall.page.waitForTimeout(500)
    assert.deepEqual(calls(), [], 'nothing is asked before a press is to be sent')
    await id('timer1-cancel').tap()
    await id('timer1-note').filter({ hasText: 'Timer changed. Check it and try again.' }).waitFor()
    await wall.page.locator('[data-testid="timer1-cancel"]:enabled').waitFor()
    assert.deepEqual(calls(), [read, { op: 'cancel', slot: 1, episode }])
  })
}

/** The row on Home: every tap is sent once and in order, however fast, and Cancel takes two taps. */
async function homeTimer({ id, page }, slots, start) {
  const sent = []
  let asked = 0
  let held
  let episode = slots[0].episode
  const intercept = async route => {
    const { name, body } = route.request().postDataJSON()
    if (name === 'timer') asked += 1
    if (body.op !== 'read') sent.push(body)
    // The first answer waits until the taps after it are made.
    if (sent.length === 1 && !held) await new Promise(resolve => { held = resolve })
    if (body.op === 'add') episode = String(sent.length).repeat(32)
    await route.fulfill({ json: { confirmed: body.op !== 'read', slots: [{ ...slots[0], episode }, ...slots.slice(1)] } })
  }
  await page.route(endpoint, intercept)
  try {
    await start()
    const add = id('timer1-tile-add')
    await page.locator('[data-testid="timer1-tile-add"]:enabled').waitFor()
    assert.equal(asked, 0, 'the buttons are there without a question')
    // The code that sends loads with the first of these.
    for (let taps = 0; taps < 3; taps += 1) await add.tap()
    await add.filter({ hasText: '+3 min' }).waitFor()
    const { x, y, width, height } = await id('timer1-tile-cancel').boundingBox()
    for (let taps = 0; taps < 2; taps++) await page.touchscreen.tap(x + width / 2, y + height / 2)
    assert.match(await id('timer1-tile-cancel').innerText(), /Tap again/)
    assert.equal(sent.length, 1, 'one request at a time')
    held()
    await add.filter({ hasText: '+1 min' }).waitFor()
    assert.equal(await id('detail').count(), 0, 'a button on Home does not open the sheet')
    // Three seconds without the second tap, and nothing is ended. The second tap of a double tap is none.
    await id('timer1-tile-cancel').filter({ hasNotText: 'Tap again' }).waitFor()
    assert.deepEqual(sent, [slots[0].episode, '1'.repeat(32), '2'.repeat(32)].map(episode => ({ op: 'add', slot: 1, episode })))
  } finally {
    held?.()
    await page.unroute(endpoint, intercept)
  }
}

async function alarm(wall, spectator, send) {
  const { id, page, observed } = wall
  const epoch = String(observed.current().epoch)
  const calls = []
  const episode = 'd'.repeat(32)
  const slots = [
    { slot: 1, state: 'paused', episode: 'c'.repeat(32), actions: ['add', 'cancel'] },
    { slot: 2, state: 'idle', episode: null, actions: [] },
    { slot: 3, state: 'ringing', episode, actions: ['stop'] },
  ]
  const intercept = async route => {
    const request = route.request()
    const payload = request.postDataJSON()
    calls.push({ method: request.method(), epoch: request.headers()['x-panel-epoch'], payload })
    if (payload.body.op === 'read') return route.fulfill({ json: { slots } })
    if (calls.filter(call => call.payload.body.op !== 'read').length === 1) {
      return route.fulfill({ status: 409, body: '' })
    }
    const idle = { slot: 3, state: 'idle', episode: null, actions: [] }
    await route.fulfill({ json: { confirmed: true, slots: [...slots.slice(0, 2), idle] } })
  }
  const viewerRequests = []
  const deny = route => {
    viewerRequests.push(route.request().method())
    return route.fulfill({ status: 403, body: '' })
  }
  await page.route(endpoint, intercept)
  await spectator.page.route(endpoint, deny)
  try {
    // A ring arriving while the tab is hidden needs a fresh read on
    // return, even when the WebSocket and its epoch have stayed alive.
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: true })
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await send('week ring')
    await id('group-timers').locator('[data-status="ringing"]').waitFor()
    assert.equal(calls.length, 0)
    await page.evaluate(() => {
      delete document.hidden
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await spectator.id('group-timers').locator('[data-status="ringing"]').waitFor()
    assert.equal(await spectator.id('timer3-tile-stop').count(), 0)
    await spectator.id('group-timers').tap()
    await spectator.id('timer-view-only').waitFor()
    assert.equal(await spectator.id('timer-sound').count(), 0)
    await back(spectator)
    const stop = page.locator('[data-testid="timer3-tile-stop"]:enabled')
    await stop.waitFor()
    assert.equal(await id('alarm-sound').innerText(), 'Turn on sound')
    assert.equal(await spectator.id('alarm-sound').count(), 0)
    await id('timer-details').tap()
    await page.locator('[data-testid="timer3-stop"]:enabled').waitFor()
    await back(wall)
    await stop.waitFor()
    assert.deepEqual(calls, [], 'opening and closing details asks and writes nothing')
    await stop.tap()
    await stop.filter({ hasText: 'Timer changed' }).waitFor()
    assert.equal(await id('detail').count(), 0, 'a single Stop tap stays on Home')
    const write = { op: 'stop', slot: 3, episode }
    assert.deepEqual(calls.map(call => call.payload.body), [read, write])
    // A fresh tap on a valid ring sends one more stop. The report remains
    // visible and disabled until the authoritative indicator turns off.
    await single(stop)
    await page.locator('[data-testid="timer3-tile-stop"]:disabled[aria-busy="false"]').waitFor()
    const bodies = [read, write, read, write]
    assert.deepEqual(calls, bodies.map(body => ({ method: 'POST', epoch, payload: { name: 'timer', body } })))
    assert.deepEqual(viewerRequests, [], 'ringing gives a viewer no controls or permission reads')
    await send('week silence')
    await id('timer3-tile-stop').waitFor({ state: 'detached' })
  } finally {
    await spectator.page.unroute(endpoint, deny)
    await page.unroute(endpoint, intercept)
  }
}

// The kitchen display, known by its address, sounds a ring that nobody asked it to. Another screen never does.
async function chime(wall, spectator, send) {
  const { id, page, observed } = wall
  const listen = display => display.page.evaluate(() => {
    window.testBells = 0
    const start = window.OscillatorNode.prototype.start
    window.OscillatorNode.prototype.start = function (...when) { window.testBells += 1; return start.apply(this, when) }
  })
  const moved = async (step, named) => {
    const { epoch } = observed.current()
    await send('week ' + step)
    const snapshot = await observed.wait('received', message => message.type === 'snapshot' && message.epoch > epoch, step)
    assert.equal(snapshot.cards.includes('chime'), named)
  }
  const kept = () => page.evaluate(() => localStorage.getItem('panel.timer-chime.v1'))
  await listen(wall)
  await listen(spectator)
  assert.equal(await kept(), null)
  assert.ok(!observed.current().cards.includes('chime'), 'the tracker names another address at first')
  await moved('chime_here', true)
  await send('week ring')
  await page.waitForFunction(() => window.testBells > 0)
  assert.deepEqual([await id('alarm-sound').count(), await kept()], [0, null], 'nobody had to turn it on')
  await spectator.id('group-timers').locator('[data-status="ringing"]').waitFor()
  await send('week silence')
  await id('timer3-tile-stop').waitFor({ state: 'detached' })
  // The display got another address, and this one is not the kitchen any more.
  await moved('chime_away', false)
  const before = await page.evaluate(() => window.testBells)
  await send('week ring')
  await id('alarm-sound').filter({ hasText: 'Turn on sound' }).waitFor()
  assert.equal(await page.evaluate(() => window.testBells), before)
  assert.equal(await spectator.page.evaluate(() => window.testBells), 0)
  await send('week silence')
  await id('timer3-tile-stop').waitFor({ state: 'detached' })
}

/**
 * The question sends nothing, so it holds no display. It stays with its notice while the displays turn, and however the
 * sheet is closed under it, they go on turning. The answer names the notice as Home's own button does.
 */
async function notices(wall, spectator, send, { room }) {
  const { id, page } = wall
  let paused = false, status = 409, gone
  const reply = async body => {
    if (body.op === 'pause') paused = body.paused
    if (body.op === 'clear' && status) return status
    if (body.op === 'clear') await gone?.()
    return { paused, notice: { text: 'Recycling day', token: 'd'.repeat(32), dismissible: true } }
  }
  const clear = { op: 'clear', text: 'Recycling day', createdAt: null }
  const question = id('notice-confirm').getByText('Recycling day')
  const shown = id('notice-detail').locator('[aria-hidden=false]').getByTestId('notice-text')
  const following = () => id('notice-detail').locator('article').getAttribute('data-view')
  const note = words => id('notice-action-note').filter({ hasText: words }).waitFor()
  const ask = async () => {
    await single(id('notice-dismiss'))
    await question.waitFor()
  }
  await checkCard(wall, 'notice', 'notifications', reply, async calls => {
    await ask()
    assert.equal(await following(), 'live', 'a question alone holds nothing')
    await send('week rotate')
    // Playwright sees it once the display has: the note of the picture tells that another one is on the displays now.
    await id('notice-detail').locator('[aria-hidden=false]').getByTestId('notice-inactive').waitFor()
    assert.deepEqual([await question.count(), await shown.innerText(), await following()], [1, 'Recycling day', 'browse'])
    await single(id('notice-dismiss-confirm'))
    await note('Nothing was dismissed. The display changed first, or this notice is about to end.')
    assert.deepEqual(calls(), [read, clear])
    await shown.filter({ hasText: 'Delivery expected' }).waitFor()
    await send('week notice_restore')
    await shown.filter({ hasText: 'Recycling day' }).waitFor()
    await ask()
    await single(id('notice-keep'))
    await question.waitFor({ state: 'detached' })
    // The notice goes while the question stands. The sheet says so in one place, also to whoever stayed on that notice.
    await id('notice-hold').tap()
    await ask()
    await send('week notice_drop')
    await note('This notice is no longer there, so nothing was dismissed.')
    assert.equal(await id('notice-lost').count(), 0)
    await send('week notice_restore')
    await shown.filter({ hasText: 'Recycling day' }).waitFor()
    assert.deepEqual(calls(), [read, clear])
    // The notice leaves the list before the answer comes. That is what was asked for, and no loss.
    status = undefined
    let lost
    gone = async () => {
      await send('week notice_drop')
      await id('notice-position').filter({ hasText: 'of 2' }).waitFor()
      lost = await id('notice-lost').count()
    }
    await ask()
    await single(id('notice-dismiss-confirm'))
    await note('Dismissed on every display.')
    assert.deepEqual([calls(), lost, await id('notice-lost').count()], [[read, clear, clear], 0, 0])
    gone = undefined
    await send('week notice_restore')
    await shown.filter({ hasText: 'Recycling day' }).waitFor()
    for (const [how, close] of Object.entries({
      Close: () => back(wall), 'a tap beside it': () => page.locator('main > .scrim').tap({ position: { x: 8, y: 8 } }),
      'a swipe': () => flickCloses(wall), 'a swipe from its handle': () => flickCloses(wall, true),
    })) {
      await ask()
      const { length } = calls()
      await close()
      await id('detail').waitFor({ state: 'detached' })
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
      assert.deepEqual([paused, calls().slice(length)], [false, []], `closed by ${how}, the question leaves the displays turning`)
      await id('group-notifications').tap()
    }
  })
  // On the way to a room no request of Home counts any more. An answer that was given goes out before that, once.
  const sent = []
  const intercept = async route => {
    const { name, body } = route.request().postDataJSON()
    if (name === 'notice') sent.push(body)
    return route.fulfill({ json: name === 'notice' ? await reply(body) : { players: [] } })
  }
  await page.route(endpoint, intercept)
  for (const answers of [false, true]) {
    sent.length = 0
    await id('group-notifications').tap()
    await ask()
    if (answers) await single(id('notice-dismiss-confirm'))
    await page.evaluate(to => { location.hash = '#/' + to }, room)
    await id('panel-room').waitFor()
    await id('panel-room').getByTestId('back').tap()
    await id('group-notifications').waitFor()
    await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    assert.deepEqual([paused, sent], [false, answers ? [read, clear] : [read]], 'a room opens over the question')
  }
  // With the link goes the question. The sheet then follows the displays again.
  await id('group-notifications').tap()
  await ask()
  await send('week rotate')
  await id('notice-live').waitFor()
  await send('disconnect')
  await question.waitFor({ state: 'detached' })
  await shown.filter({ hasText: 'Delivery expected' }).waitFor()
  await id('notice-dismiss').waitFor()
  await back(wall)
  await send('week notice_restore')
  await page.unroute(endpoint, intercept)
  return 1
}

// Home's button means the notice on screen. The publisher's newest can still be waiting for its picture.
async function lateNotice(wall, send) {
  const { id, page } = wall
  const art = '**/assets/art/*'
  const shown = id('group-notifications').locator('[aria-hidden=false] [data-testid=notice-glance]')
  const calls = []
  const intercept = route => {
    const { name, body } = route.request().postDataJSON()
    if (name === 'notice') calls.push(body)
    return route.fulfill({ json: {} })
  }
  const never = () => {}
  await shown.filter({ hasText: 'Recycling day' }).waitFor()
  await page.route(art, never)
  await page.route(endpoint, intercept)
  try {
    const asked = page.waitForRequest(request => request.url().includes('/assets/art/'))
    await send('week notice_new')
    await asked
    // Long enough for a card that goes by the publisher to take the new one for settled.
    await page.waitForTimeout(1000)
    assert.equal((await shown.innerText()).trim(), 'Recycling day')
    const sent = page.waitForRequest(request => request.url().endsWith('/assets/card-actions') && request.postDataJSON().name === 'notice')
    await id('notice-clear').tap()
    // The request event can come before the route above has noted the call. Its answer cannot.
    await (await sent).response()
    assert.deepEqual(calls, [{ op: 'clear', text: 'Recycling day', createdAt: null }])
    // News does not wait for its picture for long. This one never comes, and the words do.
    await shown.filter({ hasText: 'Side gate open' }).waitFor({ timeout: 4000 })
    assert.equal(await id('group-notifications').locator('[aria-hidden=false] img').count(), 0)
  } finally {
    await page.unroute(endpoint, intercept)
    await page.unroute(art, never)
    await send('week notice_restore')
  }
}

/**
 * What was pressed on Home goes out once, whatever covers Home before its turn comes: another sheet, or a room. The
 * room is asked for at once. From then on the gateway takes only the commands that the display has named with that.
 * So a door that moves can be stopped meanwhile.
 */
async function leaving(wall, send, { room, garage }) {
  const { id, page, observed } = wall
  const model = Object.values(observed.current().model)
  const films = model.find(entry => entry.movieRows).movieRows.map((row, at) => ({ ...row, key: String(at).padStart(24, 'e'), liked: false }))
  const [film] = films.filter(({ category }) => category === 'in_theaters')
  const timers = [{ slot: 1, state: 'paused', episode: 'c'.repeat(32), actions: ['add', 'cancel'] },
    ...[2, 3].map(slot => ({ slot, state: 'idle', episode: null, actions: [] }))]
  const player = {
    home: Object.entries(observed.current().model).find(([, { group }]) => group === 'music')[0], id: 'item_' + 'a'.repeat(24),
    revision: '1'.repeat(32), label: 'Kitchen', state: 'playing', title: 'Paper Sails', artist: null, percent: 40, muted: false,
    actions: ['previous', 'pause', 'next', 'volume', 'mute'],
  }
  const event = {
    title: 'Family picnic', location: '', notes: '', start: '2028-02-29', end: '2028-03-01', day: 'Tue, Feb 29, 2028', when: 'All day',
    rank: 0, recurring: false, repeat: '', rule: '', revision: 'b'.repeat(32), edit: true, remove: true,
  }
  const month = calendarPage({
    start: '2028-01-30', end: '2028-03-05', scopes: [], repeats: [['', 'Never']], weekdays: [], ends: [], into: [['family', 'Family']],
    calendars: [{ source: 'family', label: 'Family', available: true, create: true, revision: event.revision, events: [event] }],
  })
  const answer = {
    timer: () => ({ confirmed: true, slots: timers }), notice: () => ({ paused: false }),
    music: ({ op }) => op === 'read' ? { players: [player] } : { sent: true },
    calendar: ({ op }) => op === 'read' ? month : { confirmed: true, text: 'Done.' },
    movie: ({ op }) => op === 'detail' ? { key: film.key, facts: {}, showtimes: { note: '', days: [] } }
      : { titles: films, hidden: [], updated: null, actions: ['detail', 'like', 'dismiss'] },
  }
  const views = () => observed.messages('sent', 'view')
  let sent = [], slow = [], answered = 0, rooms
  const intercept = async route => {
    const { name, body } = route.request().postDataJSON(), number = Number(route.request().headers()['x-panel-command'])
    const [left] = views().slice(rooms)
    if (left && !left.given?.includes(number)) return route.fulfill({ status: 403 })
    if (!['read', 'detail'].includes(body.op)) sent.push(name + ' ' + body.op)
    if (slow[0] === body.op) await page.waitForTimeout(slow[1])
    answered++
    await route.fulfill({ json: answer[name](body) })
  }
  const covers = {
    async sheet() {
      await id('group-weather').tap()
      await id('detail').waitFor()
      return () => back(wall)
    },
    async room(press) {
      const { epoch } = observed.current()
      await page.evaluate(to => { location.hash = '#/' + to }, room)
      await observed.wait('sent', message => message.type === 'view' && views().indexOf(message) >= rooms, 'the room asked for')
      // A Like goes out and is answered while the details still load. All the others have not ended yet.
      assert.equal(!!views()[rooms].given, press !== 'movie like', press + ' and the room')
      return async () => {
        await observed.wait('received', message => message.type === 'snapshot' && message.viewId === room && message.epoch > epoch, 'the room after it')
        await wall.visit('home')
      }
    },
  }
  const presses = {
    'timer add,timer add': [['read', 700], async () => {
      for (let taps = 0; taps < 2; taps++) await id('timer1-tile-add').tap()
    }],
    // The first press on the card finds out first which speaker it is.
    'music mute': [['read', 700], () => id('group-music').getByTestId('music-mute').tap()],
    'movie dismiss': [['read', 700], async () => {
      // The answer to the last one stands there until the list comes without the film.
      if (await id('movie-tile-keep').count()) await button(id('group-movies'), 'Close').tap()
      await id('movie-tile-dismiss').first().tap()
      await single(id('movie-tile-yes'))
    }],
    'notice show,notice clear': [['show', 1500], async () => {
      await button(id('group-notifications'), 'Next').tap()
      await page.waitForTimeout(750) // a notice that has just come up takes no dismissal
      await id('notice-clear').tap()
    }],
    // Its details are still on their way.
    'movie like': [['detail', 700], async () => {
      await id('group-movies').getByRole('button', { name: 'All movies and shows' }).tap()
      await id('movie-shelf-in_theaters').getByText(film.title, { exact: true }).tap()
      await id('movie-like').tap()
      await back(wall)
    }],
    'calendar delete': [['delete', 1500], async () => {
      await id('calendar-open').tap()
      await id('calendar-day-2028-02-29').tap()
      await button(id('calendar-browser'), 'Family picnic').tap()
      await button(id('calendar-editor'), 'Delete…').tap()
      await single(id('calendar-submit'))
      await back(wall)
    }],
    // The same key as "notice clear", from the sheet. The gateway holds the notice first and then clears it.
    'notice clear': [['clear', 1500], async () => {
      await id('group-notifications').tap()
      await single(id('notice-dismiss'))
      await single(id('notice-dismiss-confirm'))
      await back(wall)
    }],
  }
  await send('week pause')
  await page.locator('[data-testid="timer1-tile-add"]:enabled').waitFor()
  await page.route(endpoint, intercept)
  try {
    for (const [expected, [late, press]] of Object.entries(presses)) {
      // A press in a sheet has that sheet closed over it already.
      for (const [cover, go] of Object.entries(covers).slice(/timer|like|calendar|^notice clear/.test(expected) ? 1 : 0)) {
        sent = []
        slow = late
        rooms = views().length
        await press()
        const uncover = await go(expected)
        for (let wait = 0; sent.length < expected.split(',').length && wait < 40; wait++) await page.waitForTimeout(100)
        assert.equal(sent.join(), expected, `${cover} opened meanwhile`)
        slow = []
        await uncover()
      }
    }
    await send('controls door opening 40')
    sent = []
    slow = ['add', 2800]
    rooms = views().length
    await id('timer1-tile-add').tap()
    for (let wait = 0; !sent.length && wait < 40; wait++) await page.waitForTimeout(50)
    const before = answered
    await page.evaluate(to => { location.hash = '#/' + to }, room)
    await observed.wait('sent', message => message.viewId === room && views().indexOf(message) >= rooms, 'the room asked for')
    await page.evaluate(() => { location.hash = '#/' })
    await id('panel-room').waitFor({ state: 'detached' })
    await id('group-garage').tap()
    await id('detail-' + garage.key).locator('[data-op="stop_door"]:enabled').waitFor()
    assert.deepEqual([sent, answered], [['timer add'], before], 'Stop is on while the timer still waits for its answer')
    await back(wall)
    await send('controls door closed 0')
    // The card follows the displays again, as whoever comes next finds it.
    await button(id('group-notifications'), 'Play').tap()
    await button(id('group-notifications'), 'Pause').waitFor()
  } finally {
    await page.unroute(endpoint, intercept)
  }
}

async function movies(wall) {
  const { id } = wall
  const key = 'e'.repeat(24)
  const title = { key, category: 'in_theaters', title: 'Paper Birds', year: '2026', liked: false }
  const date = await wall.page.evaluate(() => new Date(Date.now() + 86_400_000).toISOString().slice(0, 10))
  let hidden = false
  await checkCard(wall, 'movie', 'movies', body => {
    if (body.op === 'detail') return {
      key, facts: { summary: 'A test screening.' },
      showtimes: { note: '', days: [{ date, theaters: [{ name: 'Local cinema', times: ['6:15 PM'] }] }] },
    }
    if (body.op === 'like') title.liked = body.on
    if (body.op === 'dismiss') hidden = true
    if (body.op === 'restore') hidden = false
    if (body.op === 'refresh') return 429
    return {
      titles: hidden ? [] : [title], hidden: hidden ? [{ ...title, art: null, note: '2026' }] : [], updated: null,
      actions: ['detail', 'like', 'dismiss', 'restore', 'refresh'],
    }
  }, async calls => {
    await id('movie-refresh').waitFor()
    await id('movie-shelf-in_theaters').getByText(title.title, { exact: true }).tap()
    await id('movie-showtimes').getByText('6:15 PM').waitFor()
    assert.equal(await id('movie-summary').innerText(), 'A test screening.')
    await id('movie-like').tap()
    await button(id('movie-title'), 'Liked').waitFor()
    await id('movie-dismiss').tap()
    await single(id('movie-keep'))
    assert.deepEqual(calls(), [read, { op: 'detail', key }, { op: 'like', key, on: true }])
    await single(id('movie-dismiss'))
    await id('movie-dismiss-yes').tap()
    await id('movie-hidden').tap()
    await button(id('movie-detail'), 'Restore Paper Birds').tap()
    await id('movie-tools').getByText('Restored.', { exact: true }).waitFor()
    const heart = id('movie-shelf-like')
    assert.equal(await heart.getAttribute('aria-pressed'), 'true')
    await heart.tap()
    await id('movie-detail').locator('[data-testid="movie-shelf-like"][aria-pressed="false"]').waitFor()
    await id('movie-shelf-dismiss').tap()
    await id('movie-keep').tap()
    assert.equal(hidden, false)
    await id('movie-back').tap()
    await id('movie-refresh').tap()
    await id('movie-tools').getByText('The lists were refreshed within the last minute.').waitFor()
    assert.deepEqual(calls().slice(3), [{ op: 'dismiss', key }, { op: 'restore', key }, { op: 'like', key, on: false }, { op: 'refresh' }, read])
  })
}

/** A menu can be slow, late or never come. The buttons stay in place, and a tap is sent once. */
async function lunch(wall, send) {
  const { id, page } = wall
  const sheet = id('detail')
  const part = name => sheet.locator(`[data-testid^="lunch-${name}-"]`)
  const [older, newer, settings, heading] = ['load-previous', 'load-next', 'settings', 'month'].map(part)
  const [back, on] = ['previous', 'next'].map(part)
  const line = sheet.getByRole('status')
  const [year, month] = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' }).format(new Date()).split('-').map(Number)
  let steps = 0
  let refused = false
  const at = () => new Date(Date.UTC(year, month - 1 + steps)).toISOString().slice(0, 7)
  const report = extra => ({ revision: at(), months: [{ title: 'West', month: at(), previous: true, next: true }], ...extra })
  // Every answer that takes time is held until the check gives it.
  const asked = []
  let heard
  const answer = async (value, moved = 0) => {
    if (!asked.length) await new Promise(resolve => { heard = resolve })
    steps += moved
    asked.shift()(typeof value === 'number' ? value : report(value))
  }
  const greyed = async (keys = [older, newer]) => {
    for (const key of keys) assert.ok(await key.isDisabled(), 'a button is grey in place')
    assert.ok(await settings.isDisabled(), 'Settings stay in place')
    // A second tap lands on a grey button and sends nothing.
    await newer.tap({ force: true })
  }
  const shows = async () => {
    await page.locator('[data-testid^="lunch-load-next-"]:enabled').waitFor()
    assert.equal(await heading.getAttribute('data-month'), at())
    assert.ok(await settings.isEnabled())
  }
  const waiting = { waiting: true, note: 'The menu is still on its way.' }
  const more = (direction = 'next') => ({ op: 'month', revision: at(), school: 'West', direction })
  const wait = { op: 'read', wait: true }
  const sent = [read]
  await send('week ok')
  await checkCard(wall, 'lunch', 'lunch', body => {
    if (body.op === 'read' && !body.wait) return refused ? 403 : report()
    return new Promise(resolve => {
      asked.push(resolve)
      heard?.()
    })
  }, async calls => {
    await button(sheet, 'West').tap()
    // There at once.
    sent.push(more())
    await newer.tap()
    await answer({}, 1)
    await shows()
    assert.equal(await line.count(), 0)
    // Slow: the month says so and the arrows are grey until it is there.
    sent.push(more('previous'))
    await older.tap()
    await line.filter({ hasText: 'Loading menu…' }).waitFor()
    await sheet.locator('.lunch-month[aria-busy="true"]').waitFor()
    await greyed([older, newer, back, on])
    await answer({}, -1)
    await shows()
    // Late: the line changes, another view can be opened, and the menu appears by itself.
    sent.push(more(), wait, wait)
    await newer.tap()
    await answer(waiting)
    await line.filter({ hasText: waiting.note }).waitFor()
    await sheet.locator('.lunch-month[aria-busy="false"]').waitFor()
    await greyed()
    await part('tabs').getByRole('button').first().tap()
    await part('week').waitFor()
    await answer(waiting)
    await line.filter({ hasText: waiting.note }).waitFor()
    await button(sheet, 'West').tap()
    await greyed()
    await answer({}, 1)
    await shows()
    assert.equal(await line.count(), 0)
    // Late, and the person browses on meanwhile: the menu is there, and nobody is taken away from a page.
    sent.push(more(), wait)
    const reading = new Date(Date.UTC(year, month - 1)).toISOString().slice(0, 7)
    await newer.tap()
    await answer(waiting)
    await line.filter({ hasText: waiting.note }).waitFor()
    await back.tap()
    await answer({}, 1)
    await page.locator('[data-testid^="lunch-load-next-"]:enabled').waitFor()
    assert.equal(await heading.getAttribute('data-month'), reading)
    assert.equal(await line.count(), 0)
    // A week that reaches into the next month gives that month a page as well, before the one that came.
    while (await heading.getAttribute('data-month') < at()) await on.tap()
    await shows()
    // Never: the month that was there stays, and the buttons come back.
    sent.push(more(), wait)
    await newer.tap()
    await answer(waiting)
    await answer({ note: 'The menu did not arrive. Try again.' })
    await line.filter({ hasText: 'The menu did not arrive. Try again.' }).waitFor()
    await shows()
    // It comes after all: it opens by itself and the line goes.
    sent.push(read)
    steps += 1
    await send('week lunch_long')
    await page.locator(`[data-testid^="lunch-month-"][data-month="${at()}"]`).waitFor()
    await shows()
    assert.equal(await line.count(), 0)
    // Only the school a menu was sent for is dimmed.
    sent.push(more())
    await newer.tap()
    await sheet.locator('.lunch-month[aria-busy="true"]').waitFor()
    await button(sheet, 'East').tap()
    await sheet.locator('.lunch-month[aria-busy="false"]').waitFor()
    await line.filter({ hasText: 'Loading menu…' }).waitFor()
    await button(sheet, 'West').tap()
    await sheet.locator('.lunch-month[aria-busy="true"]').waitFor()
    await answer({}, 1)
    await shows()
    // A lost answer: the panel looks once, and never sends the command again.
    sent.push(more(), read)
    await newer.tap()
    await answer(504)
    await line.filter({ hasText: 'Could not confirm the new menu.' }).waitFor()
    await shows()
    // A save that is not confirmed keeps Settings, and shows the schools as they are.
    const titles = ['West', 'East', 'North']
    sent.push({ op: 'settings' }, { op: 'save', revision: at(), indices: [0, 1, 2] }, read)
    await settings.tap()
    await answer({ choices: titles.map((title, index) => ({ title, selected: index < 2 })) })
    await sheet.getByLabel('North').tap()
    // A tick that is not saved is not lost to a swipe beside the form.
    assert.equal(await sheet.locator('[data-unsaved]').count(), 1)
    await flick(wall)
    await page.waitForTimeout(500)
    assert.ok(await sheet.getByLabel('North').isChecked(), 'a school that is not saved yet is kept')
    await part('save').tap()
    await line.filter({ hasText: 'Saving schools…' }).waitFor()
    assert.ok(await part('save').isDisabled())
    await answer(504)
    await line.filter({ hasText: 'Could not confirm your school selection.' }).waitFor()
    await part('week').waitFor()
    assert.ok(await settings.isEnabled())
    await button(sheet, 'West').tap()
    // Only a refused look takes the controls away. Without them the sheet asks for itself, until it has an answer.
    sent.push(more(), read, read)
    refused = true
    await newer.tap()
    await answer(504)
    const asks = sheet.getByTestId('first-read')
    await asks.filter({ hasText: 'Lunch settings are unavailable. The panel tries again by itself.' }).waitFor()
    await line.filter({ hasText: 'Could not confirm the new menu.' }).waitFor()
    assert.equal(await newer.count() + await settings.count(), 0)
    assert.deepEqual(calls(), sent)
    refused = false
    await page.locator('[data-testid^="lunch-settings-"]:enabled').waitFor()
    assert.equal(await asks.count(), 0)
    assert.deepEqual([...new Set(calls().slice(sent.length).map(call => JSON.stringify(call)))], [JSON.stringify(read)], 'only the look is repeated')
  })
}

/** Close shares a row with the month, the week and the day. It must take a tap in every view. */
const closeReachable = ({ id }) => id('detail').getByTestId('back').tap({ trial: true })

async function calendar(wall) {
  const { id, page } = wall
  const bounds = { start: '2028-01-30', end: '2028-03-05' }
  const revision = 'b'.repeat(32)
  const event = {
    title: 'Family picnic', location: 'Park', notes: '', start: '2028-02-29', end: '2028-03-01', day: 'Tue, Feb 29, 2028', when: 'All day',
    rank: 0, recurring: true, repeat: 'Every week', rule: 'WEEKLY 1   ', revision, edit: true, remove: true,
  }
  // The gateway answers in words, whether it was saved or not.
  const unseen = 'Not confirmed. It was sent and may still appear. Trying again only checks.'
  const refusal = 'Not saved. This event is already in Family.'
  const replaces = 'Saving replaces the event. Guests are not kept.'
  const answers = [
    { confirmed: false, open: true, text: unseen }, { confirmed: false, text: refusal }, { confirmed: true, text: 'Event saved.' },
    { confirmed: false, text: 'Not saved. The calendar changed.' }, { confirmed: true, text: 'Deleted.' },
  ]
  // Two short classes one after the other, two at once, and more whole days than a day of the week has room for.
  const class_ = (title, from, to, ...place) => ({
    ...event, title, start: `2028-03-01T${from}:00-05:00`, end: `2028-03-01T${to}:00-05:00`, when: `${from} – ${to}`, time: from, recurring: false, place,
  })
  const timed = [
    class_('Swim', '09:00', '09:15', '7.69% 0% 88.46% 0%', 0.038), class_('Judo', '09:30', '10:00', '11.54% 0% 84.62% 0%', 0.038),
    class_('Piano', '14:00', '16:00', '46.15% 50% 38.46% 0%', 0.154), class_('Chess', '15:00', '16:00', '53.85% 0% 38.46% 50%', 0.077),
    ...['Trip', 'Fair', 'Camp', 'Half term'].map(title => ({ ...event, title, start: '2028-03-02', end: '2028-03-03' })),
  ]
  // A hidden calendar has no places over the hours.
  const placed = hidden => hidden.includes('family') ? timed.map(({ place, ...rest }) => rest) : timed
  let saved = false
  let lost = false
  let held
  // Held back until the row beside the month was measured while it loads.
  let first
  const measured = new Promise(resolve => first = resolve)
  await checkCard(wall, 'calendar', 'calendar', async body => {
    await measured
    if (body.op !== 'read') {
      const reply = answers.shift()
      if (reply.confirmed) saved = body.op === 'create'
      return reply
    }
    if (lost) {
      lost = false
      return 503
    }
    const week = body.view === 'week'
    await held
    return calendarPage({
      ...(week ? { view: 'week', start: '2028-02-27', end: '2028-03-05', label: 'Feb 27 – Mar 4, 2028', hours: hours(8, 21) } : bounds),
      into: [['family', 'Family'], ['tub', 'Hot tub']],
      scopes: [
        ['one', 'Only this date', 'Delete only this date?', 'Delete this date', 'Only this date changes.'],
        ['future', 'This and later', 'Delete this date and all later ones?', 'Delete this and later', 'Earlier dates stay.'],
      ],
      repeats: [['', 'Never'], ['WEEKLY', 'Weekly', 'weeks']], weekdays: ['SU', 'MO', 'TU', 'WE', 'TH', 'FR', 'SA'].map(day => [day, day]),
      ends: [['', 'Never'], ['count', 'After a number']],
      calendars: [
        { source: 'family', label: 'Family', available: true, create: true, revision, replaces, events: week ? placed(body.hidden) : saved ? [event] : [] },
        { source: 'tub', label: 'Hot tub', available: true, create: true, revision, events: [] },
      ],
    })
  }, async calls => {
    const browser = id('calendar-browser')
    const editor = id('calendar-editor')
    await browser.getByText('Loading calendar…', { exact: true }).waitFor()
    // Sideways only: the sheet may still be on its way up.
    const row = async () => Promise.all(['Week', 'Date range', '+ Add event'].map(async name => {
      const { x, width } = await button(browser, name).boundingBox()
      return [Math.round(x), Math.round(width)]
    }))
    const loading = await row()
    first()
    await button(browser, 'Hot tub').waitFor()
    assert.deepEqual(await row(), loading, 'the answer moves no button')
    assert.deepEqual(calls(), [read], 'opening the Home calendar loads the month directly')
    await closeReachable({ id })
    await button(browser, '+ Add event').tap()
    assert.equal(await editor.getByLabel('Start date', { exact: true }).inputValue(), '2028-02-01', 'an event can start from the month')
    await closeReachable({ id })
    await button(editor, 'Cancel').tap()
    await id('calendar-day-2028-02-29').tap()
    await closeReachable({ id })
    await button(browser, '+ Add event').tap()
    assert.equal(await editor.getByLabel('Start date', { exact: true }).inputValue(), '2028-02-29', 'an event starts on the open day')
    assert.ok(await id('calendar-submit').isDisabled(), 'an untitled event is incomplete')
    const title = editor.getByLabel('Title', { exact: true })
    await title.fill('Family picnic')
    await flickKeeps(wall, title, 'Family picnic', 'a swipe beside the fields keeps the event')
    await title.fill(event.title)
    await editor.getByLabel('Location', { exact: true }).fill(event.location)
    await button(editor, 'Hot tub').tap()
    await button(editor, 'Weekly').tap()
    await button(editor, 'FR').tap()
    await button(editor, 'After a number').tap()
    const form = {
      title: event.title, location: event.location, notes: '', allDay: true, start: '2028-02-29', end: '2028-02-29', from: '09:00', to: '10:00',
      repeat: 'WEEKLY', every: '1', days: ['FR'], ends: 'count', limit: '10',
    }
    const add = { op: 'create', form, into: ['family', 'tub'] }
    // The same event is asked for again until its answer is clear. A gateway that has just started then only looks for it.
    const again = { ...add, again: true }
    // The form is longer than the sheet. Its button, and what came of it, stay in view.
    const inView = async text => {
      const [frame, ...parts] = await Promise.all([browser, id('calendar-submit'), editor.getByText(text, { exact: true })].map(part => part.boundingBox()))
      for (const { y, height } of parts) assert.ok(y >= frame.y && y + height <= frame.y + frame.height + 1, text + ' is in view')
    }
    for (const [notice, sent, offline] of [
      [unseen, [add]], ['Not confirmed. Check the calendar, then try again.', [add], true], [refusal, [add, again]],
    ]) {
      if (offline) await page.route(endpoint, route => route.abort(), { times: 1 })
      await id('calendar-submit').tap()
      await editor.getByText(notice, { exact: true }).waitFor()
      await inView(notice)
      await title.scrollIntoViewIfNeeded()
      await inView(notice)
      assert.equal(await editor.getByLabel('Title', { exact: true }).inputValue(), event.title, 'what was typed stays')
      assert.equal(await editor.getByLabel('Location', { exact: true }).inputValue(), event.location, 'what was typed stays')
      assert.deepEqual(calls(), [read, ...sent])
    }
    await id('calendar-submit').tap()
    await browser.getByText('Event saved.', { exact: true }).waitFor()
    const february = { ...read, view: 'month', at: '2028-02-01' }
    assert.deepEqual(calls().slice(3), [add, february])
    await id('calendar-list').getByText('Family picnic', { exact: true }).tap()
    await button(editor, 'Delete…').tap()
    await editor.getByRole('alert').getByText('Delete only this date? This cannot be undone.').waitFor()
    assert.equal(await editor.getByText(replaces).count(), 0)
    await button(editor, 'Cancel').tap()
    await button(editor, 'Edit').tap()
    await inView(replaces)
    await button(editor, 'Cancel').tap()
    await button(editor, 'Copy…').tap()
    await title.waitFor()
    assert.equal(await editor.getByText(replaces).count(), 0, 'a copy replaces nothing')
    await button(editor, 'Cancel').tap()
    assert.equal(calls().length, 5, 'only a confirmed deletion is sent')
    await button(editor, 'Delete…').tap()
    await button(editor, 'This and later').tap()
    await editor.getByRole('alert').getByText('Delete this date and all later ones? This cannot be undone.').waitFor()
    await button(editor, 'Delete this and later').tap()
    await browser.getByText('Not saved. The calendar changed.', { exact: true }).waitFor()
    const deletion = { ...bounds, op: 'delete', source: 'family', revision, scope: 'future', confirm: true }
    assert.deepEqual(calls().slice(5), [deletion])
    assert.equal(await id('calendar-submit').count(), 1, 'a refusal keeps the event open')
    // Leaving it reads the dates again. When that fails too, the open day is hidden,
    // so the arrows must load dates instead of moving that day.
    lost = true
    await button(editor, 'Cancel').tap()
    // It comes up where Cancel was, and there the second tap of a double tap does nothing.
    await wall.page.waitForTimeout(400)
    await button(editor, 'Back to dates').tap()
    await browser.getByText(/Could not load these dates/).waitFor()
    assert.deepEqual(calls().slice(6), [february])
    await button(browser, 'Next').tap()
    await id('calendar-day-2028-02-29').waitFor()
    assert.deepEqual(calls().slice(7), [{ ...february, go: 1 }])
    assert.equal(await browser.getByText(/Not saved/).count(), 0)
    await calendarWeek(wall)
    // Off, on, off and on again before the first answer. One more read then lays the hours out for what is chosen.
    const before = calls().length
    let answer
    held = new Promise(resolve => answer = resolve)
    const reads = family => request => request.postDataJSON()?.body?.hidden?.includes('family') === !family
    const hidden = page.waitForRequest(reads(false))
    await button(browser, 'Family').tap()
    await hidden
    const shown = page.waitForResponse(response => reads(true)(response.request()))
    for (let tap = 0; tap < 3; tap++) await button(browser, 'Family').tap()
    answer()
    await shown
    await browser.locator('.slots').getByText('Swim').waitFor()
    assert.equal(calls().length, before + 2)
    assert.equal(await browser.getByText(/Calendar unavailable/).count(), 0, 'only the last tap asks')
    await button(browser, 'Month').tap()
    await id('calendar-day-2028-02-01').waitFor()
    // The handle still closes, with a field open too. Without one, free space does as well.
    await button(browser, '+ Add event').tap()
    await title.waitFor()
    for (const handle of [true, false]) {
      await flickCloses(wall, handle)
      await id('group-calendar').tap()
      await browser.waitFor()
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
    }
  })
}

/** The week by the hour, with taps on the glass where a finger lands. */
async function calendarWeek({ id, page }) {
  const browser = id('calendar-browser')
  const editor = id('calendar-editor')
  const field = name => editor.getByLabel(name).inputValue()
  await button(browser, 'Week').tap()
  await browser.getByRole('heading', { name: 'Feb 27 – Mar 4, 2028' }).waitFor()
  await closeReachable({ id })
  const spots = await browser.locator('.week').evaluate(week => {
    const box = element => element.getBoundingClientRect()
    const event = title => box([...week.querySelectorAll('.entry')].find(entry => entry.innerText.includes(title)))
    const middle = rect => [rect.x + rect.width / 2, rect.y + rect.height / 2]
    const [swim, judo, piano, chess] = ['Swim', 'Judo', 'Piano', 'Chess'].map(event)
    const day = box(week.querySelectorAll('.slots')[3])
    const hour = at => day.y + day.height * (at - 8) / 13
    const at = (rect, from, to) => Math.abs(rect.top - hour(from)) < 4 && Math.abs(rect.bottom - hour(to)) < 4
    // A quarter past eleven, in an empty hour. The short class can also be hit a little above it.
    return {
      Swim: middle(swim), Judo: middle(judo), Chess: middle(chess), above: [swim.x + 20, swim.y - 8], eleven: [day.x + day.width / 2, day.y + day.height * 3.25 / 13],
      // Each stands at its time and is as long as it lasts, a quarter of an hour as half an hour. Two at once share the day.
      placed: at(swim, 9, 9.5) && at(judo, 9.5, 10) && at(piano, 14, 16) && at(chess, 15, 16) && swim.width > day.width * .9,
      apart: piano.right <= chess.x && piano.width > day.width * .45 && chess.width > day.width * .45, target: box(week.querySelector('.day')).height,
    }
  })
  assert.ok(spots.placed && spots.apart && spots.target >= 47.5, JSON.stringify(spots))
  for (const [spot, title] of [['Swim', 'Swim'], ['above', 'Swim'], ['Judo', 'Judo'], ['Chess', 'Chess']]) {
    await page.touchscreen.tap(...spots[spot])
    await editor.getByRole('heading', { name: title, exact: true }).waitFor()
    await button(editor, 'Back to dates').tap()
  }
  await page.touchscreen.tap(...spots.eleven)
  await editor.getByRole('heading', { name: 'Add event', exact: true }).waitFor()
  assert.deepEqual([await field('Start date'), await field(/^Start time/), await field(/^End time/)], ['2028-03-01', '11:00', '12:00'], 'a new event starts in the tapped hour')
  await button(editor, 'Cancel').tap()
  // What does not fit is counted, and the count opens the day.
  await button(browser, '+2 more').tap()
  await id('calendar-list').getByText('Half term', { exact: true }).waitFor()
  assert.equal(await id('calendar-list').getByRole('article').count(), 4)
  await button(browser, 'Back to week').tap()
  await id('calendar-day-2028-02-29').tap()
  await browser.getByRole('heading', { name: 'Tue, Feb 29, 2028' }).waitFor()
  await button(browser, 'Back to week').tap()
}

/**
 * A minute after the last one, the calendar reads its dates again by itself. That reading can take long. What somebody
 * confirms meanwhile goes out at once, so it is not lost with the sheet, and the late answer brings no deleted event back.
 */
async function calendarLate(wall) {
  const { id, page } = wall
  const event = {
    title: 'Family picnic', location: '', notes: '', start: '2028-02-29', end: '2028-03-01', day: 'Tue, Feb 29, 2028', when: 'All day',
    rank: 0, recurring: false, repeat: '', rule: '', revision: 'b'.repeat(32), edit: true, remove: true,
  }
  let events = [event], held
  const month = () => calendarPage({
    start: '2028-01-30', end: '2028-03-05', scopes: [], repeats: [['', 'Never']], weekdays: [], ends: [], into: [['family', 'Family']],
    calendars: [{ source: 'family', label: 'Family', available: true, create: true, revision: event.revision, events }],
  })
  const browser = id('calendar-browser'), editor = id('calendar-editor'), confirm = id('calendar-submit')
  const day = id('calendar-day-2028-02-29'), row = button(browser, 'Family picnic')
  await page.evaluate(() => { window.__now = Date.now })
  let minutes = 0
  /** The page's clock is a minute further, and its next reading begins. The link goes by the time that really passes. */
  const quiet = async (calls, asked = calls().length) => {
    let answer
    held = new Promise(resolve => { answer = resolve })
    await page.evaluate(late => {
      Date.now = () => window.__now() + late
      document.dispatchEvent(new Event('visibilitychange'))
    }, ++minutes * 61_000)
    for (let n = 0; calls().length === asked && n < 40; n++) await page.waitForTimeout(50)
    assert.equal(calls().slice(asked).map(body => body.op).join(), 'read', 'the quiet reading is on its way')
    held = undefined
    return answer
  }
  const steps = {
    create: async () => {
      await button(browser, '+ Add event').tap()
      await editor.getByLabel('Title', { exact: true }).fill('School fair')
    },
    edit: async () => {
      await day.tap()
      await row.tap()
      await button(editor, 'Edit').tap()
      await editor.getByLabel('Title', { exact: true }).fill('School fair')
    },
    delete: async () => {
      await day.tap()
      await row.tap()
      await button(editor, 'Delete…').tap()
    },
  }
  try {
    await checkCard(wall, 'calendar', 'calendar', async body => {
      if (body.op !== 'read') return { confirmed: true, text: 'Done.' }
      const before = month()
      await held
      return before
    }, async calls => {
      await day.waitFor()
      for (const [op, fill] of Object.entries(steps)) {
        const answer = await quiet(calls), before = calls().length
        await fill()
        await single(confirm)
        // The finger is on its way to "Close" already.
        await back(wall)
        assert.deepEqual(calls().slice(before).map(body => body.op).filter(op => op !== 'read'), [op], `${op} goes out once although the sheet closes`)
        answer()
        await id('calendar-open').tap()
        await day.waitFor()
      }
      const answer = await quiet(calls), late = page.waitForResponse(endpoint)
      await steps.delete()
      events = []
      await single(confirm)
      await browser.getByText('Done.', { exact: true }).waitFor()
      await row.waitFor({ state: 'detached' })
      answer()
      await (await late).finished()
      await page.waitForTimeout(200)
      assert.equal(await row.count(), 0, 'an answer from before the change shows nothing')
    })
  } finally {
    await page.evaluate(() => { Date.now = window.__now })
  }
}

/** A lost connection, as at a rollout. The sheet and a form stay, and nothing goes out by itself. */
async function calendarBreak({ context, id, observed, page }, spectator, send) {
  const days = { view: 'month', at: '2028-02-01' }
  const month = calendarPage({
    start: '2028-01-30', end: '2028-03-05', scopes: [], repeats: [['', 'Never']], weekdays: [], ends: [],
    calendars: [{ source: 'family', label: 'Family', available: true, create: true, revision: null, events: [] }],
  })
  const calls = []
  let cuts = 0
  let other = 0
  /** The gateway lets go of every display. The other one is back before the next time, so both lose as many links. */
  const cut = async () => {
    await spectator.observed.wait('received', ({ type, available, epoch }) => type === 'snapshot' && available && epoch > other, 'the other display is back')
    other = spectator.observed.current().epoch
    cuts++
    await context.setOffline(true)
    await send('disconnect')
  }
  let answer = () => ({ status: 503, body: '' })
  const intercept = async route => {
    const { name, body } = route.request().postDataJSON()
    if (name !== 'calendar') return route.fulfill({ json: { players: [] } })
    calls.push([Number(route.request().headers()['x-panel-epoch']), body])
    await route.fulfill(await answer())
  }
  const editor = id('calendar-editor')
  const title = editor.getByLabel('Title', { exact: true })
  const save = id('calendar-submit')
  const waiting = editor.getByText('Waiting for the calendar. Nothing is lost.', { exact: true })
  /** The notice of a lost link: how often it is seen, and the words or keys of the sheet that it covers. */
  const notice = () => id('detail').evaluate(sheet => {
    const seen = [...sheet.querySelectorAll('.banner')].map(node => node.getBoundingClientRect()).filter(rect => rect.width)
    return [seen.length, seen.flatMap(rect => [...sheet.querySelectorAll('button, h1, h2')].filter(node => {
      const other = node.getBoundingClientRect()
      return other.width && rect.left < other.right && other.left < rect.right && rect.top < other.bottom && other.top < rect.bottom
    }).map(node => node.textContent.trim() || node.ariaLabel))]
  })
  /** Away and back. The form is there all the time, and its button only after the read of the new connection. */
  const interrupt = async (typed, reply) => {
    const { epoch } = observed.current()
    let release
    const asked = new Promise(resolve => { answer = () => { resolve(); return new Promise(done => { release = done }) } })
    calls.length = 0
    await cut()
    await waiting.waitFor()
    assert.deepEqual(await notice(), [1, []], 'the notice stands beside the title of the form')
    assert.ok(await save.isDisabled())
    await title.fill(typed)
    await context.setOffline(false)
    await asked
    assert.ok(await save.isDisabled(), 'the new connection has not answered yet')
    assert.equal(await title.inputValue(), typed)
    release({ json: reply })
    await waiting.waitFor({ state: 'detached' })
    assert.ok(calls[0][0] > epoch)
    assert.deepEqual(calls, [[calls[0][0], { ...read, ...days }]], 'nothing but the read goes out by itself')
  }
  await page.route(endpoint, intercept)
  try {
    // The first read fails. The week stands in until the month has come.
    const browser = id('calendar-browser')
    const off = browser.getByText('Month unavailable. Showing this week.', { exact: true })
    await id('calendar-open').tap()
    await off.waitFor()
    answer = () => ({ json: { ...month, into: [['family', 'Family']] } })
    await id('calendar-day-2028-02-01').waitFor()
    assert.deepEqual(calls.map(([, body]) => body), [read, read])

    // The keys of the month stand where the title of another sheet has its notice. The calendar says it below them.
    const add = button(browser, '+ Add event')
    const lost = browser.getByText('Calendar disconnected. It comes back by itself.', { exact: true })
    await cut()
    await lost.waitFor()
    assert.deepEqual(await notice(), [0, []])
    const again = page.waitForResponse(endpoint, { timeout: 8000 })
    await context.setOffline(false)
    await again
    await lost.waitFor({ state: 'detached' })

    await add.tap()
    // A choice made by a key alone is something to lose as well.
    assert.equal(await editor.getAttribute('data-unsaved'), null)
    await button(editor, 'All day on').tap()
    assert.equal(await editor.getAttribute('data-unsaved'), '')
    await title.fill('Fam')
    await interrupt('Family picnic', { ...month, into: [['family', 'Family']] })
    answer = () => ({ json: { confirmed: false, text: 'Not saved. Made-up reason.' } })
    await save.tap()
    await editor.getByText('Not saved. Made-up reason.', { exact: true }).waitFor()
    assert.equal(await title.inputValue(), 'Family picnic')
    assert.deepEqual(calls.slice(1).map(([epoch, body]) => [epoch, body.op, body.form.title]), [[calls[0][0], 'create', 'Family picnic']])

    // The link goes while a change is on its way. The read of the new one waits for that and does not count as
    // failed, or it would be asked again only after a longer and longer wait.
    let release
    answer = () => new Promise(done => { release = done })
    calls.length = 0
    await save.tap()
    await page.waitForFunction(() => document.querySelector('[data-testid="calendar-submit"]')?.disabled)
    await cut()
    const { epoch } = observed.current()
    await context.setOffline(false)
    await observed.wait('received', message => message.type === 'snapshot' && message.available && message.epoch > epoch, 'the new connection')
    await page.waitForTimeout(3000)
    assert.deepEqual(calls.map(([, body]) => body.op), ['create'])
    answer = () => ({ json: { ...month, into: [['family', 'Family']] } })
    release({ status: 504, body: '' })
    await page.waitForFunction(() => !document.querySelector('[data-testid="calendar-submit"]').disabled, undefined, { timeout: 1500 })
    await editor.getByText('Not confirmed. Check the calendar, then try again.', { exact: true }).waitFor()
    assert.deepEqual(calls.map(([, body]) => body.op), ['create', 'read'])

    // The link goes twice in a row, and the read of the first return never gets its answer. The second return does not
    // wait for that one, which would keep the button off for up to 16 seconds.
    let stuck
    const hung = new Promise(resolve => { answer = () => { resolve(); return new Promise(done => { stuck = done }) } })
    await cut()
    await waiting.waitFor()
    await context.setOffline(false)
    await hung
    calls.length = 0
    await cut()
    answer = () => ({ json: { ...month, into: [['family', 'Family']] } })
    await context.setOffline(false)
    await page.waitForFunction(() => !document.querySelector('[data-testid="calendar-submit"]').disabled, undefined, { timeout: 8000 })
    assert.deepEqual(calls.map(([, body]) => body.op), ['read'])
    stuck({ status: 504, body: '' })
    assert.equal(await title.inputValue(), 'Family picnic')

    // The display may no longer write. What was typed must not stay on it.
    await interrupt('Family dinner', month)
    await id('calendar-day-2028-02-01').waitFor()
    assert.equal(await editor.count(), 0)
    assert.equal(await button(id('calendar-browser'), '+ Add event').count(), 0)
    assert.equal(await id('calendar-browser').getByText(/Not saved/).count(), 0, 'its refusal goes with the form')
    await back({ id, page })

    // Who has chosen the days from Home stays there, and no key moves: not as the link goes, not as the month comes back.
    answer = () => ({ status: 503, body: '' })
    await id('calendar-open').tap()
    await off.waitFor()
    /** Where each one stands, at both sizes. */
    const places = async what => {
      const at = []
      for (const [width, height] of [[1280, 720], [1920, 1080]]) {
        await page.setViewportSize({ width, height })
        at.push(await what.evaluateAll(all => all.map(node => {
          const { x, y, width, height } = node.getBoundingClientRect()
          return [node.textContent.trim(), x, y, width, height].join(' ')
        })))
      }
      return at
    }
    const keys = browser.locator('.tools button')
    const dates = browser.locator('[id^="date-"]')
    const day = await dates.first().getAttribute('id')
    assert.equal(await dates.count(), 7)
    /** What needs the calendar is off, and none of it is away. */
    const closed = async () => {
      for (const name of ['Previous', 'Next', 'Today', 'Month', 'Date range', '+ Add event']) assert.ok(await button(browser, name).isDisabled(), name)
      for (const name of ['Week', 'List']) assert.ok(await button(browser, name).isEnabled(), name)
    }
    await closed()
    await id('calendar-list').tap()
    await id('calendar-agenda').waitFor()
    assert.equal(await dates.first().getAttribute('id'), day, 'the list has the same days')
    await closed()
    await id('calendar-week').tap()
    await browser.locator('.entry').filter({ hasText: 'Night walk' }).tap()
    // Whoever only looks has nothing to lose.
    await editor.getByText('View only', { exact: true }).waitFor()
    assert.equal(await editor.getByText(/Nothing is lost/).count(), 0)
    await button(editor, 'Back to dates').tap()
    assert.equal(await off.count(), 1, 'the reason stays after an event was open')
    await dates.first().tap()
    assert.equal(await off.count(), 1, 'and with a day')
    await browser.getByRole('button', { name: 'Back to week' }).tap()
    for (const what of ['week', 'day']) {
      answer = () => ({ status: 503, body: '' })
      if (what === 'day') await dates.first().tap()
      const stood = await places(keys)
      await cut()
      await lost.waitFor()
      assert.deepEqual(await places(keys), stood, `the keys of the ${what} stay where they are without the link`)
      answer = () => ({ json: { ...month, into: [['family', 'Family']] } })
      await context.setOffline(false)
      await add.and(page.locator(':enabled')).waitFor()
      assert.deepEqual(await places(keys), stood, 'and when the month can be read again')
      assert.equal(await off.count() + await lost.count(), 0)
      if (what === 'week') {
        assert.equal(await dates.first().getAttribute('id'), day)
        assert.equal(await dates.count(), 7)
      } else await browser.getByRole('button', { name: 'Back to week' }).tap()
    }
    // So does an event that is open.
    await browser.locator('.entry').filter({ hasText: 'Night walk' }).tap()
    await cut()
    const answered = page.waitForResponse(endpoint, { timeout: 8000 })
    await context.setOffline(false)
    await answered
    await add.waitFor({ state: 'detached' })
    await editor.getByText(/ · 9:30 PM – 10:30 PM$/).waitFor()
    await editor.getByText('View only', { exact: true }).waitFor()
    await button(editor, 'Back to dates').tap()
    assert.equal(await dates.first().getAttribute('id'), day)
    // The calendar can be read again. The next tap on that event has its keys, in the week as in its day.
    const [walk] = Object.values(observed.current().model).flatMap(({ week }) => week?.calendars ?? []).flatMap(({ events }) => events)
      .filter(event => event.title === 'Night walk')
    const real = { ...month.calendars[0], events: [{ ...walk, notes: 'Made-up notes', revision: 'r', edit: true, remove: true }] }
    answer = () => ({ json: { ...month, into: [['family', 'Family']], calendars: [real] } })
    calls.length = 0
    await cut()
    await lost.waitFor()
    await context.setOffline(false)
    await add.and(page.locator(':enabled')).waitFor()
    assert.deepEqual(calls[0][1], { op: 'read', view: 'dates', at: day.slice(5), last: await dates.last().getAttribute('id').then(id => id.slice(5)) })
    for (const open of [() => browser.locator('.entry').filter({ hasText: 'Night walk' }).tap(), async () => {
      await dates.nth(2).tap()
      await browser.getByText('Made-up notes', { exact: true }).waitFor()
      await button(browser, 'Night walk').tap()
    }]) {
      await open()
      for (const name of ['Edit', 'Delete…']) await button(editor, name).waitFor()
      assert.equal(await editor.getByText('View only', { exact: true }).count(), 0)
      await button(editor, 'Back to dates').tap()
      assert.equal(await dates.count(), await browser.getByRole('button', { name: 'Back to week' }).count() ? 0 : 7)
    }
    await browser.getByRole('button', { name: 'Back to week' }).tap()
    answer = () => ({ json: month })
    await id('calendar-month').tap()
    const date = id('calendar-day-2028-02-01')
    await date.waitFor()
    // The same in the month, and in a day opened from it.
    for (const what of [date, id('calendar-list')]) {
      const stood = await places(what)
      await cut()
      await lost.waitFor()
      assert.deepEqual(await places(what), stood, 'the dates stay where they are without the link')
      await context.setOffline(false)
      await lost.waitFor({ state: 'detached' })
      assert.deepEqual(await places(what), stood, 'and as it returns')
      if (what === date) await date.tap()
    }
    // A calendar that becomes unavailable says so without a longer key: the keys after it keep their row and place.
    await button(browser, 'Back to month').tap()
    const names = ['Family', 'Holidays', 'Hot Tub Maintenance', 'School']
    const four = (...down) => ({ ...month, calendars: names.map(label =>
      ({ ...month.calendars[0], source: label.toLowerCase().replaceAll(' ', '-'), label, available: !down.includes(label) })) })
    answer = () => ({ json: four() })
    await button(browser, 'Today').tap()
    await button(browser, 'Holidays').and(page.locator(':enabled')).waitFor()
    const all = await places(keys)
    answer = () => ({ json: four('Holidays') })
    await button(browser, 'Today').tap()
    await button(browser, 'Holidays unavailable').and(page.locator(':disabled')).waitFor()
    assert.deepEqual(await places(keys), all, 'an unavailable calendar moves no key')
    // An empty day does not look free then, in a day and in the list.
    for (const [down, words] of [[['Holidays'], 'Nothing listed on the visible calendars. Holidays unavailable.'],
      [names, 'Calendar unavailable. The panel tries again by itself.']]) {
      answer = () => ({ json: four(...down) })
      await button(browser, 'Month').tap()
      await button(browser, `${down.at(-1)} unavailable`).waitFor()
      await id('calendar-day-2028-02-02').tap()
      await id('calendar-list').getByText(words, { exact: true }).waitFor()
      await button(browser, 'Back to month').tap()
      answer = () => ({ json: { ...four(...down), view: 'list' } })
      await button(browser, 'List').tap()
      await id('calendar-agenda').getByText(words, { exact: true }).waitFor()
    }
    // The gateway may refuse this display. Then nothing that it has read stays on view, and the days from Home stand in.
    answer = () => ({ status: 403, body: '' })
    await button(browser, 'Today').tap()
    await off.waitFor()
    await closed()
    assert.equal(await dates.first().getAttribute('id'), day)
    await back({ id, page })
    return cuts
  } catch (error) {
    console.error('Calendar break failed:', calls.map(([epoch, body]) => [epoch, body.op]).slice(-12))
    throw error
  } finally {
    await context.setOffline(false)
    await page.unroute(endpoint, intercept)
  }
}

async function volumeFill(scope, percent) {
  const { width, track, height } = await scope.locator('.volume-fill').evaluate(fill => ({
    width: fill.getBoundingClientRect().width, height: fill.getBoundingClientRect().height,
    track: fill.parentElement.getBoundingClientRect().width,
  }))
  assert.ok(track > 0 && height > 0, 'volume track is visible')
  assert.ok(Math.abs(width - track * percent / 100) < 0.5, `volume fill ${width}px should be ${percent}% of ${track}px`)
}

async function musicLauncher({ id, page }, scope, name, blocked = false) {
  const start = page.url()
  const launch = scope.getByTestId('music-launch')
  const frame = page.locator('iframe[title="Music Assistant"]')
  await launch.waitFor()
  assert.equal(await page.locator('iframe').count(), 0, 'reading music must leave the app closed')
  const intercepted = []
  await page.route(musicRoot, route => {
    const request = route.request()
    intercepted.push([request.method(), request.resourceType(), request.headers().referer])
    return route.fulfill({ contentType: 'text/html', body: '<p>Mock music library</p>' })
  }, { times: 2 })
  // A browser that keeps nothing for a page refuses even the look.
  if (blocked) await page.evaluate(() => Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('blocked', 'SecurityError') } }))
  const open = async () => {
    await launch.tap()
    await page.frameLocator('iframe[title="Music Assistant"]').getByText('Mock music library').waitFor()
  }
  await open()
  assert.deepEqual(intercepted, [['GET', 'document', undefined]])
  assert.equal(await frame.getAttribute('sandbox'), 'allow-scripts allow-same-origin allow-forms')
  const layer = await page.locator('.assistant').boundingBox()
  assert.deepEqual([layer.x, layer.y, layer.width, layer.height], [0, 0, 1920, 1080], 'Music Assistant has the whole display')
  assert.equal(await scope.isVisible(), false, 'nothing behind it can be seen or focused')
  // How to sign in is there by itself until someone has read it, and after that whenever they ask.
  const why = id('music-why'), help = id('music-help')
  await why.getByText('Sign in here with a Music Assistant name and password.').waitFor()
  assert.equal(await help.getAttribute('aria-expanded'), 'true')
  const known = await id('music-known').boundingBox(), app = await frame.boundingBox()
  assert.ok(known.height >= 48 && known.y + known.height <= app.y && app.height > 700, 'the words leave the player its room')
  await id('music-known').tap()
  await why.waitFor({ state: 'detached' })
  await id('music-return').tap()
  await open()
  assert.deepEqual([await why.count(), await help.getAttribute('aria-expanded')], [0, 'false'], 'once is enough')
  await help.tap()
  await why.waitFor()
  await help.tap()
  await why.waitFor({ state: 'detached' })
  assert.equal(await page.evaluate(() => { try { return localStorage.getItem('panel.music-sign-in') } catch { return 'blocked' } }), blocked ? 'blocked' : '1')
  const back = id('music-return')
  assert.equal((await back.innerText()).trim(), name)
  assert.ok((await back.boundingBox()).height >= 48, 'return remains a large touch target')
  const inner = page.frame({ url: musicRoot })
  assert.ok(inner && inner.parentFrame() === page.mainFrame())
  await Promise.all([page.waitForEvent('framedetached', detached => detached === inner), back.tap()])
  await frame.waitFor({ state: 'detached' })
  await launch.waitFor()
  assert.equal(page.url(), start, 'the kiosk stays on the panel')
  assert.equal(page.frames().length, 1)
}

// Every control on the front card, with a speaker that answers when the test lets it. This takes a
// page of its own: a sheet or a timer loads the same code, and a page loads a module only once.
async function speaker(wall) {
  const { id, page, observed } = wall
  const card = id('group-music')
  const model = observed.current().model
  const home = Object.keys(model).find(key => model[key].group === 'music')
  const player = {
    home, id: 'item_' + 'a'.repeat(24), revision: '1'.repeat(32), label: 'Kitchen', state: 'playing',
    title: 'Paper Sails', artist: 'Test Artist', percent: 40, muted: false, actions: ['previous', 'pause', 'next', 'volume', 'mute'],
  }
  const change = patch => Object.assign(player, patch, { revision: String(Number(player.revision[0]) + 1).repeat(32) })
  const writes = []
  let reads = 0
  const intercept = async route => {
    const { name, body } = route.request().postDataJSON()
    // The timer rows ask the same address on their own.
    if (name !== 'music') return route.fallback()
    if (body.op === 'read') {
      reads++
      return route.fulfill({ json: { launcher: musicRoot, players: [player] } })
    }
    writes.push(body)
    await route.fulfill({ json: { sent: true } })
  }
  await page.route(endpoint, intercept)
  try {
    const slider = card.getByTestId('volume-slider')
    // Until a finger lands, the card draws Home's own reading and asks nothing.
    await card.locator('[data-testid="volume-slider"][aria-valuenow="25"][aria-disabled="false"]').waitFor()
    assert.equal(reads, 0, 'an untouched speaker card sends no request')
    // The first touch asks for the code that sends. Hold it back: the knob follows the finger all
    // the same, and of two slides made meanwhile the last one is sent, exactly once. That code shares its
    // file with views, whose styles do not load here: what acts must not wait for them, nor fail with them.
    let release
    const released = new Promise(resolve => { release = resolve })
    const held = []
    const hold = async route => {
      if (route.request().resourceType() === 'stylesheet') return route.abort()
      if (route.request().resourceType() !== 'script') return route.fallback()
      held.push(route.request().url())
      await released
      await route.fallback()
    }
    await page.route('**/*', hold)
    const box = await slider.boundingBox()
    const reach = async (from, to) => {
      const y = box.y + box.height / 2
      await page.mouse.move(box.x + box.width * from, y)
      await page.mouse.down()
      // Whatever file it is in, the page asks for it now, and so it does not have it yet.
      for (let wait = 0; !held.length && wait < 20; wait++) await new Promise(resolve => setTimeout(resolve, 100))
      assert.ok(held.length, 'the first touch asks for the code that sends')
      await page.mouse.move(box.x + box.width * to, y, { steps: 3 })
      const level = Number(await slider.getAttribute('aria-valuenow'))
      assert.ok(Math.abs(level - 100 * to) <= 3, `the knob is under the finger: ${level} at ${100 * to}`)
      await page.mouse.up()
      return level
    }
    let percent
    try {
      await reach(0.6, 0.8)
      percent = await reach(0.7, 0.55)
      assert.deepEqual([reads, writes], [0, []], 'the code is not here yet')
    } finally {
      release()
    }
    await card.locator('[data-testid="volume-slider"][aria-busy="true"]').waitFor()
    await page.unroute('**/*', hold)
    for (let wait = 0; !writes.length && wait < 20; wait++) await new Promise(resolve => setTimeout(resolve, 100))
    assert.deepEqual(writes, [{ op: 'volume', player: player.id, revision: '1'.repeat(32), percent }])
    assert.equal(await slider.getAttribute('aria-valuenow'), String(percent))
    change({ percent })
    await card.locator('[data-testid="volume-slider"][aria-busy="false"]').waitFor()
    for (const key of ['music-previous', 'music-toggle', 'music-next', 'music-mute', 'music-launch', 'volume-slider']) {
      const box = await card.getByTestId(key).boundingBox()
      assert.ok(box.width >= 48 && box.height >= 48, key + ' is a full touch target')
    }
    await volumeFill(slider, percent)
    // The level asked for shows at once, marked, and becomes plain only when the speaker reports it.
    await slider.focus()
    await page.keyboard.press('End')
    await card.locator('[data-testid="volume-slider"][aria-valuenow="100"][aria-busy="true"]').waitFor()
    await card.getByText('Setting volume…').waitFor()
    await volumeFill(slider, 100)
    change({ percent: 100 })
    await card.locator('[data-testid="volume-slider"][aria-valuenow="100"][aria-busy="false"]').waitFor()
    // A swipe up over the bar is no tap on it.
    const given = writes.length
    await swipeUp(wall, slider, 0.3)
    assert.deepEqual([await slider.getAttribute('aria-valuenow'), writes.length], ['100', given], 'a swipe sets no volume on the card')
    await card.getByTestId('music-mute').tap()
    await card.getByText('Muting…').waitFor()
    change({ muted: true, actions: ['previous', 'pause', 'next', 'volume', 'unmute'] })
    await card.locator('[data-testid="music-mute"][data-operation="unmute"][aria-busy="false"]').waitFor()
    await card.getByTestId('music-next').tap()
    change({ title: 'Silver Clouds' })
    await card.locator('[data-testid="music-next"][aria-busy="false"]').waitFor()
    // A speaker that never reports the change is not claimed to have made it.
    await card.getByTestId('music-toggle').tap()
    await card.getByText('Pausing…').waitFor()
    await card.getByText('No confirmation').waitFor({ timeout: 9000 })
    assert.equal(await card.getByTestId('music-toggle').getAttribute('data-operation'), 'pause')
    assert.deepEqual(writes.slice(1).map(body => [body.op, body.percent]), [['volume', 100], ['mute', undefined], ['next', undefined], ['pause', undefined]])
    assert.equal(await id('detail').count(), 0, 'no key opens the sheet')
    await musicLauncher(wall, card, 'Back to Home', true)
    assert.equal(await id('detail').count(), 0, 'Music Assistant returns to where it was opened')
    // Nothing playing is when it is needed most.
    change({ state: 'idle', title: null, artist: null, actions: ['play', 'volume', 'unmute'] })
    await id('music-glance').locator('.words').tap()
    await id('detail').waitFor()
    await back(wall)
    await card.locator('[data-testid="music-previous"]:disabled').waitFor()
    assert.ok(await card.getByTestId('music-launch').isEnabled())
  } finally {
    await page.unroute(endpoint, intercept)
  }
}

// What it plays from, shuffle, repeat and who plays along, in the words of the gateway. The second line of a
// speaker says what a press does to its own music.
async function musicChoices(wall, first, other) {
  const { id, page } = wall
  for (const size of [{ width: 1280, height: 720 }, { width: 1920, height: 1080 }]) {
    await page.setViewportSize(size)
    await choicesAt(wall, id, page, first, other)
  }
}

async function choicesAt(wall, id, page, first, other) {
  const item = letter => 'item_' + letter.repeat(24)
  let on = false
  let revision = 1
  let shuffle = false
  let house = false
  let place = 200
  const speaker = () => ({ ...first, revision: String(revision).repeat(32), ...(place !== undefined && { track: { at: place, of: 4000, set: true } }), state: 'paused', keys: [
    { op: 'key_source', name: 'Source', now: 'TV', all: ['TV', 'Line-in', 'Queue'].map((name, at) => [name, name, { with: { at, mark: 7 } }]) },
    { all: [['key_shuffle', 'Shuffle', { with: { on: !shuffle }, on: shuffle }], ['key_repeat', 'Repeat', { with: { at: 1 }, on: false }]] },
    house ? { op: 'key_group', name: 'Group', now: null, fold: true, all: [...'abcdefghi'].map((_, at) => [
      item(String(at)), 'Living room ' + at, { with: { at, on: true }, on: false, says: 'Stops its own music' }]) } :
    { op: 'key_group', name: 'Group', now: null, all: [
      [item('d'), 'Living room', { with: { at: 1, on: !on }, on, ...(!on && { says: 'Stops its own music' }) }],
      [item('e'), 'Study', { with: { at: 2, on: true }, on: false, says: 'Leaves its group' }],
      [item('f'), 'Porch', { with: { at: 3, on: false }, on: true }],
      [item('b'), 'Den', { with: { at: 4, on: true }, on: false, off: true, says: 'Leads its group\'s music' }],
      ['others', 'Others', { with: { at: 10, on: false }, on: true, off: true, says: 'Not on this list' }],
    ] },
  ] })
  const detail = id('detail')
  await checkCard(wall, 'music', 'music', body => {
    if (body.op === 'read') return { launcher: musicRoot, players: [speaker(), other] }
    revision++
    if (body.op === 'key_group') on = body.args.on
    if (body.op === 'key_shuffle') shuffle = body.args.on
    if (body.op === 'seek') place = body.seconds
    return { sent: true }
  }, async calls => {
    const group = detail.getByRole('group', { name: 'Group of Kitchen' }).getByRole('button')
    await group.first().waitFor()
    const keys = await detail.locator('.rows button').evaluateAll(all => all.map(key => {
      const { width, height } = key.getBoundingClientRect()
      return [key.textContent.trim(), width >= 48 && height >= 48 && key.scrollWidth <= key.clientWidth, key.scrollHeight <= key.clientHeight]
    }))
    assert.equal(keys.length, 10)
    assert.deepEqual(keys.filter(([, wide, high]) => !wide || !high), [], 'full touch targets')
    assert.deepEqual(await legible(detail), [])
    // What a press will do stands below the name.
    const beside = await detail.locator('.rows button:has(> span)').evaluateAll(all => all.flatMap(key => {
      const name = document.createRange()
      name.selectNode(key.firstChild)
      return key.lastElementChild.getBoundingClientRect().top >= name.getBoundingClientRect().bottom - 2 ? [] : [key.innerText]
    }))
    assert.deepEqual(beside, [])
    assert.deepEqual((await group.allInnerTexts()).map(text => text.split('\n').map(line => line.trim())),
      [['Living room', 'Stops its own music'], ['Study', 'Leaves its group'], ['Porch'], ['Den', 'Leads its group\'s music'], ['Others', 'Not on this list']])
    assert.deepEqual(await group.evaluateAll(all => all.map(key => [key.getAttribute('aria-pressed'), key.disabled])),
      [['false', false], ['false', false], ['true', false], ['false', true], ['true', true]])
    const places = () => detail.locator('button, .slide').evaluateAll(all => all.map(el => {
      const { x, y, width, height } = el.getBoundingClientRect()
      return [x, y, width, height].map(Math.round)
    }))
    await detail.evaluate(async sheet => { await Promise.allSettled(sheet.getAnimations().map(each => each.finished)) })
    const before = await places()
    await group.first().tap()
    await detail.locator(`[data-testid="key_group-${item('d')}"][aria-pressed="true"][aria-busy="false"]`).waitFor()
    assert.deepEqual(await places(), before, 'nothing moves, also when the second line of a key goes')
    await id('key_shuffle').tap()
    await detail.locator('[data-testid="key_shuffle"][aria-pressed="true"][aria-busy="false"]').waitFor()
    await group.first().tap()
    await detail.locator(`[data-testid="key_group-${item('d')}"][aria-pressed="false"][aria-busy="false"]`).waitFor()
    // How far the track is stands above the keys, and a finger moves it. The rooms have the rest: speaker-room.cjs.
    const track = id('music-track'), times = detail.locator('.track:has(.slide) > span')
    assert.deepEqual(await times.allInnerTexts(), ['3:20', '1:06:40'])
    const { x, y, width, height } = await track.boundingBox()
    assert.ok(height >= 48 && width >= 200, `${width}×${height}`)
    await page.touchscreen.tap(x + width / 2, y + height / 2)
    await detail.locator('.track [data-testid="music-track"]:enabled').waitFor()
    await page.waitForFunction(() => document.querySelector('[data-testid="music-note"]').textContent === '')
    const { seconds } = calls().find(body => body.op === 'seek')
    assert.ok(Math.abs(seconds - 2000) < 60, String(seconds))
    assert.equal(await track.getAttribute('aria-valuetext'), `33:${String(seconds - 1980).padStart(2, '0')} of 1:06:40`)
    assert.deepEqual(calls().filter(body => body.op !== 'read').map(({ op, args }) => [op, args]),
      [['key_group', { at: 1, on: true }], ['key_shuffle', { on: true }], ['key_group', { at: 1, on: false }], ['seek', undefined]], 'one tap, one command')
    // A station has no length. Only the line goes, and the cover takes its place: no key moves.
    const buttons = () => detail.locator('button').evaluateAll(all => all.map(el => Math.round(el.getBoundingClientRect().y)))
    const rest = await buttons()
    place = undefined
    await track.waitFor({ state: 'detached' })
    assert.deepEqual(await buttons(), rest)
    assert.equal(page.frames().length, 1)
    // With the whole house to choose from, the list opens above its line and scrolls there. The keys below it stay whole.
    house = true
    await id('key_shuffle').tap()
    await detail.locator('.rows [aria-expanded]').tap()
    await detail.locator('.rows [aria-expanded="true"] + div button').last().waitFor()
    assert.deepEqual(await legible(detail), [])
    const board = await detail.locator('.board').boundingBox()
    for (const name of ['music-previous', 'music-toggle', 'music-next', 'music-mute', 'volume-slider', 'music-launch']) {
      const key = await detail.getByTestId(name).boundingBox()
      assert.ok(key.height >= 48 && key.y >= board.y && key.y + key.height <= board.y + board.height, `${name} ends in the board`)
    }
  })
}

async function music(wall) {
  const { id, page } = wall
  const model = wall.observed.current().model
  const home = Object.keys(model).find(key => model[key].group === 'music')
  const first = {
    home, id: 'item_' + 'a'.repeat(24), revision: '1'.repeat(32), label: 'Kitchen',
    state: 'playing', title: 'Paper Sails', artist: 'Test Artist', percent: 1, muted: false, actions: ['volume', 'pause'],
  }
  const other = {
    ...first, home: 'item_' + 'b'.repeat(24), id: 'item_' + 'c'.repeat(24), label: 'Dining room',
    revision: '2'.repeat(32), percent: 40, actions: ['volume', 'off'],
  }
  let updated = false
  let answer
  let held = new Promise(resolve => { answer = resolve })
  const detail = id('detail')
  // Where the keys, the slider, the launch and the list stand, once the sheet itself has come to rest.
  const places = async () => {
    await detail.evaluate(async sheet => { await Promise.allSettled(sheet.getAnimations().map(each => each.finished)) })
    return detail.evaluate(sheet => Object.fromEntries(
      ['music-previous', 'music-toggle', 'music-next', 'music-mute', 'volume-slider', 'music-launch', 'Speakers'].map(name => {
        const { x, y, width, height } = sheet.querySelector(`[data-testid="${name}"], [aria-label="${name}"]`).getBoundingClientRect()
        return [name, [x, y, width, height].map(Math.round)]
      })))
  }
  const launch = detail.getByTestId('music-launch')
  await checkCard(wall, 'music', 'music', async body => {
    await held
    if (body.op === 'volume') {
      updated = true
      return { sent: true }
    }
    return { launcher: musicRoot, players: [first, updated ? { ...other, revision: '3'.repeat(32), percent: 41 } : other] }
  }, async calls => {
    const writes = () => calls().filter(body => body.op !== 'read')
    const slider = id('detail').getByTestId('volume-slider')
    await launch.waitFor()
    assert.equal(await launch.locator('xpath=ancestor::*[@inert]').count(), 1, 'the launch waits for its address')
    const before = await places()
    answer()
    await detail.locator('[data-testid="volume-slider"][aria-valuenow="1"]').waitFor()
    await id('music-player').nth(1).waitFor()
    assert.equal(await launch.locator('xpath=ancestor::*[@inert]').count(), 0)
    assert.deepEqual(await places(), before, 'the answer moves nothing')
    await volumeFill(slider, 1)
    await slider.focus()
    await page.keyboard.down('Home')
    await volumeFill(slider, 0)
    await page.keyboard.press('Escape')
    await page.keyboard.up('Home')
    await volumeFill(slider, 1)
    await musicLauncher(wall, id('detail'), 'Back to Music')
    await volumeFill(slider, 1)
    await swipeUp(wall, slider, 0.8)
    await volumeFill(slider, 1)
    assert.deepEqual(writes(), [], 'preview, a swipe up over the bar, launch and return must stay local')
    await id('music-player').filter({ hasText: other.label }).tap()
    await id('media-off').tap()
    await button(id('detail'), 'Turn off Dining room?').waitFor()
    await id('music-cancel').tap()
    await volumeFill(slider, 40)
    await slider.focus()
    await page.keyboard.down('ArrowRight')
    await volumeFill(slider, 41)
    assert.notEqual(await id('music-note').innerText(), '')
    assert.deepEqual(await places(), before, 'nor does the note beside the launch')
    assert.equal(await slider.getAttribute('aria-valuetext'), '41%')
    assert.deepEqual(writes(), [], 'choosing, cancelling and previewing must all stay local')
    await page.keyboard.up('ArrowRight')
    await id('detail').locator('[data-testid="volume-slider"][aria-busy="false"][aria-valuenow="41"]').waitFor()
    assert.equal(await id('music-note').innerText(), '', 'a refreshed reading does not attribute a change to our command')
    assert.equal(await slider.getAttribute('aria-valuetext'), '41%')
    assert.deepEqual(writes(), [{ op: 'volume', player: other.id, revision: other.revision, percent: 41 }])
    assert.deepEqual(calls().at(-1), read)
  })
  // The next sheet starts with the list it had, grey.
  held = new Promise(resolve => { answer = resolve })
  await checkCard(wall, 'music', 'music', async () => {
    await held
    return { launcher: musicRoot, players: [first, other] }
  }, async calls => {
    const rows = id('music-player')
    await rows.nth(1).waitFor()
    assert.deepEqual(await rows.evaluateAll(all => all.map(row => [!!row.closest('[inert]'), row.getAttribute('aria-pressed')])), [[true, 'true'], [true, 'false']])
    const before = await places()
    answer()
    await detail.locator('[aria-label="Speakers"]:not([inert])').waitFor()
    assert.ok(await rows.nth(1).isEnabled())
    assert.deepEqual(await places(), before, 'the answer moves nothing the second time')
    assert.deepEqual(calls().filter(body => body.op !== 'read'), [])
  })
  await musicChoices(wall, first, other)
  // An answer nobody can read ends the sheet. What waited for it goes, instead of staying grey for good.
  await checkCard(wall, 'music', 'music', () => ({ players: 'none' }), async calls => {
    await detail.locator('[aria-label="Speakers"]:not([inert])').waitFor()
    assert.deepEqual([await launch.count(), await id('music-player').count()], [0, 0])
    assert.ok(await detail.getByTestId('music-toggle').isDisabled())
    assert.deepEqual(calls().filter(body => body.op !== 'read'), [])
  })
}

// The same build on a display without grants, as on a phone: the readings, and nothing to press.
async function musicViewer(display) {
  await display.id('music-glance').locator('.words').tap()
  const sheet = display.id('detail').locator('article')
  // The sheet's own line. The plain row, there until the sheet has loaded, says it in other words.
  await sheet.locator('p.volume').filter({ hasText: 'Volume 25%' }).waitFor()
  assert.equal(await sheet.locator('button, [role=slider]').count(), 0)
  assert.equal(await display.id('detail').getByLabel('Speakers', { exact: true }).count(), 0, 'and no place is kept for a list')
  await back(display)
}

/** A repair takes two taps, sends one command, and says how it went in the controller's own words. */
async function repairs({ id, page }, calls, answer, send) {
  await send('week beat')
  await id('health-results').getByRole('button', { name: 'Back to checks' }).tap()
  // This display may act, so it also reads what somebody wrote. A viewer does not: see checkWeek.
  await id('health-detail').getByRole('button', { name: 'Alert history' }).tap()
  await id('health-history').getByText('Restarted the made-up broker, see …', { exact: true }).waitFor()
  await single(id('health-detail').getByRole('button', { name: 'Back to checks' }))
  await id('health-detail').getByRole('button', { name: 'Printer', exact: true }).tap()
  const row = id('health-repair-row')
  await row.filter({ hasText: 'Repair failed · Did not recover after 300s (attempt 2; retry at 2:55 PM)' }).waitFor()
  assert.doesNotMatch(await id('health-results').innerText(), /NeverShow/)
  const seen = calls().length
  const sent = () => calls().slice(seen)
  const key = id('health-repair')
  await key.tap()
  await key.filter({ hasText: 'Tap again to power-cycle the printer' }).waitFor()
  await page.waitForTimeout(600)
  assert.deepEqual(sent(), [])
  await key.tap()
  await key.filter({ hasText: 'Starting…' }).waitFor()
  // Nothing on the sheet takes a tap until the answer is there.
  await key.tap({ force: true })
  await id('health-auto').tap({ force: true })
  const repair = { op: 'repair', checker: 'Printer', last: '2001-12-21T14:20:00' }
  assert.deepEqual(sent(), [repair])
  answer({ confirmed: true })
  await key.filter({ hasText: /^Repair$/ }).waitFor()
  // Any delay in one choice. The switch takes the one on the screen with it.
  const stood = await Promise.all([id('health-delay'), id('health-delay-save')].map(key => key.boundingBox()))
  assert.ok(await id('health-delay-save').isDisabled(), 'there is nothing to save yet')
  await id('health-delay').selectOption('30')
  await id('health-delay-save').and(page.locator(':enabled')).waitFor()
  assert.deepEqual(await Promise.all([id('health-delay'), id('health-delay-save')].map(key => key.boundingBox())), stood, 'Save does not come under the finger that taps +')
  await flickKeeps({ id, page }, id('health-delay'), '30', 'a delay that is not saved is kept')
  await id('health-auto').tap()
  await page.waitForFunction(() => document.querySelector('[data-testid="health-auto"]')?.matches(':disabled'))
  answer(504)
  await id('health-note').filter({ hasText: 'Not confirmed. See the list.' }).waitFor()
  assert.deepEqual(sent(), [repair, { op: 'auto', checker: 'Printer', on: false, delay: 30, asked: false }])
  // A countdown runs by the second, and one tap stops it.
  await send('week repair_due')
  const left = async last => {
    const text = await page.waitForFunction(last => {
      const found = /Printer · Auto-repair in (\d+)m (\d+)s/.exec(document.querySelector('[data-testid="health-pending"]')?.textContent ?? '')
      const seconds = found && found[1] * 60 + Number(found[2])
      return seconds && seconds !== last && seconds
    }, last)
    return text.jsonValue()
  }
  const first = await left(null)
  const second = await left(first)
  assert.ok(first <= 130 && first - second === 1 && second - await left(second) === 1, 'no step is longer than a second')
  assert.equal(await key.count(), 0, 'nothing to start while one is on its way')
  await id('health-cancel').tap()
  await page.waitForFunction(() => document.querySelector('[data-testid="health-cancel"]')?.matches(':disabled'))
  answer({ confirmed: true })
  await id('health-note').filter({ hasText: 'Cancelled. The next failed check starts a new countdown.' }).waitFor()
  assert.deepEqual(sent().slice(2), [{ op: 'cancel', checker: 'Printer' }])
  // With the delay as it was, nothing would be lost, and a swipe beside the text closes this page too.
  await id('health-delay').selectOption('5')
  await flickCloses({ id, page })
  await id('group-health').tap()
  await id('health-detail').waitFor()
}

/** A note after a press moves nothing on the sheet, however long it is, and stays on its page. */
async function health(wall, send) {
  const { id, page } = wall
  const sheet = id('health-detail')
  const note = id('health-note')
  // Within the sheet, which may still be on its way up.
  const places = () => sheet.evaluate(el => {
    const from = el.getBoundingClientRect()
    return Array.from(el.querySelectorAll('.pulse, .pulse > *, .pulse button, .ledger, .check'), item => {
      const { x, y, width, height } = item.getBoundingClientRect()
      return [x - from.x, y - from.y, width, height].map(Math.round).join(' ')
    })
  })
  const recheck = { op: 'recheck' }
  let answer
  await checkCard(wall, 'health', 'health', body => body.op === 'read'
    ? { actions: ['recheck'], repairs: { Printer: 'power-cycle the printer' } }
    : new Promise(resolve => { answer = resolve }), async calls => {
    const key = id('health-recheck')
    await key.waitFor()
    const before = await places()
    assert.ok(before.length > 5)
    await key.tap()
    await key.filter({ hasText: 'Checking…' }).waitFor()
    await page.waitForFunction(() => !document.querySelector('[data-testid="health-recheck"]')?.matches(':active'))
    assert.deepEqual(await places(), before)
    answer(503)
    await note.filter({ hasText: 'Not available now. Try again in a moment.' }).waitFor()
    assert.deepEqual(await places(), before)
    const [words, room] = await note.evaluate(el => {
      const range = document.createRange()
      range.selectNodeContents(el)
      return [range, el.closest('.pulse')].map(item => item.getBoundingClientRect()).map(({ top, bottom }) => ({ top, bottom }))
    })
    assert.ok(words.top >= room.top && words.bottom <= room.bottom, 'the whole note is inside its card')
    await sheet.locator('.drill').first().tap()
    await id('health-results').waitFor()
    assert.equal(await note.count(), 0)
    assert.deepEqual(calls(), [read, recheck])
    await repairs(wall, calls, value => answer(value), send)
  })
}

/** The school's name, the teachers and the rooms are only for a display that may act. checkWeek looks at a viewer. */
async function schedule({ id }) {
  await id('group-schedule').tap()
  await id('school-detail').getByText('Alder, Mx · 7', { exact: true }).first().waitFor()
  await id('school-updated-rotation').filter({ hasText: /^Sample West · 6-day rotation · Updated / }).waitFor()
  await id('back').tap()
  await id('school-detail').waitFor({ state: 'detached' })
}

/** Everything that is done with a card of Home and its sheet. One that cuts the link of the displays says how often. */
const homeScenes = {
  board, shelves, faultyBoard, countdown, timer, alarm, notices,
  lateNotice: (wall, spectator, send) => lateNotice(wall, send),
  leaving: (wall, spectator, send, controls) => leaving(wall, send, controls),
  movies, calendar, calendarLate, calendarBreak,
  lunch: (wall, spectator, send) => lunch(wall, send),
  schedule, music,
  musicViewer: (wall, spectator) => musicViewer(spectator),
  health: (wall, spectator, send) => health(wall, send),
}

module.exports = { checkCard, chime, flickCloses, flickKeeps, homeScenes, makers, musicRoot, newWords, ownDrafts, secondTaps, single, speaker, swipeUp, unwritten }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected-controls.cjs home')
