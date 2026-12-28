import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compile } from 'svelte/compiler'
import { iconBuild } from '../icon-sprite.ts'

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
const source = read('../src/shell/Icon.svelte')
const { component, sprite } = iconBuild(source)

// The vocabulary as the component declares it: one rule per shape, the subject set marked by its attribute.
const style = /<style>([\s\S]*)<\/style>/.exec(source)?.[1] ?? ''
const rules = [...style.matchAll(/^\s*path(\[data-set\])?\[data-icon(?:="([a-z-]+)")?\] \{ d: path\("([^"]+)"\); \}$/gm)]
  .map((rule) => ({ set: rule[1] ? 'subject' : undefined, name: rule[2], d: rule[3] }))
const shapes = [...sprite.matchAll(/<path id="([^"]*)" d="([^"]*)"\/>/g)].map((shape) => ({ id: shape[1], d: shape[2] }))

/** What the built component draws: the named shape of the set, or the set's neutral shape. */
function drawn(name: string, set?: string): string | undefined {
  const find = (id: string) => shapes.find((shape) => shape.id === id)
  const lookup = /getElementById\(([^()]+)\) \?\? document\.getElementById\(([^()]+)\)/.exec(component)
  assert.ok(lookup, 'the component reads the shape, then the neutral shape of the same set')
  const id = (expression: string) => String(new Function('name', 'set', `return ${expression}`)(name, set))
  return (find(id(lookup[1])) ?? find(id(lookup[2])))?.d
}

test('the build draws every icon as a path with its own geometry, not through a style rule', () => {
  const weather = rules.filter(({ name }) => name?.startsWith('weather-'))
  assert.equal(rules.length - weather.length, 93)
  assert.equal(weather.length, 13)
  // The source keeps its declared form; the build output carries no geometry in CSS.
  assert.match(source, /<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon=\{name\} data-set=\{set\} d=\{path\} \/><path class="sun" d=\{name === 'weather-partlycloudy' \? '[^']+' : null\} \/><\/svg>/)
  // The second path is fixed markup, so it needs no shape rule and no lookup.
  assert.equal(component.match(/class="sun"/g)?.length, 1)
  assert.doesNotMatch(component, /<style|d: path\(/)
  const built = compile(component, { filename: 'Icon.svelte', generate: 'client' })
  assert.deepEqual(built.warnings.map((warning) => warning.code), [])
  assert.equal(built.css, null)
  // One svg, its path and the sun's, the same hooks, and the geometry as the path's own attribute.
  assert.match(component, /<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon=\{name\} data-set=\{set\} d=\{path \?\? [^<>]+\} \/><path class="sun" d=\{[^<>]+\} \/><\/svg>\s*$/)
  assert.match(built.js.code, /set_attribute\(\w+, 'd',/)
  // A page without the sprite draws nothing rather than failing the view.
  assert.match(component, /\)\?\.getAttribute\('d'\)/)
  // Nothing is loaded, injected or handled: the shape is read from the page the build wrote.
  assert.doesNotMatch(component, /\bon[a-z]+=|href|src=|tabindex|role=|style=|url\(|\{@html|innerHTML|\bfetch\b|import\(|https?:/)
})

test('the close control and movie categories resolve to distinct local symbols', () => {
  const geometry = ['close', 'movies', 'plex', 'calendar-clock'].map(name => drawn(name))
  assert.equal(new Set([...geometry, drawn('')]).size, 5)
})

test('the sprite holds each declared shape once, as inert paths', () => {
  assert.equal(shapes.length, rules.length)
  assert.equal(new Set(shapes.map((shape) => shape.id)).size, shapes.length, 'every id is unique')
  assert.deepEqual(shapes.map((shape) => shape.d), rules.map((rule) => rule.d))
  for (const shape of shapes) assert.match(shape.d, /^M[\d\s.,MLHVCSQTAZmlhvcsqtaz-]+$/, shape.id)
  // Only a hidden holder, one svg and its paths: no script, style, link, handler or reference.
  assert.match(sprite, /^<div hidden><svg>(?:<path id="[a-z-]+" d="[^"<>&]+"\/>)+<\/svg><\/div>$/)
  assert.doesNotMatch(sprite, /\bon[a-z]+=|href|src=|style|script|url\(|https?:|data-icon|data-set/)
})

test('names, the fallback and the subject set resolve as the style rules did', () => {
  const neutral = rules.find((rule) => !rule.set && !rule.name)?.d
  const ring = rules.find((rule) => rule.set && !rule.name)?.d
  assert.ok(neutral && ring && neutral !== ring)
  for (const rule of rules.filter((rule) => rule.name)) assert.equal(drawn(rule.name, rule.set), rule.d, `${rule.set ?? ''} ${rule.name}`)
  // Unknown names take the neutral shape of their own set.
  for (const name of ['', 'nope', 'Home', 'home ', '__proto__', 'constructor', '"><script>', 'undefined']) {
    assert.equal(drawn(name), neutral, name)
    assert.equal(drawn(name, 'subject'), ring, name)
  }
  // A set is a vocabulary of its own: a subject token cannot borrow a shape from outside it, nor the reverse.
  for (const name of ['home', 'back', 'lights', 'garage']) assert.equal(drawn(name, 'subject'), ring, name)
  for (const name of ['flask', 'earth', 'school', 'subject']) assert.equal(drawn(name), neutral, name)
  // A name in both vocabularies keeps each set's own entry.
  assert.equal(drawn('palette'), rules.find((rule) => !rule.set && rule.name === 'palette')?.d)
  assert.equal(drawn('music', 'subject'), rules.find((rule) => rule.set && rule.name === 'music')?.d)
})

test('the build writes the sprite into the page and compiles the built component', () => {
  const config = read('../vite.config.ts')
  assert.match(config, /import \{ iconSprite \} from '\.\/icon-sprite\.ts'/)
  // Ahead of the Svelte plugin, so the compiler sees the built component.
  assert.match(config, /const controls = env\.VITE_PANEL_CONTROLS === '1'/)
  assert.ok(config.includes(`plugins: [
      iconSprite(),
      cssNames(join(root, 'src')),
      svelte({ compilerOptions: command === 'build' ? { cssHash: componentScope(), discloseVersion: false } : {} }),
      svelteRuntime(svelteVersion, env.VITE_PANEL_SVELTE_PROOF === '1'),
      browserRuntime(),
      versionFile(version, controls),
      sharedNames(),
      withoutExportHelper(),
      viewNeeds(),
    ]`))
  // The module is part of what the build is made from.
  assert.match(config, /const files = \[[^\]]*'icon-sprite\.ts'[^\]]*\]/)
  // The source page stays as it is: the sprite exists only in the built page.
  assert.doesNotMatch(read('../index.html'), /<svg|<path/)
})

test('access readings use distinct sprite geometry while reusing established closed and fault symbols', () => {
  const access = read('../src/views/AccessDetail.svelte')
  assert.match(access, /import Icon from '\.\.\/shell\/Icon\.svelte'/)
  assert.doesNotMatch(access, /<(?:svg|path)\b|:global/)
  const names = ['access-unavailable', 'access-unknown', 'alert', 'lock-moving', 'locks', 'lock-open', 'garage', 'garage-opening', 'garage-closing', 'garage-open', 'doors', 'door-open', 'access-note']
  for (const name of names) {
    assert.ok(access.includes(`'${name}'`), `${name} is used by the access sheet`)
    assert.ok(rules.some((rule) => !rule.set && rule.name === name), `${name} has declared geometry`)
  }
  assert.equal(new Set(names.map((name) => drawn(name))).size, names.length, 'every access reading has a distinct shape')
  assert.match(access, /entry\.state === 'opening' \? 'garage-opening' : 'garage-closing'/)
})
