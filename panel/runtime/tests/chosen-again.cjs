'use strict'
// A tap on what is chosen already: a tab, a filter, a view, a theme, a speaker. Nothing may stay empty or load for ever,
// and nothing is sent. No sheet is named here. The keys are found by what they say of themselves, so a new sheet needs
// no line for it: aria-pressed, aria-selected, aria-checked and aria-current.
const assert = require('node:assert/strict')

/** In the page: finds the keys and says how the surface stands. */
function installKeys() {
  const says = ['aria-pressed', 'aria-selected', 'aria-checked', 'aria-current']
  const chosen = key => says.some(name => ![null, 'false'].includes(key.getAttribute(name)))
  const tidy = text => text.replace(/\s+/g, ' ').trim()
  /** Its name without what is only for the eye, such as "Selected". */
  function nameOf(key) {
    const texts = document.createTreeWalker(key, NodeFilter.SHOW_TEXT)
    let name = ''
    while (texts.nextNode()) if (!texts.currentNode.parentElement.closest('[aria-hidden="true"]')) name += ' ' + texts.currentNode.data
    return tidy(key.getAttribute('aria-label') ?? name)
  }
  const inReach = node => node.checkVisibility({ visibilityProperty: true }) && !node.closest('[inert]')
  // A key stays the same one when its name changes with it, as from "Shadow on" to "Shadow off".
  const known = []
  const numberOf = key => (known.includes(key) || known.push(key), known.indexOf(key))
  // An answer has come once the page has drawn what it says.
  let open = 0
  const ask = window.fetch
  window.fetch = (...request) => {
    open++
    return ask(...request).finally(() => requestAnimationFrame(() => requestAnimationFrame(() => open--)))
  }
  // What the last taps landed on, for the report of one that did nothing.
  const hits = []
  addEventListener('touchstart', ({ target, timeStamp }) => {
    hits.push(`${Math.round(timeStamp)} ms ${target.closest('[data-testid]')?.dataset.testid ?? ''} ${target.className}`)
  }, true)
  window.__chosen = {
    report: () => `${hits.slice(-4).join(', ')}. On show: ${tidy(document.body.innerText)}`,
    /** The keys that belong together, each with its name, whether it is chosen and whether it can be pressed. */
    groups(scope) {
      const keys = [...document.querySelectorAll(says.map(name => `${scope} [${name}]`).join())]
        .filter(key => key.matches('button, a, input, [role="tab"], [role="option"]') && inReach(key))
      const among = box => keys.filter(key => box.contains(key)).length
      const found = new Map()
      for (const key of keys) {
        const near = key.closest('[role="group"], [role="tablist"], [role="radiogroup"], nav')
        const box = among(key.parentElement) < 2 && near && among(near) > 1 ? near : key.parentElement
        found.set(box, [...found.get(box) ?? [], key])
      }
      return [...found].map(([box, keys]) => ({
        name: box.getAttribute('aria-label') ?? '',
        keys: keys.map(key => ({
          number: numberOf(key), name: nameOf(key), chosen: chosen(key), off: key.matches(':disabled, [aria-disabled="true"]'),
          // The day that is today opens like any other.
          opens: !key.hasAttribute('aria-pressed') && key.getAttribute('aria-current') === 'date',
        })),
      }))
    },
    /** Earlier, later and today: the keys that step through dates or pages. */
    steps: scope => [...document.querySelectorAll(`${scope} button:enabled`)].map(key => ({ number: numberOf(key), name: nameOf(key), near: inReach(key) }))
      .filter(({ name, near }) => near && /^(Today|(Previous|Next)( (day|week|month|page|dates))?)$/.test(name)),
    /** Where a finger lands on this key, or nothing when something lies over it. */
    place(number) {
      const key = known[number]
      if (!key.isConnected) return
      key.scrollIntoView({ block: 'center', inline: 'center' })
      const { x, y, width, height } = key.getBoundingClientRect()
      const spot = { x: x + width / 2, y: y + height / 2 }
      if (key.contains(document.elementFromPoint(spot.x, spot.y))) return spot
    },
    /** The words of the surface, without numbers: a clock may go on. */
    words: scope => tidy(document.querySelector(scope)?.innerText.replace(/\d+/g, '#') ?? ''),
    /** What is still under way: an answer, a key that waits, and a line that ends with an ellipsis. A key may have one in its name. */
    waits(scope) {
      const found = open ? ['an answer'] : []
      for (const root of document.querySelectorAll(scope)) {
        for (const node of [root, ...root.querySelectorAll('[aria-busy="true"]')]) {
          if (node.getAttribute('aria-busy') === 'true' && inReach(node)) found.push(`busy "${nameOf(node).slice(0, 40)}"`)
        }
        const texts = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
        while (texts.nextNode()) {
          const text = tidy(texts.currentNode.data), { parentElement } = texts.currentNode
          if (text.endsWith('…') && inReach(parentElement) && !parentElement.closest('button, a, label, select')) found.push(text)
        }
      }
      return found
    },
  }
}

