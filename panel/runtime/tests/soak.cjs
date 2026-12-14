// OP1027 R9: a two-hour soak of the real built client and gateway on the LAN
// loopback harness, in desktop Chromium 134 at 6x CPU throttling. It waits
// passively between evenly spaced post-GC heap samples and runs 50 changes/s
// bursts through the synthetic upstream while Home is shown.
//
//   node panel/runtime/tests/soak.cjs soak         hosted Panel soak workflow only
//   node panel/runtime/tests/soak.cjs burst-smoke  one short burst, non-certifying
//
// Output is aggregate metrics and failure reasons only: no page text, logs or screenshots.
const { withDisplay } = require('./connected.cjs')
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')

const now = () => Number(process.hrtime.bigint()) / 1e6 // CLOCK_MONOTONIC, shared with the server.
const mode = process.argv[2]
let stage = 'setup'

// The reading text is the only digits-and-unit text of an element in the weather
// card. Installed by evaluate, so the page needs no eval under its CSP.
function installReader(marker) {
  window.__soakMarker = marker
  window.__readWeather = () => {
    const card = document.querySelector('[data-testid="group-weather"]')
    for (const el of card ? card.querySelectorAll('*') : []) {
      const m = /^(-?\d+)°C$/.exec(el.textContent.trim())
      if (m) return m[1]
    }
    return null
  }
}
const readWeather = () => window.__readWeather()

async function soak(plan, display, { burstOnly }) {
  const { page, cdp, id, home, send, origin, faults } = display
  let reloads = 0
  let crashes = 0
  const { measureScope, measureBurst } = await import('../../tools/budget.mjs')
  const controller = new AbortController()
  const fail = (reason) => {
    if (!controller.signal.aborted) console.log('LAN R9 failure:', reason)
    controller.abort()
  }
  page.on('crash', () => { crashes++; fail('browser crash') })
  page.on('pageerror', () => fail('page error'))
  stage = 'navigation'
  const response = await page.goto(origin + '/')
  assert.equal(response.status(), 200)
  stage = 'Home readiness'
  await home()
  page.on('domcontentloaded', () => { reloads++; fail('document reload') })
  const marker = `r9-${process.hrtime.bigint()}`
  await page.evaluate(installReader, marker)
  const onHome = async () => (await id('panel-home').isVisible()) && (await id('group-weather').isVisible())
  const sameDocument = async () => {
    if ((await page.evaluate(() => window.__soakMarker).catch(() => null)) !== marker) fail('lost original document')
    controller.signal.throwIfAborted()
  }

  const sample = async () => {
    await sameDocument()
    stage = 'heap sample'
    await cdp.send('HeapProfiler.collectGarbage')
    const { usedSize } = await cdp.send('Runtime.getHeapUsage')
    const result = { at: now(), heapBytes: Math.round(usedSize), gc: true, onHome: await onHome() }
    console.log('LAN R9 sample', JSON.stringify(result))
    return result
  }

  const burst = async (k, changes) => {
    await sameDocument()
    stage = 'update burst'
    const ready = await onHome()
    const before = await page.evaluate(readWeather)
    const base = (k + 1) * 100_000
    // Align browser performance.now() with the host monotonic clock for this burst.
    const syncStart = now()
    const pageTime = await page.evaluate(() => {
      const ticks = (window.__burstTimes = [])
      const seen = (window.__burstSeen = [])
      const record = () => {
        const value = window.__readWeather()
        if (value !== null && value !== seen.at(-1)) {
          seen.push(value)
          ticks.push(performance.now())
        }
      }
      window.__burstObserver = new MutationObserver(record)
      window.__burstObserver.observe(document.body, { subtree: true, childList: true, characterData: true })
      record()
      return performance.now()
    })
    const offset = (syncStart + now()) / 2 - pageTime
    const sent = await send(`burst ${changes} ${plan.burstRate} ${base}`)
    const last = String(base + changes - 1)
    let convergedAt = NaN
    try {
      await page
        .getByTestId('group-weather')
        .getByText(`${last}°C`, { exact: true })
        .waitFor({ timeout: 10_000 })
      convergedAt = now()
    } catch {} // Recorded as not converged; the validator fails it.
    const { observed, ticks } = await page.evaluate(() => {
      window.__burstObserver.disconnect()
      return { observed: window.__burstSeen, ticks: window.__burstTimes }
    })
    const final = await page.evaluate(readWeather)
    const observedAt = ticks.map((t) => t + offset)
    const result = { ...sent, base, count: changes, before, observed, observedAt, final, convergedAt, onHome: ready && (await onHome()) }
    const failures = measureBurst(result)
    if (failures.length) fail(failures.join(', '))
    controller.signal.throwIfAborted()
    if (!burstOnly) console.log('LAN R9 burst', JSON.stringify({
      changes, observedChanges: observed.length - 1, convergenceMs: convergedAt - sent.lastSentAt,
    }))
    return result
  }

  const report = {
    evidence: 'loopback-r9-soak',
    clock: 'CLOCK_MONOTONIC',
    chromiumMajor: Number(page.context().browser().version().split('.')[0]),
    cpuThrottle: 6,
    samples: [],
    bursts: [],
  }
  const until = (t) => delay(Math.max(0, t - now() + 20), undefined, { signal: controller.signal }) // Passive: nothing runs in the test.
  report.startedAt = now()
  report.wallStartedAt = Date.now()
  if (burstOnly) {
    report.bursts.push(await burst(0, plan.burstRate * 2))
  } else {
    const warmupEndAt = report.startedAt + plan.warmupMs
    const step = (plan.durationMs - plan.warmupMs) / (plan.samples - 1)
    await until(report.startedAt + plan.warmupMs / 2)
    report.bursts.push(await burst(0, plan.burstChanges))
    for (let i = 0; i < plan.samples; i++) {
      await until(warmupEndAt + i * step)
      report.samples.push(await sample())
      if (i === plan.samples - 1) break
      await until(warmupEndAt + (i + 0.5) * step)
      report.bursts.push(await burst(i + 1, plan.burstChanges))
    }
    report.warmupEndAt = warmupEndAt
  }
  await sameDocument()
  report.endedAt = now()
  report.wallEndedAt = Date.now()
  report.reloads = reloads
  report.crashes = crashes
  report.pageErrors = faults.length
  stage = 'scope audit'
  const { failures } = measureScope(await send('scope'))
  const stats = await send('audit')
  if (failures.length || stats.views !== 1) fail('upstream subscriptions did not stay on Home')
  controller.signal.throwIfAborted()
  report.scopes = stats.scopes
  report.commands = stats.commands
  return report
}

