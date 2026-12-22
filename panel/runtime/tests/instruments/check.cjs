// Real device details and controllers, synthetic frames only; no peer, route or listener.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

const SHADES = ['kitchen.tilt', 'kitchen.open', 'kitchen.close', 'dining.tilt', 'dining.open', 'dining.close', 'one.set', 'two.set']
const CLIMATE = ['zone1.mode', 'zone1.set', 'zone2.mode', 'zone2.set']
const shadeModel = () => ({ kitchen: { state: 'closed' }, dining: { state: 'open' }, one: { state: 'closed' }, two: { state: 'open' } })
const heat = (target = 70) => ({ mode: 'heat', current: 68.4, target })
const auto = (low = 65, high = 75) => ({ mode: 'auto', current: 71, low, high })
const climateModel = () => ({ zone1: heat(), zone2: auto() })

async function run() {
  const bundle = await script('instrument-driver.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, hasTouch: true, offline: true })
    page.setDefaultTimeout(5000)
    const faults = []
    page.on('request', () => faults.push('unexpected request'))
    page.on('websocket', () => faults.push('unexpected socket'))
    page.on('pageerror', error => faults.push(error.message))
    await page.clock.install({ time: new Date('2031-01-01T00:00:00Z') })
    await page.clock.pauseAt(new Date('2031-01-01T00:01:00Z'))
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    const rig = harness(page)
    await shades(page, rig)
    await climate(page, rig)
    assert.deepEqual(faults, [])
    await page.close()
    console.log('Integrated shade and thermostat sheets: exact commands, reported readings, compact layout, permissions, cancellation and feedback; no network.')
  } finally { await browser.close() }
}

function harness(page) {
  let seq = 0
  const state = () => page.evaluate(() => window.driver.state())
  const drain = () => page.evaluate(() => window.driver.drain())
  const receive = frames => page.evaluate(frames => window.driver.receive(frames), frames)
  const idle = async () => assert.deepEqual(await drain(), [], 'no unsolicited or repeated command')
  const phase = (key, status) => page.locator(`[data-testid="${key}-status"][data-status="${status}"]`).waitFor()
  return {
    state, drain, receive, idle, phase,
    async start(kind, target, capabilities, model, available = true, step = 1) {
      seq = 0
      await page.evaluate(({ kind, target, capabilities, step }) => window.driver.start(kind, target, capabilities, step), { kind, target, capabilities, step })
      const outgoing = await drain()
      assert.ok(outgoing.length >= 1)
      assert.equal(outgoing[0].type, 'hello')
      assert.ok(outgoing.every(frame => ['hello', 'view'].includes(frame.type)))
      const request = outgoing.at(-1)
      const viewId = kind === 'shade' ? 'rooms/kitchen' : 'home'
      assert.equal(request.viewId, viewId)
      await receive([{ type: 'snapshot', requestId: request.requestId, viewId, epoch: 1, seq: 0, available, model, schemaVersion: 1 }])
      await page.getByTestId('device-detail').waitFor()
      assert.equal((await state()).viewId, viewId)
      assert.equal(await page.getByTestId('device-detail').getAttribute('data-kind'), kind === 'shade' ? 'cover' : 'climate')
      await idle()
    },
    diff(changes, removed = []) { return receive([{ type: 'diff', epoch: 1, seq: ++seq, changes, removed }]) },
    result(command, status) { return receive([{ type: 'result', requestId: command.requestId, status }]) },
    async command(id, actionId, args) {
      await page.getByTestId(id).tap()
      const batch = await drain()
      assert.equal(batch.length, 1, `${id} sends once`)
      const command = batch[0]
      assert.equal(typeof command.requestId, 'string')
      assert.ok(command.requestId.length > 0)
      assert.deepEqual(command, { type: 'command', requestId: command.requestId, epoch: 1, actionId, args })
      return command
    },
    async disabled(ids) {
      for (const id of ids) {
        const button = page.getByTestId(id)
        assert.ok(await button.isDisabled(), id)
        await button.evaluate(element => element.click())
      }
      await idle()
    },
    async note(key, expected) { assert.equal(await page.getByTestId(key + '-status').locator('.note').innerText(), expected) },
  }
}

