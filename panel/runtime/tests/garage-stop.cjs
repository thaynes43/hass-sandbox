// The keys of a garage door that reports where it is every half second, as the real ones do, and of a lock.
// Synthetic devices only. Runs on the production client and gateway of connected-controls.cjs, on a display
// of its own whose clock the check moves on, so no pause costs its real time.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

const EVERY = 500
/** How long the keys that start something wait after the last tap, once a report has changed them. */
const HOLD = 1500
/** Seconds between two taps of somebody who hammers. */
const PACES = [200, 450, 700, 1000]
/** Where the finger is, in parts of the row: a key, or a button of the question that takes its place. */
const STOP = 0.48, RIGHT = 5 / 6, LEFT = 1 / 6, CANCEL = 0.42
/**
 * Late taps from the lab, half a second apart, on a door that arrived with its Stop question open. Before the
 * keys waited, all but the last two for a closed door and the last three for an open one started it again.
 */
const LATE = {
  closed: [[0.84, 0.5], [0.84, 0.46], [0.84, 0.33], [0.84, 0.84, 0.84, 0.46], [0.5, 0.84, 0.46], [0.33, 0.84, 0.33], [0.84, 0.54], [0.84, 0.84]],
  open: [[0.33, 0.84], [0.3, 0.84], [0.3, 0.54], [0.3, 0.3], [0.84, 0.46, 0.84], [0.5, 0.84, 0.5, 0.84]],
}

/** Each place that offers a door's keys: the garage card's sheet on Home, and the door's sheet in its room. */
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
  // A sheet takes no press for a moment after it opens.
  await wall.page.locator('.sheet-exit').waitFor({ state: 'detached' })
}

