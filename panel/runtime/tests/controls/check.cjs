// The isolated browser is given a test bundle directly. No route or listener is installed.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { createInterface } = require('node:readline')
const { once } = require('node:events')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function run() {
  const bundle = await script('control-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    await check(browser, bundle, 'room', exercise)
    await check(browser, bundle, 'access', exerciseAccess)
    const accessSheet = await script('access-sheet-driver.ts')
    for (const kind of ['lock', 'garage']) {
      await check(browser, accessSheet, 'access', exerciseSheet, kind)
    }
    await check(browser, bundle, 'transport', exerciseTransport)
    await check(browser, bundle, 'volume', exerciseVolume)
    await check(browser, bundle, 'shades', exerciseShades)
    await check(browser, bundle, 'timers', exerciseTimers)
    await check(browser, bundle, 'climate', exerciseClimate)
  } finally {
    await browser.close()
  }
}

async function check(browser, bundle, suite, exerciseSuite, kind) {
  const driver = { timers: 'timer_peer.py', climate: 'climate_peer.py', volume: 'volume_peer.py' }[suite] || 'peer.py'
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/controls/' + driver, suite], {
    env: { PYTHONPATH: 'panel/gateway', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  try {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true, offline: true })
    page.setDefaultTimeout(5000)
    const faults = []
    page.on('request', () => faults.push('unexpected request'))
    page.on('websocket', () => faults.push('unexpected socket'))
    page.on('pageerror', e => faults.push(e.message))
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    assert.match(browser.version(), /^134[.]/)
    const state = () => page.evaluate(() => window.driver.state())
    async function exchange(step, beforeDiff) {
      const batch = await page.evaluate(() => window.driver.drain())
      // The last visible reading can be stale by the time a tap reaches the gateway.
      if (step === 'motion_before_tap') {
        assert.equal(batch.length, 1)
        assert.equal(batch[0].actionId, 'kitchen.tilt')
        batch.unshift('shade_moving')
      } else if (step) batch.push(step)
      peer.stdin.write(JSON.stringify(batch) + '\n')
      const { done, value } = await stream.next()
      assert.ok(!done, 'test peer closed')
      const { frames, calls } = JSON.parse(value)
      const receive = data => page.evaluate(batch => window.driver.receive(batch), data)
      if (beforeDiff) {
        // Exercise both permitted orderings even if the gateway usually coalesces both messages.
        assert.deepEqual(frames.map(f => f.type).sort(), ['diff', 'result'])
        await receive(frames.filter(f => f.type === 'result'))
        await beforeDiff()
        await receive(frames.filter(f => f.type === 'diff'))
      } else {
        await receive(frames)
      }
      assert.deepEqual(faults, [])
      return { calls, results: frames.filter(f => f.type === 'result').map(f => f.status) }
    }

    // Gateway deadlines use fake time. Browser timers must not compete with them on busy runners.
    await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
    await page.clock.pauseAt(new Date('2031-01-01T00:01:00Z'))
    await page.evaluate(name => { document.body.dataset.suite = name }, suite)
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    if (kind) await page.evaluate(id => window.driver.start(id, [id + '.set']), kind)
    await exchange()
    assert.equal((await state()).viewId, ['timers', 'climate'].includes(suite) ? 'home' : 'rooms/kitchen')
    assert.equal((await state()).controlsEnabled, true)
    await exerciseSuite(page, state, exchange, kind)
    await page.close()
    assert.deepEqual(faults, [])
  } finally {
    peer.stdin.end()
    assert.deepEqual(await exit, [0, null])
  }
}

run().catch(e => { console.error(e.stack); process.exitCode = 1 })