async function compact(page) {
  const detail = page.getByTestId('device-detail')
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    const overflow = await page.evaluate(() => {
      const root = document.documentElement
      const issues = []
      if (root.scrollWidth > innerWidth + 1 || root.scrollHeight > innerHeight + 1) issues.push('document')
      for (const element of document.querySelectorAll('.room, .detail, .device-sheet, [data-testid="device-detail"], [data-testid="device-detail"] *')) {
        const style = getComputedStyle(element)
        if (style.display === 'none' || !element.getClientRects().length) continue
        if (['auto', 'scroll'].includes(style.overflowY) && element.scrollHeight > element.clientHeight + 1) issues.push(element.className + ':vertical')
        if (['auto', 'scroll'].includes(style.overflowX) && element.scrollWidth > element.clientWidth + 1) issues.push(element.className + ':horizontal')
      }
      return issues
    })
    assert.deepEqual(overflow, [], `no scrolling at ${width}x${height}`)
    const box = await detail.boundingBox()
    assert.ok(box && box.x >= -1 && box.y >= -1 && box.x + box.width <= width + 1 && box.y + box.height <= height + 1, 'detail fits screen')
    for (const button of await detail.locator('button:visible').all()) {
      const target = await button.boundingBox()
      assert.ok(target && target.width >= 48 && target.height >= 48, `48px touch target: ${await button.getAttribute('data-testid')}`)
      assert.ok(target.x >= -1 && target.y >= -1 && target.x + target.width <= width + 1 && target.y + target.height <= height + 1, 'button fits screen')
    }
  }
  await page.setViewportSize({ width: 1280, height: 720 })
}

async function touchHeld(page, id, change, cancel = false) {
  const cdp = await page.context().newCDPSession(page)
  try {
    const box = await page.getByTestId(id).boundingBox()
    assert.ok(box)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: box.x + box.width / 2, y: box.y + box.height / 2 }] })
    await change()
    await cdp.send('Input.dispatchTouchEvent', { type: cancel ? 'touchCancel' : 'touchEnd', touchPoints: [] })
  } finally { await cdp.detach() }
}

async function canceledGestures(page, rig, id) {
  await touchHeld(page, id, rig.idle, true)
  await rig.idle()
  const box = await page.getByTestId(id).boundingBox()
  assert.ok(box)
  const x = box.x + box.width / 2
  const y = box.y + box.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await rig.idle()
  await page.mouse.move(x + 16, y)
  await page.mouse.up()
  await rig.idle()
  await page.getByTestId(id).focus()
  await page.keyboard.down('Space')
  await rig.idle()
  await page.keyboard.press('Escape')
  await page.keyboard.up('Space')
  await rig.idle()
  await page.keyboard.down('Space')
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  await page.keyboard.up('Space')
  await rig.idle()
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.evaluate(() => window.dispatchEvent(new WheelEvent('wheel', { deltaY: 100 })))
  await page.mouse.up()
  await rig.idle()
}

async function revokeGesture(page, rig, id, capabilities) {
  await touchHeld(page, id, async () => {
    await page.evaluate(() => window.driver.allow([]))
    assert.equal(await page.getByTestId(id).count(), 0)
    await rig.idle()
    await page.evaluate(ids => window.driver.allow(ids), capabilities)
    await page.getByTestId(id).waitFor()
  })
  await rig.idle()
}

