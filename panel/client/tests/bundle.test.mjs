import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { gzipSync } from 'node:zlib'
import { acceptedSizes, checkBundle, checkIndependent } from '../scripts/check-bundle.mjs'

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
    detail: { file: 'assets/view.js', name: 'sheet', imports: ['shared', 'child'], css: ['assets/view.css'], assets: ['assets/view.woff2'] },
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

test('Theme, Diagnostics, Arrange, the chime and the Stop button may not need a sheet file', (t) => {
  const { directory, manifest, saveManifest } = splitFixture(t)
  const views = ['src/views/Theme.svelte', 'src/views/Diagnostics.svelte', 'src/shell/arrange.ts']
  const ring = ['src/views/TimerAlarm.svelte', 'src/core/timer-chime.ts']
  const check = (controls) => {
    saveManifest()
    return checkIndependent(directory, { controls })
  }
  Object.assign(manifest, {
    home: { file: 'assets/main.js', name: 'index' },
    common: { file: 'assets/shared.js', name: 'common', imports: ['home'] },
    sheet: { file: 'assets/child.js', name: 'sheet', imports: ['home', 'common'] },
  })
  for (const source of views) manifest[source] = { file: 'assets/view.js', name: 'View', imports: ['home', 'common'] }
  assert.deepEqual(check(false), views)
  assert.throws(() => check(true), /TimerAlarm\.svelte has no file of its own/)
  for (const source of ring) manifest[source] = { file: 'assets/view.js', name: 'View', imports: ['common'] }
  assert.deepEqual(check(true), [...views, ...ring])
  for (const source of [...views, ...ring]) {
    const { imports } = manifest[source]
    manifest[source].imports = [...imports, 'sheet']
    assert.throws(() => check(true), new RegExp(source.replace('.', '\\.') + ' needs the file "sheet"'))
    manifest[source].imports = imports
  }
  // The timers' file may stand under the name of its group. It may need a sheet no more than before.
  const { [ring[0]]: alarm } = manifest
  delete manifest[ring[0]]
  manifest.timers = { ...alarm, name: 'timers' }
  assert.deepEqual(check(true), [...views, ...ring])
  manifest.timers.imports = ['common', 'sheet']
  assert.throws(() => check(true), /TimerAlarm\.svelte needs the file "sheet"/)
  manifest.timers.imports = ['common']
  // Diagnostics may stand in the file that it shares with Music Assistant, under the same rule.
  const { [views[1]]: diagnostics } = manifest
  delete manifest[views[1]]
  manifest.apart = { ...diagnostics, name: 'apart', imports: ['home', 'common', 'sheet'] }
  assert.throws(() => check(false), /Diagnostics\.svelte needs the file "sheet"/)
  manifest.apart.imports.pop()
  // What a press does waits for no styles. Views may have some, and so may Home.
  for (const name of ['timers', 'common']) {
    manifest[name].css = ['assets/view.css']
    assert.throws(() => check(true), new RegExp(`The file "${name}" has styles, so a press fails when they do`))
    delete manifest[name].css
  }
  manifest.apart.css = ['assets/view.css']
  manifest.home.css = ['assets/main.css']
  assert.deepEqual(check(true), [...views, ...ring])
  // A sheet reached through a shared file stops them all the same.
  manifest.common.imports.push('sheet')
  assert.throws(() => check(false), /needs the file "sheet"/)
})

