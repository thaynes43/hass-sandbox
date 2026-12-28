import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import postcss from 'postcss'
import { resetOrder, saveOrder } from '../src/core/layout-change.ts'
import { EVERYDAY_LAYOUT, layoutKey, loadOrder, type StorageLike } from '../src/core/layout.ts'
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

test('there are seven palettes and three modes, and a new browser starts on Noctis Dark', () => {
  assert.deepEqual(PALETTES.map((palette) => palette.id), ['noctis', 'ha', 'graphite', 'everyday', 'glass', 'christmas', 'princess'])
  assert.deepEqual(MODES.map((mode) => mode.id), ['auto', 'light', 'dark'])
  assert.deepEqual(DEFAULT_THEME, { palette: 'noctis', mode: 'dark' })
  assert.deepEqual(loadTheme(memoryStorage()), DEFAULT_THEME)
  for (const item of [...PALETTES, ...MODES]) assert.ok(item.label.length > 0 && item.note.length > 0, item.id)
  assert.equal(themeLabel({ palette: 'ha', mode: 'auto' }), 'Home Assistant, Auto')
  assert.equal(themeLabel({ palette: 'glass', mode: 'light' }), 'Liquid Glass, Light')
  assert.equal(themeLabel({ palette: 'christmas', mode: 'dark' }), 'Christmas, Dark')
  assert.equal(themeLabel({ palette: 'princess', mode: 'light' }), 'Princess, Light')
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

/** What every palette defines in its own block. */
const PALETTE_ROLES = [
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
]

/** What a color means. The root block gives each one a value; a palette sets the ones its own colors need. */
const MEANING_ROLES = [
  'ok', 'caution', 'critical', 'unknown',
  'attention', 'on-attention', 'error', 'on-error', 'moving',
  'warm', 'cool', 'lit', 'glow',
  'alarm', 'alarm-deep', 'on-alarm', 'alarm-edge',
  'cue-house', 'cue-plans', 'cue-kitchen', 'cue-media',
  'cal-family', 'cal-holiday', 'cal-tub',
  'sky-cloud', 'sky-sun', 'sky-rain', 't10', 't32', 't52', 't70', 't85', 't100',
  'sheen', 'rim', 'shade', 'scrim',
]

const ROLES = [...PALETTE_ROLES, ...MEANING_ROLES]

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
  ['ink', 'moving'],
  ['on-alarm', 'alarm'],
  ['on-alarm', 'alarm-deep'],
  // Words in a state's or a reading's color: a healthy check, heating and cooling, a light that is on.
  ['ok', 'surface'],
  ['warm', 'surface'],
  ['cool', 'surface'],
  ['lit', 'surface'],
]

/** Marks: a state's sign, a family's icon and the sky. Each keeps 3:1 on the card. */
const SIGNS = ['ok', 'caution', 'critical', 'unknown', 'cue-house', 'cue-plans', 'cue-kitchen', 'cue-media', 'cal-family', 'cal-holiday', 'cal-tub', 'sky-cloud', 'sky-sun', 'sky-rain']
const STATES = ['ok', 'caution', 'critical', 'unknown']
const SCALE = ['t10', 't32', 't52', 't70', 't85', 't100']
const SCHEMES = ['light', 'dark'] as const
type Scheme = (typeof SCHEMES)[number]

/** Each custom property as written, from the root block and then the palette's own. */
function declared(rule: postcss.Rule): Record<string, string> {
  const values: Record<string, string> = {}
  rule.walkDecls(/^--/, (declaration) => void (values[declaration.prop.slice(2)] = declaration.value))
  return values
}

/** The flat color a role ends up as on the page root, in one scheme: light-dark() picks, var() follows. */
function resolve(values: Record<string, string>, role: string, scheme: Scheme, seen: string[] = []): string {
  assert.ok(!seen.includes(role), `a loop through ${[...seen, role].join(' > ')}`)
  let value = values[role]?.trim() ?? ''
  const pair = /^light-dark\(\s*([^,]+?)\s*,\s*([^,]+?)\s*\)$/.exec(value)
  if (pair) value = scheme === 'light' ? pair[1] : pair[2]
  const reference = /^var\(--([\w-]+)\)$/.exec(value)
  if (reference) return resolve(values, reference[1], scheme, [...seen, role])
  assert.match(value, /^#(?:[0-9a-f]{6}|[0-9a-f]{8})$/, `${role} ${scheme}: ${values[role]}`)
  return value
}

const rgbOf = (hex: string) => [1, 3, 5].map((at) => Number.parseInt(hex.slice(at, at + 2), 16) / 255)
const linear = (channel: number) => (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
const gamma = (channel: number) => {
  const c = Math.min(1, Math.max(0, channel))
  return c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055
}
const hexOf = (rgb: number[]) => `#${rgb.map((c) => Math.round(Math.min(1, Math.max(0, c)) * 255).toString(16).padStart(2, '0')).join('')}`

function luminance(hex: string): number {
  const [r, g, b] = rgbOf(hex).map(linear)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(first: string, second: string): number {
  const [high, low] = [luminance(first), luminance(second)].sort((a, b) => b - a)
  return (high + 0.05) / (low + 0.05)
}

/** color-mix(in srgb, first share%, second), as the stylesheet writes it. */
function mix(first: string, share: number, second: string): string {
  const [a, b] = [rgbOf(first), rgbOf(second)]
  return hexOf(a.map((channel, at) => channel * share + b[at] * (1 - share)))
}

/** color-mix(in oklab, first share%, second), as the stylesheet writes it. */
function mixOklab(first: string, share: number, second: string): string {
  const oklab = (hex: string) => {
    const [r, g, b] = rgbOf(hex).map(linear)
    const [l, m, s] = [
      0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b,
      0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b,
      0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b,
    ].map(Math.cbrt)
    return [
      0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
      1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
      0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
    ]
  }
  const other = oklab(second)
  const [light, a, b] = oklab(first).map((value, at) => value * share + other[at] * (1 - share))
  const [l, m, s] = [
    light + 0.3963377774 * a + 0.2158037573 * b,
    light - 0.1055613458 * a - 0.0638541728 * b,
    light - 0.0894841775 * a - 1.291485548 * b,
  ].map((value) => value ** 3)
  return hexOf([
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ].map(gamma))
}

/** CIELAB, D65. */
function lab(hex: string): [number, number, number] {
  const [r, g, b] = rgbOf(hex).map(linear)
  const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116)
  const [x, y, z] = [
    f((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047),
    f(0.2126 * r + 0.7152 * g + 0.0722 * b),
    f((0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883),
  ]
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)]
}

const difference = (first: string, second: string) => Math.hypot(...lab(first).map((value, at) => value - lab(second)[at]))
const chroma = (hex: string) => Math.hypot(lab(hex)[1], lab(hex)[2])

/** How a color looks without red or without green cones (Machado, Oliveira and Fernandes 2009, full severity). */
const VISION = {
  normal: null,
  protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
} as const

function seenWith(vision: keyof typeof VISION, hex: string): string {
  const matrix = VISION[vision]
  if (!matrix) return hex
  const rgb = rgbOf(hex).map(linear)
  return hexOf(matrix.map((row) => gamma(row[0] * rgb[0] + row[1] * rgb[1] + row[2] * rgb[2])))
}

const root = rulesFor(':root').find((rule) => rule.selector === ':root')
assert.ok(root)
const rootValues = declared(root)

// The dresses: what a palette adds beyond its colors. One may also hold a block of the small colors that need
// not be right in the first frame; the first frame, before it arrives, has to hold with the root's.
const DRESSED = ['glass', 'christmas', 'princess']
const dressOf = (id: string) => postcss.parse(readFileSync(join(src, 'styles', `${id}.css`), 'utf8'))
/** A dress rule drawn in the page's own mode, so Auto follows the system: each color it sets with light-dark(), in
 * each scheme, a role of the palette read as the page has it. */
function dressRule(id: string, selector: string): Record<string, Record<Scheme, string>> {
  const rules = dressOf(id).nodes.flatMap((node) => (node.type === 'rule' && node.selector === selector ? [node] : []))
  assert.equal(rules.length, 1, `${id}: one rule for ${selector}`)
  const palette = palettes.get(id as (typeof PALETTES)[number]['id'])
  assert.ok(palette)
  const set: Record<string, Record<Scheme, string>> = {}
  const read = (value: string, scheme: Scheme) => {
    const role = /^var\(--([\w-]+)\)$/.exec(value)?.[1]
    return role ? palette.color(role, scheme) : value.length === 4 ? `#${[...value.slice(1)].map((digit) => digit + digit).join('')}` : value
  }
  rules[0].walkDecls((declaration) => {
    assert.notEqual(declaration.prop, 'color-scheme', `${id}: ${selector} keeps the page's mode`)
    const pair = /^light-dark\((#[0-9a-f]+|var\(--[\w-]+\)), (#[0-9a-f]+)\)$/.exec(declaration.value)
    if (pair) set[declaration.prop] = { light: read(pair[1], 'light'), dark: read(pair[2], 'dark') }
  })
  return set
}
const LATE = ['cue-house', 'cue-plans', 'cue-kitchen', 'cue-media', 'cal-family', 'cal-holiday', 'cal-tub',
  'sky-cloud', 'sky-sun', 'sky-rain', 't10', 't32', 't52', 't70', 't85', 't100', 'rim', 'shade', 'scrim']
function lateBlock(id: string): postcss.Rule | undefined {
  if (!DRESSED.includes(id)) return undefined
  const blocks = dressOf(id).nodes.flatMap((node) => (node.type === 'rule' && node.selector === `[data-palette='${id}']` ? [node] : []))
  assert.ok(blocks.length <= 1, `${id}: one block of small colors`)
  return blocks[0]
}

// Colored cards: a palette that turns them on gives the three accent places these roles of its own.
const ISLAND = ['surface', 'high', 'line', 'muted', 'primary', 'selected', 'critical', 'unknown']
const ISLAND_NAMES = ['islands', 'island-scheme', ...ISLAND.map((role) => `island-${role}`)]

const palettes = new Map([...paletteRules].map(([id, rule]) => {
  const own = declared(rule)
  const block = lateBlock(id)
  const late = block ? declared(block) : {}
  const first = { ...rootValues, ...own }
  const values = { ...first, ...late }
  const color = (role: string, scheme: Scheme) => resolve(values, role, scheme)
  const before = (role: string, scheme: Scheme) => resolve(first, role, scheme)
  return [id, { rule, own, late, first, values, color, before }]
}))

test('every palette defines its own colors once, and sets a meaning only where it needs its own', () => {
  for (const [id, { own, late }] of palettes) {
    for (const name of Object.keys(late)) {
      assert.ok(LATE.includes(name), `${id}'s dress sets --${name}, which has to be right in the first frame`)
      assert.ok(!(name in own), `${id} sets --${name} twice`)
    }
    for (const role of PALETTE_ROLES) {
      assert.match(own[role] ?? '', /^light-dark\(#[0-9a-f]{6}, #[0-9a-f]{6}\)$/, `${id} ${role}`)
    }
    for (const name of Object.keys(own)) assert.ok([...ROLES, ...ISLAND_NAMES, 'faults', 'heads', 'card', 'control'].includes(name), `${id} sets --${name}, which no role names`)
    if ('faults' in own) assert.equal(own.faults, 'solid', id)
    if ('heads' in own) assert.equal(own.heads, 'band', id)
    assert.match(own.card ?? '', /^\d+px$/, id)
    assert.match(own.control ?? '', /^\d+px$/, id)
  }
  // The root block holds every meaning and none of a palette's own colors.
  for (const role of MEANING_ROLES) assert.ok(role in rootValues, `the root block lacks --${role}`)
  for (const role of PALETTE_ROLES) assert.ok(!(role in rootValues) || paletteRules.get('noctis') === root, role)
})

test('every role is a flat color in every palette and mode, and the states and the page are opaque', () => {
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      for (const role of ROLES) {
        const value = color(role, scheme)
        if (!['sheen', 'rim', 'shade', 'scrim'].includes(role)) assert.equal(value.length, 7, `${id} ${scheme} ${role} is see-through`)
      }
    }
  }
})

test('text meets 4.5:1 on every fill it is drawn on, muted text included, in light and dark', () => {
  for (const [id, { color, own }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      for (const [text, fill] of TEXT_PAIRS) {
        const ratio = contrast(c(text), c(fill))
        assert.ok(ratio >= 4.5, `${id} ${scheme}: ${text} on ${fill} is ${ratio.toFixed(2)}:1`)
      }
      if (own.faults === 'solid') {
        // A faulted device or door is filled whole and all its words are on-error; a note on an ordinary
        // tile is the error color in light and on-error in dark (DeviceTile).
        assert.ok(contrast(c('on-error'), c('error')) >= 4.5, `${id} ${scheme}: on-error on a faulted tile`)
        const note = scheme === 'light' ? c('error') : c('on-error')
        assert.ok(contrast(note, c('surface')) >= 4.5, `${id} ${scheme}: a device's note on its tile`)
      } else {
        // A device or door in fault mixes its fill into the card (DeviceTile 48%, AccessDetail 50%), and its
        // words stay readable.
        for (const share of [0.48, 0.5]) {
          assert.ok(contrast(c('on-error'), mix(c('error'), share, c('surface'))) >= 4.5, `${id} ${scheme}: on-error on a faulted tile`)
        }
      }
      // The selected outline and the warning fill stand out from the card they sit on or beside.
      assert.ok(contrast(c('primary'), c('surface')) >= 3, `${id} ${scheme}: selected outline`)
      assert.notEqual(c('attention'), c('selected'), `${id} ${scheme}: warning and selected`)
      assert.notEqual(c('attention'), c('error'), `${id} ${scheme}: warning and error`)
    }
  }
})

test('every sign keeps 3:1 on its card, and the mark drawn inside a state keeps 3:1 on it', () => {
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      for (const sign of SIGNS) {
        const ratio = contrast(c(sign), c('surface'))
        assert.ok(ratio >= 3, `${id} ${scheme}: ${sign} on surface is ${ratio.toFixed(2)}:1`)
      }
      // Health draws its tick, "!", "–", "×" and "?" in the card's color on the state's (checkers.css).
      for (const state of STATES) {
        const ratio = contrast(c('surface'), c(state))
        assert.ok(ratio >= 3, `${id} ${scheme}: the mark on ${state} is ${ratio.toFixed(2)}:1`)
      }
    }
  }
})

test('before a dress arrives, every word and sign of the first frame holds with the small colors of the root', () => {
  for (const [id, { late, before }] of palettes) {
    if (!Object.keys(late).length) continue
    for (const scheme of SCHEMES) {
      const c = (role: string) => before(role, scheme)
      for (const [text, fill] of TEXT_PAIRS) assert.ok(contrast(c(text), c(fill)) >= 4.5, `${id} ${scheme} before its dress: ${text} on ${fill}`)
      for (const sign of SIGNS) assert.ok(contrast(c(sign), c('surface')) >= 3, `${id} ${scheme} before its dress: ${sign}`)
    }
  }
})

test('an untinted key has a visible shape on a card and on a sheet in every palette', () => {
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      // Sheets are the canvas mixed into the surface (kitchen.css).
      const sheet = mix(c('canvas'), 0.6, c('surface'))
      assert.ok(contrast(c('high'), c('surface')) >= 1.4, `${id} ${scheme}: a key on a card is ${contrast(c('high'), c('surface')).toFixed(2)}:1`)
      assert.ok(contrast(c('high'), sheet) >= 1.25, `${id} ${scheme}: a key on a sheet is ${contrast(c('high'), sheet).toFixed(2)}:1`)
    }
  }
})

test('the key of an open door or an unlocked lock keeps its shape on the amber card and on a plain one', () => {
  const controls = readFileSync(join(src, 'views', 'EntryControls.svelte'), 'utf8')
  assert.match(controls, /button\.current \{ background: light-dark\(color-mix\(in srgb, var\(--attention\) 88%, var\(--on-attention\)\), var\(--attention\)\); color: var\(--ink\); box-shadow: inset 0 0 0 2px var\(--primary\); \}/)
  // A closed door and a locked lock share the theme's ok color; no fixed blue marks a state.
  assert.match(controls, /button\.current:is\(\[data-op='close_door'\], \[data-op='lock'\]\) \{ background: color-mix\(in srgb, var\(--ok\) 24%, var\(--surface\)\); \}/)
  assert.doesNotMatch(controls, /\.current[^{]*\{[^}]*--moving/)
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      const key = scheme === 'light' ? mix(c('attention'), 0.88, c('on-attention')) : c('attention')
      // AccessDetail mixes its amber card from the same color at 42%.
      for (const [card, fill] of [['the amber card', mix(c('attention'), 0.42, c('surface'))], ['a plain card', c('surface')]]) {
        const ratio = contrast(key, fill)
        assert.ok(ratio >= 1.38, `${id} ${scheme}: the key on ${card} is ${ratio.toFixed(2)}:1`)
      }
      assert.ok(contrast(c('ink'), key) >= 4.5, `${id} ${scheme}: words on the key`)
    }
  }
})

