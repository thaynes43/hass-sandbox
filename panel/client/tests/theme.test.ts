import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import postcss from 'postcss'
import { EVERYDAY_LAYOUT, layoutKey, loadOrder, resetOrder, saveOrder, type StorageLike } from '../src/core/layout.ts'
import {
  DEFAULT_THEME,
  THEME_KEY,
  applyTheme,
  dressed,
  loadTheme,
  resolveTheme,
} from '../src/core/theme.ts'
import { MODES, PALETTES, saveTheme, themeLabel } from '../src/core/theme-choices.ts'
import { paletteRules, rulesFor, stylesheet } from './theme-source.ts'

const src = join(import.meta.dirname, '..', 'src')

function memoryStorage(initial: Record<string, string> = {}): StorageLike & { data: Map<string, string> } {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    removeItem: (key: string) => void data.delete(key),
  }
}

const denied: StorageLike = {
  getItem: () => {
    throw new Error('denied')
  },
  setItem: () => {
    throw new Error('denied')
  },
  removeItem: () => {
    throw new Error('denied')
  },
}

// The choice and its storage

test('there are six palettes and three modes, and a new browser starts on Noctis Dark', () => {
  assert.deepEqual(PALETTES.map((palette) => palette.id), ['noctis', 'ha', 'graphite', 'everyday', 'glass', 'christmas'])
  assert.deepEqual(MODES.map((mode) => mode.id), ['auto', 'light', 'dark'])
  assert.deepEqual(DEFAULT_THEME, { palette: 'noctis', mode: 'dark' })
  assert.deepEqual(loadTheme(memoryStorage()), DEFAULT_THEME)
  for (const item of [...PALETTES, ...MODES]) assert.ok(item.label.length > 0 && item.note.length > 0, item.id)
  assert.equal(themeLabel({ palette: 'ha', mode: 'auto' }), 'Home Assistant, Auto')
  assert.equal(themeLabel({ palette: 'glass', mode: 'light' }), 'Liquid Glass, Light')
  assert.equal(themeLabel({ palette: 'christmas', mode: 'dark' }), 'Christmas, Dark')
})

test('a saved palette and mode come back, every palette in every mode', () => {
  for (const { id: palette } of PALETTES) {
    for (const { id: mode } of MODES) {
      const storage = memoryStorage()
      assert.equal(saveTheme(storage, { palette, mode }), true)
      assert.deepEqual([...storage.data.keys()], [THEME_KEY])
      assert.deepEqual(JSON.parse(storage.data.get(THEME_KEY) ?? ''), { v: 1, palette, mode })
      assert.deepEqual(loadTheme(storage), { palette, mode })
    }
  }
})

test('an unknown or wrongly shaped saved value falls back, each field on its own', () => {
  assert.deepEqual(resolveTheme({ palette: 'graphite', mode: 'light' }), { palette: 'graphite', mode: 'light' })
  assert.deepEqual(resolveTheme({ palette: 'neon', mode: 'light' }), { palette: 'noctis', mode: 'light' })
  assert.deepEqual(resolveTheme({ palette: 'everyday', mode: 'dim' }), { palette: 'everyday', mode: 'dark' })
  assert.deepEqual(resolveTheme({ palette: 'toString', mode: 'constructor' }), DEFAULT_THEME)
  for (const value of [null, undefined, 7, 'ha', [], ['ha', 'light'], { palette: 3, mode: {} }, { palette: ['ha'], mode: null }]) {
    assert.deepEqual(resolveTheme(value), DEFAULT_THEME, JSON.stringify(value))
  }
  for (const text of ['{oops', '', 'null', '"ha"', '{"v":2,"palette":"ha","mode":"light"}', '{"palette":"ha","mode":"light"}']) {
    assert.deepEqual(loadTheme(memoryStorage({ [THEME_KEY]: text })), DEFAULT_THEME, text)
  }
  const mixed = memoryStorage({ [THEME_KEY]: '{"v":1,"palette":"ha","mode":"sepia","extra":"x"}' })
  assert.deepEqual(loadTheme(mixed), { palette: 'ha', mode: 'dark' })
  // Only a validated palette and mode are ever written.
  const storage = memoryStorage()
  const untyped = { palette: 'neon', mode: 'light', extra: 'x' } as unknown as typeof DEFAULT_THEME
  assert.equal(saveTheme(storage, untyped), true)
  assert.deepEqual(JSON.parse(storage.data.get(THEME_KEY) ?? ''), { v: 1, palette: 'noctis', mode: 'light' })
})