test('counts what Home loads without a tap, an address or a ring as Home, with all it needs', (t) => {
  const { directory, write, gzip, manifest, saveManifest } = splitFixture(t)
  const own = ['assets/main.js', 'assets/shared.js']
  write('assets/main.js', `import "./shared.js"
    export const open = () => import("./view.js")
    export const start = () => import("./tile.js")`)
  write('assets/tile.js', 'import "./helper.js"; export const more = () => import("./next.js"); export const open = () => import("./theme.js")')
  write('assets/tile.css', 'b {}')
  write('assets/helper.js', 'export const helper = 3')
  write('assets/next.js', 'export const next = 4')
  write('assets/theme.js', 'export const theme = 5')
  manifest['index.html'].dynamicImports.push('tile')
  manifest.tile = { file: 'assets/tile.js', src: 'src/views/NoticeControls.svelte', imports: ['helper'], css: ['assets/tile.css'], dynamicImports: ['next', 'theme'] }
  manifest.helper = { file: 'assets/helper.js', name: 'common' }
  manifest.next = { file: 'assets/next.js', src: 'src/views/Next.svelte' }
  manifest.theme = { file: 'assets/theme.js', src: 'src/views/Theme.svelte' }
  saveManifest()
  const { js, css, started, homeFiles, initialFiles, lazyFiles, onDemand } = checkBundle(directory)
  // The tile, what it needs and what it loads by itself. What it opens on a tap stays out.
  assert.equal(js, gzip(...own, 'assets/tile.js', 'assets/helper.js', 'assets/next.js'))
  assert.equal(css, gzip('assets/main.css', 'assets/tile.css'))
  assert.deepEqual([...started].map(([source, sizes]) => [source, sizes.js]), [
    ['src/views/NoticeControls.svelte', gzip('assets/tile.js', 'assets/helper.js')], ['src/views/Next.svelte', gzip('assets/next.js')],
  ])
  assert.ok(['assets/tile.js', 'assets/helper.js', 'assets/next.js'].every((file) => homeFiles.has(file) && !initialFiles.has(file) && !lazyFiles.has(file)))
  assert.deepEqual([...onDemand.keys()].sort(), ['assets/theme.js', 'assets/view.js'])
  // Together they break Home's limit, where each file alone does not.
  write('assets/shared.js', script(35_000).replace('value', 'shared'))
  checkBundle(directory)
  write('assets/next.js', script(35_000))
  assert.throws(() => checkBundle(directory), /Bundle js is/)
})

test('a file that a tap opens counts as Home once Home loads it by itself as well', (t) => {
  const { directory, write, gzip, manifest, saveManifest } = splitFixture(t)
  write('assets/main.js', 'export { shared } from "./shared.js"; export const open = () => import("./view.js"); export const start = () => import("./tile.js")')
  write('assets/tile.js', 'import "./view.js"; export {}')
  manifest.tile = { file: 'assets/tile.js', src: 'src/views/NoticeControls.svelte', imports: ['detail'] }
  saveManifest()
  const { js, lazyFiles } = checkBundle(directory)
  assert.equal(js, gzip('assets/main.js', 'assets/shared.js', 'assets/tile.js', 'assets/view.js', 'assets/child.js'))
  assert.equal(lazyFiles.size, 0)
})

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

function navigationFixture(t) {
  const split = splitFixture(t)
  const { write, manifest, saveManifest } = split
  manifest['index.html'].dynamicImports.push('room')
  manifest.detail.imports.push('index.html')
  manifest.room = { file: 'assets/room.js', src: 'src/views/Room.svelte', imports: ['index.html', 'child'], css: ['assets/room.css'] }
  write('assets/main.js', `
    export { shared } from "./shared.js"
    export const detail = () => import("./view.js")
    export const room = () => import("./room.js")
  `)
  write('assets/view.js', 'import "./main.js"; import "./child.js"')
  write('assets/room.js', 'import "./main.js"; import "./child.js"')
  write('assets/room.css', 'section {}')
  saveManifest()
  return split
}

function script(bytes) {
  return `export const value = "${randomBytes(bytes).toString('base64')}"`
}

test('a static cycle through Home excludes sibling loaders but charges shared lazy dependencies on both paths', (t) => {
  const { directory, write, gzip, input } = navigationFixture(t)
  write('assets/view.js', `import "./main.js"; import "./child.js"; ${script(35_000)}`)
  write('assets/room.js', `import "./main.js"; import "./child.js"; ${script(35_000)}`)
  const { initial, packaged, onDemand } = checkBundle(directory)
  assert.equal(initial.total, gzip('index.html', '.vite/manifest.json', 'assets/main.js', 'assets/main.css', 'assets/shared.js'))
  assert.equal(packaged.total, [...input.values()].reduce((sum, bytes) => sum + bytes, 0))
  assert.ok(packaged.js > 60_000)
  assert.equal(onDemand.size, 2)
  assert.equal(onDemand.get('assets/view.js').total, gzip('assets/view.js', 'assets/child.js', 'assets/view.css', 'assets/view.woff2'))
  assert.equal(onDemand.get('assets/room.js').total, gzip('assets/room.js', 'assets/child.js', 'assets/room.css'))
})