async function exercise(page, state, exchange) {
  const button = key => page.getByTestId('room-control-' + key)
  const status = (key, phase) => page.locator(`[data-control="${key}"][data-status="${phase}"]`).waitFor()
  let calls = 0
  for (const key of ['lamp', 'switch', 'fan', 'scene']) {
    const scene = key === 'scene'
    const action = scene ? 'scene.activate' : key + '.set'
    await status(key, 'ready')
    await button(key).tap()
    await status(key, 'pending')
    assert.equal(await button(key).isDisabled(), true)
    assert.deepEqual((await state()).pendingActions, [action])
    // A second click on the disabled button cannot submit a second command.
    await button(key).evaluate(el => el.click())
    assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
    await status(key, 'pending')
    if (!scene) assert.equal((await state()).model[key].on, false)
    const released = await exchange('deliver')
    if (scene) {
      assert.deepEqual(released, { calls, results: [] })
      await status(key, 'pending')
      assert.deepEqual(await exchange('expire'), { calls, results: ['error'] })
      await status(key, 'fault')
      assert.equal(await button(key).getAttribute('data-reason'), 'error')
    } else {
      assert.deepEqual(released, { calls, results: ['confirmed'] })
      await status(key, 'confirmed')
      assert.equal((await state()).model[key].on, true)
      assert.equal(await button(key).getAttribute('data-on'), 'true')
    }
    assert.deepEqual((await state()).pendingActions, [])
  }
  // Exercise the opposite direction, including the actual resolved service and target.
  await button('lamp').tap()
  assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
  await status('lamp', 'pending')
  assert.deepEqual(await exchange('deliver'), { calls, results: ['confirmed'] })
  await status('lamp', 'confirmed')
  assert.equal(await button('lamp').getAttribute('data-on'), 'false')
  await page.evaluate(() => window.driver.deny())
  assert.deepEqual(await exchange(), { calls: 5, results: ['rejected'] })
  assert.equal((await state()).feedback.reason, 'rejected')
  await page.evaluate(() => window.driver.stop())
  console.log('Room controls passed. Four confirmed power changes, one unconfirmed scene and one rejected intent.')
}

// Drive the actual Home detail plus the test-only confirmation row through
// the same isolated gateway and correlated mock observations as the controls.
async function exerciseSheet(page, state, exchange, kind) {
  const button = name => page.getByTestId(kind + '-' + name)
  const value = page.getByTestId('detail-' + kind).locator('.big')
  const phase = name => page.locator(`[data-testid="${kind}-actions"][data-status="${name}"]`).waitFor()
  const initial = kind === 'lock' ? 'Locked' : 'Closed'
  const changed = kind === 'lock' ? 'Unlocked' : 'Open'
  await phase('ready')
  assert.equal(await value.innerText(), initial)
  await button('intent').tap()
  await phase('armed')
  assert.deepEqual(await exchange(), { calls: 0, results: [] })
  const other = kind === 'lock' ? 'moving' : 'jammed'
  assert.deepEqual(await exchange(other), { calls: 0, results: [] })
  await page.clock.runFor(650)
  await phase('armed')
  await button('confirm').tap()
  await phase('pending')
  assert.deepEqual((await state()).pendingActions, [kind + '.set'])
  assert.deepEqual(await exchange(), { calls: 1, results: ['accepted'] })
  assert.equal(await value.innerText(), initial)
  const observed = await exchange('deliver', async () => {
    await phase('pending')
    assert.equal(await value.innerText(), initial)
    assert.equal(await button('status').getAttribute('data-waiting'), 'observation')
  })
  assert.deepEqual(observed, { calls: 1, results: ['confirmed'] })
  await phase('confirmed')
  assert.equal(await value.innerText(), changed)
  assert.deepEqual(await exchange(), { calls: 1, results: [] })
  await page.evaluate(() => window.driver.stop())
  console.log('Access sheet passed through isolated gateway with one observed change for ' + kind)
}