test('missing or blocked storage loads the default and reports that nothing was saved', () => {
  assert.deepEqual(loadTheme(null), DEFAULT_THEME)
  assert.deepEqual(loadTheme(denied), DEFAULT_THEME)
  assert.equal(saveTheme(null, { palette: 'ha', mode: 'light' }), false)
  assert.equal(saveTheme(denied, { palette: 'ha', mode: 'light' }), false)
})

test('the theme is stored apart from the layout, and resetting the layout keeps it', () => {
  const storage = memoryStorage()
  const defaults = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  const moved = [defaults[1], defaults[0], ...defaults.slice(2)]
  const key = layoutKey('d1', EVERYDAY_LAYOUT.id)
  assert.notEqual(THEME_KEY, key)
  assert.ok(!key.startsWith(THEME_KEY) && !THEME_KEY.startsWith('panel.layout'))

  assert.equal(saveOrder(storage, 'd1', EVERYDAY_LAYOUT, moved), true)
  assert.equal(saveTheme(storage, { palette: 'graphite', mode: 'auto' }), true)
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), moved)

  assert.deepEqual(resetOrder(storage, 'd1', EVERYDAY_LAYOUT), defaults)
  assert.deepEqual([...storage.data.keys()], [THEME_KEY])
  assert.deepEqual(loadTheme(storage), { palette: 'graphite', mode: 'auto' })

  // And the other way round: a new theme leaves a saved order alone.
  assert.equal(saveOrder(storage, 'd1', EVERYDAY_LAYOUT, moved), true)
  assert.equal(saveTheme(storage, { palette: 'everyday', mode: 'light' }), true)
  assert.deepEqual(loadOrder(storage, 'd1', EVERYDAY_LAYOUT), moved)
})

test('applying a choice sets the two attributes the stylesheet reads and nothing else', () => {
  const attributes = new Map<string, string>()
  const root = { setAttribute: (name: string, value: string) => void attributes.set(name, value) }
  applyTheme(root, { palette: 'ha', mode: 'auto' })
  assert.deepEqual([...attributes], [['data-palette', 'ha'], ['data-mode', 'auto']])
  applyTheme(root, { palette: 'neon', mode: 'dim' } as unknown as typeof DEFAULT_THEME)
  assert.deepEqual([...attributes], [['data-palette', 'noctis'], ['data-mode', 'dark']])
})

// The stylesheet's palettes

const ROLES = [
  'canvas',
  'surface',
  'high',
  'ink',
  'muted',
  'line',
  'primary',
  'on-primary',
  'selected',
  'on-selected',
  'attention',
  'on-attention',
  'error',
  'on-error',
]

/** Text on its fill, for every place the stylesheet puts one role on another. */
const TEXT_PAIRS: readonly (readonly [text: string, fill: string])[] = [
  ['ink', 'canvas'],
  ['ink', 'surface'],
  ['ink', 'high'],
  ['muted', 'canvas'],
  ['muted', 'surface'],
  ['muted', 'high'],
  ['primary', 'canvas'],
  ['primary', 'surface'],
  ['primary', 'high'],
  ['surface', 'muted'],
  ['on-primary', 'primary'],
  ['on-selected', 'selected'],
  ['on-selected', 'surface'],
  ['on-attention', 'attention'],
  ['on-error', 'error'],
]

type Tokens = Record<string, { light: string; dark: string; raw: string }>

function tokensOf(rule: postcss.Rule): Tokens {
  const tokens: Tokens = {}
  rule.walkDecls(/^--/, (declaration) => {
    const pair = /^light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\)$/.exec(declaration.value)
    tokens[declaration.prop.slice(2)] = { light: pair?.[1] ?? '', dark: pair?.[2] ?? '', raw: declaration.value }
  })
  return tokens
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const channel = Number.parseInt(hex.slice(at, at + 2), 16) / 255
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(first: string, second: string): number {
  const [high, low] = [luminance(first), luminance(second)].sort((a, b) => b - a)
  return (high + 0.05) / (low + 0.05)
}

