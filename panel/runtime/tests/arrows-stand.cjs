// What a finger finds on Home. An arrow is tapped again and again at one place, slowly and quickly. Whatever it changes, it stays there. Made-up data.
const assert = require('node:assert/strict')
const { setTimeout: delay } = require('node:timers/promises')
const { calendarPage, hours } = require('./calendar-page.cjs')
const { checkCard } = require('./home-card-controls.cjs')

/** What a finger finds that taps on where the arrow `name` of `scope` stood: that arrow each time, and not a pixel further. */
async function stands({ page }, scope, name, taps, gaps = [500, 200]) {
  // Its label, not its role: an arrow that is hidden is one that did not stay.
  const key = scope.locator(`button[aria-label="${name}"]`)
  await page.locator('.sheet-exit').waitFor({ state: 'detached' }) // what has just opened takes no press
  await key.evaluate(() => Promise.allSettled(document.getAnimations().filter(each => each.effect?.getTiming().iterations !== Infinity).map(each => each.finished)))
  const middle = async () => {
    const { x, y, width, height } = await key.boundingBox()
    return [x + width / 2, y + height / 2]
  }
  const cdp = await page.context().newCDPSession(page)
  try {
    for (const gap of gaps) {
      const [x, y] = await middle()
      let at = Date.now()
      for (let tap = 1; tap <= taps; tap++) {
        const why = `"${name}", tap ${tap} of ${taps}, ${gap} ms apart, at ${page.viewportSize().width}`
        const found = await key.evaluate((key, [x, y]) => {
          const there = document.elementFromPoint(x, y)
          return key.contains(there) || (there?.closest('button')?.innerText || there?.className || 'nothing')
        }, [x, y])
        assert.equal(found, true, `${why}: the finger finds ${found}`)
        // A tap has the time at which the finger came, so a busy machine cannot turn a slow one into a quick one.
        for (const type of ['touchStart', 'touchEnd']) {
          await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }], timestamp: at / 1000 })
        }
        at = Math.max(at + gap, Date.now())
        await delay(Math.max(0, at - Date.now()))
        const [left, top] = await middle()
        assert.ok(Math.abs(left - x) < 1 && Math.abs(top - y) < 1, `${why}: it went ${Math.round(left - x)} px across and ${Math.round(top - y)} down`)
      }
    }
  } finally {
    await cdp.detach()
  }
}

/** Titles and dates of one line and of four. "Show active" comes with the first tap and takes a part of their room. */
async function countdowns(wall, send) {
  const { id } = wall
  await send('week countdowns')
  await id('group-timers').tap()
  const place = id('countdown-position')
  await place.filter({ hasText: '1 of 6' }).waitFor()
  await stands(wall, id('countdown-active'), 'Next', 5)
  // Ten taps in a round of six.
  await place.filter({ hasText: '5 of 6' }).waitFor()
  await stands(wall, id('countdown-active'), 'Previous', 5)
  await place.filter({ hasText: '1 of 6' }).waitFor()
  await id('back').tap()
  await id('detail').waitFor({ state: 'detached' })
}

/** The names of the months, weeks and days are of all lengths, and "Today" stands beside them. */
async function dates(wall) {
  const { id } = wall
  const names = {
    month: ['May 2027', 'September 2027', 'June 2027', 'November 2027'],
    week: ['May 2 – 8, 2027', 'Sep 26 – Oct 2, 2027', 'Dec 26, 2027 – Jan 1, 2028'],
  }
  let turns = 0
  await checkCard(wall, 'calendar', 'calendar', body => {
    if (body.go) turns++
    const view = body.view ?? 'month', all = names[view]
    return calendarPage({
      ...(view === 'week' ? { view, start: '2027-05-02', end: '2027-05-09', hours: hours(8, 21) } : { start: '2027-04-25', end: '2027-06-06' }),
      label: all[turns % all.length], calendars: [{ source: 'family', label: 'Family', available: true, events: [] }],
    })
  }, async () => {
    const browser = id('calendar-browser')
    for (const view of ['week', 'month']) {
      await id('calendar-' + view).tap()
      await browser.getByRole('heading', { name: '2027' }).waitFor()
      for (const name of ['Next', 'Previous']) await stands(wall, browser, name, 4)
    }
    await id('calendar-day-2027-05-11').tap()
    for (const name of ['Next day', 'Previous day']) await stands(wall, browser, name, 4)
  })
}

/** At the end of the row an arrow leads nowhere. Gone, it would leave the finger to the card, which opens the sheet. */
async function films({ page, id, ...wall }, send) {
  await send('week catalog_full')
  const card = id('group-movies')
  await card.locator('.tile').filter({ hasText: 'Test feature number 20' }).waitFor({ state: 'attached' })
  const shown = name => card.locator(`button[aria-label="${name}"]`).isVisible()
  assert.equal(await shown('Previous titles'), false, 'an arrow that never led anywhere is not shown')
  // As in Safari, where a tap gives a button no focus: the arrow has to stay all the same.
  await page.evaluate(() => {
    window.unfocused = event => event.preventDefault()
    document.addEventListener('mousedown', window.unfocused, true)
  })
  await stands({ page, id, ...wall }, card, 'Next titles', 7, [500])
  await stands({ page, id, ...wall }, card, 'Previous titles', 7, [500])
  await page.evaluate(() => document.removeEventListener('mousedown', window.unfocused, true))
  assert.equal(await id('detail').count(), 0, 'no tap past the end opens the sheet')
  // The finger goes elsewhere, and so does the arrow.
  await card.getByRole('button', { name: 'Coming soon', exact: true }).tap()
  await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') !== 'Previous titles')
  assert.equal(await shown('Previous titles'), false)
}

/** A card with keys of its own opens from everywhere else, from its rim too. */
async function rims({ page, id }, send) {
  await send('week new_album') // with no photo the card is one key
  await id('group-photos').getByTitle('Photo settings').waitFor()
  const tried = {}
  for (const name of ['photos', 'notifications', 'music', 'movies']) {
    let rims = 0
    for (const side of ['left', 'lower']) {
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
      // Along the edge, clear of the round corners and of every key: the browser gives a tap to a key close to it.
      const at = await id('group-' + name).evaluate((card, side) => {
        const { x, y, width, height } = card.getBoundingClientRect()
        const key = ([x, y]) => document.elementFromPoint(x, y)?.closest('button, .slider')
        for (let part = 24; part < (side === 'left' ? height : width) - 24; part += 4) {
          const [left, top] = side === 'left' ? [x + 2, y + part] : [x + part, y + height - 2]
          if (![-12, -4, 4, 12].some(dx => [-12, -4, 4, 12].some(dy => key([left + dx, top + dy])))) return [left, top]
        }
      }, side)
      if (!at) continue
      rims++
      await page.touchscreen.tap(...at)
      await id('detail').waitFor({ timeout: 2000 }).catch(() => assert.fail(`the ${side} rim of ${name} opens nothing at ${page.viewportSize().width}`))
      await id('back').tap()
      await id('detail').waitFor({ state: 'detached' })
    }
    tried[name] = rims
  }
  // The keys of a small card can take all of its rim. At the larger size each card has some.
  if (page.viewportSize().width > 1900) assert.ok(Object.values(tried).every(Boolean), 'each card has a rim: ' + JSON.stringify(tried))
}

/** On Home, at the size the display has. */
async function arrowsStand(wall, send) {
  await rims(wall, send)
  await countdowns(wall, send)
  await dates(wall)
  await films(wall, send)
}

module.exports = { arrowsStand }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/connected-controls.cjs taps')
