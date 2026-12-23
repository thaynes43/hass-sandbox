// Stop on a garage door that reports where it is every half second, as the real ones do. Synthetic door only.
// Runs on the production client and gateway of connected-controls.cjs, on a display of its own.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

const EVERY = 500

/** The door on its way. Reports are sent one at a time, on an absolute schedule. */
function travel(send, state, from, by) {
  const began = performance.now()
  let at = from, halted = false, reports = 0, wake
  const report = async () => {
    at = Math.min(99, Math.max(1, at + by))
    reports++
    await send(`controls door ${state} ${at}`)
  }
  const done = (async () => {
    await report()
    while (!halted) {
      await Promise.race([delay(Math.max(0, began + reports * EVERY - performance.now())), new Promise(resolve => { wake = resolve })])
      if (!halted) await report()
    }
  })()
  return {
    began, get at() { return at }, get reports() { return reports },
    async halt() { halted = true; wake?.(); await done },
  }
}

/** Each place that offers Stop: the garage card's sheet on Home, and the door's sheet in its room. */
function places(wall, garage) {
  return [
    { name: 'garage card', key: garage.key, view: 'home', open: () => wall.id('group-garage').tap(), sheet: wall.id('detail-' + garage.key) },
    { name: 'room', key: garage.roomKey, view: garage.room, open: () => wall.id('entry-' + garage.roomKey).tap(), sheet: wall.id('device-detail') },
  ]
}

async function openPlace(wall, place) {
  if (wall.observed.current().viewId !== place.view) await wall.visit(place.view)
  else if (await wall.id('detail').count()) {
    await wall.id('detail').getByTestId('back').tap()
    await wall.id('detail').waitFor({ state: 'detached' })
    await wall.page.locator('.sheet-exit').waitFor({ state: 'detached' })
  }
  await place.open()
  await place.sheet.waitFor()
  await wall.id('detail').evaluate(async node => { await Promise.allSettled(node.getAnimations().map(a => a.finished)) })
}