async function exerciseAccess(page, state, exchange) {
  let calls = 0
  const button = (key, name) => page.getByTestId(key + '-' + name)
  const phase = (key, name) => page.locator(`[data-testid="${key}-status"][data-status="${name}"]`).waitFor()
  const idle = async () => {
    assert.deepEqual((await state()).pendingActions, [])
    assert.deepEqual(await exchange(), { calls, results: [] })
  }
  async function arm(key) {
    await button(key, 'intent').tap()
    await phase(key, 'armed')
    assert.equal(await button(key, 'confirm').isDisabled(), true)
    await button(key, 'confirm').evaluate(el => el.click())
    await idle()
    // Advance only the simulated double-tap guard, keeping all other deadlines frozen.
    await page.clock.runFor(600)
    assert.equal(await button(key, 'confirm').isEnabled(), true)
  }
  for (const [key, before, after] of [
    ['lock', 'locked', 'unlocked'], ['garage', 'closed', 'open'],
    ['lock', 'unlocked', 'locked'], ['garage', 'open', 'closed'],
  ]) {
    const observation = async () => (await state()).model[key].state
    assert.equal(await observation(), before)
    await arm(key)
    await button(key, 'cancel').tap()
    assert.equal(await button(key, 'confirm').isDisabled(), true)
    await idle()
    await arm(key)
    await button(key, 'confirm').tap()
    await phase(key, 'pending')
    await button(key, 'confirm').evaluate(el => el.click())
    assert.deepEqual((await state()).pendingActions, [key + '.set'])
    assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
    await phase(key, 'pending')
    assert.equal(await observation(), before)
    const beforeDiff = async () => {
      assert.equal(await observation(), before)
      await phase(key, 'pending')
      assert.equal(await button(key, 'status').getAttribute('data-waiting'), 'observation')
      assert.equal(await button(key, 'intent').isDisabled(), true)
    }
    assert.deepEqual(await exchange('deliver', calls <= 2 ? beforeDiff : undefined), { calls, results: ['confirmed'] })
    await phase(key, 'confirmed')
    assert.equal(await observation(), after)
    await idle()
  }

  const oldEpoch = (await state()).epoch
  assert.deepEqual(await exchange('offline'), { calls, results: [] })
  assert.equal((await state()).controlsEnabled, false)
  for (const key of ['garage', 'lock']) assert.equal(await button(key, 'status').getAttribute('data-outcome'), null)
  assert.deepEqual(await exchange('recover'), { calls, results: [] })
  assert.ok((await state()).epoch > oldEpoch)
  for (const key of ['garage', 'lock']) await phase(key, 'ready')
  await idle()

  // Loss of eligibility cancels the pending question without a second command.
  for (const [key, change, status] of [['garage', 'moving', 'moving'], ['lock', 'jammed', 'fault']]) {
    await arm(key)
    assert.deepEqual(await exchange(change), { calls, results: [] })
    await phase(key, status)
    assert.equal(await button(key, 'confirm').isDisabled(), true)
    assert.equal(await button(key, 'intent').isDisabled(), true)
    assert.deepEqual(await exchange('settled'), { calls, results: [] })
    await phase(key, 'ready')
    assert.equal(await button(key, 'confirm').isDisabled(), true)
    await button(key, 'confirm').evaluate(el => el.click())
    await idle()
  }
  await page.evaluate(() => window.driver.stop())
  console.log('Access controls passed. Four confirmed transitions, cancellation, movement and jam checks.')
}

// Touch release can click the replacement node even if the original was removed.
async function holdTouch(page, button, change) {
  const cdp = await page.context().newCDPSession(page)
  const { x, y, width, height } = await button.boundingBox()
  const point = { x: x + width / 2, y: y + height / 2 }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
  await change()
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await cdp.detach()
}