async function shades(page, rig) {
  for (const unit of ['kitchen', 'dining']) {
    await rig.start('shade', unit, SHADES, shadeModel())
    await rig.phase(unit, 'ready')
    const ids = ['tilt', 'open', 'close'].map(op => unit + '-' + op)
    assert.deepEqual(await page.getByTestId('device-detail').locator('button[data-testid]').evaluateAll(buttons => buttons.map(button => button.dataset.testid)), ids)
    assert.equal(await page.getByTestId(unit + '-status').getAttribute('data-state'), unit === 'kitchen' ? 'closed' : 'open')
    await compact(page)
    for (const op of ['tilt', 'open', 'close']) {
      const before = (await rig.state()).model
      const command = await rig.command(unit + '-' + op, unit + '.' + op, {})
      await rig.phase(unit, 'pending')
      await rig.disabled(ids)
      assert.deepEqual((await rig.state()).pendingActions, [unit + '.' + op])
      assert.deepEqual((await rig.state()).model, before)
      await rig.result(command, 'accepted')
      await rig.phase(unit, 'pending')
      await rig.result(command, 'confirmed')
      await rig.phase(unit, 'unconfirmed')
      await rig.note(unit, 'Sent, not confirmed')
      assert.deepEqual((await rig.state()).model, before, 'scene receipt does not invent a position')
    }
    const command = await rig.command(unit + '-open', unit + '.open', {})
    await rig.result(command, 'rejected')
    await rig.phase(unit, 'fault')
    await rig.note(unit, 'Not accepted')
    assert.equal(await page.getByTestId(unit + '-status').getAttribute('data-reason'), 'rejected')
    await rig.idle()
  }
  await rig.start('shade', 'kitchen', SHADES, shadeModel())
  const tilt = page.getByTestId('kitchen-tilt')
  await tilt.press('Space')
  const sent = await rig.drain()
  assert.deepEqual(sent.map(f => f.actionId), ['kitchen.tilt'])
  await rig.result(sent[0], 'confirmed')
  await rig.phase('kitchen', 'unconfirmed')
  await tilt.evaluate(node => node.click())
  const assisted = await rig.drain()
  assert.deepEqual(assisted.map(f => f.actionId), ['kitchen.tilt'])
  await rig.result(assisted[0], 'confirmed')
  await rig.idle()
  for (const unit of ['one', 'two']) {
    await rig.start('shade', unit, SHADES, shadeModel())
    await rig.phase(unit, 'ready')
    assert.equal(await page.getByTestId(unit + '-tilt').count(), 0)
    await compact(page)
    for (const open of unit === 'one' ? [true, false] : [false, true]) {
      const id = unit + (open ? '-open' : '-close')
      const other = unit + (open ? '-close' : '-open')
      await rig.disabled([other])
      const before = (await rig.state()).model
      const command = await rig.command(id, unit + '.set', { open })
      await rig.phase(unit, 'pending')
      await rig.disabled([id, other])
      await rig.result(command, 'accepted')
      assert.deepEqual((await rig.state()).model, before)
      await rig.diff({ [unit]: { state: open ? 'open' : 'closed' } })
      await rig.result(command, 'confirmed')
      await rig.phase(unit, 'ready')
      assert.equal(await page.getByTestId(unit + '-status').getAttribute('data-state'), open ? 'open' : 'closed')
      await rig.disabled([id])
    }
  }
  await rig.start('shade', 'kitchen', SHADES, shadeModel())
  await rig.phase('kitchen', 'ready')
  await canceledGestures(page, rig, 'kitchen-tilt')
  await touchHeld(page, 'kitchen-tilt', async () => {
    await rig.diff({ kitchen: { state: 'opening' } })
    await rig.phase('kitchen', 'moving')
    await rig.disabled(['kitchen-tilt', 'kitchen-open', 'kitchen-close'])
    await rig.diff({ kitchen: { state: 'closed' } })
    await rig.phase('kitchen', 'ready')
  })
  await rig.idle()
  await revokeGesture(page, rig, 'kitchen-tilt', SHADES)
  await rig.diff({}, ['kitchen'])
  await rig.phase('kitchen', 'missing')
  await rig.disabled(['kitchen-tilt', 'kitchen-open', 'kitchen-close'])
  await rig.start('shade', 'one', SHADES, { ...shadeModel(), one: { state: 'closing' } })
  await rig.phase('one', 'moving')
  await rig.disabled(['one-open', 'one-close'])
  await rig.start('shade', 'kitchen', ['kitchen.open', 'kitchen.*'], shadeModel())
  await rig.phase('kitchen', 'ready')
  assert.equal(await page.getByTestId('kitchen-tilt').count(), 0)
  assert.equal(await page.getByTestId('kitchen-close').count(), 0)
  assert.ok(await page.getByTestId('kitchen-open').isEnabled())
  await rig.start('shade', 'kitchen', ['kitchen.*', 'one.set.extra'], shadeModel())
  assert.equal(await page.getByTestId('kitchen-status').count(), 0)
  assert.equal(await page.getByTestId('kitchen-open').count(), 0)
  await rig.idle()
  await rig.start('shade', 'one', SHADES, shadeModel(), false)
  await rig.phase('one', 'missing')
  await rig.disabled(['one-open', 'one-close'])
}

