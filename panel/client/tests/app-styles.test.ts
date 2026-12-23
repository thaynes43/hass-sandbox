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
  for (const rule of ['.sheets {', '.fact {', '.device-sheet {', '.sheet-handle {', '.home > .detail > .access-sheets {']) {
    assert.ok(style.includes(rule), `${rule} moved: load its new home in app-styles.ts`)
  }
})

test('a sheet that is still loading says so after a moment, and has no hidden button until then', () => {
  assert.match(read('src/views/Home.svelte'), /<div class="detail wait">\s*<div class="line">\s*<button /)
  const css = read('src/styles/kitchen.css')
  assert.ok(css.includes('.wait { transition: opacity 0s 0.3s; }'))
  assert.ok(css.includes('.wait button { transition: transform 0s 0.3s; }'))
  assert.ok(css.includes('@starting-style { .wait { opacity: 0; } .wait button { transform: scale(0); } }'))
})

for (const driver of ['device-driver', 'access-sheet-driver', 'instrument-driver']) {
  test(`${driver} starts from the app's styles and adds none of its own`, () => {
    const source = read(`tests/${driver}.ts`)
    assert.equal(/^import .*$/m.exec(source)?.[0], "import './app-styles.ts'")
    assert.deepEqual(sheets(source), [])
  })
}
