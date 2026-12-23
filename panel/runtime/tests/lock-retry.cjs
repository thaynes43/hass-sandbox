// A lock that may stand either way: jammed, unknown, or after a request that failed. Synthetic lock only. Runs on
// the display of garage-stop.cjs, whose clock the check moves on.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

/** Longer than the keys wait after a report has changed them. */
const HOLD = 1600
/** Longer than Confirm waits where it takes the place of the other key. */
const SETTLED = 1100

async function lockRetry(wall, lock, send) {
  const { page } = wall
  const pass = ms => page.clock.runFor(ms)
  const sheet = wall.id('detail-' + lock.key)
  const row = sheet.locator('.entry-buttons'), status = sheet.getByRole('status')
  const key = op => sheet.locator(`button[data-op="${op}"]`)
  const confirm = sheet.getByTestId('entry-confirm')
  const commands = () => wall.observed.messages('sent', 'command').length
  const services = async () => (await send('controls stats')).controlCalls.map(call => call.service)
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
  const at = { unlock: 0.25, lock: 0.75 }, other = { unlock: 'lock', lock: 'unlock' }
  /** The usual two taps at a usual pace, then what the house says to it. */
  async function ask(op, answer) {
    await wall.observed.pace()
    const before = commands(), calls = await services()
    await tap(at[op])
    await status.filter({ hasText: new RegExp(`^${op === 'lock' ? 'Lock' : 'Unlock'} .+\\?$`) }).waitFor()
    assert.equal(await confirm.innerText(), 'Confirm ' + op)
    await pass(SETTLED)
    if (answer === 'refuse') await send('controls refuse')
    await tap(at[other[op]])
    await send('controls wait ' + (calls.length + 1))
    for (let n = 0; commands() === before && n < 40; n++) await delay(25)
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

  // Somebody who presses one key and at once the other changes their mind. That must not confirm the first.
  // The clock stands still between the taps, so that a slow machine does not make them slower. It is moved on to
  // where it stops, and the margin is for the time that a loaded machine takes to say so.
  await report('jammed', 'jammed', 'Jammed')
  const before = commands()
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 3000))
  for (const [first, then] of [[at.unlock, at.lock], [at.lock, at.unlock]]) {
    for (const pace of [150, 450, 950]) {
      await tap(first)
      await confirm.waitFor()
      for (let n = 0; n < 4; n++) {
        await pass(pace)
        await tap(then)
        assert.equal(await confirm.count(), 1, `every ${pace} ms: tap ${n + 1} ends the question`)
        assert.equal(await confirm.getAttribute('aria-disabled'), 'true', `every ${pace} ms: Confirm says that it waits`)
      }
      // The place of the first tap always cancels, at once.
      await tap(first)
      await confirm.waitFor({ state: 'detached' })
      await send('controls lock unknown')
      await reads('unknown', 'Unknown')
      await send('controls lock jammed')
      await reads('jammed', 'Jammed')
      await pass(HOLD)
    }
  }
  await page.clock.resume()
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
  console.log('Lock keys: a jammed, unknown or failed lock takes both ways and another try, one out of reach takes none, and a quick change of mind confirms nothing.')
}

module.exports = { lockRetry }