test('by night the leaf of a door or shade is drawn in the theme, and stands on the sheet inside its edge', () => {
  const detail = readFileSync(join(src, 'views', 'DeviceDetail.svelte'), 'utf8')
  const drawing = /\n {2}\.window \{([^}]*)\}/.exec(detail)?.[1] ?? ''
  assert.match(drawing, /light-dark\(#f4f1ea, color-mix\(in srgb, var\(--muted\) 30%, var\(--surface\)\)\)/)
  assert.match(drawing, /light-dark\(#d8d3c7, color-mix\(in srgb, var\(--muted\) 18%, var\(--surface\)\)\)/)
  // By night the sky is a deep blue, a little lighter at the horizon, the same in every palette; with the day slats it is
  // the only fixed color left.
  assert.deepEqual(drawing.match(/#[0-9a-f]{6}\b/g), ['#b9dcf7', '#0b1a30', '#e6f3fb', '#1a3352', '#f4f1ea', '#d8d3c7'])
  const [zenith, horizon] = ['#0b1a30', '#1a3352']
  assert.ok(contrast(horizon, '#000000') > contrast(zenith, '#000000'), 'the horizon is the lighter end')
  // The leaf's lower edge, where it meets the sky, carries the edge color by night only.
  assert.match(detail, /\.window :global\(\.slide > i\) \{ box-shadow: inset 0 -2px 0 light-dark\(transparent, color-mix\(in srgb, var\(--muted\) 70%, var\(--surface\)\)\); \}/)
  for (const [id, { color }] of palettes) {
    const c = (role: string) => color(role, 'dark')
    const leaf = mix(c('muted'), 0.3, c('surface'))
    const sheet = mix(c('canvas'), 0.6, c('surface'))
    const edge = mix(c('muted'), 0.7, c('surface'))
    assert.ok(contrast(leaf, sheet) >= 1.9, `${id}: the leaf is ${contrast(leaf, sheet).toFixed(2)}:1 on the sheet`)
    assert.ok(contrast(edge, leaf) >= 2.3, `${id}: the edge is ${contrast(edge, leaf).toFixed(2)}:1 on the leaf`)
    assert.ok(contrast(leaf, mix(c('muted'), 0.18, c('surface'))) >= 1.25, `${id}: the slats run together`)
    // The night sky is calmer than the leaf, and the leaf's lower edge stands on all of it.
    assert.ok(contrast(leaf, '#000000') >= contrast(horizon, '#000000'), `${id}: the night sky is lighter than the leaf`)
    for (const sky of [zenith, horizon]) assert.ok(contrast(edge, sky) >= 3, `${id}: the leaf's lower edge is ${contrast(edge, sky).toFixed(2)}:1 on the sky`)
  }
})

test('the drawing of a door or shade has an edge that holds on the sheet in every palette', () => {
  const detail = readFileSync(join(src, 'views', 'DeviceDetail.svelte'), 'utf8')
  // Inside the drawing, as the sheet's scroll clips an outer shadow, and never in the way of a finger.
  assert.match(detail, /\.window :global\(\.slide\)::after \{ content: ''; position: absolute; inset: 0; border-radius: inherit; box-shadow: inset 0 0 0 2px color-mix\(in srgb, var\(--muted\) 70%, var\(--surface\)\); pointer-events: none; \}/)
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      const edge = mix(c('muted'), 0.7, c('surface'))
      const sheet = mix(c('canvas'), 0.6, c('surface'))
      assert.ok(contrast(edge, sheet) >= 3, `${id} ${scheme}: the edge is ${contrast(edge, sheet).toFixed(2)}:1 on the sheet`)
      // The slats are near white in light, so there the edge holds against them too.
      if (scheme === 'light') assert.ok(contrast(edge, '#f4f1ea') >= 3, `${id}: the edge is ${contrast(edge, '#f4f1ea').toFixed(2)}:1 on the slats`)
    }
  }
})

test('every mark of the chosen one is ringed in the primary as well as tinted, and the ring holds in every palette', () => {
  const ring = 'box-shadow: inset 0 0 0 2px var(--primary);'
  const read = (file: string) => readFileSync(join(src, file), 'utf8')
  // The tint alone is within 1.35:1 of the plain key beside it, so each place that tints the chosen one rings it too.
  const marks: [string, RegExp][] = [
    ['styles/app.css', /\.chip\.tint\[aria-pressed='true'\] \{\n {2}([^}]*)\}/],
    ['views/DeviceDetail.svelte', /\.pair \.key\.here \{([^}]*)\}/],
    ['views/BoardDetail.svelte', /\.board :global\(\[aria-checked='true'\]\) \{([^}]*)\}/],
    ['views/LunchDetail.svelte', /\.lunch-date\[aria-pressed='true'\] \{([^}]*)\}/],
    ['views/MusicControls.svelte', /\.speaker\[aria-pressed='true'\] \{([^}]*)\}/],
    ['views/PhotoSettings.svelte', /\.photo-settings :global\(\[aria-pressed='true'\]\) \{([^}]*)\}/],
    ['views/CalendarBrowser.svelte', /\.week > \[aria-current\] \{([^}]*)\}/],
    ['views/EntryControls.svelte', /button\.current \{([^}]*)\}/],
  ]
  for (const [file, rule] of marks) {
    const body = rule.exec(read(file))?.[1] ?? ''
    assert.ok(body.includes(ring), `${file}: the chosen one is not ringed`)
  }
  // Nothing that is only open is ringed: the Vestaboard queue's fold heading starts open, and nothing is chosen there.
  const board = read('views/BoardDetail.svelte')
  for (const rule of board.matchAll(/([^{}]*)\{([^}]*)\}/g)) {
    if (rule[1].includes("aria-expanded='true'")) assert.ok(!rule[2].includes(ring), `BoardDetail rings an open fold: ${rule[1].trim()}`)
  }
  // A thermostat's modes are rows of KeyRows chips, so the chosen mode takes the ring of every chosen chip.
  assert.match(read('views/KeyRows.svelte'), /class="chip" class:tint=\{on\}[^>]*aria-pressed=\{on\}/)
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      for (const [name, fill] of [['its tint', c('selected')], ['a plain key', c('high')]]) {
        const ratio = contrast(c('primary'), fill)
        assert.ok(ratio >= 3, `${id} ${scheme}: the ring on ${name} is ${ratio.toFixed(2)}:1`)
      }
      // The current key of a door or lock: open on amber, closed or locked on the ok tint.
      const open = scheme === 'light' ? mix(c('attention'), 0.88, c('on-attention')) : c('attention')
      for (const [name, fill] of [['an open door', open], ['a closed door', mix(c('ok'), 0.24, c('surface'))]]) {
        assert.ok(contrast(c('primary'), fill) >= 2.7, `${id} ${scheme}: the ring on ${name}'s key is ${contrast(c('primary'), fill).toFixed(2)}:1`)
      }
    }
  }
})