async function exerciseTransport(page, state, exchange) {
  const select = speaker => page.getByTestId('select-' + speaker).tap()
  const button = page.getByTestId('playback')
  const shown = async (speaker, reading, status) => {
    assert.equal(await page.getByTestId('transport').getAttribute('data-selected'), speaker)
    const label = page.getByTestId('playback-status')
    assert.equal(await label.getAttribute('data-state'), reading)
    assert.equal((await label.locator('.value').innerText()).trim(), reading === 'playing' ? 'Playing' : 'Paused')
    assert.equal((await button.innerText()).trim(), reading === 'playing' ? 'Pause' : 'Play')
    if (status === 'fault') {
      assert.equal(await label.getAttribute('data-reason'), 'error')
      assert.equal(await label.locator('.note').innerText(), 'Failed')
    }
    assert.equal(await button.getAttribute('data-status'), status)
    assert.equal((await state()).model[speaker].state, reading)
    assert.equal(await button.isDisabled(), status === 'pending')
  }

  await holdTouch(page, button, () => page.getByTestId('select-den').evaluate(el => el.click()))
  await shown('den', 'playing', 'ready')
  await select('kitchen')
  await shown('kitchen', 'paused', 'ready')
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  assert.deepEqual(await exchange(), { calls: 0, results: [] })
  await button.tap()
  await shown('kitchen', 'paused', 'pending')
  await button.evaluate(el => el.click())
  await select('den')
  assert.deepEqual(await exchange(), { calls: 1, results: ['accepted'] })
  assert.deepEqual((await state()).pendingActions, ['kitchen.playback'])
  await shown('den', 'playing', 'ready')
  assert.deepEqual(await exchange('deliver'), { calls: 1, results: ['confirmed'] })
  await shown('den', 'playing', 'ready')
  assert.equal((await state()).model.kitchen.state, 'playing')

  // Only the selected speaker can complete its command, even with a matching context elsewhere.
  await button.tap()
  assert.deepEqual(await exchange(), { calls: 2, results: ['accepted'] })
  assert.deepEqual(await exchange('other_speaker'), { calls: 2, results: [] })
  await shown('den', 'playing', 'pending')
  await select('kitchen')
  await shown('kitchen', 'paused', 'ready')
  await select('den')
  await shown('den', 'playing', 'pending')
  const earlyResult = () => shown('den', 'playing', 'ready')
  assert.deepEqual(await exchange('deliver', earlyResult), { calls: 2, results: ['confirmed'] })
  await shown('den', 'paused', 'ready')

  await button.press('Space')
  assert.deepEqual(await exchange(), { calls: 3, results: ['accepted'] })
  assert.deepEqual(await exchange('unrelated_resume'), { calls: 3, results: [] })
  await shown('den', 'playing', 'pending')
  await button.evaluate(el => el.click())
  assert.deepEqual(await exchange('expire'), { calls: 3, results: ['error'] })
  await shown('den', 'playing', 'fault')
  await select('kitchen')
  await shown('kitchen', 'paused', 'ready')
  assert.deepEqual(await exchange(), { calls: 3, results: [] })
  await page.evaluate(() => window.driver.stop())
  console.log('Transport passed. Two player changes, wrong speaker ignored and expiry without retry.')
}

async function exerciseShades(page, state, exchange) {
  const button = name => page.getByTestId(name)
  const status = (key, phase) => page.locator(`[data-testid="${key}-status"][data-status="${phase}"]`).waitFor()
  let calls = 0
  for (const group of ['kitchen', 'dining']) {
    for (const operation of ['tilt', 'open', 'close']) {
      await button(group + '-' + operation).tap()
      await status(group, 'pending')
      assert.deepEqual((await state()).pendingActions, [group + '.' + operation])
      for (const sibling of ['tilt', 'open', 'close']) {
        const control = button(group + '-' + sibling)
        assert.equal(await control.isDisabled(), true)
        await control.evaluate(el => el.click())
      }
      assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
      assert.deepEqual(await exchange('deliver'), { calls, results: [] })
      await status(group, 'pending')
      assert.deepEqual(await exchange('expire'), { calls, results: ['error'] })
      await status(group, 'fault')
      assert.deepEqual((await state()).pendingActions, [])
    }
  }

  for (const [key, next] of [['one', 'open'], ['two', 'close'], ['one', 'close'], ['two', 'open']]) {
    const other = key === 'one' ? 'two' : 'one'
    const before = (await state()).model
    assert.equal(await button(key + (next === 'open' ? '-close' : '-open')).isDisabled(), true)
    await button(key + '-' + next).tap()
    await status(key, 'pending')
    for (const op of ['open', 'close']) assert.equal(await button(key + '-' + op).isDisabled(), true)
    assert.deepEqual((await state()).pendingActions, [key + '.set'])
    assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
    assert.deepEqual((await state()).model, before)
    assert.deepEqual(await exchange('deliver'), { calls, results: ['confirmed'] })
    const after = (await state()).model
    assert.equal(after[key].state, next === 'open' ? 'open' : 'closed')
    assert.deepEqual(after[other], before[other])
    await status(key, 'ready')
    assert.equal(await button(key + '-status').getAttribute('data-state'), after[key].state)
    assert.ok((await button(key + '-status').innerText()).toLowerCase().includes(after[key].state))
    assert.equal(await button(key + '-' + next).isDisabled(), true)
  }
  // Tap while the display still shows a stationary group. The peer sees
  // motion before it receives this command, and must reject it without a call.
  await button('kitchen-tilt').tap()
  await status('kitchen', 'pending')
  assert.deepEqual(await exchange('motion_before_tap'), { calls, results: ['rejected'] })
  assert.deepEqual((await state()).pendingActions, [])
  await status('kitchen', 'moving')
  await status('one', 'moving')
  assert.equal(await button('two-close').isEnabled(), true)
  for (const id of ['one-open', 'one-close', 'kitchen-tilt', 'kitchen-open', 'kitchen-close']) {
    assert.equal(await button(id).isDisabled(), true)
    await button(id).evaluate(el => el.click())
  }
  assert.deepEqual(await exchange(), { calls: 10, results: [] })
  await page.evaluate(() => window.driver.stop())
  console.log('Shades passed. Six scene receipts without false confirmation and four individual changes.')
}

