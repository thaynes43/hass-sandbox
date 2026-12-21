import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { gzipSync } from 'node:zlib'
import { checkBundle } from '../scripts/check-bundle.mjs'

function fixture(t) {
  const directory = mkdtempSync(join(tmpdir(), 'panel-bundle-'))
  t.after(() => rmSync(directory, { recursive: true, force: true }))
  mkdirSync(join(directory, 'assets'))
  writeFileSync(join(directory, 'index.html'), '<script src="/assets/main.js"></script>')
  writeFileSync(join(directory, 'assets', 'main.js'), 'export {}')
  return directory
}

test('counts compressed output in nested asset directories', (t) => {
  const directory = fixture(t)
  writeFileSync(join(directory, 'assets', 'style.css'), 'body {}')
  const { js, css, total } = checkBundle(directory)
  assert.ok(js > 0 && css > 0 && total > js + css)
})

test('rejects a missing index', (t) => {
  const directory = fixture(t)
  rmSync(join(directory, 'index.html'))
  assert.throws(() => checkBundle(directory), { code: 'ENOENT' })
})

test('rejects empty JavaScript output', (t) => {
  const directory = fixture(t)
  writeFileSync(join(directory, 'assets', 'main.js'), '')
  assert.throws(() => checkBundle(directory), /no nonempty JavaScript/)
})

for (const [asset, name, bytes] of [
  ['js', 'large.js', 65_000],
  ['css', 'large.css', 17_000],
  ['total', 'large.bin', 155_000],
]) {
  test(`rejects output over the ${asset} ceiling`, (t) => {
    const directory = fixture(t)
    writeFileSync(join(directory, 'assets', name), randomBytes(bytes))
    assert.throws(() => checkBundle(directory), new RegExp(`Bundle ${asset} is`))
  })
}

function splitFixture(t) {
  const directory = fixture(t)
  mkdirSync(join(directory, '.vite'))
  const input = new Map()
  function write(name, content) {
    input.set(name, gzipSync(content).length)
    writeFileSync(join(directory, name), content)
  }
  function gzip(...names) {
    return names.reduce((total, name) => total + input.get(name), 0)
  }
  const manifest = {
    'index.html': { file: 'assets/main.js', imports: ['shared'], css: ['assets/main.css'], dynamicImports: ['detail'] },
    shared: { file: 'assets/shared.js' },
    detail: { file: 'assets/view.js', imports: ['shared', 'child'], css: ['assets/view.css'], assets: ['assets/view.woff2'] },
    child: { file: 'assets/child.js' },
  }
  write('index.html', '<script type="module" src="./assets/main.js"></script>')
  write('assets/main.js', 'export { shared } from "./shared.js"; export const open = () => import("./view.js")')
  write('assets/shared.js', 'export const shared = 1')
  write('assets/child.js', 'export const child = 2')
  write('assets/view.js', 'import "./shared.js"; import "./child.js"; export {}')
  write('assets/main.css', 'body {}')
  write('assets/view.css', 'main {}')
  write('assets/view.woff2', randomBytes(32))
  const saveManifest = () => write('.vite/manifest.json', JSON.stringify(manifest))
  saveManifest()
  return { directory, input, manifest, write, gzip, saveManifest }
}

test('exempts only output reached exclusively through a real dynamic import', (t) => {
  const { directory, input, write, gzip } = splitFixture(t)
  write('assets/orphan.js', 'const unused = 1')
  write('assets/orphan.css', 'aside {}')
  const { js, css, total, initialFiles, lazyFiles, onDemand } = checkBundle(directory)
  assert.equal(js, gzip('assets/main.js', 'assets/shared.js', 'assets/orphan.js'))
  assert.equal(css, gzip('assets/main.css', 'assets/orphan.css'))
  assert.equal(total, [...input.values()].reduce((sum, bytes) => sum + bytes, 0))
  assert.deepEqual(initialFiles, new Set(['assets/main.js', 'assets/shared.js', 'assets/main.css']))
  assert.deepEqual(lazyFiles, new Set(['assets/view.js', 'assets/child.js', 'assets/view.css', 'assets/view.woff2']))
  const { files, ...viewSizes } = onDemand.get('assets/view.js')
  assert.deepEqual(new Set(files), lazyFiles)
  assert.deepEqual(viewSizes, {
    js: gzip('assets/view.js', 'assets/child.js'),
    css: gzip('assets/view.css'),
    total: gzip(...lazyFiles),
  })
})