test("a slider's grip on the theme's own color, such as a speaker's volume, is seen in every palette", () => {
  const slider = readFileSync(join(src, 'views', 'Slider.svelte'), 'utf8')
  assert.match(slider, /> i::after \{[^}]*background: var\(--grip, color-mix\(in srgb, var\(--on-primary\) 85%, transparent\)\);/)
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      const ratio = contrast(mix(c('on-primary'), 0.85, c('primary')), c('primary'))
      assert.ok(ratio >= 3, `${id} ${scheme}: the grip is ${ratio.toFixed(2)}:1 on its fill`)
    }
  }
})

test("a thermostat's track is warm while it heats, cool while it cools and quiet while it waits, and shows its handle and the temperature now", () => {
  // Its track is no fill in the theme's own color, so its handle is not the grip above: it is white in a dark ring of its own.
  const slider = readFileSync(join(src, 'views', 'Slider.svelte'), 'utf8')
  assert.match(slider, /\.mark > i \{[^}]*background: #fff; box-shadow: 0 0 0 3px #0006; \}/)
  const keys = readFileSync(join(src, 'views', 'ThermostatKeys.svelte'), 'utf8')
  assert.match(keys, /--track: linear-gradient\([^;]*var\(--ink\)[^;]*, var\(--toned, color-mix\(in oklab, var\(--tone\) 38%, var\(--high\)\)\);/)
  // What it does, not the mode it is in: a heater that waits is quiet.
  assert.match(keys, /class="target \{end !== 'high' && doing === 'heating' \? 'warm' : end !== 'low' && doing === 'cooling' \? 'cool' : 'idle'\}"/)
  assert.match(keys, /\.idle \{ --tone: var\(--high\); \}/)
  // Coral into Christmas's fir is khaki, so Christmas gives the warm track its own color in each mode.
  const own = /\[data-palette='christmas'\] main:not\(\.lapsed\) \.target\.warm \{ --toned: light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\); \}/.exec(readFileSync(join(src, 'styles', 'christmas.css'), 'utf8'))
  assert.ok(own, 'Christmas has a warm track of its own')
  assert.equal(mixOklab('#ffffff', 0.5, '#000000'), '#636363', 'as a browser mixes it')
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const tracks = Object.fromEntries((['warm', 'cool', 'high'] as const).map((tone) => [tone,
        id === 'christmas' && tone === 'warm' ? own[scheme === 'light' ? 1 : 2] : mixOklab(color(tone, scheme), 0.38, color('high', scheme))]))
      for (const [tone, track] of Object.entries(tracks)) {
        for (const [part, ratio] of [
          ['handle in its ring', contrast('#ffffff', mix('#000000', 0.4, track))], ['temperature now', contrast(color('ink', scheme), track)],
        ] as const) assert.ok(ratio >= 3, `${id} ${scheme}: the ${part} on the ${tone} track is ${ratio.toFixed(2)}:1`)
      }
      if (id !== 'christmas') continue
      // Heating, cooling and waiting are three colors apart, and the warm one is no brown: a clear red-orange.
      for (const [one, other] of [['warm', 'cool'], ['warm', 'high'], ['cool', 'high']]) {
        assert.ok(difference(tracks[one], tracks[other]) >= 20, `${scheme}: the ${one} and ${other} tracks are ${difference(tracks[one], tracks[other]).toFixed(1)} apart`)
      }
      const [, a, b] = lab(tracks.warm)
      assert.ok(a > 15 && Math.hypot(a, b) > 25 && a > b * 0.8, `${scheme}: the warm track is no khaki, tan or brown`)
    }
  }
})