async function garageStop(wall, garage, send) {
  const { page } = wall
  const hand = await wall.context.newCDPSession(page)
  const sent = () => wall.observed.messages('sent', 'command').length
  const services = async () => (await send('controls stats')).controlCalls.map(call => call.service)
  const positions = key => wall.observed.messages('received', 'diff').filter(diff => diff.changes[key]).length
  const act = (place, op) => place.sheet.locator(`button[data-op="${op}"]:enabled`)
  const question = place => place.sheet.getByTestId('entry-confirm')

  /** A finger that rests on the button while the door reports once more, and taps again right after. */
  async function press(target, during) {
    const box = await target.boundingBox()
    const point = { id: 1, x: box.x + box.width / 2, y: box.y + box.height / 2 }
    await hand.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
    await during()
    await hand.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.touchscreen.tap(point.x, point.y)
  }
  async function reading(state, position) {
    await send(`controls door ${state} ${position}`)
  }
  /** Ask on a given reading, change it, and see the question go with nothing sent. */
  async function closes(place, op, before, change, label) {
    await reading(...before)
    await act(place, op).tap()
    await question(place).waitFor()
    const [commands, calls] = [sent(), (await services()).length]
    await change()
    await question(place).waitFor({ state: 'detached' })
    await delay(300)
    assert.equal(sent(), commands, label + ' must not send')
    assert.equal((await services()).length, calls, label + ' must not reach the door')
  }

  for (const [width, height] of [[1280, 720], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    for (const place of places(wall, garage)) {
      const label = `${place.name} at ${width}x${height}`
      await openPlace(wall, place)
      // Slow: 1.5 s between Stop and Confirm, then 1.3 s on Confirm, five reports or more in all. And once at a
      // normal pace. A second tap follows at once.
      for (const [wait, hold, state, from, by] of [[1500, 1300, 'closing', 80, -2], [250, 0, 'opening', 10, 2]]) {
        if (!hold && width !== 1280) continue
        await reading(state, from)
        await act(place, 'stop_door').waitFor()
        await wall.observed.pace()
        const [commands, before] = [sent(), await services()]
        const door = travel(send, state, from, by)
        try {
          await delay(650)
          await act(place, 'stop_door').tap()
          const seen = positions(place.key)
          await question(place).waitFor()
          await place.sheet.getByRole('status').filter({ hasText: /^Stop .+\?$/ }).waitFor()
          const node = await question(place).elementHandle()
          await delay(wait)
          assert.equal(await node.evaluate(button => button.isConnected), true, `${label}: Confirm must stay under the finger`)
          await press(question(place), async () => {
            const last = positions(place.key)
            await delay(hold)
            for (let n = 0; positions(place.key) === last && n < 40; n++) await delay(25)
            assert.ok(positions(place.key) > last, 'the door reports while the finger is down')
          })
          assert.ok(positions(place.key) - seen >= Math.floor((wait + hold) / EVERY), `${label}: the door reported since the question`)
          for (let n = 0; sent() === commands && n < 40; n++) await delay(25)
          assert.equal(sent(), commands + 1, label + ': Confirm sends the Stop')
          await send('controls wait ' + (before.length + 1))
        } finally { await door.halt() }
        await question(place).waitFor({ state: 'detached' })
        await send('controls confirm')
        await act(place, 'close_door').waitFor()
        await delay(700)
        assert.equal(sent(), commands + 1, label + ': one Stop, sent once')
        assert.deepEqual(await services(), [...before, 'stop_cover'], label + ': the door gets one Stop')
      }

      // Everything else about the question is as strict as before. The size changes nothing in it.
      if (width !== 1280) continue
      await closes(place, 'open_door', ['closed', 0], () => reading('closed', 1), label + ' Open, new reading')
      await closes(place, 'close_door', ['open', 60], () => reading('open', 61), label + ' Close, new reading')
      await closes(place, 'stop_door', ['opening', 40], () => reading('open', 41), label + ' Stop, door at rest')
      await closes(place, 'stop_door', ['closing', 40], async () => {
        await reading('closing', 38)
        await delay(200)
        await place.sheet.getByTestId('entry-cancel').tap()
      }, label + ' Stop, cancelled')
      await closes(place, 'stop_door', ['opening', 40], async () => {
        // A second tap at the same spot can only cancel, also on a door that moves.
        const box = await place.sheet.getByTestId('entry-cancel').boundingBox()
        await reading('opening', 42)
        await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2)
      }, label + ' Stop, tapped twice')
      await closes(place, 'stop_door', ['closing', 40], () => reading('unavailable', 40), label + ' Stop, reading lost')
    }
  }

  // The time limit counts from the first tap, however often the door reports.
  const [home] = places(wall, garage)
  await openPlace(wall, home)
  await reading('opening', 5)
  await act(home, 'stop_door').waitFor()
  const before = sent()
  const slow = travel(send, 'opening', 5, 1)
  try {
    await act(home, 'stop_door').tap()
    const asked = performance.now()
    await question(home).waitFor()
    await delay(asked + 9000 - performance.now())
    assert.equal(await question(home).count(), 1, 'the question stays for its usual time')
    await question(home).waitFor({ state: 'detached', timeout: 3000 })
    assert.ok(performance.now() - asked < 11_500, 'reports must not extend the time limit')
  } finally { await slow.halt() }
  assert.equal(sent(), before)

  // A lost link takes the question with it, and here the sheet too. The same door still moves on the new link.
  const { epoch } = wall.observed.current()
  await closes(home, 'stop_door', ['opening', 40], () => send('disconnect'), 'Stop, link lost')
  await wall.observed.wait('received', message => message.type === 'snapshot' && message.available && message.epoch !== epoch, 'a new link')
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  assert.equal(await home.sheet.count(), 0)
  await openPlace(wall, home)
  await act(home, 'stop_door').waitFor()
  assert.equal(await question(home).count(), 0, 'a new link does not bring the question back')
  assert.equal(sent(), before, 'nor send it')
  await closes(home, 'stop_door', ['opening', 42], () => send('unlist'), 'Stop, permission lost')
  console.log('Garage Stop: one command per confirmation on a door that reports every 0.5 s, on the garage card and in the room at both sizes; every other question closes as before.')
}

module.exports = { garageStop }
