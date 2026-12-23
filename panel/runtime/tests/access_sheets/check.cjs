// Real access detail and action controls; synthetic local frames, no peer or service.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

const VIEW = 'rooms/kitchen'
const GUARD = 650
const WINDOW = 8000
const rules = {
  lock: { from: 'locked', to: 'unlocked', via: 'unlocking', back: 'locking', args: { locked: false }, reverse: { locked: true }, value: 'Locked', next: 'Unlocked' },
  garage: { from: 'closed', to: 'open', via: 'opening', back: 'closing', args: { open: true }, reverse: { open: false }, value: 'Closed', next: 'Open' },
}

async function run() {
  const bundle = await script('access-sheet-driver.ts')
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
    // Include the same local icon paths the Vite plugin puts in the served page.
    const html = require('node:fs').readFileSync('panel/client/dist/index.html', 'utf8')
    const sprite = html.match(/<div hidden><svg>.*?<\/svg><\/div>/s)?.[0]
    assert.ok(sprite)
    await page.evaluate(markup => document.body.insertAdjacentHTML('afterbegin', markup), sprite)
    await page.addStyleTag({ content: bundle.css })
    await page.addScriptTag({ content: bundle.js })
    const rig = harness(page)
    for (const kind of ['lock', 'garage']) {
      await confirmation(page, rig, kind)
      await invalidations(page, rig, kind)
      await gestures(page, rig, kind)
      await permissions(page, rig, kind)
    }
    assert.deepEqual(faults, [])
    await page.close()
    console.log('Integrated lock and garage sheets: guarded confirmation, exact commands, authoritative readback, interruption, permissions and compact layout; no network.')
  } finally { await browser.close() }
}

function harness(page) {
  let seq = 0
  let kind
  const drain = () => page.evaluate(() => window.driver.drain())
  const state = () => page.evaluate(() => window.driver.state())
  const receive = frames => page.evaluate(frames => window.driver.receive(frames), frames)
  const idle = async () => assert.deepEqual(await drain(), [], 'no unsolicited or repeated command')
  const phase = status => page.locator(`[data-testid="${kind}-status"][data-status="${status}"]`).waitFor()
  const value = () => page.getByTestId('detail-' + kind).locator('.big').innerText()
  const icon = () => page.getByTestId('detail-' + kind).locator('svg path[data-icon]').getAttribute('data-icon')
  const allow = ids => page.evaluate(ids => window.driver.allow(ids), ids)
  const advance = async ms => {
    // Keep session liveness separate from the confirmation window under test.
    while (ms > 0) {
      const step = Math.min(ms, 3000)
      await receive([{ type: 'diff', epoch: 1, seq: ++seq, changes: {}, removed: [] }])
      await page.clock.runFor(step)
      ms -= step
    }
  }
  return {
    state, drain, receive, idle, phase, value, allow, advance, icon,
    async start(next, capabilities = [next + '.set'], available = true) {
      kind = next
      seq = 0
      await page.evaluate(({ kind, capabilities }) => window.driver.start(kind, capabilities), { kind, capabilities })
      const outgoing = await drain()
      assert.ok(outgoing.length >= 1)
      assert.equal(outgoing[0].type, 'hello')
      assert.ok(outgoing.every(frame => ['hello', 'view'].includes(frame.type)))
      const request = outgoing.at(-1)
      assert.equal(request.viewId, VIEW)
      await receive([{ type: 'snapshot', requestId: request.requestId, viewId: VIEW, epoch: 1, seq: 0, available, model: { [kind]: { state: rules[kind].from } }, schemaVersion: 1 }])
      await page.getByTestId('access-detail').waitFor()
      assert.equal((await state()).viewId, VIEW)
      assert.equal(await page.getByTestId((kind === 'lock' ? 'garage' : 'lock') + '-actions').count(), 0, 'one access control per sheet')
      await idle()
    },
    diff(reading, removed = []) { return receive([{ type: 'diff', epoch: 1, seq: ++seq, changes: reading === null ? {} : { [kind]: { state: reading } }, removed }]) },
    result(command, status) { return receive([{ type: 'result', requestId: command.requestId, status }]) },
    async disabled(ids) {
      for (const id of ids) {
        const button = page.getByTestId(kind + '-' + id)
        assert.ok(await button.isDisabled(), `${kind}-${id} disabled`)
        await button.evaluate(element => element.click())
      }
      await idle()
    },
    async arm() {
      await page.getByTestId(kind + '-intent').tap()
      await phase('armed')
      await idle()
      await page.clock.runFor(GUARD)
      assert.ok(await page.getByTestId(kind + '-confirm').isEnabled())
    },
    async confirm(args) {
      const before = (await state()).model
      await page.getByTestId(kind + '-confirm').tap()
      const batch = await drain()
      assert.equal(batch.length, 1, 'separate confirm sends exactly once')
      const command = batch[0]
      assert.equal(typeof command.requestId, 'string')
      assert.ok(command.requestId.length > 0)
      assert.deepEqual(command, { type: 'command', requestId: command.requestId, epoch: 1, actionId: kind + '.set', args })
      await phase('pending')
      assert.deepEqual((await state()).model, before, 'no optimistic reading')
      return command
    },
  }
}