test('checks nested loaders independently and charges transitive eager dependencies and stylesheet imports', (t) => {
  const { directory, write, gzip, manifest, saveManifest } = navigationFixture(t)
  write('assets/main.js', 'export const open = () => import("./view.js")')
  write('assets/view.js', 'import "./main.js"; export const more = () => import("./room.js")')
  write('assets/child.js', 'export * from "./leaf.js"')
  write('assets/leaf.js', 'export const leaf = 1')
  write('assets/room.css', '@import "./leaf.css";')
  write('assets/leaf.css', 'button{}')
  manifest['index.html'].dynamicImports = ['detail']
  manifest.detail.dynamicImports = ['room']
  manifest.leaf = { file: 'assets/leaf.js' }
  saveManifest()
  const { onDemand } = checkBundle(directory)
  assert.equal(onDemand.get('assets/view.js').js, gzip('assets/view.js', 'assets/child.js', 'assets/leaf.js'))
  assert.equal(onDemand.get('assets/room.js').total, gzip('assets/room.js', 'assets/room.css', 'assets/leaf.css', 'assets/child.js', 'assets/leaf.js'))
  write('assets/room.css', `/*${randomBytes(17_000).toString('base64')}*/`)
  assert.throws(() => checkBundle(directory), /On-demand bundle css is .*room.js/)
})

test('separate loader branches keep their own eager dependencies and share unconditional imports', (t) => {
  const { directory, write, gzip, manifest, saveManifest } = navigationFixture(t)
  write('assets/main.js', `
    export const open = (room) => {
      import("./always.js")
      if (room) import("./room.js")
      else import("./view.js")
    }
  `)
  write('assets/always.js', 'export {}')
  manifest.always = { file: 'assets/always.js', src: 'src/views/Theme.svelte' }
  saveManifest()
  const { onDemand } = checkBundle(directory)
  assert.equal(onDemand.get('assets/always.js + assets/room.js').js, gzip('assets/always.js', 'assets/room.js', 'assets/child.js'))
  assert.equal(onDemand.get('assets/always.js + assets/view.js').js, gzip('assets/always.js', 'assets/view.js', 'assets/child.js'))
})

test('one gesture loading two chunks counts the union once and rejects combined excess', (t) => {
  const { directory, write, gzip } = navigationFixture(t)
  write('assets/main.js', 'export const open = () => Promise.all([import("./view.js"), import("./room.js")])')
  const { onDemand } = checkBundle(directory)
  assert.equal(onDemand.size, 1)
  assert.equal(onDemand.get('assets/room.js + assets/view.js').js, gzip('assets/room.js', 'assets/view.js', 'assets/child.js'))
  write('assets/view.js', script(34_000))
  write('assets/room.js', script(34_000))
  assert.throws(() => checkBundle(directory), /On-demand bundle js is .*room.js.*view.js/)
})

test('a Vite loader charges its preload table, including dependencies from another call site', (t) => {
  const { directory, write, gzip } = navigationFixture(t)
  const table = 'const __vite__mapDeps=(i,m=__vite__mapDeps,d=m.f||(m.f=["./room.js","./room.css"]))=>i.map(i=>d[i]);'
  write('assets/main.js', `${table}
    export const detail = () => import("./view.js")
    export const other = () => load(() => import("./view.js"), __vite__mapDeps([0,1]), import.meta.url)
  `)
  const { onDemand } = checkBundle(directory)
  assert.equal(onDemand.get('assets/view.js').js, gzip('assets/view.js', 'assets/room.js', 'assets/child.js'))
  write('assets/main.js', `${table} export const bad = () => load(() => import("./view.js"), __vite__mapDeps([2]), import.meta.url)`)
  assert.throws(() => checkBundle(directory), /Invalid bundle preload index/)
})

test('a list that stands beside the view charges its files, and each must be in the build', (t) => {
  const { directory, write, gzip } = navigationFixture(t)
  // With the address the names are relative to, and without it. A list in another call names no files.
  for (const rest of [', import.meta.url', '']) {
    const main = (needs) => write('assets/main.js', `export const detail = () => load(() => import("./view.js"), ${needs}${rest})\nexport const rows = pick(() => detail, [1, name])`)
    main('[`./view.js`, `./room.js`, `./room.css`]')
    const { onDemand } = checkBundle(directory)
    assert.equal(onDemand.get('assets/view.js').js, gzip('assets/view.js', 'assets/room.js', 'assets/child.js'))
    assert.equal(onDemand.get('assets/view.js').css, gzip('assets/view.css', 'assets/room.css'))
    main('[`./view.js`, `./gone.css`]')
    assert.throws(() => checkBundle(directory), /Missing or invalid bundle asset/)
    main('[`./view.js`, styles]')
    assert.throws(() => checkBundle(directory), /Invalid bundle asset reference/)
  }
})