test('the four states stay apart in every palette and mode, also without red or green cones', () => {
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      for (const vision of Object.keys(VISION) as (keyof typeof VISION)[]) {
        for (const [at, first] of STATES.entries()) {
          for (const second of STATES.slice(at + 1)) {
            const apart = difference(seenWith(vision, color(first, scheme)), seenWith(vision, color(second, scheme)))
            assert.ok(apart >= 15, `${id} ${scheme} ${vision}: ${first} and ${second} differ by ${apart.toFixed(1)}`)
          }
        }
      }
    }
  }
})

test('a fault and a ringing timer are the strongest colors on the page, and a fault is never decoration', () => {
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      const page = ['canvas', 'surface', 'high', 'selected', 'line']
      for (const loud of ['critical', 'alarm']) {
        for (const fill of page) assert.ok(chroma(c(loud)) > chroma(c(fill)), `${id} ${scheme}: ${fill} is as strong as ${loud}`)
        for (const fill of [...page, 'primary']) {
          assert.ok(difference(c(loud), c(fill)) >= 25, `${id} ${scheme}: ${loud} is near ${fill} (${difference(c(loud), c(fill)).toFixed(1)})`)
        }
      }
      for (const cue of ['cue-plans', 'cue-media']) {
        assert.ok(difference(c('critical'), c(cue)) >= 15, `${id} ${scheme}: critical is near ${cue}`)
      }
      assert.ok(difference(c('alarm'), c('caution')) >= 10, `${id} ${scheme}: a ringing timer looks like a warning`)
    }
  }
})

test('the temperature scale reads cold to warm in every palette, and no step looks like a state', () => {
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const step = SCALE.map((role) => color(role, scheme))
      const [, , b10] = lab(step[0])
      const [, , b32] = lab(step[1])
      const [, , b70] = lab(step[3])
      const [, a85] = lab(step[4])
      const [, a100] = lab(step[5])
      assert.ok(b10 < -5 && b32 < -5, `${id} ${scheme}: the cold end is not blue`)
      assert.ok(b70 > 35, `${id} ${scheme}: 70 °F is not golden`)
      assert.ok(a85 > 20 && a100 > 30 && a100 > a85, `${id} ${scheme}: the warm end does not redden`)
      for (const [at, value] of step.entries()) {
        if (at) assert.ok(difference(value, step[at - 1]) >= 12, `${id} ${scheme}: ${SCALE[at - 1]} and ${SCALE[at]} look alike`)
        for (const state of ['ok', 'critical']) {
          assert.ok(difference(value, color(state, scheme)) >= 10, `${id} ${scheme}: ${SCALE[at]} looks like ${state}`)
        }
      }
    }
  }
})

test('Christmas sets its own states in its first-frame block, and its fault is never the cranberry of the dress', () => {
  const christmas = palettes.get('christmas')
  assert.ok(christmas)
  for (const role of ['ok', 'caution', 'critical', 'unknown', 'error', 'on-error', 'alarm', 'on-alarm', 'alarm-edge']) {
    assert.ok(role in christmas.own, `Christmas inherits --${role}`)
  }
  for (const scheme of SCHEMES) {
    const c = (role: string) => christmas.color(role, scheme)
    // Headings and readings stay legible on the selected fill, sage in light and cranberry in dark.
    for (const role of ['ink', 'muted', 'primary']) {
      assert.ok(contrast(c(role), c('selected')) >= 4.5, `${scheme} ${role} on selected`)
    }
    // The fault is vermilion, apart from the cranberry, in hue and in lightness.
    for (const deco of ['primary', 'selected', 'cue-plans']) {
      assert.ok(difference(c('critical'), c(deco)) >= 25, `${scheme}: critical is near ${deco}`)
    }
    assert.ok(difference(c('error'), c('selected')) >= 12, `${scheme}: a fault's fill is near the selected fill`)
    // A fault's fill is a strong vermilion with light words, apart from the cranberry of the heads and cards.
    for (const deco of ['primary', 'island-surface']) {
      assert.ok(difference(c('error'), c(deco)) >= 20, `${scheme}: a fault's fill is near ${deco}`)
    }
    assert.ok(contrast(c('on-error'), '#000000') > contrast(c('on-error'), '#ffffff'), `${scheme}: a fault's words are dark`)
    // The ok tick is a Christmas green, a green the card already has: pine in light, a soft pine in dark.
    const [, a, b] = lab(c('ok'))
    assert.ok(a < -15 && b > 0, `${scheme}: ok is not a pine green`)
  }
})

// Colored cards. Every role used on one is resolved against that card, in its color-scheme, and holds there.

const islandRules: postcss.Rule[] = []
stylesheet.walkAtRules('container', (rule) => {
  if (rule.params === 'style(--islands: on)') rule.walkRules((inner) => void islandRules.push(inner))
})

function islandColor(values: Record<string, string>, scheme: Scheme) {
  return (role: string) => resolve(values, ISLAND.includes(role) ? `island-${role}` : role, scheme)
}

const ACCENT = ".home .place:is([data-place='0'], [data-keep='lunch'], [data-place='11']) > .group:not(.warn)"