async function exerciseTimers(page, state, exchange) {
  const button = id => page.getByTestId('timer' + id)
  const press = (slot, op) => button(slot + '-' + op).tap()
  const pending = async actions => assert.deepEqual((await state()).pendingActions.slice().sort(), actions)

  // Neither an expired confirmation nor a new timer in the same slot inherits the first tap.
  const phase = (slot, status) => page.locator('[data-testid="timer' + slot + '-status"][data-status="' + status + '"]').waitFor()
  async function displayed(slot, status, expectedState, time) {
    await phase(slot, status)
    const row = button(slot + '-status')
    assert.equal(await row.getAttribute('data-state'), expectedState)
    assert.equal(await row.locator('.value').innerText(), time)
  }
  await press(2, 'cancel')
  await phase(2, 'armed')
  await page.clock.fastForward(3000)
  await phase(2, 'ready')
  await press(2, 'cancel')
  assert.deepEqual(await exchange(), { calls: 0, results: [] })
  assert.deepEqual(await exchange('replace'), { calls: 0, results: [] })
  await press(2, 'cancel')
  assert.deepEqual(await exchange(), { calls: 0, results: [] })
  await page.clock.fastForward(2999)
  await press(2, 'cancel')
  await press(1, 'add')
  await press(3, 'stop')
  const actions = ['timer1.add', 'timer2.cancel', 'timer3.stop']
  await pending(actions)
  assert.deepEqual(await exchange(), { calls: 3, results: ['accepted', 'accepted', 'accepted'] })
  await pending(actions)
  await displayed(1, 'pending', 'active', '2:00')
  await displayed(2, 'pending', 'paused', '1:30')
  await displayed(3, 'pending', 'ringing', '0:00')
  assert.equal((await state()).model.timer1.seconds, 120)
  assert.equal((await state()).model.timer3.state, 'ringing')
  for (const id of ['1-add', '1-cancel', '2-add', '2-cancel', '3-stop']) {
    assert.equal(await button(id).isDisabled(), true)
    await button(id).evaluate(el => el.click())
  }
  assert.deepEqual(await exchange('silence'), { calls: 3, results: ['confirmed'] })
  await pending(actions.slice(0, 2))
  assert.equal((await state()).model.timer3.state, 'idle')
  await displayed(3, 'ready', 'idle', '0:00')
  assert.deepEqual(await exchange('extend'), { calls: 3, results: ['confirmed'] })
  await pending(['timer2.cancel'])
  assert.equal((await state()).model.timer1.seconds, 179)
  await displayed(1, 'ready', 'active', '2:59')
  assert.deepEqual(await exchange('cancel'), { calls: 3, results: ['confirmed'] })
  await pending([])
  assert.equal((await state()).model.timer2.state, 'idle')
  await displayed(2, 'ready', 'idle', '0:00')
  assert.deepEqual(await exchange(), { calls: 3, results: [] })
  await page.evaluate(() => window.driver.stop())
  console.log('Kitchen timers passed. Three slots, replacement, cancel boundary, add and stop.')
}