;(async () => {
  if (mode !== 'soak' && mode !== 'burst-smoke') throw new Error('usage: soak.cjs soak|burst-smoke')
  if (mode === 'soak' && (process.env.GITHUB_ACTIONS !== 'true' ||
    process.env.RUNNER_ENVIRONMENT !== 'github-hosted' ||
    process.env.GITHUB_EVENT_NAME !== 'workflow_dispatch' || process.env.GITHUB_REF !== 'refs/heads/main')) {
    console.error('The R9 soak runs only in the hosted Panel soak workflow. Use burst-smoke locally.')
    process.exitCode = 1
    return
  }
  const { measureSoak, measureBurst, soakPlan } = await import('../../tools/budget.mjs')
  stage = 'Chromium launch'
  const browser = await chromium.launch({ args: ['--mute-audio', '--disable-background-networking'] })
  let report
  try {
    stage = 'Chromium version'
    assert.match(browser.version(), /^134[.]/)
    stage = 'loopback startup'
    await withDisplay(browser, 'lan', async (display) => {
      report = await soak(soakPlan, display, { burstOnly: mode === 'burst-smoke' })
    })
  } finally {
    await browser.close()
  }
  stage = 'report validation'
  const scoped = report.scopes === 1 && report.commands === 0
  if (mode === 'burst-smoke') {
    const [b] = report.bursts
    const failures = measureBurst(b)
    if (!scoped) failures.push('Home was not the only scope or a command was sent')
    console.log('NON-CERTIFYING R9 burst smoke', JSON.stringify({
      changes: b.count, observed: b.observed.length, convergenceMs: b.convergedAt - b.lastSentAt, failures,
    }))
    process.exitCode = Number(failures.length > 0)
    return
  }
  const { metrics, failures } = measureSoak(report)
  if (!scoped) failures.push('R9 Home was not the only scope or a command was sent')
  console.log('LAN R9', JSON.stringify(metrics))
  for (const failure of failures) console.log('LAN R9 failure:', failure)
  assert.deepEqual(failures, [])
  console.log('LAN R9 PASS')
})().catch((error) => {
  // Never print the exception message, stack or arbitrary fields from the page.
  const kind = ['AssertionError', 'TimeoutError', 'AbortError', 'TypeError', 'RangeError'].includes(error?.name)
    ? error.name : 'Error'
  const code = ['ERR_ASSERTION', 'ABORT_ERR', 'ENOENT', 'EPIPE'].includes(error?.code) ? error.code : ''
  console.error('LAN R9 failure:', stage, kind, code)
  process.exitCode = 1
})