test('a second HTML entry, top-level Vite imports and immediate imports stay on Home', (t) => {
  const { directory, write, manifest, saveManifest } = navigationFixture(t)
  write('index.html', '<script src="./assets/main.js"></script><script src="./assets/boot.js"></script>')
  write('assets/boot.js', 'load(() => import("./room.js"), [], import.meta.url); (() => import("./view.js"))()')
  manifest.boot = { file: 'assets/boot.js' }
  saveManifest()
  const { initialFiles, lazyFiles } = checkBundle(directory)
  assert.ok(initialFiles.has('assets/view.css') && initialFiles.has('assets/room.css'))
  assert.equal(lazyFiles.size, 0)
})

test('an incomplete or missing manifest reserves all output on Home', (t) => {
  const { directory, write } = splitFixture(t)
  write('assets/child.js', script(35_000))
  write('assets/shared.js', script(35_000))
  write('.vite/manifest.json', '{}')
  assert.throws(() => checkBundle(directory), /Bundle js is/)
  rmSync(join(directory, '.vite/manifest.json'))
  assert.throws(() => checkBundle(directory), /Bundle js is/)
})

test('enforces a separate packaged ceiling, defaulting to 150000 even with independently small loads', (t) => {
  const { directory, write } = splitFixture(t)
  write('assets/other.bin', randomBytes(80_000))
  write('assets/view.woff2', randomBytes(80_000))
  assert.throws(() => checkBundle(directory), /Packaged bundle total is .*limit 150000/)
  const { initial, packaged, onDemand } = checkBundle(directory, { packagedLimit: 170_000 })
  assert.equal(packaged.total, initial.total + onDemand.get('assets/view.js').total)
  assert.equal(checkBundle(directory, { packagedLimit: packaged.total }).total, packaged.total)
  assert.throws(() => checkBundle(directory, { packagedLimit: packaged.total - 1 }), /Packaged bundle total is/)
})

test('the packaged override cannot bypass the Home or navigation transfer limits', (t) => {
  const { directory, write } = splitFixture(t)
  const check = () => checkBundle(directory, { packagedLimit: 400_000 })
  write('assets/view.woff2', randomBytes(155_000))
  assert.throws(check, /On-demand bundle total is .*limit 150000/)
  write('assets/other.bin', randomBytes(155_000))
  assert.throws(check, /Bundle total is .*limit 150000/)
})

test('a dated exception accepts named sizes until its last day, and nothing beyond them', (t) => {
  const exception = {
    issue: 'https://github.com/owner/repo/issues/1', from: '2030-01-01', until: '2030-01-15', accepted: { homeJs: 70_000, package: 200_000 },
  }
  const directory = fixture(t)
  writeFileSync(join(directory, 'assets', 'large.js'), randomBytes(65_000))
  const accepted = acceptedSizes(exception, '2030-01-15')
  assert.throws(() => checkBundle(directory), /Bundle js is .*limit 60000/)
  const { excused } = checkBundle(directory, { accepted })
  assert.equal(excused.length, 1)
  assert.match(excused[0], /Bundle js is \d+ bytes gzip \(limit 60000\), accepted up to 70000/)
  assert.throws(() => checkBundle(directory, { accepted: acceptedSizes(exception, '2030-01-16') }), /Bundle js is/, 'it ends by itself')
  assert.throws(() => checkBundle(directory, { accepted: { homeJs: 65_000 } }), /Bundle js is/, 'an accepted size may not grow')
  // Styles, one load of Home and every other load keep their limits.
  writeFileSync(join(directory, 'assets', 'large.css'), randomBytes(17_000))
  assert.throws(() => checkBundle(directory, { accepted }), /Bundle css is/)
  for (const wrong of [undefined, {}, { ...exception, issue: 'later' }, { ...exception, until: undefined }, { ...exception, until: '2029-01-01' },
    { ...exception, accepted: { css: 1 } }, { ...exception, accepted: { homeJs: '70000' } }]) {
    assert.throws(() => acceptedSizes(wrong, '2030-01-02'), /Invalid size exception/)
  }
})

test('rejects invalid packaged limits', (t) => {
  const directory = fixture(t)
  for (const packagedLimit of [null, 0, -1, 1.5, NaN, Infinity, '150000']) {
    assert.throws(() => checkBundle(directory, { packagedLimit }), /positive packaged byte limit/)
  }
})