test('keeps HTML preloads and their static dependencies in the initial budget', (t) => {
  const { directory, write, gzip } = splitFixture(t)
  write('index.html', '<script type="module" src="./assets/main.js"></script><link href=./assets/view.js rel=modulepreload>')
  const { js, css, lazyFiles } = checkBundle(directory)
  assert.equal(js, gzip('assets/main.js', 'assets/shared.js', 'assets/view.js', 'assets/child.js'))
  assert.equal(css, gzip('assets/main.css', 'assets/view.css'))
  assert.equal(lazyFiles.size, 0)
})

test('keeps CSS linked from an initial stylesheet in the initial budget', (t) => {
  const { directory, write, gzip } = splitFixture(t)
  write('assets/main.css', '@import url("./view.css") screen; body {}')
  assert.equal(checkBundle(directory).css, gzip('assets/main.css', 'assets/view.css'))
})

test('a claimed dynamic import in manifest, source text or an orphan module is insufficient', (t) => {
  const { directory, write } = splitFixture(t)
  write('assets/main.js', 'const text = `import("./view.js")`')
  write('assets/orphan.js', 'export const open = () => import("./view.js")')
  write('assets/view.js', randomBytes(65_000))
  assert.throws(() => checkBundle(directory), /Bundle js is/)
})

test('allows independently budgeted initial and on-demand code over 60 kB combined', (t) => {
  const { directory, write } = splitFixture(t)
  const js = () => `export const value = "${randomBytes(40_000).toString('base64')}"`
  write('assets/child.js', js())
  write('assets/shared.js', js().replace('value', 'shared'))
  const { js: initial, onDemand } = checkBundle(directory)
  const lazy = onDemand.get('assets/view.js').js
  assert.ok(initial <= 60_000 && lazy <= 60_000 && initial + lazy > 60_000)
})

for (const [asset, fail] of [
  ['js', ({ write }) => write('assets/child.js', `export const value = "${randomBytes(65_000).toString('base64')}"`)],
  ['css', ({ write }) => write('assets/view.css', `/*${randomBytes(17_000).toString('base64')}*/`)],
]) {
  test(`rejects on-demand ${asset} over its ceiling`, (t) => {
    const split = splitFixture(t)
    fail(split)
    assert.throws(() => checkBundle(split.directory), new RegExp(`On-demand bundle ${asset} is`))
  })
}

for (const [name, fail] of [
  ['HTML asset', ({ write }) => write('index.html', '<script src="./assets/missing.js"></script>')],
  ['static import', ({ write }) => write('assets/main.js', 'import "./missing.js"')],
  ['dynamic import', ({ write }) => write('assets/main.js', 'export const open = () => import("./missing.js")')],
  ['computed import', ({ write }) => write('assets/main.js', 'export const open = (path) => import(path)')],
  ['CSS import', ({ write }) => write('assets/main.css', '@import "./missing.css";')],
  ['manifest asset', ({ manifest, saveManifest }) => {
    manifest.detail.css.push('assets/missing.css')
    saveManifest()
  }],
]) {
  test(`fails closed for invalid ${name}`, (t) => {
    const split = splitFixture(t)
    fail(split)
    assert.throws(() => checkBundle(split.directory), /(?:Missing or invalid bundle asset|Unresolved bundle JavaScript import)/)
  })
}
