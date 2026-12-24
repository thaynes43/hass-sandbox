/**
 * Puts a clock into a page that runs by itself and that a check can also move on, and keeps it from going back.
 * Playwright 1.51 awaits inside both: a tick of the running clock that began before `runFor` may finish after it, and
 * then sets the time back to its own, older target. A tap that was due by then came too early for the page.
 *
 * A door or lock command says how long ago the page read the gateway's last heartbeat or snapshot. The gateway holds
 * that against a clock that nobody moves on, and refuses what cannot be true. So this one figure is told in real time.
 * It is below zero when a check set the clock back after such a message, which no display can do.
 */
async function movingClock(page) {
  const forward = () => {
    const clock = globalThis.__pwClock.controller, advance = clock._advanceNow
    if (!advance) throw new Error('This Playwright has another clock. See whether it still goes back.')
    clock._advanceNow = function (to) { if (to > this._now.ticks) advance.call(this, to) }
  }
  const honest = () => {
    const real = () => globalThis.__pwClock.controller._embedder.performanceNow()
    globalThis.WebSocket = class extends globalThis.WebSocket {
      constructor(...args) {
        super(...args)
        this.addEventListener('message', ({ data }) => { if (['heartbeat', 'snapshot'].includes(JSON.parse(data).type)) this.read = real() })
      }
      send(data) { super.send(data.replace(/"heard":-?\d+/, () => `"heard":${Math.round(real() - this.read)}`)) }
    }
  }
  await page.clock.install()
  await page.addInitScript(honest)
  await page.addInitScript(forward)
  await page.evaluate(forward) // the document that is there already
}

module.exports = { movingClock }
if (require.main === module) throw new Error('This file only helps other checks. It runs nothing by itself.')