/**
 * Walks through one open surface. `sent()` counts what was sent so far that is no read. An answer has to take a while,
 * so that a second tap falls before it.
 */
function chosenAgain(page, sent) {
  const failed = []
  const found = []
  let tapped = 0

  /**
   * `done` holds the groups that were walked in another part of the same sheet. True when it has stepped through dates
   * or pages, so the surface does not stand as it did.
   */
  async function walk(scene, scope, done = new Set()) {
    const ask = (name, ...rest) => page.evaluate(([name, rest]) => window.__chosen[name](...rest), [name, rest])
    const fail = why => failed.push(`${scene}: ${why}`)
    const seen = new Set()
    let always = []

    /** Waits until nothing is under way any more, and says what never came. */
    async function rest(what) {
      const end = Date.now() + 3000
      for (;;) {
        const left = (await ask('waits', scope)).filter(text => !always.includes(text))
        if (!left.length) return true
        if (Date.now() > end) {
          always = [...always, ...left]
          fail(`${what} leaves for ever: ${left.join(', ')}`)
          return false
        }
        await page.evaluate(() => new Promise(requestAnimationFrame))
      }
    }
    async function tap({ number }, times = 1) {
      const spot = await ask('place', number)
      if (!spot) return false
      for (let time = 0; time < times; time++) await page.touchscreen.tap(spot.x, spot.y)
      tapped += times
      return true
    }
    const groups = async () => (await ask('groups', scope)).map(group => ({ ...group, id: group.name + '|' + group.keys.map(key => key.name).slice(0, 4).join('|') }))
    /** This key as it stands now, with the others beside it. */
    async function find({ number, name }, id) {
      const all = await groups()
      const same = all.find(group => group.keys.some(key => key.number === number)) ?? all.find(group => group.id === id)
      const key = same?.keys.find(key => key.number === number) ?? same?.keys.find(key => key.name === name)
      return key && { ...key, beside: same.keys.filter(other => other !== key) }
    }

    /** One chosen key: once, then twice in a row. */
    async function again(first, id) {
      const label = `"${first.name}"${id.startsWith('|') ? '' : ` of ${id.split('|')[0]}`}`
      seen.add(first.name)
      let words = await ask('words', scope)
      let key = await find(first, id)
      if (!key) return fail(`${label} is gone`)
      // One of several choices. Any other key turns something on and off, and may send that.
      const choice = key.beside.length > 0 && !key.beside.some(other => other.chosen)
      for (const times of [1, 2]) {
        const count = sent()
        if (!await tap(key, times)) return fail(`${label} is chosen, and something lies over it`)
        const what = `${times > 1 ? 'two taps' : 'a tap'} on ${label}`
        if (!await rest(what)) return
        key = await find(key, id)
        if (!key) return fail(`${label} is gone after ${what}`)
        const more = sent() - count
        if (choice ? more : more > 1) fail(`${what} sends ${more} command${more > 1 ? 's' : ''}`)
        if (!key.chosen && (choice && key.beside.some(other => other.chosen))) return fail(`${what} chooses another`)
        if (!key.chosen) {
          // It is off now. On again, as it was.
          if (!await tap(key) || !await rest(`another tap on ${label}`)) return
          key = await find(key, id)
          if (!key) return fail(`${label} is gone`)
          words = await ask('words', scope)
          continue
        }
        if (more) continue
        const after = await ask('words', scope)
        if (after === words) continue
        // It may go back to its start: what stands there when somebody comes from the choice beside it.
        const other = times === 1 && key.beside.find(other => !other.off)
        if (other && await tap(other) && await rest(`a tap on "${other.name}"`) && await tap(await find(key, id)) && await rest(what)) {
          words = await ask('words', scope)
          key = await find(key, id)
        }
        if (after !== words) return fail(`${what} changes "${words.slice(0, 400)}" to "${after.slice(0, 400)}"`)
      }
    }

    async function views() {
      for (;;) {
        // The innermost first: a tab comes after everything that stands under it.
        const group = (await groups()).filter(group => !done.has(group.id)).at(-1)
        if (!group) return
        const { id, keys } = group
        done.add(id)
        const near = keys.filter(key => !key.off && !key.opens)
        const chosen = near.filter(key => key.chosen)
        for (const key of chosen) await again(key, id)
        // Then the others: two taps at once, the second before the answer to the first, and again.
        const others = near.filter(key => !key.chosen)
        for (const other of others.length > 8 ? others.slice(-1) : others) {
          const key = await find(other, id)
          const count = sent()
          if (!key || !await tap(key, 2) || !await rest(`two taps on "${key.name}"`)) continue
          if (sent() - count > 1) fail(`two taps on "${key.name}" send ${sent() - count} commands`)
          const now = await find(key, id)
          if (!now?.chosen) continue
          if (chosen.length !== 1) {
            // It is on now. Off again, as it was.
            if (await tap(now)) await rest(`another tap on "${key.name}"`)
            continue
          }
          await again(key, id)
          await views()
        }
        if (chosen.length !== 1) continue
        const start = await find(chosen[0], id)
        if (start && !start.chosen && await tap(start, 2)) await rest(`two taps on "${start.name}"`)
      }
    }
    await page.locator(scope).first().waitFor()
    if (!await rest('opening it')) return false
    await views()

    // Today when it is today, and an arrow until it has come to its end.
    const steps = await ask('steps', scope)
    for (const { name } of steps) for (let turn = 0; turn < 3; turn++) {
      const key = (await ask('steps', scope)).find(key => key.name === name)
      if (!key || !await tap(key, 2)) break
      await rest(`two taps on "${name}"`)
    }
    assert.ok(await page.locator(scope).count(), 'the sheet is still open')
    found.push(`${scene}: ${[...seen, ...new Set(steps.map(key => key.name))].join(', ') || 'nothing is chosen'}`)
    return steps.length > 0
  }

  /** Opens something with two taps in a row. The second one must not close it again. */
  async function open(key) {
    await key.scrollIntoViewIfNeeded()
    const { x, y, width, height } = await key.boundingBox()
    for (let time = 0; time < 2; time++) await page.touchscreen.tap(x + width / 2, y + height / 2)
    tapped += 2
    // What has just opened takes no press for 350 ms (core/opening.ts). A tap in that time would test nothing.
    await page.waitForTimeout(400)
  }

  /** Leaves something with two taps in a row. What comes back under the finger must not take the second one. */
  async function leave(key) {
    const hit = page.evaluate(() => {
      const names = []
      document.addEventListener('click', ({ target }) => {
        const key = target.closest('button') ?? target.closest('[data-testid]')
        names.push(key?.dataset.testid ?? key?.textContent.trim())
      })
      return new Promise(resolve => setTimeout(resolve, 1000)).then(() => names)
    })
    const name = await key.evaluate(node => node.dataset.testid ?? node.textContent.trim())
    await open(key)
    const names = await hit
    if (names.join() !== name) failed.push(`two taps on ${name} land on ${names.join(' and ')}`)
  }

  return { walk, open, leave, failed, found, tapped: () => tapped }
}

module.exports = { chosenAgain, installKeys }
if (require.main === module) throw new Error('This file checks nothing by itself. Run: node panel/runtime/tests/sheet-input.cjs chosen')