async function exerciseClimate(page, state, exchange) {
  const button = id => page.getByTestId('zone' + id)
  const phase = (zone, status) => page.locator(`[data-testid="zone${zone}-status"][data-status="${status}"]`).waitFor()
  let calls = 0
  async function request(zone, action) {
    const before = (await state()).model
    const tap = button(zone + '-' + action)
    await tap.tap()
    await phase(zone, 'pending')
    assert.ok(await button(zone + '-off').isDisabled())
    await tap.evaluate(el => el.click())
    assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
    await phase(zone, 'pending')
    assert.deepEqual((await state()).model, before)
  }
  const displayed = async (id, expected) => {
    assert.ok(await button(id).isVisible())
    assert.equal(await button(id).innerText(), expected + '°')
  }
  await displayed('1-current', 68.4)
  // Hold the original button while another user changes this zone. A release
  // must never reinterpret the gesture against the replacement setpoint.
  const hold = (id, ...events) => holdTouch(page, button(id), async () => {
    for (const event of events) assert.deepEqual(await exchange(event), { calls, results: [] })
  })
  await hold('1-up', 'raised')
  await displayed('1-target', 72)
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await button('1-off').hover()
  await page.mouse.down()
  await exchange('cool')
  await exchange('reset')
  await page.mouse.up()
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await hold('2-low-up', 'wider')
  await displayed('2-high', 77)
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  // Changing mode can put the single target underneath a held range button.
  await hold('2-high-up', 'single')
  await displayed('2-target', 70)
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await button('1-up').focus()
  await page.keyboard.down('Space')
  await exchange('raised')
  await page.keyboard.up('Space')
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await exchange('reset')
  // Other zones and a fresh measurement leave this gesture intact.
  await hold('1-up', 'measured', 'normal')
  await phase(1, 'pending')
  await displayed('1-current', 68.5)
  assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
  await displayed('1-target', 70)
  await request(2, 'low-up')
  await displayed('2-low', 65)
  assert.deepEqual((await state()).pendingActions.sort(), ['zone1.set', 'zone2.set'])
  // An unrelated observation at exactly the desired temperature doesn't settle the request.
  assert.deepEqual(await exchange('other'), { calls, results: [] })
  await phase(1, 'pending')
  assert.deepEqual(await exchange('low'), { calls, results: ['confirmed'] })
  assert.deepEqual((await state()).pendingActions, ['zone1.set'])
  await phase(1, 'pending')
  assert.deepEqual(await exchange('heat'), { calls, results: ['confirmed'] })
  assert.equal((await state()).model.zone1.target, 71)
  await displayed('1-target', 71)
  await displayed('2-low', 66)
  await request(2, 'high-down')
  await displayed('2-high', 75)
  assert.deepEqual(await exchange('high'), { calls, results: ['confirmed'] })
  assert.deepEqual((await state()).model.zone2, { mode: 'auto', current: 71, low: 66, high: 74 })
  await displayed('2-high', 74)
  for (const mode of ['cool', 'off', 'auto']) {
    await request(1, mode)
    assert.deepEqual(await exchange(mode), { calls, results: ['confirmed'] })
    assert.equal((await state()).model.zone1.mode, mode)
    assert.equal(await button('1-' + mode).getAttribute('aria-pressed'), 'true')
  }
  await request(1, 'heat')
  assert.deepEqual(await exchange('expire'), { calls, results: ['error'] })
  await phase(1, 'fault')
  assert.equal(await button('1-status').getAttribute('data-reason'), 'error')
  assert.equal(await button('1-status').getAttribute('data-action'), 'zone1-heat')
  await phase(2, 'ready')
  await displayed('2-high', 74)
  assert.equal((await state()).model.zone1.mode, 'auto')
  assert.deepEqual((await state()).pendingActions, [])
  await displayed('1-low', 67)
  await displayed('1-high', 76)
  assert.deepEqual(await exchange(), { calls: 7, results: [] })
  await page.evaluate(() => window.driver.stop())
  console.log('Climate passed. Held gestures, two zones, single and dual targets, modes, unrelated update and expiry.')
}