test('the three accent places touch nowhere on the Home grid, beside, above or at a corner, at every height', () => {
  const kitchen = readFileSync(join(src, 'styles', 'kitchen.css'), 'utf8')
  const places = [...ACCENT.matchAll(/\[data-(place|keep)='([^']+)'\]/g)].map(([attr]) => attr)
  assert.equal(places.length, 3)
  // Each place's area, and the rows a shorter display gives it (kitchen.css, max-height: 980px).
  const short = kitchen.slice(kitchen.indexOf('@media (max-height: 980px)'))
  const area = (attr: string) => {
    const at = new RegExp(`\\.home \\.place${attr.replace(/[[\]]/g, '\\$&')} \\{ grid-area: (\\d+) / (\\d+) / span (\\d+) / span (\\d+); \\}`).exec(kitchen)
    assert.ok(at, `${attr} has no grid area`)
    const [row, column, rows, columns] = at.slice(1).map(Number)
    const moved = new RegExp(`${attr.replace(/[[\]]/g, '\\$&')}[^{]*\\{ grid-row: (\\d+) / span (\\d+); \\}`).exec(short.slice(0, short.indexOf('\n}')))
    const tall = { row, rows, column, columns }
    return [tall, moved ? { ...tall, row: Number(moved[1]), rows: Number(moved[2]) } : tall]
  }
  const touch = (a: { row: number; rows: number; column: number; columns: number }, b: typeof a) =>
    a.row <= b.row + b.rows && b.row <= a.row + a.rows && a.column <= b.column + b.columns && b.column <= a.column + a.columns
  for (const height of [0, 1]) {
    const boxes = places.map((attr) => area(attr)[height])
    for (const [index, box] of boxes.entries()) {
      for (const [other, next] of boxes.slice(index + 1).entries()) {
        assert.ok(!touch(box, next), `${places[index]} and ${places[index + 1 + other]} touch`)
      }
    }
  }
  // The dresses put their snow and velvet on the same places.
  for (const id of ['christmas', 'princess']) {
    assert.ok(readFileSync(join(src, 'styles', `${id}.css`), 'utf8').includes(`[data-palette='${id}'] ${ACCENT} {`), id)
    assert.doesNotMatch(readFileSync(join(src, 'styles', `${id}.css`), 'utf8'), /home\.(weather|health)/, id)
  }
})

test('colored cards are one rule for every palette, and a palette only fills in their colors', () => {
  assert.equal(islandRules.length, 1)
  const [rule] = islandRules
  // The accent belongs to the place, as the fit does, never to a card (Tom, 24 Dec): whichever card is arranged there.
  assert.equal(rule.selector, ACCENT)
  const set: Record<string, string> = {}
  rule.walkDecls((declaration) => void (set[declaration.prop] = declaration.value))
  assert.deepEqual(set, {
    'color-scheme': 'var(--island-scheme)',
    ...Object.fromEntries(ISLAND.map((role) => [`--${role}`, `var(--island-${role})`])),
    // Text inherits its color, so the card sets its own ink or every word in it keeps the page's.
    color: 'var(--ink)',
  })
  // Nothing else reads the island colors, in Home or in a dress.
  const sheets = [stylesheet, ...DRESSED.map(dressOf)]
  for (const sheet of sheets) {
    sheet.walkDecls((declaration) => {
      if (declaration.parent !== rule) assert.doesNotMatch(declaration.value, /var\(--island/, `${declaration.prop}: ${declaration.value}`)
    })
  }
  for (const [id, { own }] of palettes) {
    const named = ISLAND_NAMES.filter((name) => name in own)
    assert.ok(named.length === 0 || named.length === ISLAND_NAMES.length, `${id} sets only ${named.join(', ')}`)
    if (named.length) {
      assert.equal(own.islands, 'on', id)
      assert.match(own['island-scheme'] ?? '', /^(light|dark)$/, id)
    }
  }
  assert.equal(palettes.get('christmas')?.own.islands, 'on')
})

test('on a colored card every word, sign and key holds against that card, and the states stay apart', () => {
  for (const [id, { own, first, values }] of palettes) {
    if (own.islands !== 'on') continue
    const scheme = own['island-scheme'] as Scheme
    for (const [frame, set] of [['first frame', first], ['dressed', values]] as const) {
      const c = islandColor(set, scheme)
      const at = `${id} ${frame}, on its colored cards`
      for (const role of ISLAND) assert.equal(c(role).length, 7, `${at}: ${role} is see-through`)
      // The page itself is never drawn inside a card.
      for (const [text, fill] of TEXT_PAIRS.filter(([, fill]) => fill !== 'canvas')) {
        assert.ok(contrast(c(text), c(fill)) >= 4.5, `${at}: ${text} on ${fill} is ${contrast(c(text), c(fill)).toFixed(2)}:1`)
      }
      for (const sign of SIGNS) assert.ok(contrast(c(sign), c('surface')) >= 3, `${at}: ${sign} is ${contrast(c(sign), c('surface')).toFixed(2)}:1`)
      for (const state of STATES) assert.ok(contrast(c('surface'), c(state)) >= 3, `${at}: the mark on ${state}`)
      assert.ok(contrast(c('primary'), c('surface')) >= 3, `${at}: selected outline`)
      assert.ok(contrast(c('high'), c('surface')) >= 1.4, `${at}: a key is ${contrast(c('high'), c('surface')).toFixed(2)}:1`)
      for (const vision of Object.keys(VISION) as (keyof typeof VISION)[]) {
        for (const [index, firstState] of STATES.entries()) {
          for (const second of STATES.slice(index + 1)) {
            const apart = difference(seenWith(vision, c(firstState)), seenWith(vision, c(second)))
            assert.ok(apart >= 15, `${at} ${vision}: ${firstState} and ${second} differ by ${apart.toFixed(1)}`)
          }
        }
      }
      // On a colored card the fault is not the strongest hue but the strongest contrast: the first thing seen.
      for (const state of ['ok', 'caution', 'unknown']) {
        assert.ok(contrast(c('critical'), c('surface')) > contrast(c(state), c('surface')), `${at}: ${state} is as loud as critical`)
      }
    }
  }
})

test('a dress that puts a surface in its own color-scheme keeps its words and icons readable on it', () => {
  let surfaces = 0
  for (const id of DRESSED) {
    const palette = palettes.get(id as (typeof PALETTES)[number]['id'])
    assert.ok(palette)
    dressOf(id).walkRules((rule) => {
      const set: Record<string, string> = {}
      rule.walkDecls((declaration) => void (set[declaration.prop] = declaration.value))
      if (!set['color-scheme']) return
      surfaces += 1
      const scheme = set['color-scheme'] as Scheme
      assert.ok(SCHEMES.includes(scheme), `${id}: ${rule.selector}`)
      const fill = set.background ?? set['background-color'] ?? ''
      assert.match(fill, /^#[0-9a-f]{6}$/, `${id}: ${rule.selector} is one flat color`)
      assert.equal(set.color, 'var(--ink)', `${id}: ${rule.selector} sets its own ink`)
      for (const role of ['ink', 'muted', 'primary']) {
        const ratio = contrast(palette.color(role, scheme), fill)
        assert.ok(ratio >= 4.5, `${id}: ${role} on ${rule.selector} is ${ratio.toFixed(2)}:1`)
      }
    })
  }
  // The gold warning plates are. The dock and the heads follow the page's own mode (the test after the next).
  assert.ok(surfaces >= 1)
})

test('solid faults are one rule in each faulted tile, and every word on such a tile is on-error', () => {
  for (const [file, tile] of [['DeviceTile.svelte', '.fault'], ['AccessDetail.svelte', '.access-card.fail']]) {
    const source = readFileSync(join(src, 'views', file), 'utf8')
    const block = source.match(/@container style\(--faults: solid\) \{\n([\s\S]*?)\n {2}\}/)?.[1] ?? ''
    assert.ok(block.includes(`${tile} { background: var(--error); `), `${file}: a solid fault fills the tile`)
    assert.match(block, /color: var\(--on-error\)/, file)
    assert.doesNotMatch(block, /var\(--(ink|muted)\)/, file)
  }
  assert.equal(palettes.get('christmas')?.own.faults, 'solid')
  // A failed card on Home writes every word in on-error in every theme, also on an accent place, whose rule it
  // follows and matches. A jammed lock's names were 3.5 to 4.1:1 in ha and noctis by night without it.
  const glance = readFileSync(join(src, 'styles', 'glance.css'), 'utf8')
  // A tag on it ("Picked") writes on-primary on primary, so the two swap: error on on-error, which the loop below holds.
  // Picked on a jammed lock was white on cream in Christmas and Princess by day (1.09:1).
  const failed = glance.indexOf("\n.home .place > .group.fail[data-slot] { --muted: var(--on-error); --primary: var(--on-error); --on-primary: var(--error); color: var(--on-error); }\n")
  assert.ok(failed > glance.indexOf('@container style(--islands: on)'), 'after the accent places')
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) assert.ok(contrast(color('on-error', scheme), color('error', scheme)) >= 4.5, `${id} ${scheme}`)
  }
})

test('a warning in Christmas and Princess is a gold plate with dark words by night too, the Schedule\'s clock as well', () => {
  for (const id of ['christmas', 'princess']) {
    const rule = dressOf(id).nodes.find((node): node is postcss.Rule => node.type === 'rule' && node.selector.startsWith(`[data-palette='${id}'] :where(.warn, .rotation-note,`))
    assert.ok(rule, id)
    assert.ok(rule.nodes.some((node) => node.type === 'decl' && node.prop === 'color-scheme' && node.value === 'light'), id)
    assert.ok(rule.selector.endsWith(':not(:where(.lapsed :not(.banner), .gone, .gone *))'), `${id}: an old reading warns of nothing`)
  }
})

test('a light level a dress paints is one flat color in each mode, and the words on it keep 4.5:1', () => {
  let levels = 0
  for (const id of DRESSED) {
    const palette = palettes.get(id as (typeof PALETTES)[number]['id'])
    assert.ok(palette)
    dressOf(id).walkRules((rule) => {
      if (!/\.level > span$/.test(rule.selector)) return
      levels += 1
      const set: Record<string, string> = {}
      rule.walkDecls((declaration) => void (set[declaration.prop] = declaration.value))
      assert.equal(set.opacity, '1', `${id}: ${rule.selector}`)
      const [, light, dark] = /^light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)$/.exec(set.background ?? '') ?? []
      assert.ok(light && dark, `${id}: ${rule.selector} is one flat color in each mode`)
      for (const [scheme, fill] of [['light', light], ['dark', dark]] as const) {
        // A light's value is in its lit color, any other device's in primary (DeviceTile).
        for (const role of ['ink', /\.warm \.level/.test(rule.selector) ? 'lit' : 'primary']) {
          const ratio = contrast(palette.color(role, scheme), fill)
          assert.ok(ratio >= 4.5, `${id} ${scheme}: ${role} on ${rule.selector} is ${ratio.toFixed(2)}:1`)
        }
      }
    })
  }
  assert.ok(levels >= 2)
})