async function compact(page) {
  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    const issues = await page.getByTestId('access-detail').evaluate(detail => {
      const problems = []
      const root = document.documentElement
      if (root.scrollWidth > innerWidth + 1 || root.scrollHeight > innerHeight + 1) problems.push('document scroll')
      for (const element of [detail, ...detail.querySelectorAll('*')]) {
        if (!element.getClientRects().length || getComputedStyle(element).display === 'none') continue
        const box = element.getBoundingClientRect()
        if (box.left < -1 || box.top < -1 || box.right > innerWidth + 1 || box.bottom > innerHeight + 1) problems.push('outside viewport: ' + element.tagName)
        if (element.scrollWidth > element.clientWidth + 1 || element.scrollHeight > element.clientHeight + 1) problems.push('clipped content: ' + element.tagName)
        if (element.tagName === 'BUTTON' && (box.width < 48 || box.height < 48)) problems.push('small target: ' + element.dataset.testid)
        // The sheet is fixed to the screen, so nothing outside it can clip it.
        for (let child = element, parent; (parent = child.parentElement) && getComputedStyle(child).position !== 'fixed'; child = parent) {
          const style = getComputedStyle(parent)
          const clip = parent.getBoundingClientRect()
          if (['hidden', 'clip', 'auto', 'scroll'].includes(style.overflowX) && (box.left < clip.left - 1 || box.right > clip.right + 1)) problems.push('horizontal clipping')
          if (['hidden', 'clip', 'auto', 'scroll'].includes(style.overflowY) && (box.top < clip.top - 1 || box.bottom > clip.bottom + 1)) problems.push('vertical clipping')
        }
      }
      return problems
    })
    assert.deepEqual(issues, [], `sheet fits without clipping at ${width}x${height}`)
  }
  await page.setViewportSize({ width: 1280, height: 720 })
}

async function confirmation(page, rig, kind) {
  const rule = rules[kind]
  await rig.start(kind)
  await rig.phase('ready')
  assert.equal(await rig.value(), rule.value)
  assert.equal(await rig.icon(), kind === 'lock' ? 'locks' : 'garage')
  await compact(page)
  await rig.disabled(['confirm', 'cancel'])
  await page.getByTestId(kind + '-intent').tap()
  await rig.phase('armed')
  assert.equal(await page.getByTestId(kind + '-intent').isVisible(), false)
  assert.ok(await page.getByTestId(kind + '-cancel').isVisible())
  assert.ok(await page.getByTestId(kind + '-confirm').isVisible())
  await rig.disabled(['intent', 'confirm'])
  await page.clock.runFor(599)
  await rig.disabled(['confirm'])
  await page.clock.runFor(GUARD - 599)
  assert.ok(await page.getByTestId(kind + '-confirm').isEnabled())
  await compact(page)
  await page.getByTestId(kind + '-cancel').tap()
  await rig.phase('ready')
  assert.equal(await page.getByTestId(kind + '-status').getAttribute('data-outcome'), 'cancelled')
  await rig.disabled(['confirm', 'cancel'])
  await rig.advance(WINDOW + 1)
  await rig.idle()
  await rig.arm()
  await rig.advance(WINDOW - GUARD)
  await rig.phase('ready')
  assert.equal(await page.getByTestId(kind + '-status').getAttribute('data-outcome'), 'expired')
  await rig.disabled(['confirm', 'cancel'])
  await rig.arm()
  const command = await rig.confirm(rule.args)
  assert.equal(await rig.value(), rule.value)
  await rig.disabled(['intent', 'confirm', 'cancel'])
  await rig.result(command, 'accepted')
  await rig.phase('pending')
  await rig.result(command, 'confirmed')
  await rig.phase('pending')
  assert.equal(await rig.value(), rule.value, 'gateway receipt alone does not alter the reading')
  await rig.diff(rule.via)
  await rig.phase('pending')
  assert.equal(await rig.icon(), kind === 'lock' ? 'lock-moving' : 'garage-opening')
  await rig.diff(rule.to)
  await rig.phase('confirmed')
  assert.equal(await rig.value(), rule.next)
  assert.equal(await rig.icon(), kind + '-open')
  await rig.idle()
  await rig.arm()
  const reverse = await rig.confirm(rule.reverse)
  await rig.diff(rule.from)
  await rig.phase('pending')
  await rig.result(reverse, 'confirmed')
  await rig.phase('confirmed')
  assert.equal(await rig.value(), rule.value)
  await page.clock.runFor(1000)
  await rig.idle()
}