/** `all` hammers every pattern at every pace, for a lab run. */
async function garageStop(wall, garage, lock, send, all) {
  const { page } = wall
  const hand = await wall.context.newCDPSession(page)
  const pass = ms => page.clock.runFor(ms)
  // From here on only `pass` moves the panel's clock. It also runs by itself, and a loaded machine then turns a tap
  // after 1 s into one after more than 1.5 s, which counts. The jump is for what such a machine takes to stop it.
  const freeze = async () => page.clock.pauseAt(await page.evaluate(() => Date.now() + 3000))
  const now = () => page.evaluate(() => performance.now())
  const sent = () => wall.observed.messages('sent', 'command').length
  const services = async () => (await send('controls stats')).controlCalls.map(call => call.service)
  const act = (place, op) => place.sheet.locator(`button[data-op="${op}"]:enabled`)
  const question = place => place.sheet.getByTestId('entry-confirm')
  const row = place => place.sheet.locator('.entry-buttons')
  const reports = key => wall.observed.messages('received', 'diff').filter(diff => diff.changes[key]).length

  /** One report, which the panel shows before this returns. */
  async function reading(place, state, position) {
    const seen = reports(place.key)
    const { controlReadings: { [garage.entity]: before } } = await send('controls stats')
    if (before.s === state && before.a.current_position === position) return
    await send(`controls door ${state} ${position}`)
    await delivered(place.key, seen)
  }
  async function delivered(key, seen) {
    const { epoch } = wall.observed.current(), end = performance.now() + 5000
    while (reports(key) === seen && performance.now() < end) await delay(5)
    assert.ok(reports(key) > seen, `the panel gets the report, on link ${epoch} and now ${wall.observed.current().epoch}`)
    await page.evaluate(() => {})
  }
  /**
   * A report that changes no key: the door settles by one percent and back. The panel gives up a link that is
   * silent for eight seconds, and on a clock that is moved on the real heartbeats come too rarely.
   */
  async function settles(place) {
    // Home shows the door too, so a lock's sheet hears of it.
    const key = place.view === 'home' ? garage.key : place.key, seen = reports(key)
    const { controlReadings: { [garage.entity]: { s, a } } } = await send('controls stats')
    await send(`controls door ${s} ${a.current_position ^ 1}`)
    // A report still on its way would close the next question, as any newer reading does.
    await delivered(key, seen)
  }
  /** A door on its way for this long, one report every half second. */
  async function travel(place, state, from, by, time) {
    let at = from
    for (let left = time; left > 0; left -= EVERY) {
      await reading(place, state, at += by)
      await pass(Math.min(EVERY, left))
    }
    return at
  }
  const nothing = async (from, label) => {
    await pass(300)
    await delay(20)
    assert.equal(sent(), from.commands, label + ' must not send')
    assert.deepEqual(await services(), from.calls, label + ' must not reach the door')
  }
  const mark = async () => ({ commands: sent(), calls: await services() })
  /** Ask on a given reading, change it, and see the question go with nothing sent. */
  async function closes(place, op, before, change, label) {
    await reading(place, ...before)
    await pass(HOLD + 100)
    await act(place, op).tap()
    await question(place).waitFor()
    const from = await mark()
    await change()
    await question(place).waitFor({ state: 'detached' })
    await nothing(from, label)
  }

  let taps = 0
  for (const place of places(wall, garage)) {
    await openPlace(wall, place)
    for (const [width, height] of [[1920, 1080], [1280, 720]]) {
      await page.setViewportSize({ width, height })
      const label = `${place.name} at ${width}x${height}`
      // Slow: 1.5 s between Stop and Confirm, then 1.3 s on Confirm, five reports or more in all. And once at a
      // normal pace. A second tap follows at once.
      for (const [wait, press, state, from, by] of [[1500, 1300, 'closing', 80, -2], [250, 0, 'opening', 10, 2]]) {
        if (!press && width !== 1280) continue
        await reading(place, state, from)
        await wall.observed.pace()
        const { commands, calls } = await mark()
        await act(place, 'stop_door').tap()
        await question(place).waitFor()
        await place.sheet.getByRole('status').filter({ hasText: /^Stop .+\?$/ }).waitFor()
        const node = await question(place).elementHandle()
        const at = await travel(place, state, from, by, wait)
        assert.equal(await node.evaluate(button => button.isConnected), true, `${label}: Confirm must stay under the finger`)
        const box = await question(place).boundingBox()
        const point = { id: 1, x: box.x + box.width / 2, y: box.y + box.height / 2 }
        await hand.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] })
        await travel(place, state, at, by, press || EVERY)
        // Once with a finger that really rests that long, as the browser may take a long press for something else.
        if (press && width === 1280 && place.view === 'home') await delay(press)
        await hand.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
        await page.touchscreen.tap(point.x, point.y)
        for (let n = 0; sent() === commands && n < 40; n++) await delay(25)
        assert.equal(sent(), commands + 1, label + ': Confirm sends the Stop')
        await send('controls wait ' + (calls.length + 1))
        await question(place).waitFor({ state: 'detached' })
        await send('controls confirm')
        await act(place, 'close_door').waitFor()
        await nothing({ commands: commands + 1, calls: [...calls, 'stop_cover'] }, label + ': after one Stop, a second')
      }
      if (width !== 1280) continue

      // Everything else about the question is as strict as before. The size changes nothing in it.
      await closes(place, 'open_door', ['closed', 0], () => reading(place, 'closed', 1), label + ' Open, new reading')
      await closes(place, 'close_door', ['open', 60], () => reading(place, 'open', 61), label + ' Close, new reading')
      await closes(place, 'stop_door', ['opening', 40], () => reading(place, 'open', 41), label + ' Stop, door at rest')
      await closes(place, 'stop_door', ['closing', 40], async () => {
        await reading(place, 'closing', 38)
        await place.sheet.getByTestId('entry-cancel').tap()
      }, label + ' Stop, cancelled')
      await closes(place, 'stop_door', ['opening', 40], async () => {
        // A second tap at the same spot can only cancel, also on a door that moves.
        const box = await place.sheet.getByTestId('entry-cancel').boundingBox()
        await reading(place, 'opening', 42)
        await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2)
      }, label + ' Stop, tapped twice')
      await closes(place, 'stop_door', ['closing', 40], () => reading(place, 'unavailable', 40), label + ' Stop, reading lost')
    }
    await wholeWay(place)
    await hammerDoor(place)
  }
  await hammerLock()

  // The time limit counts from the first tap, however often the door reports.
  const [home] = places(wall, garage)
  await openPlace(wall, home)
  await reading(home, 'opening', 5)
  const before = sent()
  await act(home, 'stop_door').tap()
  const asked = await now()
  let at = 5, last = 0
  while (await question(home).count()) {
    last = await now() - asked
    assert.ok(last < 11_000, 'reports must not extend the time limit')
    at = await travel(home, 'opening', at, 1, EVERY)
  }
  assert.ok(last > 8_500, 'the question stays for its usual time')
  assert.equal(sent(), before)

  // A lost link takes the question with it, and here the sheet too. A sheet opened again before the link is back
  // stays. It has no keys, and the new link brings those for what the door reports by then.
  const { epoch } = wall.observed.current()
  await reading(home, 'opening', 40)
  await pass(HOLD + 100)
  await act(home, 'stop_door').tap()
  await question(home).waitFor()
  await wall.context.setOffline(true)
  await send('disconnect')
  await question(home).waitFor({ state: 'detached' })
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  assert.equal(await home.sheet.count(), 0)
  await openPlace(wall, home)
  assert.equal(await home.sheet.locator('button:enabled').count(), 0, 'no key works while the link is down')
  await send('controls door open 100')
  assert.equal(wall.observed.current().epoch, epoch, 'the link is still down')
  await wall.context.setOffline(false)
  await act(home, 'close_door').waitFor()
  assert.notEqual(wall.observed.current().epoch, epoch)
  assert.equal(await act(home, 'stop_door').count(), 0, 'the key goes by the new reading')
  assert.equal(await question(home).count(), 0, 'a new link does not bring the question back')
  assert.equal(sent(), before, 'nor send it')
  await closes(home, 'stop_door', ['opening', 42], () => send('unlist'), 'Stop, permission lost')
  console.log(`Door and lock keys: one Stop per confirmation on a door that reports every 0.5 s, on the garage card and in the room at both sizes; every other question closes as before; ${taps} hammered taps through an arrival start nothing.`)

  /** Somebody taps on while a door or a lock gets there, at the same spots of its row whatever they have become. */
  async function hammer(place, { label, moving, rest, first, then, pace, end, next, verb }) {
    await moving()
    await freeze()
    const box = await row(place).boundingBox()
    const tap = async part => {
      taps++
      await page.touchscreen.tap(box.x + box.width * part, box.y + box.height / 2)
    }
    const from = await mark()
    for (const part of first) { await tap(part); await pass(pace) }
    const calls = await rest(from)
    // The counts above a lock's keys may grow by a few pixels. More would put another key under the finger.
    const { y, ...rowBox } = await row(place).boundingBox()
    assert.deepEqual({ ...rowBox, y: Math.abs(y - box.y) <= 4 }, { x: box.x, width: box.width, height: box.height, y: true }, label + ': the keys stay where they are')
    for (let n = 0; n < Math.max(4, HOLD / pace + 1); n++) {
      await tap(then[n % then.length])
      assert.equal(await question(place).count(), 0, `${label}: tap ${n + 1} after the arrival must ask nothing`)
      await settles(place)
      await pass(pace)
    }
    const key = place.sheet.locator(`button[data-op="${next}"]`)
    const shown = () => key.evaluate(node => ({ waits: node.getAttribute('aria-disabled'), box: JSON.stringify(node.getBoundingClientRect()) }))
    const quiet = await shown()
    assert.equal(quiet.waits, 'true', label + ': the key says that it waits')
    await pass(HOLD)
    assert.deepEqual(await shown(), { waits: 'false', box: quiet.box }, label + ': nothing jumps')
    // Whoever waits gets the usual question, at the first tap, and a second one there cancels it.
    const at = { closed: RIGHT, open: LEFT, locked: LEFT, unlocked: RIGHT }[end]
    await tap(at)
    const asks = await place.sheet.getByRole('status').innerText()
    assert.ok(asks.startsWith(verb + ' ') && asks.endsWith('?'), `${label}: the first tap after the wait shows "${asks}"`)
    await tap(at)
    assert.equal(await question(place).count(), 0)
    await nothing({ commands: from.commands + calls.length, calls: [...from.calls, ...calls] }, label)
  }

  /** One command all the way, for longer than Home Assistant knows whose it was. */
  async function wholeWay(place) {
    await reading(place, 'closed', 0)
    for (const [op, service, way, by, end, back] of [
      ['open_door', 'open_cover', 'opening', 1, 'open', 'close_door'], ['close_door', 'close_cover', 'closing', -1, 'closed', 'open_door'],
    ]) {
      await pass(HOLD + 100)
      await wall.observed.pace()
      const { commands, calls } = await mark()
      await act(place, op).tap()
      await question(place).tap()
      await send('controls wait ' + (calls.length + 1))
      await reading(place, way, 50)
      await send('controls forget')
      await travel(place, way, 50, by, 2 * EVERY)
      await reading(place, end, end === 'open' ? 100 : 0)
      // The way back is there as soon as the keys have waited for late taps, and nothing says "Not confirmed".
      await act(place, back).waitFor({ timeout: 5000 })
      assert.equal(await place.sheet.getByRole('status').innerText(), '', `${place.name}, ${end}: a door that arrived has answered`)
      await nothing({ commands: commands + 1, calls: [...calls, service] }, `${place.name}, ${end}: the whole way`)
    }
  }

  async function hammerDoor(place) {
    // At rest the first tap in a sheet asks at once.
    await reading(place, 'closed', 0)
    await openPlace(wall, place)
    const box = await row(place).boundingBox()
    const point = part => ({ id: 1, x: box.x + box.width * part, y: box.y + box.height / 2 })
    const tap = part => { taps++; return page.touchscreen.tap(point(part).x, point(part).y) }
    // Then Stop is there with the first report of a confirmed Open or Close, for a finger that has not stopped tapping.
    for (const [key, way, service, turn] of [[RIGHT, 'opening', 'open_cover', 3], [LEFT, 'closing', 'close_cover', 1]]) {
      await tap(key)
      assert.equal(await question(place).count(), 1, 'a door at rest answers the first tap')
      await wall.observed.pace()
      const { commands, calls } = await mark()
      await question(place).tap()
      await send('controls wait ' + (calls.length + 1))
      for (let n = 0; n < 3; n++) { await tap(STOP); await pass(200) }
      await reading(place, way, turn)
      await tap(STOP)
      assert.equal(await question(place).count(), 1, 'Stop never waits, not even after a confirmed move')
      await wall.observed.pace()
      await tap(RIGHT)
      await send('controls wait ' + (calls.length + 2))
      await send('controls confirm')
      await act(place, 'close_door').waitFor()
      await nothing({ commands: commands + 2, calls: [...calls, service, 'stop_cover'] }, 'after a confirmed move and its Stop')
      await pass(HOLD)
    }

    for (const [way, end, next, verb] of [['closing', 'closed', 'open_door', 'Open'], ['opening', 'open', 'close_door', 'Close']]) {
      const position = end === 'closed' ? 0 : 100
      const arrives = async () => { await reading(place, end, position); return [] }
      // The door gets there first, and then its Stop is answered.
      const stopped = async from => {
        await send('controls wait ' + (from.calls.length + 1))
        await send('controls confirm ' + end)
        await place.sheet.locator(`button[data-op="${next}"]:enabled`).waitFor()
        return ['stop_cover']
      }
      // The old Confirm, then the Confirm of the question that a tap there would have opened.
      const through = end === 'closed' ? [RIGHT, CANCEL] : [LEFT, RIGHT]
      for (const pace of all || place.view === 'home' ? PACES : [PACES[1]]) {
        // A display may send two commands a second, so the cases that send one take turns with the others.
        for (const [name, first, then, rest] of [
          ['on Stop', [STOP], [STOP], arrives],
          ['on Confirm, sent', [STOP, RIGHT], [RIGHT], stopped],
          ['on Confirm', [STOP], [RIGHT], arrives],
          ['on both', [STOP], through, arrives],
          // At one pace, unless it is to hammer them all.
          ...all || pace === PACES[0] ? [
            ['on both, sent', [STOP, RIGHT], through, stopped],
            ['on Stop, cancelled', [STOP, STOP], [STOP], arrives],
          ] : [],
        ]) {
          if (rest === stopped) await wall.observed.pace()
          await hammer(place, {
            label: `${place.name}, ${way}, ${name}, every ${pace / 1000} s`, first, then, pace, rest, end, next, verb,
            moving: () => reading(place, way, end === 'closed' ? 6 : 94),
          })
        }
      }
      for (const late of LATE[end]) {
        await reading(place, way, 60)
        await freeze()
        const from = await mark()
        await tap(STOP)
        assert.equal(await question(place).count(), 1)
        await pass(300)
        await arrives()
        await pass(300)
        for (const part of late) {
          await tap(part)
          assert.equal(await question(place).count(), 0, `${place.name}, ${end}: late taps at ${late.join(', ')} must ask nothing`)
          await pass(500)
        }
        await nothing(from, `${place.name}, ${end}: late taps at ${late.join(', ')}`)
      }
      // A finger that was down before the door arrived counts from the moment it lifts, however long it rested,
      // also where a key that starts something has come under it.
      for (const rest of [HOLD - 500, HOLD + 500]) {
        await reading(place, way, 50)
        await freeze()
        const from = await mark()
        await act(place, 'stop_door').tap()
        await hand.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point(through[0])] })
        await arrives()
        await pass(rest)
        await hand.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
        for (const part of [null, ...through]) {
          if (part) await tap(part)
          assert.equal(await question(place).count(), 0, `${place.name}, ${way}: a finger lifted ${rest} ms after the arrival is a tap`)
          await pass(600)
        }
        await nothing(from, 'a finger held through the arrival')
      }
      // The door starts by itself: Stop is there at once, whatever was tapped before.
      await tap(STOP)
      await reading(place, way === 'closing' ? 'opening' : 'closing', 50)
      await tap(STOP)
      assert.equal(await question(place).count(), 1, 'Stop never waits')
      await tap(STOP)
      assert.equal(await question(place).count(), 0)
    }
    await page.clock.resume()
  }

  async function hammerLock() {
    // A lock has two keys and changes sides in the same way.
    const door = { name: 'lock', key: lock.key, view: 'home', open: () => wall.id('group-locks').tap(), sheet: wall.id('detail-' + lock.key) }
    await openPlace(wall, door)
    const turns = async state => {
      await send('controls lock ' + state)
      await wall.page.locator(`[data-testid="detail-${lock.key}"][data-status="${state}"]`).waitFor()
      return []
    }
    for (const [state, end, key, next, verb, sides] of [
      ['locked', 'unlocked', LEFT, 'lock', 'Lock', [RIGHT, LEFT]], ['unlocked', 'locked', RIGHT, 'unlock', 'Unlock', [LEFT, RIGHT]],
    ]) {
      for (const [name, then] of [['on its key', [key]], ['on Confirm', [sides[0]]], ['on both', sides]]) {
        for (const pace of all ? PACES : [PACES[0], PACES[3]]) {
          await hammer(door, {
            label: `lock, ${state}, ${name}, every ${pace / 1000} s`, first: [key], then, pace, end, next, verb,
            moving: () => turns(state), rest: () => turns(end),
          })
        }
      }
    }
    await page.clock.resume()
  }
}

module.exports = { garageStop }