// A role stands in the palette's own block, or in the root block when every palette may share it.
const root = rulesFor(':root').find((rule) => rule.selector === ':root')
assert.ok(root)
const shared = Object.fromEntries(Object.entries(tokensOf(root)).filter(([name]) => ROLES.includes(name)))
const palettes = new Map([...paletteRules].map(([id, rule]) => [id, { rule, tokens: { ...shared, ...tokensOf(rule) } }]))

test('every palette defines every color role once, as a light and a dark flat color', () => {
  for (const [id, { tokens }] of palettes) {
    for (const role of ROLES) {
      assert.match(tokens[role]?.light ?? '', /^#[0-9a-f]{6}$/, `${id} ${role} light (${tokens[role]?.raw})`)
      assert.match(tokens[role]?.dark ?? '', /^#[0-9a-f]{6}$/, `${id} ${role} dark (${tokens[role]?.raw})`)
    }
    // The only other per-palette values are the two corner radii.
    assert.deepEqual(Object.keys(tokens).sort(), [...ROLES, 'card', 'control'].sort(), id)
    assert.match(tokens.card.raw, /^\d+px$/, id)
    assert.match(tokens.control.raw, /^\d+px$/, id)
  }
})

test('text meets 4.5:1 on every fill it is drawn on, muted text included, in light and dark', () => {
  for (const [id, { tokens }] of palettes) {
    for (const scheme of ['light', 'dark'] as const) {
      for (const [text, fill] of TEXT_PAIRS) {
        const ratio = contrast(tokens[text][scheme], tokens[fill][scheme])
        assert.ok(ratio >= 4.5, `${id} ${scheme}: ${text} on ${fill} is ${ratio.toFixed(2)}:1`)
      }
      // The selected outline and the warning fill stand out from the card they sit on or beside.
      assert.ok(contrast(tokens.primary[scheme], tokens.surface[scheme]) >= 3, `${id} ${scheme}: selected outline`)
      assert.notEqual(tokens.attention[scheme], tokens.selected[scheme], `${id} ${scheme}: warning and selected`)
      assert.notEqual(tokens.attention[scheme], tokens.error[scheme], `${id} ${scheme}: warning and error`)
    }
  }
})

test('amber is one color in every palette, and red is, except where the palette itself is red', () => {
  for (const [id, { rule }] of palettes) {
    const own = Object.keys(tokensOf(rule)).filter((name) => name in shared)
    assert.deepEqual(own, id === 'christmas' ? ['error', 'on-error'] : [], id)
  }
  assert.deepEqual(Object.keys(shared).sort(), ['attention', 'error', 'on-attention', 'on-error'])
})

test('Christmas headings and readings stay legible at the cranberry end of the gradients', () => {
  const tokens = palettes.get('christmas')?.tokens
  assert.ok(tokens)
  for (const scheme of ['light', 'dark'] as const) {
    for (const role of ['ink', 'muted', 'primary']) {
      assert.ok(contrast(tokens[role][scheme], tokens.selected[scheme]) >= 4.5, `${scheme} ${role} on selected`)
    }
  }
})

test('the palettes look different, and Noctis keeps its navy and a tighter card', () => {
  for (const scheme of ['light', 'dark'] as const) {
    for (const role of ['canvas', 'primary', 'selected']) {
      const seen = new Set([...palettes.values()].map(({ tokens }) => tokens[role][scheme]))
      assert.equal(seen.size, PALETTES.length, `${role} ${scheme}`)
    }
  }
  const noctis = palettes.get('noctis')?.tokens
  assert.ok(noctis)
  assert.equal(noctis.canvas.dark, '#101827')
  assert.equal(noctis.surface.dark, '#1c2b40')
  assert.equal(noctis.ink.dark, '#ffffff')
  assert.equal(noctis.muted.dark, '#bacbdf')
  const radius = (id: string) => Number.parseInt(palettes.get(id as 'noctis')?.tokens.card.raw ?? '', 10)
  assert.ok(radius('noctis') < radius('everyday'))
  // Everyday keeps the colors and corners it shipped with.
  const everyday = palettes.get('everyday')?.tokens
  assert.deepEqual(
    [everyday?.canvas.raw, everyday?.primary.raw, everyday?.card.raw, everyday?.control.raw],
    ['light-dark(#eff1eb, #101817)', 'light-dark(#006958, #81d9c3)', '28px', '16px'],
  )
})

test('a page with no choice applied yet paints Noctis Dark, and Auto follows the system setting', () => {
  // Noctis shares its block with the root, so the default needs no attribute and no script.
  assert.deepEqual(palettes.get('noctis')?.rule.selectors, [':root', "[data-palette='noctis']"])
  const schemes = (selector: string) => rulesFor(selector).flatMap((rule) =>
    rule.nodes.flatMap((node) => (node.type === 'decl' && node.prop === 'color-scheme' ? [node.value] : [])))
  assert.deepEqual(schemes(':root'), ['dark'])
  // The browser resolves light-dark() again when the system setting changes: no listener is involved.
  assert.deepEqual(schemes("[data-mode='auto']"), ['light dark'])
  assert.deepEqual(schemes("[data-mode='light']"), ['light'])
  assert.deepEqual(schemes("[data-mode='dark']"), ['dark'])
  // No color is decided by a media query any more: the mode attribute alone does it.
  stylesheet.walkAtRules('media', (rule) => assert.doesNotMatch(rule.params, /prefers-color-scheme/))
  // Later blocks win on the root, so Noctis has to come first.
  const order = PALETTES.map(({ id }) => palettes.get(id)?.rule.source?.start?.offset ?? -1)
  assert.deepEqual(order, [...order].sort((a, b) => a - b))
})

// The picker

test('the picker is one in-flow surface with the agreed hooks, and it adds no route, timer or request', () => {
  const app = readFileSync(join(src, 'App.svelte'), 'utf8')
  const picker = readFileSync(join(src, 'views', 'Theme.svelte'), 'utf8')
  const runtime = readFileSync(join(src, 'shell', 'runtime.ts'), 'utf8')
  const router = readFileSync(join(src, 'core', 'router.ts'), 'utf8')

  assert.match(app, /data-testid="theme-open"/)
  // The expanded button names a real target while the picker loads or fails.
  assert.match(app, /aria-controls=\{\$themeOpen \? 'theme' : undefined\}/)
  assert.match(app, /<section[^>]*id="theme"[^>]*role="status"/)
  assert.match(picker, /<section[^>]*id="theme"/)
  assert.match(app, /aria-expanded=\{\$themeOpen\}/)
  // Inside main, beside the view that stays mounted underneath.
  assert.match(app, /<main class:theming=\{\$themeOpen\}>[\s\S]*<ModuleSlot[\s\S]*<Theme [\s\S]*<\/main>/)
  // Arrange and Theme are never offered together.
  assert.match(app, /\{#if !\$arrange\.on\}\s*<button[^>]*data-testid="theme-open"/)

  assert.match(picker, /data-testid="theme-close"/)
  assert.match(picker, /data-testid="theme-\{palette\.id\}"/)
  assert.match(picker, /data-testid="mode-\{mode\.id\}"/)
  assert.equal(picker.match(/aria-pressed=\{/g)?.length, 2)
  assert.match(picker, /data-palette=\{palette\.id\}/)
  assert.match(picker, /data-mode=\{mode\.id\}/)
  for (const source of [picker, readFileSync(join(src, 'core', 'theme.ts'), 'utf8')]) {
    assert.doesNotMatch(source, /setTimeout|setInterval|requestAnimationFrame|fetch\(|addEventListener|matchMedia|WebSocket/)
  }
  // Opening the picker changes no route and no session view.
  assert.doesNotMatch(router, /theme/i)
  const opening = /export function openTheme\(\): void \{([^}]*)\}/.exec(runtime)?.[1] ?? 'missing'
  assert.doesNotMatch(opening, /missing|session|detail|route|slotOrder/)
})

// The dresses: what a palette adds beyond its colors

const DRESSED = ['glass', 'christmas']
const dressOf = (id: string) => postcss.parse(readFileSync(join(src, 'styles', `${id}.css`), 'utf8'))

test('every palette paints its colors from Home itself, and only a dress waits for the picker file', () => {
  assert.deepEqual(PALETTES.map(({ id }) => id).filter(dressed), DRESSED)
  const home = readFileSync(join(src, 'main.ts'), 'utf8')
  const picker = readFileSync(join(src, 'views', 'Theme.svelte'), 'utf8')
  for (const id of DRESSED) {
    assert.doesNotMatch(home, new RegExp(`styles/${id}\\.css`), `Home loads the ${id} dress`)
    assert.match(picker, new RegExp(`^  import '\\.\\./styles/${id}\\.css'$`, 'm'), `the picker brings the ${id} dress`)
    // paletteRules reads only what Home loads, so the colors are there. A dress holds none of them.
    dressOf(id).walkRules((rule) => {
      for (const selector of rule.selectors) assert.match(selector, new RegExp(`data-palette='${id}'`), `${id}: ${selector}`)
      rule.walkDecls(/^--/, (declaration) => assert.ok(!ROLES.includes(declaration.prop.slice(2)), `${id} sets ${declaration.prop}`))
    })
  }
  // A saved palette with a dress loads the picker file at startup, with nothing else changed.
  const app = readFileSync(join(src, 'App.svelte'), 'utf8')
  assert.match(app, /if \(!\(\$themeOpen \|\| dressed\(theme\.get\(\)\.palette\)\) \|\| Theme\) return/)
  assert.equal(app.match(/void import\('\.\/views\/Theme\.svelte'\)/g)?.length, 1)
})

test('a dress only decorates: when it arrives nothing takes room or moves, and nothing moves on its own', () => {
  const layout = /^(display|position|inset|top|right|bottom|left|width|height|min-|max-|margin|padding|gap|row-gap|column-gap|grid|flex|order|font|line-height|letter-spacing|border(-(top|right|bottom|left))?(-width|-style)?$|transform|translate|scale|rotate|zoom|overflow|box-sizing|aspect-ratio|white-space|text-)/
  for (const id of DRESSED) {
    const dress = dressOf(id)
    dress.walkRules((rule) => {
      const set = new Map<string, string>()
      rule.walkDecls((declaration) => void set.set(declaration.prop, declaration.value))
      for (const [prop, value] of set) {
        if (!layout.test(prop)) continue
        // Christmas's lights hang in the empty header spacer, which holds nothing else.
        if (prop === 'height' && rule.selector === "[data-palette='christmas'] header > span.grow") continue
        // A margin given back as padding leaves the content where it was.
        const back = (margin: string) => margin.split(/\s+/).map((part) => (part === '0' ? part : part.replace(/^-/, ''))).join(' ')
        if (prop === 'margin' && set.get('padding') === back(value) && value.split(/\s+/).every((part) => part === '0' || part.startsWith('-'))) continue
        if (prop === 'padding' && set.has('margin') && back(set.get('margin') ?? '') === value) continue
        assert.fail(`${id}: ${rule.selector} sets ${prop}: ${value}`)
      }
    })
    dress.walkDecls(/^(animation|transition|filter|backdrop-filter|-webkit-backdrop-filter)$/, (declaration) => assert.fail(`${id} sets ${declaration.prop}`))
  }
})

test('a dress loads after Home, and the warnings of Home still win where a dress would tie with them', () => {
  // Health's warning ring (checkers.css) and an amber badge (glance.css) beat a dress that loads later.
  const glass = readFileSync(join(src, 'styles', 'glass.css'), 'utf8')
  assert.match(glass, /^:where\(\[data-palette='glass'\]\) \.home \.place > \.group\[data-slot\]/m)
  assert.doesNotMatch(glass, /^\[data-palette='glass'\] \.home \.place > \.group\[data-slot\]/m)
  const christmas = readFileSync(join(src, 'styles', 'christmas.css'), 'utf8')
  assert.match(christmas, /\.home \.group:not\(\.tint, \.warn, \.fail\) \.badge:not\(\.warn\) \{/)
  // Glass's card edge and rail spacing take room, so they are in Home and the dress moves nothing.
  const app = readFileSync(join(src, 'styles', 'app.css'), 'utf8')
  assert.match(app, /\[data-palette='glass'\] \.rail \{ gap: 0\.45vw; \}/)
  assert.match(app, /\[data-palette='glass'\] \.clock \{ font-weight: 400; \}/)
  assert.match(app, /\[data-palette='glass'\] \.home \.place > \.group\[data-slot\]:not\(\[data-arr='fixed'\], :has\(\.vb\)\),[^{]*\{\n {2}border: 1px solid/)
})