async function climate(page, rig) {
  for (const zone of [1, 2]) {
    const key = 'zone' + zone
    await rig.start('climate', zone, CLIMATE, climateModel())
    await rig.phase(key, 'ready')
    await compact(page)
    if (zone === 1) {
      assert.equal(await page.getByTestId('device-detail').locator('.thermostat > strong').innerText(), '68.4°')
      assert.equal(await page.getByTestId('zone1-target').innerText(), '70°')
      assert.equal(await page.getByTestId('zone1-heat').getAttribute('aria-pressed'), 'true')
      assert.equal(await page.getByTestId('zone2-status').count(), 0)
    } else {
      assert.equal(await page.getByTestId('device-detail').locator('.thermostat > strong').innerText(), '71°')
      assert.equal(await page.getByTestId('zone2-low').innerText(), '65°')
      assert.equal(await page.getByTestId('zone2-high').innerText(), '75°')
      assert.equal(await page.getByTestId('zone2-auto').getAttribute('aria-pressed'), 'true')
    }
  }
  await rig.start('climate', 1, CLIMATE, climateModel())
  await rig.phase('zone1', 'ready')
  await canceledGestures(page, rig, 'zone1-up')
  await touchHeld(page, 'zone1-up', async () => {
    await rig.diff({ zone1: heat(72) })
    assert.equal(await page.getByTestId('zone1-target').innerText(), '72°')
    await rig.diff({ zone1: heat() })
  })
  await rig.idle()
  await page.getByTestId('zone1-up').focus()
  await page.keyboard.down('Space')
  await rig.diff({ zone1: heat(71) })
  await rig.diff({ zone1: heat() })
  await page.keyboard.up('Space')
  await rig.idle()
  await revokeGesture(page, rig, 'zone1-up', CLIMATE)
  const command = await rig.command('zone1-up', 'zone1.set', { target: 71 })
  await rig.phase('zone1', 'pending')
  await rig.disabled(['zone1-off', 'zone1-cool', 'zone1-auto', 'zone1-down', 'zone1-up'])
  assert.equal(await page.getByTestId('zone1-target').innerText(), '70°')
  await rig.result(command, 'accepted')
  await rig.phase('zone1', 'pending')
  await rig.diff({ zone2: auto(66, 76) })
  await rig.phase('zone1', 'pending')
  await rig.diff({ zone1: heat(71) })
  await rig.result(command, 'confirmed')
  await rig.phase('zone1', 'ready')
  assert.equal(await page.getByTestId('zone1-target').innerText(), '71°')
  for (const [mode, reading] of [['auto', auto()], ['off', { mode: 'off', current: 68.4 }], ['cool', { mode: 'cool', current: 68.4, target: 74 }], ['heat', heat()]]) {
    const sent = await rig.command('zone1-' + mode, 'zone1.mode', { mode })
    await rig.phase('zone1', 'pending')
    await rig.diff({ zone1: reading })
    await rig.result(sent, 'confirmed')
    await rig.phase('zone1', 'ready')
    assert.equal(await page.getByTestId('zone1-' + mode).getAttribute('aria-pressed'), 'true')
    await rig.disabled(['zone1-' + mode])
  }
  const failed = await rig.command('zone1-up', 'zone1.set', { target: 71 })
  await rig.result(failed, 'error')
  await rig.phase('zone1', 'fault')
  await rig.note('zone1', 'Failed')
  assert.equal(await page.getByTestId('zone1-status').getAttribute('data-reason'), 'error')
  assert.equal(await page.getByTestId('zone1-status').getAttribute('data-action'), 'zone1-up')
  await rig.idle()
  await rig.command('zone1-up', 'zone1.set', { target: 71 })
  await page.clock.runFor(3001)
  await rig.phase('zone1', 'fault')
  await rig.note('zone1', 'No confirmation')
  assert.equal(await page.getByTestId('zone1-target').innerText(), '70°')
  assert.deepEqual((await rig.state()).pendingActions, [])
  await rig.idle()
  await rig.start('climate', 2, CLIMATE, climateModel())
  await rig.phase('zone2', 'ready')
  await touchHeld(page, 'zone2-high-up', async () => {
    await rig.diff({ zone2: heat() })
    assert.equal(await page.getByTestId('zone2-target').innerText(), '70°')
  })
  await rig.idle()
  await rig.diff({ zone2: auto() })
  for (const [step, args] of [['low-up', { low: 66, high: 75 }], ['high-down', { low: 66, high: 74 }]]) {
    const sent = await rig.command('zone2-' + step, 'zone2.set', args)
    await rig.phase('zone2', 'pending')
    await rig.result(sent, 'accepted')
    await rig.diff({ zone2: auto(args.low, args.high) })
    await rig.result(sent, 'confirmed')
    await rig.phase('zone2', 'ready')
    assert.equal(await page.getByTestId('zone2-low').innerText(), args.low + '°')
    assert.equal(await page.getByTestId('zone2-high').innerText(), args.high + '°')
  }
  await rig.diff({ zone2: auto(68, 70) })
  await rig.disabled(['zone2-low-up', 'zone2-high-down'])
  await rig.diff({ zone2: heat(55) })
  await rig.disabled(['zone2-down'])
  await rig.diff({ zone2: { mode: 'cool', current: 71, target: 85 } })
  await rig.disabled(['zone2-up'])
  await rig.diff({ zone2: { mode: 'auto', current: 71, low: 70, high: 71 } })
  await rig.phase('zone2', 'unavailable')
  await rig.disabled(['zone2-off', 'zone2-heat', 'zone2-cool', 'zone2-auto'])
  await rig.start('climate', 1, CLIMATE, { zone1: heat(67.5) }, true, 0.5)
  await rig.phase('zone1', 'ready')
  assert.equal(await page.getByTestId('zone1-target').innerText(), '67.5°')
  const half = await rig.command('zone1-up', 'zone1.set', { target: 68 })
  await rig.phase('zone1', 'pending')
  assert.equal(await page.getByTestId('zone1-target').innerText(), '67.5°')
  await rig.diff({ zone1: heat(68) })
  await rig.result(half, 'confirmed')
  assert.equal(await page.getByTestId('zone1-target').innerText(), '68°')
  await rig.diff({ zone1: auto(66.5, 68.5) })
  await rig.disabled(['zone1-low-up', 'zone1-high-down'])
  await compact(page)
  const range = await rig.command('zone1-high-up', 'zone1.set', { low: 66.5, high: 69 })
  await rig.result(range, 'rejected')
  await rig.phase('zone1', 'fault')
  await compact(page)
  await rig.diff({ zone1: heat(67.25) })
  await rig.phase('zone1', 'unavailable')
  await rig.start('climate', 1, ['zone1.set'], climateModel())
  await rig.phase('zone1', 'ready')
  assert.equal(await page.getByTestId('zone1-cool').count(), 0)
  assert.ok(await page.getByTestId('zone1-up').isEnabled())
  await rig.start('climate', 1, ['zone1.mode'], climateModel())
  await rig.phase('zone1', 'ready')
  assert.equal(await page.getByTestId('zone1-up').count(), 0)
  assert.ok(await page.getByTestId('zone1-cool').isEnabled())
  await rig.start('climate', 1, ['zone1.*', 'zone1.set.extra'], climateModel())
  assert.equal(await page.getByTestId('zone1-status').count(), 0)
  assert.equal(await page.getByTestId('zone1-up').count(), 0)
  await rig.idle()
  await rig.start('climate', 1, CLIMATE, climateModel(), false)
  await rig.phase('zone1', 'stale')
  await rig.disabled(['zone1-off', 'zone1-cool', 'zone1-auto', 'zone1-down', 'zone1-up'])
}

run().catch(error => { console.error(error.stack); process.exitCode = 1 })
