/**
 * Puts a clock into a page that runs by itself and that a check can also move on, and keeps it from going back.
 * Playwright 1.51 awaits inside both: a tick of the running clock that began before `runFor` may finish after it, and
 * then sets the time back to its own, older target. A tap that was due by then came too early for the page.
 */
async function movingClock(page) {
  const forward = () => {
    const clock = globalThis.__pwClock.controller, advance = clock._advanceNow
    if (!advance) throw new Error('This Playwright has another clock. See whether it still goes back.')
    clock._advanceNow = function (to) { if (to > this._now.ticks) advance.call(this, to) }
  }
  await page.clock.install()
  await page.addInitScript(forward)
  await page.evaluate(forward) // the document that is there already
}

module.exports = { movingClock }
