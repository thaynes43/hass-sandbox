// Exercise the built Home sheets against synthetic replies. The same-origin
// session, snapshot, projected readings and touch gestures are real.
const assert = require('node:assert/strict')

const endpoint = '**/assets/card-actions'
const read = { op: 'read' }
const button = (scope, name) => scope.getByRole('button', { name, exact: true })

async function back(display) {
  await display.id('detail').getByTestId('back').tap()
  await display.id('detail').waitFor({ state: 'detached' })
}

// Keep the command assertions outside the route callback so failures surface
// directly in the browser runner, even if the UI handles a failed fetch.
async function checkCard(wall, name, group, reply, exercise) {
  const { id, page, observed } = wall
  const epoch = String(observed.current().epoch)
  const calls = []
  const intercept = async route => {
    const request = route.request()
    const payload = request.postDataJSON()
    calls.push({ method: request.method(), epoch: request.headers()['x-panel-epoch'], payload })
    const result = reply(payload.body)
    await route.fulfill(typeof result === 'number' ? { status: result, body: '' } : { json: result })
  }
  await page.route(endpoint, intercept)
  try {
    await id('group-' + group).tap()
    const bodies = () => calls.map(call => call.payload.body)
    await exercise(bodies)
    await back(wall)
    assert.deepEqual(bodies()[0], read, name + ' starts with a read')
    assert.deepEqual(calls, bodies().map(body => ({ method: 'POST', epoch, payload: { name, body } })))
  } finally {
    await page.unroute(endpoint, intercept)
  }
}

async function board(wall) {
  const { id } = wall
  const rev = 'a'.repeat(24)
  const frame = ' '.repeat(53) + 'TEST' + ' '.repeat(75)
  let sent = false
  await checkCard(wall, 'board', 'board', body => {
    if (body.op === 'send') {
      sent = true
      return { requested: true }
    }
    return {
      board: { rev: sent ? 'b'.repeat(24) : rev, source: sent ? 'user' : 'clock',
        frame: sent ? frame : ' '.repeat(132), sleeping: false, manual: sent },
      grants: ['send'], autos: [],
    }
  }, async calls => {
    await button(id('board-tabs'), 'Message').tap()
    const submit = button(id('board-compose'), 'Send to board')
    assert.ok(await submit.isDisabled(), 'an empty frame cannot be sent')
    await id('board-text').fill('Test')
    await button(id('board-compose'), '5 min').tap()
    await submit.tap()
    await id('board-note').getByText('The controller is now showing it.').waitFor()
    assert.deepEqual(calls().filter(body => body.op !== 'read'), [{ op: 'send', rev, frame, minutes: 5, stay: false }])
    assert.deepEqual(calls().at(-1), read, 'the controller must report the new frame')
  })
}

async function countdown(wall) {
  const { id } = wall
  const revision = 'a'.repeat(24)
  let saved = false
  await checkCard(wall, 'countdown', 'timers', body => {
    if (body.op === 'interval') {
      saved = true
      return { requested: true }
    }
    return { revision: saved ? 'b'.repeat(24) : revision, seconds: saved ? 31 : 30, rows: [], canAdd: true }
  }, async calls => {
    await id('countdown-manage').tap()
    const editor = id('countdown-editor')
    const save = button(editor, 'Save interval')
    assert.ok(await save.isDisabled())
    await editor.getByRole('slider').press('ArrowRight')
    await save.tap()
    await editor.getByText(/Interval saved/).waitFor()
    assert.ok(await save.isDisabled())
    assert.deepEqual(calls(), [read, read, { op: 'interval', revision, seconds: 31 }, read])
  })
}