async function exerciseVolume(page, state, exchange) {
  const volume = part => page.getByTestId('volume-' + part)
  const select = speaker => page.getByTestId('select-' + speaker).tap()
  const shown = async (speaker, level, status) => {
    assert.equal(await page.getByTestId('transport').getAttribute('data-selected'), speaker)
    assert.equal(await volume('status').getAttribute('data-status'), status)
    assert.equal(await volume('value').innerText(), level + '%')
    assert.equal(await volume('up').isDisabled(), status === 'pending' || level === 100)
    assert.equal(await volume('down').isDisabled(), status === 'pending' || level === 0)
    assert.ok(await page.getByTestId('playback').isDisabled())
  }
  let calls = 0
  const step = async direction => {
    const tap = volume(direction)
    await tap.tap()
    await tap.evaluate(el => el.click())
    assert.deepEqual(await exchange(), { calls: ++calls, results: ['accepted'] })
  }
  await shown('kitchen', 35, 'ready')
  // A held step cannot become a command for another speaker or a different starting level.
  async function holdThen(change) {
    await volume('up').hover()
    await page.mouse.down()
    await change()
    await page.mouse.up()
    assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  }
  const switchToDen = () => page.getByTestId('select-den').evaluate(el => el.click())
  // Both selections publish before Svelte renders the next frame.
  await holdTouch(page, volume('up'), () => page.evaluate(() => {
    document.querySelector('[data-testid="select-den"]').click()
    document.querySelector('[data-testid="select-kitchen"]').click()
  }))
  await shown('kitchen', 35, 'ready')
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await holdTouch(page, volume('up'), switchToDen)
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await shown('den', 45, 'ready')
  await select('kitchen')
  await holdThen(switchToDen)
  await shown('den', 45, 'ready')
  await select('kitchen')
  await holdTouch(page, volume('up'), () => exchange('external'))
  assert.deepEqual(await page.evaluate(() => window.driver.drain()), [])
  await shown('kitchen', 45, 'ready')
  await exchange('restore')
  await holdThen(() => exchange('external'))
  await shown('kitchen', 45, 'ready')
  await exchange('restore')
  await shown('kitchen', 35, 'ready')
  await step('up')
  await shown('kitchen', 35, 'pending')
  await select('den')
  await shown('den', 45, 'ready')
  // Same context and desired value, wrong speaker. Kitchen must remain pending.
  assert.deepEqual(await exchange('other'), { calls, results: [] })
  await shown('den', 40, 'ready')
  await step('down')
  await shown('den', 40, 'pending')
  assert.deepEqual((await state()).pendingActions.sort(), ['den.volume', 'kitchen.volume'])
  assert.deepEqual(await exchange('quieter'), { calls, results: ['confirmed'] })
  await shown('den', 35, 'ready')
  await select('kitchen')
  await shown('kitchen', 35, 'pending')
  assert.deepEqual(await exchange('louder'), { calls, results: ['confirmed'] })
  await shown('kitchen', 40, 'ready')
  await step('up')
  await select('den')
  assert.deepEqual(await exchange('expire'), { calls, results: ['error'] })
  await shown('den', 35, 'ready')
  await select('kitchen')
  await shown('kitchen', 40, 'fault')
  await select('den')
  assert.deepEqual(await exchange('missing'), { calls, results: [] })
  assert.ok(await volume('up').isDisabled())
  assert.ok(await volume('down').isDisabled())
  assert.doesNotMatch(await volume('value').innerText(), /\d/)
  for (const [end, action, start, limit] of [['top', 'up', 98, 100], ['bottom', 'down', 2, 0]]) {
    assert.deepEqual(await exchange('near_' + end), { calls, results: [] })
    await shown('den', start, 'ready')
    await step(action)
    await shown('den', start, 'pending')
    assert.deepEqual(await exchange(end), { calls, results: ['confirmed'] })
    await shown('den', limit, 'ready')
    await volume(action).evaluate(el => el.click())
  }
  assert.deepEqual(await exchange(), { calls: 5, results: [] })
  assert.deepEqual((await state()).pendingActions, [])
  await holdTouch(page, volume('up'), async () => {
    assert.deepEqual(await exchange('offline'), { calls: 5, results: [] })
    assert.ok(await volume('up').isDisabled())
    await volume('up').evaluate(el => el.click())
    assert.deepEqual(await exchange('recover'), { calls: 5, results: [] })
  })
  await shown('den', 0, 'ready')
  assert.deepEqual(await exchange(), { calls: 5, results: [] })
  await page.evaluate(() => window.driver.stop())
  console.log('Volume passed. ASGI gateway, two speakers, independent receipts, expiry, limits and recovery.')
}