test('a palette with banded heads has its dress draw both, a room head and a sheet head', () => {
  for (const [id, { own }] of palettes) {
    if (own.heads !== 'band') continue
    assert.ok(DRESSED.includes(id), id)
    const drawn: string[] = []
    dressOf(id).walkRules((rule) => {
      rule.walkDecls('background', () => void drawn.push(rule.selector))
    })
    assert.ok(drawn.some((selector) => /\.roomhead$/.test(selector)), `${id} draws no room head`)
    assert.ok(drawn.some((selector) => /> \.line$/.test(selector)), `${id} draws no sheet head`)
  }
  assert.equal(palettes.get('christmas')?.own.heads, 'band')
})

test('a sign a dress paints in its own color keeps 3:1 on every color of the fill it paints under it', () => {
  for (const id of DRESSED) {
    dressOf(id).walkRules((rule) => {
      const set: Record<string, string> = {}
      rule.walkDecls((declaration) => void (set[declaration.prop] = declaration.value))
      if (!/^#[0-9a-f]{6}$/.test(set.color ?? '')) return
      const fills = `${set.background ?? ''} ${set['background-image'] ?? ''}`.match(/#[0-9a-f]{6}\b/g) ?? []
      assert.ok(fills.length, `${id}: ${rule.selector} sets a color with no fill of its own`)
      for (const fill of fills) {
        assert.ok(contrast(set.color ?? '', fill) >= 3, `${id}: ${set.color} on ${fill} in ${rule.selector}`)
      }
    })
  }
})

test('Princess sets its own states and alarm: a fault is a red, and a ringing timer a hot pink that is neither a fault nor the page', () => {
  const princess = palettes.get('princess')
  assert.ok(princess)
  for (const role of ['ok', 'critical', 'attention', 'error', 'on-error', 'alarm', 'alarm-deep']) {
    assert.ok(role in princess.own, `Princess inherits --${role}`)
  }
  for (const role of ['cue-house', 'cue-plans', 'cue-media', 'cal-family', 'cal-holiday', 'cal-tub']) {
    assert.ok(role in princess.late, `Princess inherits --${role}`)
  }
  const hue = (hex: string) => {
    const [, a, b] = lab(hex)
    return ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360
  }
  for (const scheme of SCHEMES) {
    const c = (role: string) => princess.color(role, scheme)
    // Headings and readings stay legible on the selected blush.
    for (const role of ['ink', 'muted', 'primary']) {
      assert.ok(contrast(c(role), c('selected')) >= 4.5, `${scheme} ${role} on selected`)
    }
    const turn = (first: string, second: string) => {
      const apart = Math.abs(hue(c(first)) - hue(c(second)))
      return Math.min(apart, 360 - apart)
    }
    // A fault and its fill are reds: well clear of the rose, blush and plum of the page.
    for (const loud of ['critical', 'error']) {
      for (const page of ['primary', 'selected', 'line', 'high', 'cue-house', 'cue-media']) {
        assert.ok(turn(loud, page) >= 20, `${scheme}: ${loud} is the hue of ${page}`)
      }
    }
    // The alarm is pink on purpose, but a hot pink: far brighter in color than the rose of the page, and
    // never the red of a fault.
    for (const fault of ['critical', 'error']) assert.ok(turn('alarm', fault) >= 20, `${scheme}: alarm is the hue of ${fault}`)
    assert.ok(chroma(c('alarm')) >= chroma(c('primary')) + 15, `${scheme}: alarm is no brighter than the page's rose`)
  }
})

test('Princess puts its colored cards on raspberry and its dock on gems, amethyst with gold at bedtime and lilac by day', () => {
  const princess = palettes.get('princess')
  assert.ok(princess)
  assert.equal(princess.own.islands, 'on')
  assert.equal(princess.own['island-scheme'], 'dark')
  const card = islandColor(princess.values, 'dark')
  // Raspberry, not the page's rose: a deeper, redder pink that white words hold on.
  const [, a, b] = lab(card('surface'))
  assert.ok(a > 45 && b < 0 && lab(card('surface'))[0] < 40, `the colored cards are ${card('surface')}`)
  assert.ok(contrast(card('ink'), card('surface')) >= 7, 'white words on raspberry')
  // Gold on them: the links and the selected outline.
  const [, , gold] = lab(card('primary'))
  assert.ok(gold > 40, `the colored cards' primary is ${card('primary')}`)
  // The dock is one amethyst at bedtime and one lilac by day, with amethyst words by day and white at bedtime.
  const dock = dressRule('princess', "[data-palette='princess'] .rail a:not([aria-current])")
  assert.ok(lab(dock.background.dark)[2] < -25, `the dock is ${dock.background.dark} at bedtime`)
  assert.ok(lab(dock.background.light)[0] > 85 && lab(dock.background.light)[2] < -5, `the dock is ${dock.background.light} by day`)
  assert.ok(lab(dock.color.light)[2] < -25, `the dock's words are ${dock.color.light} by day`)
  // Gold edges by day.
  assert.ok(lab(dock['border-color'].light)[2] > 30, `the dock's edge is ${dock['border-color'].light} by day`)
  // Its icons are gold at bedtime and amethyst by day, each on a deeper pill like the one under the open room's icon.
  const icon = dressRule('princess', "[data-palette='princess'] .rail a:not([aria-current]) span:first-child")
  assert.ok(lab(icon.color.dark)[2] > 40, `the dock's icons are ${icon.color.dark} at bedtime`)
  assert.ok(lab(icon.color.light)[2] < -25, `the dock's icons are ${icon.color.light} by day`)
  for (const scheme of SCHEMES) {
    assert.ok(lab(icon.background[scheme])[0] < lab(dock.background[scheme])[0], `the icon pill is ${icon.background[scheme]} (${scheme})`)
    assert.ok(contrast(icon.color[scheme], icon.background[scheme]) >= 4.5, `icons on their pill (${scheme})`)
  }
})

test('by day the dock, room heads and sheet heads of Christmas and Princess are light, at bedtime as before, and Auto follows the system', () => {
  // Tom likes them at bedtime, so those colors stay exactly as they were. (#0000: Christmas draws no pill.)
  const night = {
    christmas: ['#2b6650', '#c9a45c99', '#0000', '#2b6650', '#c9a45c99', '#1d4a38', '#7a1a2d', '#2c5f49', '#95354c'],
    princess: ['#5b2a86', '#8f5cc2', '#46206a', '#7e45b6', '#ffd66e', '#4f2378', '#7a0d44', '#64308f', '#900f50'],
  }
  const sheet = '.detail:not(.theme, .cctv, :has(> .browser > .tools)) > .line'
  const solid = (hex: string) => hex.length === 7
  for (const id of ['christmas', 'princess'] as const) {
    const palette = palettes.get(id)
    assert.ok(palette)
    const at = (tail: string) => dressRule(id, `[data-palette='${id}'] ${tail}`)
    const [dock, pill, press, room, head, roomChip, headChip] = ['.rail a:not([aria-current])', '.rail a:not([aria-current]) span:first-child',
      '.rail a:not([aria-current]):active', '.room .roomhead', sheet, '.room .roomhead .chip', `${sheet} .chip`].map(at)
    assert.deepEqual([dock.background, dock['border-color'], pill.background, press.background, press['border-color'], room.background,
      head.background, roomChip.background, headChip.background].map((pair) => pair.dark), night[id], `${id} at bedtime`)
    for (const [name, rule] of Object.entries({ dock, pill, press, room, head, roomChip, headChip })) {
      assert.ok(luminance(rule.background.light) > 0.55, `${id}: the ${name} is ${rule.background.light} by day`)
    }
    for (const scheme of SCHEMES) {
      // A key's words and its icon, also while it is pressed. Christmas draws its icons in primary, on no pill at bedtime.
      const words = dock.color?.[scheme] ?? palette.color('ink', scheme)
      const icon = pill.color?.[scheme] ?? palette.color('primary', scheme)
      for (const key of [dock, press]) {
        const fill = key.background[scheme]
        assert.ok(contrast(words, fill) >= 4.5, `${id} ${scheme}: words ${words} on ${fill}`)
        const under = solid(pill.background[scheme]) ? pill.background[scheme] : fill
        assert.ok(contrast(icon, under) >= 3, `${id} ${scheme}: icons ${icon} on ${under}`)
      }
      // The heads write the page's ink, muted and primary, a room's lights that are on its lit (room.css), and their
      // chips its ink.
      for (const band of [room, head]) {
        for (const role of ['ink', 'muted', 'primary', ...(band === room ? ['lit'] : [])]) {
          const ink = palette.color(role, scheme)
          const ratio = contrast(ink, band.background[scheme])
          assert.ok(ratio >= 4.5, `${id} ${scheme}: ${role} ${ink} on ${band.background[scheme]} is ${ratio.toFixed(2)}:1`)
        }
      }
      for (const chip of [roomChip, headChip]) assert.ok(contrast(palette.color('ink', scheme), chip.background[scheme]) >= 4.5, `${id} ${scheme}: a chip`)
    }
  }
  // light-dark() alone follows the mode, Auto's system setting included: no dress asks the media or the mode attribute.
  for (const id of DRESSED) {
    dressOf(id).walkAtRules('media', (rule) => assert.doesNotMatch(rule.params, /prefers-color-scheme/, id))
    assert.doesNotMatch(readFileSync(join(src, 'styles', `${id}.css`), 'utf8'), /data-mode/, id)
  }
})

test('the palettes look different, and Noctis keeps its navy and a tighter card', () => {
  for (const scheme of SCHEMES) {
    for (const role of ['canvas', 'primary', 'selected']) {
      const seen = new Set([...palettes.values()].map(({ color }) => color(role, scheme)))
      assert.equal(seen.size, PALETTES.length, `${role} ${scheme}`)
    }
  }
  const noctis = palettes.get('noctis')
  assert.ok(noctis)
  assert.deepEqual(['canvas', 'surface', 'ink', 'muted'].map((role) => noctis.color(role, 'dark')), ['#101827', '#1c2b40', '#ffffff', '#bacbdf'])
  const radius = (id: string) => Number.parseInt(palettes.get(id as 'noctis')?.own.card ?? '', 10)
  assert.ok(radius('noctis') < radius('everyday'))
  // Everyday keeps the colors and corners it shipped with.
  const everyday = palettes.get('everyday')?.own
  assert.deepEqual(
    [everyday?.canvas, everyday?.primary, everyday?.card, everyday?.control],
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
  assert.match(app, /<main class:theming=\{\$themeOpen\} class:lapsed=\{\$lapsed\}>[\s\S]*<ModuleSlot[\s\S]*<Theme [\s\S]*<\/main>/)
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

// The dresses

test('every palette paints its colors from Home itself, and only a dress waits for the picker file', () => {
  assert.deepEqual(PALETTES.map(({ id }) => id).filter(dressed), DRESSED)
  const home = readFileSync(join(src, 'main.ts'), 'utf8')
  const picker = readFileSync(join(src, 'views', 'Theme.svelte'), 'utf8')
  for (const id of DRESSED) {
    assert.doesNotMatch(home, new RegExp(`styles/${id}\\.css`), `Home loads the ${id} dress`)
    assert.match(picker, new RegExp(`^  import '\\.\\./styles/${id}\\.css'$`, 'm'), `the picker brings the ${id} dress`)
    // paletteRules reads only what Home loads, so the colors are there. A dress holds none of them, but for
    // its one block of small colors (checked with the palette above).
    dressOf(id).walkRules((rule) => {
      const late = rule.parent?.type === 'root' && rule.selector === `[data-palette='${id}']`
      for (const selector of rule.selectors) assert.match(selector, new RegExp(`data-palette='${id}'`), `${id}: ${selector}`)
      rule.walkDecls(/^--/, (declaration) => {
        const name = declaration.prop.slice(2)
        assert.ok(late ? LATE.includes(name) : ![...ROLES, ...ISLAND_NAMES].includes(name), `${id} sets ${declaration.prop}`)
      })
    })
  }
  // A saved palette with a dress loads the picker file at startup, with nothing else changed.
  const app = readFileSync(join(src, 'App.svelte'), 'utf8')
  assert.match(app, /if \(!\(\$themeOpen \|\| dressed\(theme\.get\(\)\.palette\)\) \|\| Theme\) return/)
  assert.equal(app.match(/void import\('\.\/views\/Theme\.svelte'\)/g)?.length, 1)
})

test('a dress only decorates: when it arrives nothing takes room or moves, and nothing moves on its own', () => {
  const layout = /^(display|position|inset|align-self|justify-self|place-self|vertical-align|top|right|bottom|left|width|height|min-|max-|margin|padding|gap|row-gap|column-gap|grid|flex|order|font|line-height|letter-spacing|border(-(top|right|bottom|left))?(-width|-style)?$|transform|translate|scale|rotate|zoom|overflow|box-sizing|aspect-ratio|white-space|text-)/
  for (const id of DRESSED) {
    const dress = dressOf(id)
    dress.walkRules((rule) => {
      const set = new Map<string, string>()
      rule.walkDecls((declaration) => void set.set(declaration.prop, declaration.value))
      for (const [prop, value] of set) {
        if (!layout.test(prop)) continue
        // Christmas's lights hang in the empty header spacer, which holds nothing else.
        // A drawing placed absolutely on its own pseudo-element takes no room.
        if (/::(before|after)$/.test(rule.selector) && set.get('position') === 'absolute' && /^(position|inset|top|right|bottom|left|width|height|rotate)$/.test(prop)) continue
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

test('a key on the words of a fault is written in the ink of its own fill', () => {
  // Christmas and Princess write those words in white, also in light mode. The key has the card's color, not the fault's.
  const own = (selector: string, prop: string) => stylesheet.nodes.flatMap((node) => node.type === 'rule' && node.selector === selector
    ? node.nodes.flatMap((each) => each.type === 'decl' && each.prop === prop ? [each.value] : []) : []).join()
  const roleOf = (value: string) => /^var\(--([\w-]+)\)$/.exec(value)?.[1] ?? ''
  const pair = [roleOf(own('.fail .chip', 'color')), roleOf(own('.chip', 'background'))] as const
  for (const [id, { color }] of palettes) for (const scheme of SCHEMES) {
    assert.ok(contrast(color(pair[0], scheme), color(pair[1], scheme)) >= 4.5, `${id} ${scheme}: ${pair}`)
  }
})

test('a dress draws only small inline pictures, and never on a photo, a camera picture or a poster', () => {
  for (const id of DRESSED) {
    dressOf(id).walkRules((rule) => {
      for (const selector of rule.selectors) assert.doesNotMatch(selector, /(^|[\s>+~(])(img|video|picture|canvas)\b|poster|photo|camera|carousel/i, `${id}: ${selector}`)
      rule.walkDecls((declaration) => {
        for (const [, address] of declaration.value.matchAll(/url\(\s*["']?([^"')]{0,40})/g)) {
          assert.match(address, /^data:image\/svg\+xml,/, `${id}: ${declaration.prop}`)
        }
      })
    })
    assert.ok(readFileSync(join(src, 'styles', `${id}.css`)).byteLength < 12_000, `${id} stays small`)
  }
  // Princess leaves alert states as they are: its card rules skip every warning, fault and tinted state.
  dressOf('princess').walkRules((rule) => {
    if (!rule.selector.includes('.group') || !rule.some((node) => node.type === 'decl' && node.prop.startsWith('background'))) return
    assert.ok(rule.selector.includes('.tint, .warn, .fail)'), rule.selector)
  })
})

test("Princess's drawings in the calendar and movies headings stay off places whose words fill that heading", () => {
  // On a half-width place the rainbow lay on "Calendar" and the sparkles on a film's title; a short place writes
  // the film's title, of any length, where the sparkles are (lab, 24 Dec, both sizes).
  const princess = readFileSync(join(src, 'styles', 'princess.css'), 'utf8')
  const charms = [...princess.matchAll(/^(.*) \{\n {2}--charm:/gm)].map(([, selector]) => selector)
  assert.deepEqual(charms, [
    "[data-palette='princess'] .home .place:not([data-fit='half']) > .group[data-slot='home.calendar']",
    "[data-palette='princess'] .home .place:not([data-fit='half'], [data-fit='compact']) > .group[data-slot='home.movies']",
  ])
})

test('a door or a floor keeps its warm and cool words on its cell, on a Christmas card and on a raspberry card', () => {
  // A cell is see-through by default. A dress whose plain cards carry a gradient under the words gives it a fill of its
  // own, and only on a plain card: a warning, a fault or a tinted card keeps the default.
  assert.match(readFileSync(join(src, 'styles', 'kitchen.css'), 'utf8'),
    /\.cells > span:not\(\.tint, \.warn, \.fail\) \{ background: var\(--cell, color-mix\(in srgb, var\(--ink\) 6%, transparent\)\); \}/)
  for (const id of ['christmas', 'princess']) {
    const found: string[] = []
    dressOf(id).walkDecls('--cell', (declaration) => {
      assert.equal(declaration.value, 'color-mix(in srgb, var(--high) 40%, var(--surface))', id)
      found.push((declaration.parent as postcss.Rule).selector)
    })
    assert.equal(found.length, 1, id)
    assert.match(found[0], /\.group(\[data-slot\])?:not\(:has\(\.vb\), \.tint, \.warn, \.fail\)/, id)
  }
  // Under Christmas' shine (--high at its corner) a thermostat's set point was 4.32 to 4.46:1, and on the raspberry
  // velvet 4.08 to 4.17:1 (measured in light mode at 1280 and 1920). On the cell each holds, in both modes and on both
  // kinds of card.
  for (const id of ['christmas', 'princess'] as const) {
    const palette = palettes.get(id)
    assert.ok(palette)
    const kinds: [string, (role: string) => string][] = [
      ...SCHEMES.map((scheme) => [`${scheme} card`, (role: string) => palette.color(role, scheme)] as [string, (role: string) => string]),
      ['colored card', islandColor(palette.values, palette.own['island-scheme'] as Scheme)],
    ]
    for (const [kind, c] of kinds) {
      const cell = mix(c('high'), 0.4, c('surface'))
      for (const role of ['ink', 'muted', 'warm', 'cool']) {
        assert.ok(contrast(c(role), cell) >= 4.5, `${id} ${kind}: ${role} on a cell is ${contrast(c(role), cell).toFixed(2)}:1`)
      }
    }
  }
})

test('a ringing timer keeps its words at 4.5:1 on its sound key and in its spoken hint, in every palette', () => {
  const timers = readFileSync(join(src, 'styles', 'timers.css'), 'utf8')
  assert.match(timers, /\.kt \.kt-sound \{[^}]*background: color-mix\(in srgb, var\(--on-alarm\) 12%, var\(--alarm-deep\)\);[^}]*color: var\(--on-alarm\);/)
  // A see-through key over the ring was 4.34 to 4.43:1 in Princess, and the hint at 0.8 was 4.43 to 4.48:1 (measured).
  // The hint is in the ring's own words, at full strength: at 0.9 it would be 4.48:1 on the base palettes' orange.
  assert.match(timers, /\.kt \.kt-say \{ font-size: max\(12px, 1\.4vh\); \}/)
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      const c = (role: string) => color(role, scheme)
      const key = mix(c('on-alarm'), 0.12, c('alarm-deep'))
      assert.ok(contrast(c('on-alarm'), key) >= 4.5, `${id} ${scheme}: the sound key is ${contrast(c('on-alarm'), key).toFixed(2)}:1`)
      for (const ring of ['alarm', 'alarm-deep']) {
        assert.ok(contrast(c('on-alarm'), c(ring)) >= 4.5, `${id} ${scheme}: the hint on ${ring} is ${contrast(c('on-alarm'), c(ring)).toFixed(2)}:1`)
      }
    }
  }
})

test('a failing check on a Christmas card is a plate whose words hold in both modes', () => {
  const christmas = readFileSync(join(src, 'styles', 'christmas.css'), 'utf8')
  assert.match(christmas, /\[data-palette='christmas'\] \.home \.group \.checkers \[data-state='critical'\] \{[^}]*background: var\(--critical\);\s*color: var\(--surface\);/)
  const palette = palettes.get('christmas')
  assert.ok(palette)
  // Cream on the vermilion was 4.19:1 in light mode and the fir on it 4.22:1 in dark mode (measured, Health on three places).
  for (const scheme of SCHEMES) {
    const c = (role: string) => palette.color(role, scheme)
    assert.ok(contrast(c('surface'), c('critical')) >= 4.5, `${scheme}: a failing check is ${contrast(c('surface'), c('critical')).toFixed(2)}:1`)
  }
})

test('on the cranberry cards a failing check is a gold plate, told from a warning by its shape and by its color', () => {
  // Cranberry on a snow-white plate was 10:1 and still looked thin on the wall, beside a warning in louder gold (OP1521).
  const rules: postcss.Rule[] = []
  postcss.parse(readFileSync(join(src, 'styles', 'christmas.css'), 'utf8')).walkRules((rule) => void rules.push(rule))
  // The places of the cranberry cards (glance.css), and only while the link holds: without it nothing says "now" by its color.
  const [accent] = islandRules
  assert.match(accent.selector, /:is\(\[data-place='0'\], \[data-keep='lunch'\], \[data-place='11'\]\) > \.group:not\(\.warn\)/)
  const card = "[data-palette='christmas'] main:not(.lapsed) .place:is([data-place='0'], [data-keep='lunch'], [data-place='11']) > .group:not(.warn)"
  const read = (end: string, prop: string) => {
    const found = rules.filter((rule) => rule.selector === card + end)
    assert.equal(found.length, 1, end)
    let value = ''
    found[0].walkDecls(prop, (declaration) => void (value = declaration.value))
    return value
  }
  const mild = ":is([data-state='warning'], [data-state='degraded'])"
  const plate = read(" .checkers [data-state='critical']", 'background')
  const words = read(" .checkers [data-state='critical']", 'color')
  // The strips that widen the plate at both ends are part of it.
  assert.equal(read(" .checkers [data-state='critical']", 'box-shadow'), `0.2em 0 0 ${plate}, -0.2em 0 0 ${plate}`)
  const warning = read(` .checkers ${mild} [role='img']`, 'background')
  const palette = palettes.get('christmas')
  assert.ok(palette)
  const c = islandColor(palette.values, palette.own['island-scheme'] as Scheme)
  assert.ok(contrast(words, plate) >= 7, `the words are ${contrast(words, plate).toFixed(2)}:1`)
  assert.ok(contrast(plate, c('surface')) >= 4.5, `the plate is ${contrast(plate, c('surface')).toFixed(2)}:1 on its card`)
  // The cross is cut out of a dark disc, so the icon is as strong as the words.
  assert.equal(read(" .checkers [data-state='critical'] [role='img']", 'background'), words)
  assert.equal(read(" .checkers [data-state='critical'] [role='img']", 'color'), plate)
  // A warning is only an icon, still clear on the card and in another color than the plate.
  assert.equal(rules.some((rule) => rule.selector.endsWith(`.checkers ${mild}`)), false, 'a warning has no plate')
  assert.ok(contrast(warning, c('surface')) >= 3, `a warning is ${contrast(warning, c('surface')).toFixed(2)}:1 on its card`)
  assert.ok(contrast(warning, c('surface')) < contrast(plate, c('surface')), 'a warning is as loud as a fault')
  assert.ok(difference(warning, plate) >= 25, `a warning is ${difference(warning, plate).toFixed(1)} from a fault`)
  // The ring is in the plate's gold. Where a card has both, the fault's ring is the later rule.
  const rings = [`:not([data-arr]):has(> .checkers ${mild})`, ":not([data-arr]):has(> .checkers [data-state='critical'])"]
  assert.equal(read(rings[0], 'box-shadow'), `inset 0 0 0 2px ${warning}`)
  assert.ok(read(rings[1], 'box-shadow').startsWith(`inset 0 0 0 2px var(--surface), inset 0 0 0 6px ${plate}, inset 0 0 0 7px var(--surface), `))
  const [first, second] = rings.map((end) => rules.findIndex((rule) => rule.selector === card + end))
  assert.ok(first < second)
})

test('every word of a card with a lock on its way is in ink, on --moving, in every palette and mode', () => {
  // In the dark mode the page's primary and muted were 2.77 to 4.4:1 on it (a lock's state and name, the count of more, measured).
  const glance = readFileSync(join(src, 'styles', 'glance.css'), 'utf8')
  assert.match(glance, /\.home \.place > \.group\.busy\[data-slot\] \{ --muted: var\(--ink\); --primary: var\(--ink\); \}/)
  assert.match(readFileSync(join(src, 'views', 'GroupCard.svelte'), 'utf8'), /status === 'moving' \? 'tint busy'/)
  for (const [id, { color }] of palettes) {
    for (const scheme of SCHEMES) {
      assert.ok(contrast(color('ink', scheme), color('moving', scheme)) >= 4.5, `${id} ${scheme}`)
    }
  }
})