async function timer(wall, spectator, send) {
  const { id } = wall
  await send('week pause')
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

  const episode = 'c'.repeat(32)
  const slots = [
    { slot: 1, state: 'paused', episode, actions: ['add', 'cancel'] },
    ...[2, 3].map(slot => ({ slot, state: 'idle', episode: null, actions: [] })),
  ]
  await checkCard(wall, 'timer', 'timers', body => body.op === 'read' ? { slots } : 409, async calls => {
    await id('timer1-cancel').tap()
    await id('timer1-note').filter({ hasText: 'Tap again to cancel' }).waitFor()
    assert.deepEqual(calls(), [read])
    const refresh = wall.page.waitForResponse(response =>
      response.url().endsWith('/assets/card-actions') && response.request().postDataJSON().body.op === 'read')
    await id('timer1-cancel').tap()
    await refresh
    await id('timer1-note').filter({ hasText: 'Timer changed. Check it and try again.' }).waitFor()
    await wall.page.locator('[data-testid="timer1-cancel"]:enabled').waitFor()
    assert.deepEqual(calls(), [read, { op: 'cancel', slot: 1, episode }, read])
  })
}

async function notices(wall) {
  const { id } = wall
  const notice = { text: 'Recycling day', token: 'd'.repeat(32), dismissible: true }
  let paused = false
  await checkCard(wall, 'notice', 'notifications', body => {
    if (body.op === 'pause') paused = body.paused
    if (body.op === 'dismiss') return 409
    return { paused, notice }
  }, async calls => {
    const hold = { op: 'pause', paused: true }
    const release = { op: 'pause', paused: false }
    await id('notice-dismiss').tap()
    await id('notice-confirm').getByText(notice.text).waitFor()
    assert.deepEqual(calls(), [read, read, hold])
    await id('notice-keep').tap()
    await id('notice-dismiss').tap()
    await id('notice-dismiss-confirm').tap()
    await id('notice-action-note').filter({ hasText: 'The display changed first, so nothing was sent.' }).waitFor()
    assert.deepEqual(calls(), [read, read, hold, release, read, hold, { op: 'dismiss', notice: notice.token }, release])
  })
}

async function music(wall) {
  const { id, page } = wall
  const model = wall.observed.current().model
  const home = Object.keys(model).find(key => model[key].group === 'music')
  const first = {
    home, id: 'item_' + 'a'.repeat(24), revision: '1'.repeat(32), label: 'Kitchen',
    state: 'playing', title: 'Paper Sails', artist: 'Test Artist', percent: 25, muted: false, actions: ['volume', 'pause'],
  }
  const other = {
    ...first, home: 'item_' + 'b'.repeat(24), id: 'item_' + 'c'.repeat(24), label: 'Dining room',
    revision: '2'.repeat(32), percent: 40, actions: ['volume', 'off'],
  }
  let updated = false
  await checkCard(wall, 'music', 'music', body => {
    if (body.op === 'volume') {
      updated = true
      return { sent: true }
    }
    return { players: [first, updated ? { ...other, revision: '3'.repeat(32), percent: 41 } : other] }
  }, async calls => {
    const writes = () => calls().filter(body => body.op !== 'read')
    await id('music-choose').tap()
    await button(id('detail'), other.label).tap()
    await id('media-off').tap()
    await button(id('detail'), 'Turn off Dining room?').waitFor()
    await id('music-cancel').tap()
    const slider = id('volume-slider')
    await slider.focus()
    await page.keyboard.down('ArrowRight')
    assert.equal(await slider.getAttribute('aria-valuetext'), '41%')
    assert.deepEqual(writes(), [], 'choosing, cancelling and previewing must all stay local')
    await page.keyboard.up('ArrowRight')
    await id('volume-preview').filter({ hasText: 'Player updated' }).waitFor()
    assert.equal(await slider.getAttribute('aria-valuetext'), '41%')
    assert.deepEqual(writes(), [{ op: 'volume', player: other.id, revision: other.revision, percent: 41 }])
    assert.deepEqual(calls().at(-1), read)
  })
}

async function homeCards(wall, spectator, send) {
  await board(wall)
  await countdown(wall)
  await timer(wall, spectator, send)
  await notices(wall)
  await music(wall)
}

module.exports = { homeCards }
