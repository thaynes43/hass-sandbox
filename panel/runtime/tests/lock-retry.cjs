// A lock that may stand either way: jammed, unknown, or after a request that failed. Synthetic lock only. Runs on
// the display of garage-stop.cjs, whose clock the check moves on.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

/** Longer than the keys wait after a report has changed them. */
const HOLD = 1600
/** Longer than Confirm waits, after the last finger has left the row, where both keys are on offer. */
const SETTLED = 1100

async function lockRetry(wall, lock, send) {
  const { page } = wall
  const pass = ms => page.clock.runFor(ms)
  const sheet = wall.id('detail-' + lock.key)
  const row = sheet.locator('.entry-buttons'), status = sheet.getByRole('status')
  const key = op => sheet.locator(`button[data-op="${op}"]`)
  const confirm = sheet.getByTestId('entry-confirm')
  const commands = () => wall.observed.messages('sent', 'command').length
  /** The gateway can have a command before the browser reports the frame. */
  const sent = async count => { for (let n = 0; commands() < count && n < 40; n++) await delay(25) }
  const services = async () => (await send('controls stats')).controlCalls.map(call => call.service)
  /** As in garage-stop.cjs: the server lives on, and with it what tells why a call is missing. */
  async function reached(count, label) {
    for (const end = performance.now() + 5000; (await services()).length < count && performance.now() < end;) await delay(25)
    assert.equal((await services()).length, count, label)
  }
  const offered = async () => [await key('unlock').isEnabled({ timeout: 2000 }), await key('lock').isEnabled({ timeout: 2000 })]
  const reads = (state, text) => page.locator(`[data-testid="detail-${lock.key}"][data-status="${state}"]`).filter({ hasText: text }).waitFor()
  /** One report, and then nobody taps for long enough. */
  async function report(state, shown, text) {
    await send('controls lock ' + state)
    await reads(shown, text)
    await pass(HOLD)
  }
  async function tap(part) {
    const box = await row.boundingBox()
    await page.touchscreen.tap(box.x + box.width * part, box.y + box.height / 2)
  }
  // Each key's place. With both on offer it is also the place of its Confirm, and the other one cancels.
  const at = { unlock: 0.25, lock: 0.75 }, other = { unlock: 'lock', lock: 'unlock' }
  const hand = await wall.context.newCDPSession(page)
  async function finger(type, part) {
    const box = await row.boundingBox()
    const touchPoints = part === undefined ? [] : [{ id: 1, x: box.x + box.width * part, y: box.y + box.height / 2 }]
    await hand.send('Input.dispatchTouchEvent', { type, touchPoints })
  }
  /** The usual two taps at a usual pace, then what the house says to it. */
  async function ask(op, answer) {
    await wall.observed.pace()
    const before = commands(), calls = await services()
    const both = (await offered()).every(Boolean)
    await tap(at[op])
    await status.filter({ hasText: new RegExp(`^${op === 'lock' ? 'Lock' : 'Unlock'} .+\\?$`) }).waitFor()
    assert.equal(await confirm.innerText(), 'Confirm ' + op)
    await pass(SETTLED)
    if (answer === 'refuse') await send('controls refuse')
    await tap(at[both ? op : other[op]])
    await reached(calls.length + 1, op + ': Confirm sends it')
    await sent(before + 1)
    assert.equal(commands(), before + 1)
    assert.deepEqual(await services(), [...calls, op])
    if (!answer) await send('controls confirm')
    if (answer === 'accepted') await send('controls settled')
  }

  await wall.id('group-locks').tap()
  await sheet.waitFor()
  await wall.id('detail').evaluate(async node => { await Promise.allSettled(node.getAnimations().map(a => a.finished)) })
  await page.locator('.sheet-exit').waitFor({ state: 'detached' })
  assert.deepEqual(await offered(), [true, false], 'a locked door only unlocks')

  for (const [width, height] of [[1920, 1080], [1280, 720]]) {
    await page.setViewportSize({ width, height })
    // A jam that takes three tries: refused, refused the other way, done.
    await report('jammed', 'jammed', 'Jammed')
    assert.deepEqual(await offered(), [true, true])
    for (const op of ['lock', 'unlock']) {
      const { height: tall, width: wide } = await key(op).boundingBox()
      assert.ok(tall >= 48 && wide >= 48, op + ': a finger fits')
    }
    await ask('lock', 'refuse')
    await status.filter({ hasText: 'Lock · Not confirmed' }).waitFor()
    await reads('jammed', 'Jammed')
    await pass(HOLD)
    await ask('unlock', 'refuse')
    await status.filter({ hasText: 'Unlock · Not confirmed' }).waitFor()
    await pass(HOLD)
    await ask('lock')
    await reads('locked', 'Locked')
    await pass(HOLD)
    assert.deepEqual(await offered(), [true, false])

    // Unknown says what is known. Out of reach, no key takes a tap.
    await report('unknown', 'unknown', 'Unknown')
    assert.equal(await status.innerText(), 'May be locked or unlocked')
    assert.deepEqual(await offered(), [true, true])
    await ask('unlock')
    await reads('unlocked', 'Unlocked')
    await report('unavailable', 'unavailable', 'Unavailable')
    assert.equal(await status.innerText(), 'Cannot be reached')
    assert.deepEqual(await offered(), [false, false])
    for (const part of [at.unlock, at.lock]) await tap(part)
    assert.equal(await confirm.count(), 0)

    // A failed request leaves both ways open.
    await report('locked', 'locked', 'Locked')
    await ask('unlock', 'refuse')
    await reads('failed', 'Still locked')
    await pass(HOLD)
    assert.deepEqual(await offered(), [true, true])
    await ask('unlock')
    await reads('unlocked', 'Unlocked')
    await pass(HOLD)
  }

  // Whoever presses one key and then taps the other, at whatever pace, gets the other one or nothing. The clock
  // stands still between the taps, so that a slow machine does not make them slower. It is moved on to where it
  // stops, and the margin is for the time that a loaded machine takes to say so.
  const waits = () => confirm.getAttribute('aria-disabled')
  const fresh = async () => {
    await send('controls lock unknown')
    await reads('unknown', 'Unknown')
    await send('controls lock jammed')
    await reads('jammed', 'Jammed')
    await pass(HOLD)
  }
  // The panel gives up a link that is silent for eight seconds of its clock. The door settles by one percent.
  let door = 0
  const beat = async () => {
    const seen = wall.observed.messages('received', 'diff').length
    await send('controls door closed ' + (door ^= 1))
    for (let n = 0; wall.observed.messages('received', 'diff').length === seen && n < 200; n++) await delay(5)
  }
  await report('jammed', 'jammed', 'Jammed')
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 3000))
  for (const first of ['unlock', 'lock']) {
    const then = other[first]
    for (const pace of [150, 450, 950, 1100, 1500, 2000]) {
      const label = `${first}, then ${then} every ${pace} ms`
      const calls = await services(), before = commands()
      await tap(at[first])
      await confirm.waitFor()
      await pass(pace)
      await tap(at[then])
      assert.equal(await confirm.count(), 0, label + ': the first tap there cancels')
      await beat()
      await pass(pace)
      await tap(at[then])
      assert.equal(await confirm.innerText(), 'Confirm ' + then, label + ': the second one asks for its own key')
      if (pace > 1000) {
        await wall.observed.pace()
        await send('controls refuse')
      }
      for (let n = 0; n < (pace > 1000 ? 1 : 4); n++) {
        assert.equal(await waits(), 'true', label + ': Confirm says that it waits')
        await pass(pace)
        await tap(at[then])
      }
      if (pace > 1000) {
        await reached(calls.length + 1, label + ': Confirm sends it')
        await sent(before + 1)
      } else await delay(20)
      assert.deepEqual(await services(), pace > 1000 ? [...calls, then] : calls, label)
      assert.equal(commands(), before + (pace > 1000 ? 1 : 0), label)
      if (await confirm.count()) await tap(at[first])
      await confirm.waitFor({ state: 'detached' })
      await fresh()
    }
    // A finger that went down while Confirm waits counts from the moment it lifts, however long it rests.
    for (const rest of [300, 900, 2500]) {
      const label = `${first}, a finger that rests for ${rest} ms`
      const before = commands()
      await tap(at[first])
      await confirm.waitFor()
      await pass(500)
      await finger('touchStart', at[first])
      await pass(rest)
      assert.equal(await waits(), 'true', label)
      await finger('touchEnd')
      await pass(900)
      assert.equal(await waits(), 'true', label + ' starts the wait again')
      await delay(20)
      assert.equal(commands(), before, label + ' confirms nothing')
      await pass(200)
      assert.equal(await waits(), 'false', label + ': and then it is ready')
      await tap(at[then])
      await confirm.waitFor({ state: 'detached' })
      await fresh()
    }
  }
  await page.clock.resume()
  const before = commands()
  // Any newer reading takes the question back, also where both keys stay.
  await tap(at.lock)
  await confirm.waitFor()
  await pass(SETTLED)
  await send('controls lock unknown')
  await confirm.waitFor({ state: 'detached' })
  await tap(at.unlock)
  await delay(20)
  assert.equal(await confirm.count(), 0, 'a late tap asks nothing')
  assert.equal(commands(), before)
  // After a failure the lock can be asked for what it reports. The failure goes, and nothing is claimed.
  await report('locked', 'locked', 'Locked')
  await ask('unlock', 'refuse')
  await reads('failed', 'Still locked')
  await pass(HOLD)
  await ask('lock', 'accepted')
  await reads('locked', 'Locked')
  await status.filter({ hasText: 'Lock · Waiting for response…' }).waitFor()
  console.log('Lock keys: a jammed, unknown or failed lock takes both ways and another try, one out of reach takes none, and a change of mind at any pace never confirms the first key.')
}

module.exports = { lockRetry }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected-controls.cjs rooms')
