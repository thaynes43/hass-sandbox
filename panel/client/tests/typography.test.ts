import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { paletteRules, rulesFor, stylesheet } from './theme-source.ts'

// The type hierarchy of Home on the two display sizes, read from the stylesheets.
const DISPLAYS = { '1920 x 1080': [1920, 1080], '1280 x 720': [1280, 720] } as const
type Size = readonly [width: number, height: number]

/** The last value a selector gives a property. */
function value(selector: string, property: string): string {
  const found = rulesFor(selector).flatMap((rule) => rule.nodes.flatMap((node) =>
    node.type === 'decl' && node.prop === property && rule.parent?.type === 'root' ? [node.value] : []))
  assert.ok(found.length, `${selector} sets ${property}`)
  return found[found.length - 1]
}

/** Resolves px, em, vw and vh inside clamp(), min() and max(). */
function pixels(text: string, [width, height]: Size, em = NaN): number {
  const call = /^(clamp|min|max)\((.*)\)$/.exec(text.trim())
  if (call) {
    const parts: string[] = []
    let depth = 0
    let part = ''
    for (const char of call[2]) {
      depth += Number(char === '(') - Number(char === ')')
      if (char === ',' && !depth) {
        parts.push(part)
        part = ''
      } else part += char
    }
    const sizes = [...parts, part].map((item) => pixels(item, [width, height], em))
    if (call[1] === 'clamp') return Math.max(sizes[0], Math.min(sizes[1], sizes[2]))
    return Math[call[1] as 'min' | 'max'](...sizes)
  }
  const length = /^([\d.]+)(px|em|vw|vh)$/.exec(text.trim())
  assert.ok(length, `a plain length: ${text}`)
  return Number(length[1]) * { px: 1, em, vw: width / 100, vh: height / 100 }[length[2] as 'px' | 'em' | 'vw' | 'vh']
}

const timers = readFileSync(new URL('../src/styles/timers.css', import.meta.url), 'utf8')
const calendarCard = readFileSync(new URL('../src/views/CalendarGlance.svelte', import.meta.url), 'utf8')
const calendarSize = (selector: string): string => new RegExp(`\\n  \\${selector} \\{[^}]*font-size: ([^;]+);`).exec(calendarCard)?.[1] ?? assert.fail(selector)

const TITLE = '.home .place > .group .title'
const HERO = '.hero .lead .big'

for (const [name, size] of Object.entries(DISPLAYS)) {
  test(`${name}: a card has a quiet label, a readable value and one large highlight`, () => {
    const text = pixels(value('.group', '--text'), size)
    const label = pixels(value(TITLE, 'font-size'), size, text)
    const reading = pixels(value('.group .reading:not(.tall) > .val', 'font-size'), size, text)
    const event = pixels(calendarSize('.cal-row'), size, text)
    assert.ok(text >= 13 && event >= 13 && label >= 13, `${text} ${event} ${label}`)
    assert.ok(label <= text, 'a label is never larger than its reading')
    assert.ok(reading >= text, 'a value is never smaller than its name')
    assert.ok(pixels(value(HERO, 'font-size'), size, text) >= text * 1.7, 'the temperature stands out')
    // The time left is the largest thing on a timer's row, with one timer or with three.
    const digits = [...timers.matchAll(/--digits: ([^;]+);/g)].map((match) => pixels(match[1], size, text))
    assert.ok(digits.length > 4 && Math.min(...digits) >= text * 1.5, `${digits} over ${text}`)
    assert.ok(pixels(value('.cal-open', 'font-size'), size, text) >= 12)
    for (const selector of ['.cal-time', '.cal-date']) assert.ok(pixels(calendarSize(selector), size, event) >= 12, selector)
    assert.ok(pixels(value('.hero .lead .muted', 'font-size'), size, text) >= 12)
    // A smaller caption never takes the touch target with it.
    assert.ok(pixels(value('.frame header .chip', 'min-height'), size) >= 48)
  })
}

test('size and ink carry the hierarchy, with a medium label and regular large numerals', () => {
  assert.equal(value(TITLE, 'font-weight'), '500')
  assert.equal(value(TITLE, 'color'), 'var(--muted)')
  assert.equal(value('.clock', 'font-weight'), '400')
  assert.equal(value('.forecast .range + span', 'font-weight'), '500')
  // Secondary text on the weather card keeps its own ink.
  stylesheet.walkRules((rule) => {
    if (!rule.selectors.some((selector) => /\.(hero|lead) \.muted$/.test(selector))) return
    rule.walkDecls('color', () => assert.fail(rule.selector))
  })
})

test('the healthy checks are muted and every check that needs a look takes the full ink', () => {
  assert.equal(value('.checkers .checker', 'color'), 'var(--muted)')
  for (const state of ['warning', 'degraded', 'critical']) {
    assert.equal(value(`.checkers :is([data-state='warning'], [data-state='degraded'], [data-state='critical'])`, 'color'), 'var(--ink)', state)
  }
  assert.equal(value(".checkers [data-state='critical']", 'font-weight'), '600')
  // On Christmas's gold plate the name and how long it has lasted are equally bold (OP1521).
  for (const words of ['', ' .failing']) {
    assert.equal(value(`[data-palette='christmas'] .checkers [data-state='critical']${words}`, 'font-weight'), '700')
    // Without it, a name that just fitted beside its time went to two lines and pushed the last checks out of sight.
    assert.equal(value(`[data-palette='christmas'] .checkers [data-state='critical']${words}`, 'letter-spacing'), '-.015em')
  }
})

test('Christmas keeps its brass rim and the other palettes share a quieter one', () => {
  assert.ok(paletteRules.has('christmas'))
  // The rim is one of the small colors its dress brings.
  const dress = readFileSync(join(import.meta.dirname, '..', 'src', 'styles', 'christmas.css'), 'utf8')
  assert.match(dress, /^\[data-palette='christmas'\] \{[^}]*\n {2}--rim: light-dark\(#a8803f66, #e7c47a4d\);/m)
  assert.notEqual(value(':root', '--rim'), 'light-dark(#a8803f66, #e7c47a4d)')
  assert.match(value('.home .place > .group:not([aria-disabled], [data-arr])', 'box-shadow'), /0 0 0 1px var\(--rim\)/)
})
