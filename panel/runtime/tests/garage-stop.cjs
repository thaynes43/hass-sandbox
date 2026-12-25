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
/** How long Confirm takes no tap once "Open?" or "Close?" has come up, or once a finger has left it. */
const GUARD = 400
/** Where the finger is: a key, in parts of the row, or the spot above the row where a door's Confirm comes up. */
const LEFT = 1 / 6, STOP = 0.48, RIGHT = 5 / 6, CONFIRM = 'Confirm'
const KEYS = { close_door: LEFT, stop_door: STOP, open_door: RIGHT }
const SERVICE = { close_door: 'close_cover', stop_door: 'stop_cover', open_door: 'open_cover' }
const aim = (box, part) => part === CONFIRM ? { x: box.x + box.width * 0.75, y: box.y - 36 }
  : { x: box.x + box.width * part, y: box.y + box.height / 2 }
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

/**
 * One of two parts: the garage card, or the room and the lock. Gives back how many taps it hammered.
 * `all` hammers every pattern at every pace, for a lab run.
 */
async function garageStop(wall, garage, lock, send, { card, all }) {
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
  /** A finger that slides over a long sheet scrolls it, and the keys go along. Brings them back and says where they stand. */
  async function still(place) {
    await row(place).evaluate(node => node.scrollIntoView({ block: 'center' }))
    let was, box = await row(place).boundingBox()
    do { was = box; await delay(100); box = await row(place).boundingBox() } while (box.y !== was.y)
    return box
  }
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
  /** So many calls have reached the house. The server's own `controls wait` would end it, and with it what tells why. */
  async function reached(count, label) {
    for (const end = performance.now() + 5000; (await services()).length < count && performance.now() < end;) await delay(25)
    assert.equal((await services()).length, count, label)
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
  const [home, room] = places(wall, garage)
  for (const place of [card ? home : room]) {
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
        await reached(calls.length + 1, label + ': Confirm sends the Stop')
        await question(place).waitFor({ state: 'detached' })
        await send('controls confirm')
        await act(place, 'close_door').waitFor()
        await nothing({ commands: commands + 1, calls: [...calls, 'stop_cover'] }, label + ': after one Stop, a second')
      }
      await ownPlace(place, label)
      if (width !== 1280) continue

      // Everything else about the question is as strict as before. The size changes nothing in it.
      await closes(place, 'open_door', ['closed', 0], () => reading(place, 'closed', 1), label + ' Open, new reading')
      // Open is on offer before and after, but then it would send the door back.
      await closes(place, 'open_door', ['open', 40], () => reading(place, 'closing', 40), label + ' Open, starts to close')
      await closes(place, 'close_door', ['opening', 40], () => reading(place, 'open', 41), label + ' Close, stands still')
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
    await thereAndBack(place)
    await goesOn(place)
    await guarded(place)
    await unheeded(place)
    await unsent(place)
    await inTurn(place)
    await hammerDoor(place)
  }
  if (!card) {
    await hammerLock()
    return taps
  }

  // The time limit counts from the first tap, however often the door reports.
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

  // A lost link takes the question with it, and never the sheet. It has no keys then, and the new link brings
  // those for what the door reports by then.
  const { epoch } = wall.observed.current()
  await reading(home, 'opening', 40)
  await pass(HOLD + 100)
  await act(home, 'stop_door').tap()
  await question(home).waitFor()
  // Somebody about to confirm goes on tapping there. When the sheet went by itself, such taps opened cards behind it.
  const { x, y } = aim(await row(home).boundingBox(), CONFIRM)
  const tapsOn = async when => {
    for (let n = 0; n < 4; n++) {
      await page.touchscreen.tap(x, y)
      await pass(100)
    }
    assert.ok(await home.sheet.isVisible(), when + ': a tap meant for Confirm reaches nothing behind the sheet')
  }
  await wall.context.setOffline(true)
  await send('disconnect')
  await question(home).waitFor({ state: 'detached' })
  await tapsOn('as the link goes')
  assert.equal(await home.sheet.locator('button:enabled').count(), 0, 'no key works while the link is down')
  await home.sheet.getByText('Last known: Opening', { exact: true }).waitFor() // once: not again above the keys
  await wall.id('detail').locator('.line > .banner').waitFor()
  await send('controls door open 100')
  assert.equal(wall.observed.current().epoch, epoch, 'the link is still down')
  await wall.context.setOffline(false)
  await act(home, 'close_door').waitFor()
  assert.notEqual(wall.observed.current().epoch, epoch)
  await tapsOn('on the new link')
  assert.equal(await act(home, 'stop_door').count(), 0, 'the key goes by the new reading')
  assert.equal(await question(home).count(), 0, 'a new link does not bring the question back')
  assert.equal(sent(), before, 'nor send it')

  // A command under way when the link goes says so, also once the link is back, and goes out only once.
  const { length } = await services()
  await pass(HOLD + 100)
  await act(home, 'close_door').tap()
  await pass(500)
  await question(home).tap()
  await send('controls wait ' + (length + 1))
  await wall.context.setOffline(true)
  await send('disconnect')
  const lost = home.sheet.getByRole('status').filter({ hasText: 'Close · Connection lost' })
  await lost.waitFor()
  // The link is away for 11 s, longer than anything is told, and the door moves meanwhile. The words then stand beside
  // what it does now, long enough to be read.
  await freeze()
  await pass(8000)
  assert.ok(await lost.isVisible(), 'the words outlast the break')
  await send('controls door closing 60')
  await wall.context.setOffline(false)
  for (let n = 0; !await act(home, 'stop_door').count() && n < 200; n++) { await pass(50); await delay(25) }
  const from = await now()
  let told = -1
  for (; await lost.count(); await pass(250)) {
    told = await now() - from
    assert.ok(await home.sheet.getByText('Closing', { exact: true }).isVisible(), 'the fresh state stands beside them')
    assert.ok(told < 8000, 'the words go again')
  }
  assert.ok(told >= 4000, `the words stood for ${told} ms on the new link`)
  await page.clock.resume()
  assert.deepEqual((await services()).slice(length), ['close_cover'])

  // On a display that comes back as a viewer the sheet stays, and its keys go. This one stays a viewer from here on.
  const { epoch: allowed } = wall.observed.current()
  await closes(home, 'stop_door', ['opening', 42], () => send('demote'), 'Stop, permission lost')
  for (let n = 0; (wall.observed.current().epoch === allowed || !wall.observed.current().available) && n < 200; n++) { await pass(50); await delay(25) }
  assert.equal(wall.observed.current().grants, undefined, 'the display is a viewer now')
  await home.sheet.locator('.entry-buttons').waitFor({ state: 'detached' })
  await home.sheet.getByText('Connection lost').waitFor({ state: 'detached' })
  assert.ok(await home.sheet.isVisible())
  return taps

  /** Somebody taps on while a door or a lock gets there, at the same spots of its row whatever they have become. */
  async function hammer(place, { label, moving, rest, first, then, pace, end, next, verb }) {
    await moving()
    await freeze()
    const box = await row(place).boundingBox()
    const tap = async part => {
      taps++
      const { x, y } = aim(box, part)
      await page.touchscreen.tap(x, y)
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

  /**
   * Where a question comes up, whatever the door reports: Confirm always in one spot, where no key ever is, and
   * Cancel over the whole row. Nothing moves for it, and at rest its line says how the door is.
   */
  async function ownPlace(place, label) {
    const spot = locator => locator.evaluate(node => {
      const { left, right, top, bottom } = node.getBoundingClientRect()
      return { left, right, top, bottom, fits: node.scrollWidth <= node.clientWidth && node.scrollHeight <= node.clientHeight }
    })
    const line = place.sheet.locator('.entry-ask')
    const from = await mark()
    let keys, sure
    for (const [state, position, op] of [
      ['closed', 0, 'open_door'], ['open', 100, 'close_door'], ['open', 40, 'close_door'], ['open', 40, 'open_door'],
      ['opening', 40, 'stop_door'], ['opening', 40, 'close_door'], ['closing', 40, 'stop_door'], ['closing', 40, 'open_door'],
    ]) {
      const name = `${label}, ${state} at ${position}`
      await reading(place, state, position)
      await pass(HOLD + 100)
      const seen = { line: await spot(line), row: await spot(row(place)) }
      for (const key of await place.sheet.locator('button[data-op]').all()) seen[await key.getAttribute('data-op')] = await spot(key)
      keys ??= seen
      assert.deepEqual(seen, keys, name + ': nothing moves')
      assert.ok((await line.innerText()).trim(), name + ': the line says how the door is')
      assert.ok(await line.locator('p').first().evaluate(node => {
        // The longest it says of a door, or of a command that waits.
        const text = document.createTreeWalker(node, NodeFilter.SHOW_TEXT).nextNode(), old = text.data
        return ['for 23h 59m · 100% open', 'Close · Waiting for response…'].every(words => {
          text.data = words
          const fits = node.scrollHeight <= node.clientHeight
          text.data = old
          return fits
        })
      }), name + ': the longest text fits')
      const { x, y } = aim(await row(place).boundingBox(), CONFIRM)
      await page.touchscreen.tap(x, y)
      assert.equal(await question(place).count(), 0, name + ': the spot is no key')
      await act(place, op).tap()
      sure ??= await spot(question(place))
      assert.deepEqual(await spot(question(place)), sure, name + ': Confirm has one spot')
      assert.ok(sure.bottom + 6 <= keys.row.top && sure.top >= keys.line.top && sure.left < x && x < sure.right, name + ': above every key')
      assert.ok(sure.bottom - sure.top >= 48 && sure.right - sure.left >= (keys.row.right - keys.row.left) / 2 - 4, name + ': half the row wide, as before')
      const cancels = await Promise.all((await place.sheet.getByTestId('entry-cancel').all()).map(spot))
      const beside = state.endsWith('ing') && op !== 'stop_door'
      assert.deepEqual([cancels.length, await act(place, 'stop_door').count()], beside ? [2, 1] : [1, 0], name + ': Stop stays beside another question')
      const fits = cancels.every(button => button.fits)
      if (beside) {
        assert.deepEqual([cancels[0], await spot(act(place, 'stop_door')), cancels[1]].map(({ fits, ...at }) => at),
          Object.keys(KEYS).map(key => { const { fits, ...at } = keys[key]; return at }), name + ': Stop stays, and both other places cancel')
      } else {
        const { fits: _, ...whole } = keys.row
        assert.deepEqual(cancels.map(({ fits, ...at }) => at), [whole], name + ': every place in the row cancels')
      }
      assert.ok(fits && sure.fits && (await spot(place.sheet.getByRole('status'))).fits, name + ': the words fit')
      assert.deepEqual([await spot(line), await spot(row(place))], [keys.line, keys.row], name + ': nothing moves for the question')
      // A long name takes a second line, and one that needs more ends in dots. The verb comes first and stays.
      for (const words of ['Close Northeastern Woodworking?', 'Close Northeastern Woodworking and Machinery Outbuilding?']) {
        const shown = await place.sheet.getByRole('status').evaluate((node, words) => {
          const text = document.createTreeWalker(node, NodeFilter.SHOW_TEXT).nextNode(), range = document.createRange(), old = text.data
          text.data = words
          range.setStart(text, 0)
          range.setEnd(text, 5)
          const verb = range.getBoundingClientRect(), box = node.getBoundingClientRect(), fits = node.scrollHeight <= node.clientHeight
          return { fits, verb: verb.width > 0 && verb.left >= box.left && verb.right <= box.right && verb.top >= box.top && verb.bottom <= box.bottom, beside: box.right, old }
        }, words)
        assert.ok(shown.verb && shown.beside <= sure.left && shown.fits === words.length < 40, name + ': the verb and a name of 24 letters are readable')
        assert.deepEqual([await spot(question(place)), await spot(line), await spot(row(place))], [sure, keys.line, keys.row], name + ': nothing moves for a long name')
        await place.sheet.getByRole('status').evaluate((node, old) => { document.createTreeWalker(node, NodeFilter.SHOW_TEXT).nextNode().data = old }, shown.old)
      }
      await place.sheet.getByTestId('entry-cancel').last().tap()
    }
    await nothing(from, label + ': a question that is cancelled')
  }

  /**
   * Any place after any other, hurried or not: on a door at rest, on one that moves, and on one that gets there
   * while it asks for the Stop. A key asks for itself and for nothing else, and only Confirm right after it sends.
   */
  async function inTurn(place) {
    await freeze()
    const box = await row(place).boundingBox(), parts = [LEFT, STOP, RIGHT, CONFIRM]
    const tap = part => { taps++; const { x, y } = aim(box, part); return page.touchscreen.tap(x, y) }
    const named = part => part === CONFIRM ? part : Object.keys(KEYS).find(op => KEYS[op] === part)
    for (const [state, position, way] of [
      ['closed', 0, 'closing'], ['open', 100, 'opening'], ['closed', 0], ['open', 100], ['open', 40], ['opening', 40], ['closing', 40],
    ]) {
      const moves = state.endsWith('ing')
      const live = moves ? [state === 'opening' ? 'close_door' : 'open_door', 'stop_door']
        : [...position ? ['close_door'] : [], ...position < 100 ? ['open_door'] : []]
      for (const pace of way ? [200, 1000, HOLD, 2000] : [200, 1000]) {
        const held = way && pace < HOLD, quick = pace < GUARD
        // What is asked once a place has been tapped. `true`: that tap sends.
        const after = (asks, part) => {
          const op = named(part)
          if (op === CONFIRM) return asks && !(quick && asks !== 'stop_door') ? true : asks
          if (asks) return op === 'stop_door' && asks !== op && live.includes(op) ? op : null
          return live.includes(op) && !(held && op !== 'stop_door') ? op : null
        }
        // Every step from one place to another, each way, and every place twice, as long as none of them sends.
        const left = new Set(parts.flatMap(a => parts.map(b => a + ' ' + b)))
        const steps = []
        for (let asks = null, last; left.size;) {
          let paths = [[]], found
          const seen = new Set()
          while (!found && paths.length) {
            paths = paths.flatMap(path => parts.map(part => [...path, part])).filter(path => {
              let now = asks, at = last
              for (const part of path) {
                now = after(now, part)
                if (now === true) return false
                if (at && left.has(at + ' ' + part)) found ??= path
                at = part
              }
              const key = now + ' ' + at
              return !seen.has(key) && seen.add(key)
            })
          }
          if (!found) break
          for (const part of found) {
            left.delete(last + ' ' + part)
            asks = after(asks, part)
            last = part
            steps.push(part)
          }
        }
        assert.ok(steps.length > 12 && left.size < 3, `${state}: ${[...left]} is left out of the steps`)
        // Then each key with its Confirm, and in the lab every pair with an arrival of its own.
        const turns = [steps, ...held ? [] : live.map(op => [KEYS[op], CONFIRM]), ...all ? parts.flatMap(a => parts.map(b => [a, b, a, b])) : []]
        for (const turn of turns) {
          const label = `${place.name}, ${way ? way + ' to ' : ''}${state} at ${position}, every ${pace / 1000} s`
          let at = position
          // A door on its way reports all the time. At rest a report would take a question back.
          const wait = async ms => { if (moves) at = await travel(place, state, at, at < 60 ? 1 : -1, ms); else await pass(ms) }
          if (way) {
            await reading(place, way, 50)
            await act(place, 'stop_door').waitFor()
            await tap(STOP)
            assert.equal(await question(place).count(), 1, label)
            await pass(100)
            await reading(place, state, position)
            await pass(pace)
          } else {
            await reading(place, state, position)
            await settles(place)
            await pass(HOLD + 100)
          }
          const from = await mark()
          let asks = null, sends, silent = 0
          for (const [n, part] of turn.entries()) {
            if (n) await wait(pace)
            const step = `${label}: tap ${n + 1} of ${turn.map(named).join(', ')}`, now = after(asks, part)
            // The panel's clock stands still while the gateway's limit of two commands a second passes.
            if (now === true) await wall.observed.pace()
            await tap(part)
            if (now === true) {
              sends = asks
              break
            }
            asks = now
            assert.equal(await question(place).count(), asks ? 1 : 0, step)
            if (asks) assert.equal(await question(place).innerText(), 'Confirm ' + asks.split('_')[0], step)
            // The panel gives up a link that is silent for eight seconds.
            silent += pace
            if (!moves && !asks && silent > 3000) {
              await settles(place)
              silent = 0
            }
          }
          if (sends) await reached(from.calls.length + 1, label + ': Confirm sends it')
          await nothing(sends ? { commands: from.commands + 1, calls: [...from.calls, SERVICE[sends]] } : from, label)
          if (sends) {
            // The next step must not take this report for its own.
            const seen = reports(place.key)
            await send('controls confirm')
            await delivered(place.key, seen)
          } else if (asks) await place.sheet.getByTestId('entry-cancel').last().tap() // It outlives the reports of a door on its way.
        }
      }
    }
    await page.clock.resume()
  }

  /** Sent one way and back again before it gets there. */
  async function thereAndBack(place) {
    for (const [op, rest, way, back, turned, end] of [
      ['open_door', ['closed', 0], 'opening', 'close_door', 'closing', ['closed', 0]],
      ['close_door', ['open', 100], 'closing', 'open_door', 'opening', ['open', 100]],
    ]) {
      const label = `${place.name}, ${way} and back`, verb = back === 'open_door' ? 'Open' : 'Close'
      const waits = place.sheet.getByRole('status').filter({ hasText: verb + ' · Waiting for response…' })
      await reading(place, ...rest)
      await pass(HOLD + 100)
      const { commands, calls } = await mark()
      await wall.observed.pace()
      await act(place, op).tap()
      await question(place).waitFor()
      await pass(GUARD)
      await question(place).tap()
      await reached(calls.length + 1, label + ': the first way')
      await reading(place, way, 40)
      await pass(HOLD + 100)
      await wall.observed.pace()
      await act(place, back).tap()
      await travel(place, way, 40, 1, 2 * EVERY)
      assert.equal(await question(place).innerText(), 'Confirm ' + verb.toLowerCase())
      await question(place).tap()
      await reached(calls.length + 2, label + ': and back')
      await waits.waitFor()
      assert.equal(await act(place, 'stop_door').count(), 1, label + ': Stop is there while it turns')
      // It has to stand still before it can turn. That is the answer to neither.
      await reading(place, 'open', 45)
      await reading(place, turned, 45)
      await waits.waitFor()
      assert.equal(await act(place, 'stop_door').count(), 1, label + ': and once it has turned')
      await send('controls forget')
      await reading(place, ...end)
      await act(place, op).waitFor({ timeout: 5000 })
      assert.equal(await place.sheet.getByRole('status').innerText(), '', label + ': it has arrived, and nothing else is said')
      await nothing({ commands: commands + 2, calls: [...calls, SERVICE[op], SERVICE[back]] }, label)
    }
  }

  /** Open, Confirm, and the finger goes on where Confirm was, all the way and after it. The same for Close. */
  async function goesOn(place) {
    for (const [op, service, from, way, by, end] of [
      ['open_door', 'open_cover', ['closed', 0], 'opening', 1, ['open', 100]], ['close_door', 'close_cover', ['open', 100], 'closing', -1, ['closed', 0]],
    ]) {
      await reading(place, ...from)
      await freeze()
      await settles(place)
      await pass(HOLD + 100)
      const { x, y } = aim(await row(place).boundingBox(), CONFIRM)
      const tap = () => { taps++; return page.touchscreen.tap(x, y) }
      await wall.observed.pace()
      const { commands, calls } = await mark()
      await act(place, op).tap()
      await pass(2000)
      await tap()
      await reached(calls.length + 1, place.name + ': Confirm sends it')
      let at = 50
      for (let n = 0; n < 5; n++) {
        at = await travel(place, way, at, by, 2000)
        await tap()
      }
      await send('controls forget')
      await reading(place, ...end)
      for (let n = 0; n < 4; n++) {
        await settles(place)
        await pass(2000)
        await tap()
        assert.equal(await question(place).count(), 0)
      }
      await nothing({ commands: commands + 1, calls: [...calls, service] }, `${place.name}, ${way}: a finger that goes on where Confirm was`)
      await page.clock.resume()
    }
  }

  /** A finger that is already at Confirm's spot when "Open?" comes up, tapping or resting, confirms nothing. */
  async function guarded(place) {
    await reading(place, 'closed', 0)
    await freeze()
    await settles(place)
    await pass(HOLD + 100)
    const { x, y } = aim(await row(place).boundingBox(), CONFIRM), from = await mark()
    const tap = () => { taps++; return page.touchscreen.tap(x, y) }
    await act(place, 'open_door').tap()
    for (let n = 0; n < 6; n++) {
      await pass(200)
      await tap()
      assert.equal(await question(place).count(), 1, place.name + ': a finger that taps there already')
    }
    await hand.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ id: 1, x, y }] })
    await pass(GUARD * 2)
    await hand.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await pass(GUARD - 100)
    await tap()
    assert.equal(await question(place).count(), 1, place.name + ': a finger that rested counts from the moment it lifts')
    await nothing(from, place.name + ': a finger already at the spot')
    await pass(GUARD)
    await wall.observed.pace()
    await tap()
    await reached(from.calls.length + 1, place.name + ': the tap after it')
    await nothing({ commands: from.commands + 1, calls: [...from.calls, 'open_cover'] }, place.name + ': the tap after it')
    await send('controls confirm')
    await act(place, 'close_door').waitFor()
    await slidOff(place)
    await page.clock.resume()
  }

  /** In the page, for each theme, light and dark: how much Stop and the other keys differ from what is behind them. */
  function looks(row) {
    const root = document.documentElement, { palette, mode } = root.dataset
    const pen = new OffscreenCanvas(1, 1).getContext('2d', { willReadFrequently: true })
    const light = color => {
      pen.fillStyle = color
      pen.fillRect(0, 0, 1, 1)
      const [r, g, b] = [...pen.getImageData(0, 0, 1, 1).data].map(value => (value /= 255) <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
      return 0.2126 * r + 0.7152 * g + 0.0722 * b
    }
    const contrast = (a, b) => (Math.max(light(a), light(b)) + 0.05) / (Math.min(light(a), light(b)) + 0.05)
    const fill = node => getComputedStyle(node).backgroundColor
    let behind = row
    while (/, 0\)$|transparent/.test(fill(behind))) behind = behind.parentElement
    const names = new Set([...document.styleSheets].flatMap(sheet => [...sheet.cssRules])
      .flatMap(rule => [...(rule.selectorText ?? '').matchAll(/data-palette=["']?([\w-]+)/g)].map(([, name]) => name)))
    const found = {}
    for (const name of names) for (const shade of ['light', 'dark']) {
      Object.assign(root.dataset, { palette: name, mode: shade })
      void fill(row)
      document.getAnimations().forEach(motion => motion instanceof CSSTransition && motion.finish())
      const [stop, ...others] = ['stop_door', 'open_door', 'close_door'].map(op => row.querySelector(`[data-op=${op}]`))
      found[name + ' ' + shade] = {
        key: contrast(fill(stop), fill(behind)), ink: contrast(getComputedStyle(stop).color, fill(stop)),
        others: others.map(key => contrast(fill(key), fill(behind))),
      }
    }
    for (const [key, value] of Object.entries({ palette, mode })) if (value === undefined) delete root.dataset[key]; else root.dataset[key] = value
    if (names.size < 5) throw new Error('themes: ' + [...names])
    return found
  }

  /** The house takes the Stop and the door goes on. Whoever pressed it reads that, and can stop it once more. */
  async function unheeded(place) {
    const says = place.sheet.getByRole('status'), goes = 'Still moving. Stop again, or use the wall button.'
    await reading(place, 'opening', 20)
    await freeze()
    await settles(place)
    await pass(HOLD + 100)
    const from = await mark()
    let at = 20
    for (const n of [1, 2]) {
      const label = `${place.name}, Stop ${n} of a door that goes on`
      await wall.observed.pace()
      await act(place, 'stop_door').tap()
      await pass(GUARD)
      assert.equal(await question(place).innerText(), 'Confirm stop')
      await question(place).tap()
      await reached(from.calls.length + n, label)
      const taken = performance.now()
      await says.filter({ hasText: /^Stop · Waiting for response…$/ }).waitFor()
      at = await travel(place, 'opening', at, 1, 2500)
      assert.deepEqual([await says.innerText(), await place.sheet.locator('.entry-buttons button:enabled').count()],
        ['Stop · Waiting for response…', 0], label + ': the first seconds')
      at = await travel(place, 'opening', at, 1, 1000)
      await says.filter({ hasText: goes }).waitFor()
      for (const [width, height] of [[1920, 1080], [1280, 720]]) {
        await page.setViewportSize({ width, height })
        assert.ok(await says.evaluate(node => node.scrollHeight <= node.clientHeight && node.scrollWidth <= node.clientWidth), `${label}: all of it can be read at ${width}`)
      }
      assert.deepEqual(await place.sheet.locator('.entry-buttons button:enabled').evaluateAll(all => all.map(key => key.dataset.op)), ['stop_door'], label)
      if (n === 1) for (const [look, { key, ink, others }] of Object.entries(await place.sheet.locator('.entry-buttons').evaluate(looks))) {
        assert.ok(key >= 3 && ink >= 4.5 && key > 1.5 * Math.max(...others), `${label}: Stop stands out in ${look}: ${[key, ink, ...others].map(value => value.toFixed(1))}`)
      }
      // The gateway counts the same three seconds, on the real clock.
      await delay(Math.max(0, 3100 - (performance.now() - taken)))
      await nothing({ commands: from.commands + n, calls: [...from.calls, ...Array(n).fill('stop_cover')] }, label + ': by itself')
    }
    await send('controls confirm')
    await act(place, 'close_door').waitFor()
    assert.equal(await says.innerText(), '', 'it stands, and nothing more is said')
    await page.clock.resume()
  }

  /** The display stood still, so Confirm comes too late for the question. Whoever tapped it is told, and the next try counts. */
  async function unsent(place) {
    await reading(place, 'closed', 0)
    await freeze()
    await settles(place)
    await pass(HOLD + 100)
    const from = await mark(), says = place.sheet.getByRole('status').filter({ hasText: /^Not sent\. Try again\.$/ })
    const ask = async () => {
      await act(place, 'open_door').tap()
      await place.sheet.getByRole('status').filter({ hasText: /^Open .+\?$/ }).waitFor()
      await pass(GUARD)
    }
    await ask()
    await page.evaluate(() => {
      const { now } = performance, late = performance.now() + 10_000
      performance.now = () => late
      window.__catchUp = () => { performance.now = now }
    })
    await question(place).tap()
    await says.waitFor()
    await page.evaluate(() => window.__catchUp())
    assert.equal(await question(place).count(), 0)
    await nothing(from, place.name + ': a Confirm after the time')
    await pass(HOLD)
    await wall.observed.pace()
    await ask()
    assert.equal(await says.count(), 0, place.name + ': a new question takes the line back')
    await question(place).tap()
    await reached(from.calls.length + 1, place.name + ': the next try goes out')
    await send('controls confirm')
    await act(place, 'close_door').waitFor()
    await page.clock.resume()
  }

  /**
   * A finger goes down on Cancel just after the question, and the door starts by itself. The key goes from under the
   * finger, which then slides off the row before it lifts, so the row never hears of that. The next question works.
   */
  async function slidOff(place) {
    await reading(place, 'closed', 0)
    await pass(HOLD + 100)
    const { x, y } = aim(await row(place).boundingBox(), LEFT)
    await act(place, 'open_door').tap()
    await question(place).waitFor()
    const from = await mark()
    const key = await place.sheet.getByTestId('entry-cancel').elementHandle()
    const heard = await page.evaluateHandle(() => {
      const ends = []
      for (const type of ['pointerup', 'pointercancel']) {
        addEventListener(type, event => ends.push(!!event.target.closest?.('.entry-buttons, .entry-ask')), { capture: true })
      }
      return ends
    })
    await hand.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ id: 1, x, y }] })
    await reading(place, 'opening', 3)
    assert.equal(await key.evaluate(button => button.isConnected), false, place.name + ': the key under the finger has gone')
    const { y: top } = await place.sheet.locator('.entry-ask').boundingBox()
    // In one jump. The browser takes a slower slide for its own and ends the touch while it is still on the keys.
    await hand.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ id: 1, x, y: top - 20 }] })
    await hand.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    assert.deepEqual(await heard.jsonValue(), [false], place.name + ': the finger lifts outside, and the row does not hear it')
    await nothing(from, place.name + ': a finger that slid off the keys')
    await travel(place, 'opening', 3, 1, HOLD + 100)
    await wall.observed.pace()
    const keys = await still(place)
    for (const part of [LEFT, CONFIRM]) {
      const at = aim(keys, part)
      taps++
      await page.touchscreen.tap(at.x, at.y)
      if (part === LEFT) assert.equal(await question(place).innerText(), 'Confirm close')
      if (part === LEFT) await pass(GUARD)
    }
    await reached(from.calls.length + 1, place.name + ': after a finger that slid off, Confirm takes the first tap')
    await nothing({ commands: from.commands + 1, calls: [...from.calls, 'close_cover'] }, place.name + ': one command after a finger that slid off')
    await reading(place, 'closing', 6)
    await reading(place, 'closed', 0)
    await act(place, 'open_door').waitFor()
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
      await question(place).waitFor()
      await pass(GUARD)
      await question(place).tap()
      await reached(calls.length + 1, `${place.name}, ${op}: Confirm sends it`)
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
    const point = part => ({ id: 1, ...aim(box, part) })
    const tap = part => { taps++; return page.touchscreen.tap(point(part).x, point(part).y) }
    // Then Stop is there with the first report of a confirmed Open or Close, for a finger that has not stopped tapping.
    for (const [key, way, service, turn] of [[RIGHT, 'opening', 'open_cover', 3], [LEFT, 'closing', 'close_cover', 1]]) {
      await tap(key)
      assert.equal(await question(place).count(), 1, 'a door at rest answers the first tap')
      await pass(GUARD)
      await wall.observed.pace()
      const { commands, calls } = await mark()
      await question(place).tap()
      await reached(calls.length + 1, place.name + ': Confirm sends it')
      for (let n = 0; n < 3; n++) { await tap(STOP); await pass(200) }
      await reading(place, way, turn)
      await tap(STOP)
      assert.equal(await question(place).count(), 1, 'Stop never waits, not even after a confirmed move')
      await wall.observed.pace()
      await tap(CONFIRM)
      await reached(calls.length + 2, place.name + ': Confirm sends it')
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
        await reached(from.calls.length + 1, place.name + ': Confirm sends it')
        await send('controls confirm ' + end)
        await place.sheet.locator(`button[data-op="${next}"]:enabled`).waitFor()
        return ['stop_cover']
      }
      // The Stop is answered on the way, so both keys come up at once.
      const halted = async from => {
        await reached(from.calls.length + 1, place.name + ': Confirm sends it')
        await send('controls confirm')
        await act(place, 'open_door').waitFor()
        return ['stop_cover']
      }
      // The key that starts the door again, then the Confirm of the question that a tap there would have opened.
      const through = [end === 'closed' ? RIGHT : LEFT, CONFIRM]
      for (const pace of all ? PACES : place.view === 'home' ? [PACES[0], PACES[3]] : [PACES[1]]) {
        // A display may send two commands a second, so the cases that send one take turns with the others.
        for (const [name, first, then, rest] of [
          ['on Confirm, sent', [STOP, CONFIRM], [CONFIRM], stopped],
          // At one pace, unless it is to hammer them all. `inTurn` has the door that gets there by itself at each.
          ...all || pace === PACES[0] ? [
            ['on Stop', [STOP], [STOP], arrives],
            ['on Confirm', [STOP], [CONFIRM], arrives],
            ['on both', [STOP], through, arrives],
            ['on both, sent', [STOP, CONFIRM], through, stopped],
            ['on all, half way', [STOP, CONFIRM], [LEFT, CONFIRM, RIGHT, CONFIRM], halted],
            ['on Stop, cancelled', [STOP, STOP], [STOP], arrives],
          ] : [],
        ]) {
          if (rest !== arrives) await wall.observed.pace()
          await hammer(place, {
            label: `${place.name}, ${way}, ${name}, every ${pace / 1000} s`, first, then, pace, rest, end, next, verb,
            moving: () => reading(place, way, end === 'closed' ? 6 : 94),
          })
        }
      }
      for (const late of all || place.view === 'home' ? LATE[end] : []) {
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
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected-controls.cjs rooms')
