// What stands on view while the link is gone: a sheet or a room with a door or a lock in it. Its state is then only the
// last known one. It says so at once and until the first reading of the new link, and so does the notice beside the title.
// Every other state steps back once that has lasted for three seconds. Synthetic devices only.
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { join } = require('node:path')

const LAST = 'Last known: '
/** Where a state is named. What the history says about the last day stays true. */
const NAMED = ':is(p, strong, span):not([data-testid^="history-"] *)'
const NOTICE = '[data-testid="detail"] > .line > .banner, [data-testid="panel-room"] > .roomhead > .banner'

// The build gives most of its CSS properties short names (css-names.ts).
const short = new Map(execFileSync(process.execPath, ['css-names.ts'], { cwd: join(__dirname, '../../client'), encoding: 'utf8' })
  .trim().split('\n').map(line => line.split(/\s+/).reverse()))
const ROLES = ['ok', 'caution', 'critical', 'attention', 'error', 'moving', 'lit', 'glow', 'warm', 'cool']
  .map(role => [role, short.get('--' + role) ?? '--' + role])

/** Every color in it that tells a state, named by its role. The line with the title is left out: the notice keeps its color. */
const telling = view => view.evaluate((node, names) => {
  const probe = document.body.appendChild(document.createElement('i'))
  const roles = new Map(names.map(([role, name]) => {
    if (!getComputedStyle(probe).getPropertyValue(name)) throw new Error(`the page has no color for ${role}`)
    probe.style.color = `var(${name})`
    return [getComputedStyle(probe).color, role]
  }))
  probe.remove()
  const found = new Set()
  for (const each of node.querySelectorAll('*')) {
    if (!each.getClientRects().length || each.closest('.line')) continue
    const style = getComputedStyle(each)
    for (const name of ['color', 'backgroundColor', 'borderTopColor', 'boxShadow', 'fill', 'stroke']) {
      for (const [color, role] of roles) if (style[name].includes(color)) found.add(role)
    }
  }
  return [...found].sort()
}, ROLES)

/** From here on, every word for the state that is on view and whether a notice stands beside the title, in turn. */
const listen = (page, words) => page.evaluate(([words, last, notice, named]) => {
  const told = window.__told = []
  const look = () => {
    const view = document.querySelector('[data-testid="detail"]') ?? document.querySelector('[data-testid="panel-room"]')
    const states = [...view?.querySelectorAll(named) ?? []].filter(node => !node.children.length)
      .map(node => node.textContent.trim().replace(/ · .*/, '')).filter(text => words.includes(text.replace(last, '')) || text === 'All OK')
    const line = JSON.stringify([[...new Set(states)].join(' | '), !!document.querySelector(notice)])
    // A sheet that closes with the link, or is still on its way, says nothing.
    if (states.length && told.at(-1) !== line) told.push(line)
  }
  new MutationObserver(look).observe(document.body, { childList: true, characterData: true, subtree: true })
  look()
}, [words, LAST, NOTICE, NAMED])
const told = page => page.evaluate(() => window.__told.map(line => JSON.parse(line)))

/**
 * Loses the link with a door or a lock on view, moves it meanwhile, and brings the link back. Once it is this
 * display's own link, and once Home Assistant does not answer. `again` opens a sheet that closes with the link.
 * `moves` is for a sheet that looks different while nobody may operate what it shows.
 */
async function linkLost(wall, view, { name, from, to, move, back, again, moves }, send) {
  const { page, context, observed } = wall
  const notice = page.locator(NOTICE), mark = page.locator('main.lapsed')
  const says = text => view.locator(NAMED).filter({ hasText: new RegExp(`^${text}( ·.*)?$`) }).first()
  const places = () => view.locator('h1, h2, .access-symbol, .meter, .symbol').evaluateAll(nodes => nodes.map(node => {
    // The height too: a title that is squeezed wraps.
    const { x, y, height } = node.getBoundingClientRect()
    return [x, y, height].map(Math.round)
  }))
  for (const [cause, words, cut, join] of [
    ['its own link', 'Reconnecting. Values may be out of date.', async () => { await context.setOffline(true); await send('disconnect') }, () => context.setOffline(false)],
    ['Home Assistant', 'Home Assistant is not answering. Values may be out of date.', () => send('outage'), () => send('resume')],
  ]) {
    const label = `${name} without ${cause}`
    await says(from).waitFor()
    assert.equal(await notice.count(), 0, label + ': no notice while all is well')
    const colors = await telling(view), before = await places()
    const { epoch } = observed.current()
    await listen(page, [from, to])
    await cut()
    if (again) {
      await view.waitFor({ state: 'detached' })
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
      await again()
    }
    await says(LAST + from).waitFor()
    await notice.filter({ hasText: words }).last().waitFor()
    if (!moves) assert.deepEqual(await places(), before, label + ': nothing moves')
    // The page clock runs by itself too. The unit test of the shell has the exact time.
    await page.clock.runFor(3000)
    await mark.waitFor()
    assert.deepEqual(await telling(view), [], label + ': no color tells a state')
    await move()
    assert.equal(observed.current().epoch, epoch, label + ': the panel cannot know of it yet')
    await join()
    if (again) {
      // Such a sheet closes with every new session, also with the one after an outage.
      await mark.waitFor({ state: 'detached' })
      await page.locator('.sheet-exit').waitFor({ state: 'detached' })
      if (!await view.count()) await again()
    }
    await says(to).waitFor()
    await notice.first().waitFor({ state: 'detached' })
    assert.equal(await mark.count(), 0, label)
    assert.notEqual(observed.current().epoch, epoch)
    // Never the old state as if it held, and never a notice beside the new one.
    assert.deepEqual(await told(page), [[from, false], [LAST + from, true], [to, false]], label)
    await back()
    await says(from).waitFor()
    assert.deepEqual(await telling(view), colors, label + ': its own colors are back')
  }
}

module.exports = { linkLost, telling }