async function invalidations(page, rig, kind) {
  const rule = rules[kind]
  const cases = [[rule.via, 'moving'], [rule.to, 'ready'], [null, 'unavailable']]
  if (kind === 'lock') cases.push(['jammed', 'fault'])
  for (const [reading, status] of cases) {
    await rig.start(kind)
    await rig.arm()
    await rig.diff(reading, reading === null ? [kind] : [])
    await rig.phase(status)
    await rig.disabled(['confirm', 'cancel'])
    await rig.diff(rule.from)
    await rig.phase('ready')
    await rig.disabled(['confirm', 'cancel'])
    await rig.advance(WINDOW + 1)
    await rig.idle()
  }
  await rig.start(kind)
  await rig.arm()
  await rig.receive([{ type: 'diff', epoch: 1, seq: 99, changes: {}, removed: [] }])
  await rig.phase('stale')
  const resync = await rig.drain()
  assert.equal(resync.length, 1)
  assert.equal(resync[0].type, 'view', 'stale stream requests only a new snapshot')
  await rig.disabled(['intent', 'confirm', 'cancel'])
  await page.clock.runFor(1000)
  await rig.idle()
}

async function held(page, id, change, cancel = false) {
  const cdp = await page.context().newCDPSession(page)
  try {
    const box = await page.getByTestId(id).boundingBox()
    assert.ok(box)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: box.x + box.width / 2, y: box.y + box.height / 2 }] })
    await change()
    await cdp.send('Input.dispatchTouchEvent', { type: cancel ? 'touchCancel' : 'touchEnd', touchPoints: [] })
  } finally { await cdp.detach() }
}

async function gestures(page, rig, kind) {
  const rule = rules[kind]
  for (const op of ['intent', 'confirm']) {
    const id = kind + '-' + op
    const button = page.getByTestId(id)
    // Aborting a confirmation also disarms it. Each independent case must
    // start a fresh gesture and can never continue a previous one.
    for (const interrupt of [
      () => held(page, id, rig.idle, true),
      async () => {
        const box = await button.boundingBox()
        assert.ok(box)
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
        await page.mouse.down()
        await page.mouse.move(box.x + box.width / 2 + 16, box.y + box.height / 2)
        await page.mouse.up()
      },
      async () => {
        await button.focus()
        await page.keyboard.down('Space')
        await page.keyboard.press('Escape')
        await page.keyboard.up('Space')
      },
      async () => {
        await button.focus()
        await page.keyboard.down('Space')
        await page.evaluate(() => window.dispatchEvent(new Event('blur')))
        await page.keyboard.up('Space')
      },
      () => held(page, id, () => page.evaluate(() => {
        window.dispatchEvent(new WheelEvent('wheel', { deltaY: 100 }))
      })),
      () => held(page, id, async () => {
        await rig.diff(rule.via)
        await rig.diff(rule.from)
      }),
    ]) {
      await rig.start(kind)
      if (op === 'confirm') await rig.arm()
      await interrupt()
      await rig.phase('ready')
      await rig.disabled(['confirm', 'cancel'])
      await rig.idle()
    }
  }
}

async function permissions(page, rig, kind) {
  await rig.start(kind, [kind + '.*', kind + '.set.extra'])
  assert.equal(await page.getByTestId(kind + '-actions').count(), 0, 'only exact grant mounts actions')
  await rig.idle()
  await rig.allow([kind + '.set'])
  await rig.phase('ready')
  await rig.arm()
  await held(page, kind + '-confirm', async () => {
    await rig.allow([])
    assert.equal(await page.getByTestId(kind + '-actions').count(), 0)
    await rig.allow([kind + '.set'])
    await rig.phase('ready')
  })
  await rig.disabled(['confirm', 'cancel'])
  await rig.advance(WINDOW + 1)
  await rig.idle()
  await rig.arm()
  const command = await rig.confirm(rules[kind].args)
  await rig.result(command, 'rejected')
  await rig.phase('failed')
  await rig.idle()
}

run().catch(error => { console.error(error.stack); process.exitCode = 1 })
