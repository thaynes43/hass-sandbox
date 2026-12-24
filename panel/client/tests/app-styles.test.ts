// The browser suites measure sheets and device banks with the styles in app-styles.ts.
// These checks keep that list equal to what the app loads.
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { basename, join } from 'node:path'
import test from 'node:test'

const CLIENT = join(import.meta.dirname, '..')
const read = (file: string) => readFileSync(join(CLIENT, file), 'utf8')
const imports = (source: string) => [...source.matchAll(/^\s*import '([^']+)'$/gm)].map(([, path]) => path)
const sheets = (source: string) => imports(source).filter(path => path.endsWith('.css')).map(path => basename(path))

test('the browser suites load every stylesheet of the app, in its order', () => {
  const views = readdirSync(join(CLIENT, 'src'), { recursive: true, encoding: 'utf8' })
    .filter(file => file.endsWith('.svelte')).flatMap(file => sheets(read('src/' + file)))
  const home = sheets(read('src/main.ts'))
  assert.ok(home.length > 0 && views.length > 0)
  assert.deepEqual(sheets(read('tests/app-styles.ts')), [...home, ...views])
})

test('the shared sheet rules are in the component the suites load for them', () => {
  assert.ok(imports(read('tests/app-styles.ts')).includes('../src/views/Detail.svelte'))
  const style = read('src/views/Detail.svelte').split('<style>')[1]
  for (const rule of ['.sheets {', '.fact {', '.device-sheet {', '.sheet-handle {']) {
    assert.ok(style.includes(rule), `${rule} moved: load its new home in app-styles.ts`)
  }
})

test('what says that it waits is there at once and seen after 2.5 seconds, but a late sheet has its frame and title before', () => {
  // A room has a head of its own, which some palettes dress.
  assert.match(read('src/shell/Late.svelte'), /<div class="\{slotId \? 'room' : 'detail'\} late"[^>]*>\s*<div class="line" class:roomhead=\{slotId\}>\s*<button [^]*<\/h1>\s*<\/div>\s*<p class="muted wait" role="status">/)
  const css = read('src/styles/kitchen.css')
  assert.ok(css.includes('.early .wait { opacity: 0; }'))
  assert.ok(css.includes('@starting-style { .late { opacity: 0; } }'))
})

for (const driver of ['device-driver', 'access-sheet-driver', 'instrument-driver']) {
  test(`${driver} starts from the app's styles and adds none of its own`, () => {
    const source = read(`tests/${driver}.ts`)
    assert.equal(/^import .*$/m.exec(source)?.[0], "import './app-styles.ts'")
    assert.deepEqual(sheets(source), [])
  })
}

test('whatever is pressed lights up, in place of the square the browser would draw', () => {
  const css = read('src/styles/app.css')
  assert.match(css, /\nbody \{[^}]*-webkit-tap-highlight-color: transparent;/)
  assert.match(css, /button:active:enabled, a\.chip:active \{[^}]*box-shadow: inset 0 0 0 50vmax color-mix\(in srgb, currentColor 18%, transparent\);/)
  // The shade is no control to look at. A room's tile and a line of Health light up as a whole.
  const dark = readdirSync(join(CLIENT, 'src'), { recursive: true, encoding: 'utf8' }).filter(file => /\.(css|svelte)$/.test(file))
    .flatMap(file => [...read('src/' + file).replace(/\/\*[^]*?\*\//g, '').matchAll(/([^{}]*:active[^{}]*)\{[^}]*box-shadow: none/g)].map(([, rule]) => `${basename(file)} ${rule.trim()}`))
  assert.deepEqual(dark.sort(), ['DeviceTile.svelte button:active:enabled', 'HealthDetail.svelte .drill:active:enabled', 'kitchen.css .scrim:active:enabled'])
  assert.match(read('src/views/DeviceTile.svelte'), /\[data-pressed='whole'\]::after \{\s*content: '';[^}]*opacity: \.12/)
})

test('today lights up under a finger like every other day, and keeps its ring', () => {
  const light = /box-shadow: (inset 0 0 0 50vmax [^;]*);/.exec(read('src/styles/app.css'))![1]
  for (const [file, today] of [['CalendarBrowser', '.dates button[aria-current]'], ['SchoolDetail', ".schedule-dates [data-when='today']"]]) {
    const rules = read(`src/views/${file}.svelte`).split('<style>')[1].split('\n').map(line => line.trim())
    const ring = rules.find(line => line.startsWith(today + ' {'))
    assert.ok(ring?.includes('box-shadow: inset 0 0 0 2px var(--primary);'), file)
    assert.ok(rules.includes(`${today}:active { box-shadow: inset 0 0 0 2px var(--primary), ${light}; }`), file)
  }
})

test("a room's rules touch nothing outside it once the room has been opened", () => {
  // A file that a room brings stays in the page. A bare class or state in it would restyle Home and its sheets.
  const loose = ['room', 'yard'].flatMap(file => [...read(`src/styles/${file}.css`).replace(/\/\*[^]*?\*\//g, '').matchAll(/([^{};]+)\{/g)]
    .flatMap(([, list]) => list.trim().startsWith('@') ? [] : list.split(/,(?![^(]*\))/).map(part => part.trim()))
    .filter(part => !/\.room|\.yard|data-yard|data-kind|\.shortcut/.test(part)))
  assert.deepEqual([...new Set(loose)].sort(), [".glance > [data-tone='na']", ".glance > [data-tone='on']"])
  const views = readdirSync(join(CLIENT, 'src/views')).filter(file => /class="([^"]* )?glance[ "]/.test(read('src/views/' + file)))
  assert.ok(views.every(file => file.startsWith('Room')), views.join())
})
