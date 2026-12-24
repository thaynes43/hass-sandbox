import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import postcss from 'postcss'
import { stylesheet } from './theme-source.ts'

// One shape and one heading for every Home card. The stylesheets are read as the display loads them.
const view = (name: string) => readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')
const styleOf = (source: string) => postcss.parse(source.slice(source.indexOf('<style>') + 7, source.indexOf('</style>')))
/** The element a selector styles, without the places and states it is found in. */
const subject = (selector: string) => selector.split(/[\s>+~]+(?![^(]*\))/).at(-1) ?? ''
const isCard = (selector: string) => {
  const own = subject(selector).replace(/:not\([^)]*\)/g, '')
  return /\.(group|brief)\b|\[data-slot/.test(own) && !own.includes('::')
}

function declarations(root: postcss.Root, property: string, match: (selector: string) => boolean) {
  const found: [selector: string, value: string][] = []
  root.walkDecls(property, (declaration) => {
    const rule = declaration.parent as postcss.Rule
    for (const selector of rule.selectors ?? []) if (match(selector)) found.push([selector, declaration.value])
  })
  return found
}

test('every Home card and sheet has the same corner in every palette', () => {
  const own = declarations(stylesheet, 'border-radius', isCard)
  assert.deepEqual(own, [['.group', 'var(--radius)']], 'no card, place or palette sets a corner of its own')
  assert.deepEqual(declarations(styleOf(view('GroupCard')), 'border-radius', (selector) => /\.(group|cinema|shared)$/.test(subject(selector))), [])
  assert.deepEqual(declarations(stylesheet, 'border-radius', (selector) => subject(selector) === '.kt'), [])
  const sheets = declarations(stylesheet, 'border-radius', (selector) => subject(selector) === '.detail').map(([, value]) => value)
  assert.ok(sheets.length && sheets.every((value) => /^var\(--radius\)( var\(--radius\) 0 0)?$/.test(value)), String(sheets))
  // No palette or place may change the card size behind the corner either.
  assert.deepEqual(declarations(stylesheet, '--card', (selector) => /\.(home|place|group)\b/.test(selector)), [])
})

test('the corner is at most half the shortest card, so none turns into a pill', () => {
  let radius = ''
  stylesheet.walkDecls('--radius', (declaration) => { radius = declaration.value })
  const cap = Number(/^min\(var\(--card\) \+ 4px, (\d+)px\)$/.exec(radius)?.[1])
  // Five of 48 steps on the 1280 x 720 display, with the 7 px gap taken off.
  const shortest = 5 * (566 + 7) / 48 - 7
  assert.ok(cap > 0 && cap <= shortest / 2, `${cap} of ${shortest}`)
})

test('every heading is title case on one inset, with an icon tile of one size', () => {
  assert.deepEqual(declarations(stylesheet, 'text-transform', () => true), [])
  // Weather draws its condition larger, and a short card spans the tile over both of its lines.
  const tiles = declarations(stylesheet, '--badge', () => true).map(([selector]) => selector)
  assert.deepEqual(tiles, ['.group', '.home .place > .brief'])
  assert.deepEqual(declarations(stylesheet, 'padding', isCard).map(([, value]) => value).filter((value) => value !== '0'), ['var(--pad)'])
  assert.deepEqual(declarations(stylesheet, 'padding-inline', isCard), [])
  // A chevron only follows words that say what more there is. A bare one on some cards means nothing.
  stylesheet.walkDecls('content', (declaration) => {
    if (declaration.value.includes('›')) assert.doesNotMatch((declaration.parent as postcss.Rule).selector, /home\.(cameras|locks|garage|climate)/)
  })
})

test('Garage, Locks, Cameras and Climate share one short card, and a state has one color', () => {
  const card = view('GroupCard')
  assert.match(card, /class:brief=\{facts && room < 3\}/)
  assert.match(card, /status === 'moving' \? 'tint busy' : flag === 'fail' \? flag : flag && 'warn'/)
  assert.doesNotMatch(card, /plan\.hidden\} more<\/span>\s*\{\/if\}\s*<\/span>/, 'a count of hidden readings explains nothing')
  // The surfaces for a look, a fault and a move replace the card's own in every palette.
  for (const [selector] of declarations(stylesheet, 'background', isCard).concat(declarations(stylesheet, 'background-image', isCard))) {
    if (/data-slot='home\.(?!locks)|data-arr|\.hero|^\.card/.test(selector)) continue
    assert.match(selector, /:not\([^]*\.tint, \.warn, \.fail\)/, selector)
  }
})

test('heating, cooling and moving keep one color each in every palette', () => {
  for (const token of ['--warm', '--cool', '--moving']) {
    const [[selector, value], ...others] = declarations(stylesheet, token, () => true)
    assert.equal(selector, ':root', token)
    assert.match(value, /^light-dark\(#[\da-f]{6}, #[\da-f]{6}\)$/, token)
    // Readings from before the link went have no such color at all. That is no palette, and one rule does it.
    const step = token === '--moving' ? 'var(--high)' : 'var(--muted)'
    assert.deepEqual(others, ['.gone', '.lapsed :is(.home, .room, .detail) > :not(.line, .banner, .detail)'].map(old => [old, step]),
      `no palette changes ${token}`)
  }
  assert.deepEqual(declarations(stylesheet, 'background', (selector) => selector === '.busy'), [['.busy', 'var(--moving)']])
  assert.match(view('EntryControls'), /button\[aria-busy='true'\] \{ background: var\(--moving\)/)
  assert.match(view('ClimateGlance'), /data-active='heating'\] \.set \{ color: var\(--warm\)[^]*data-active='cooling'\] \.set \{ color: var\(--cool\)/)
})
