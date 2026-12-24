import assert from 'node:assert/strict'
import { mkdtempSync, readdirSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { build, type BuildEnvironmentOptions, type Plugin } from 'vite'
import config, { browserRuntime, viewNeeds } from '../vite.config.ts'

// Home, a sheet with two views in it, a room that draws one of them and opens the sheet, and the bell, which has no styles.
const style = (name: string) => `.${name} { color: ${name}; width: calc(1px * var(--${name})) }`
const made: Record<string, string> = {
  '/made/main.js': `import '/made/home.css'
    import { now } from '/made/home.js'
    globalThis.open = { sheet: () => import('/made/sheet.js').then((m) => m.default), room: () => import('/made/room.js'), bell: () => import('/made/bell.js'), now }`,
  '/made/home.js': `export const now = () => Date.now()`,
  '/made/shared.js': `import '/made/shared.css'
    import { now } from '/made/home.js'
    export const shared = () => ['shared', now()]`,
  '/made/sheet.js': `import '/made/sheet.css'
    import { shared } from '/made/shared.js'
    export default () => [shared(), import('/made/garage.js'), import('/made/locks.js'), import('/made/bell.js')]`,
  '/made/garage.js': `import '/made/garage.css'
    import { shared } from '/made/shared.js'
    export default () => ['garage', shared(), import('/made/locks.js'), import('/made/room.js')]`,
  '/made/locks.js': `import '/made/locks.css'
    import { shared } from '/made/shared.js'
    export default () => ['locks', shared()]`,
  '/made/room.js': `import '/made/room.css'
    import locks from '/made/locks.js'
    export default () => ['room', locks(), import('/made/sheet.js')]`,
  '/made/bell.js': `import { now } from '/made/home.js'
    export default () => ['bell', now()]`,
  ...Object.fromEntries(['home', 'shared', 'sheet', 'garage', 'locks', 'room'].map((name) => [`/made/${name}.css`, style(name)])),
}
// As in the Panel: the views of a sheet share a file, and so do their styles.
const groups = [
  { name: 'styles', priority: 2, test: /(garage|locks)\.css$/, includeDependenciesRecursively: false },
  { name: 'views', priority: 1, test: /(garage|locks)\.js$/, includeDependenciesRecursively: false },
]

async function built(plugins: Plugin[], options: BuildEnvironmentOptions = {}, sources: Record<string, string> = {}): Promise<Map<string, string>> {
  const { terserOptions, rolldownOptions } = (await (config as (env: object) => { build: BuildEnvironmentOptions })({ mode: 'production', command: 'build' })).build
  const folder = mkdtempSync(join(tmpdir(), 'view-needs-')), all = { ...made, ...sources }
  const { minify } = rolldownOptions!.output as { minify: object }
  await build({
    root: folder, base: './', configFile: false, logLevel: 'silent',
    build: {
      outDir: join(folder, 'dist'), target: 'chrome134', minify: 'terser', terserOptions, modulePreload: { polyfill: false }, ...options,
      rolldownOptions: {
        input: '/made/main.js', external: ['./elsewhere.js'],
        output: { minify, entryFileNames: 'assets/[name].js', chunkFileNames: 'assets/[name].js', assetFileNames: 'assets/[name][extname]', codeSplitting: { groups } },
      },
    },
    plugins: [{ name: 'made', enforce: 'pre', resolveId: (id) => id in all ? id : undefined, load: (id) => all[id] }, ...plugins],
  })
  return new Map(readdirSync(join(folder, 'dist/assets')).map((file) => [file, readFileSync(join(folder, 'dist/assets', file), 'utf8')]))
}

/** What each place that loads a view asks for, in either way of writing it: the file it stands in, the view, and the list. */
function asked(files: Map<string, string>): [file: string, view: string | undefined, needs: string[]][] {
  return [...files].sort(([a], [b]) => a < b ? -1 : 1).flatMap(([file, code]) => {
    const table = JSON.parse(/m\.f=(\[.*?\])/.exec(code)?.[1] ?? '[]') as string[]
    return [...code.matchAll(/(?:import\(`\.\/([\w-]+\.js)`\)|Promise\.resolve\(\))(?:(?!import\(|Promise\.).)*?,(?:__vite__mapDeps\(\[([\d,]*)\]\)|\[([^\]]*)\]|void 0),import\.meta\.url\)/gs)]
      .map(([, view, places, names]): [string, string | undefined, string[]] => [file, view,
        (places ? places.split(',').map((place) => table[Number(place)]!) : names ? names.split(',').map((name) => name.slice(1, -1)) : []).map((name) => name.replace('./', ''))])
  })
}

test('a view asks for the files that Vite names, in the same order, without those of Home', async () => {
  const vite = asked(await built([])), panel = await built([viewNeeds()]), own = ['main.js', 'main.css']
  assert.ok([...panel.values()].every((code) => !code.includes('__vite__mapDeps')))
  assert.deepEqual(asked(panel), vite.map(([file, view, needs]) => {
    const rest = needs.filter((name) => !own.includes(name))
    return [file, view, rest.length > 1 ? rest : []]
  }))
  // It is not a comparison of nothing: a view waits for the styles of all it draws, and first come those of what it uses.
  const lists = new Map(asked(panel).map(([file, view, needs]) => [`${file} ${view}`, needs]))
  assert.deepEqual(lists.get('main.js room.js'), ['room.js', 'views.js', 'shared.js', 'shared.css', 'styles.css', 'room.css'])
  assert.deepEqual(lists.get('sheet.js views.js'), ['views.js', 'shared.js', 'shared.css', 'styles.css'])
  assert.ok(vite.some(([, , needs]) => own.every((name) => needs.includes(name))))
  // The file that asks is there with all it has, also when the view uses it.
  assert.deepEqual(lists.get('views.js room.js'), ['room.js', 'room.css'])
  // A script that comes alone is asked for by its import(), and a view in the same file is there.
  assert.deepEqual(lists.get('main.js bell.js'), [])
  assert.deepEqual(lists.get('views.js undefined'), [])
})

test('the lists leave out where they are when the loader is in the same folder, and only then', async () => {
  const [loader] = [browserRuntime()].map(({ name, transform }): Plugin => ({ name, enforce: 'post', transform }))
  const named = await built([viewNeeds()]), near = await built([loader!, viewNeeds()])
  const calls = (files: Map<string, string>) => [...files.values()].join().match(/,import\.meta\.url\)/g)?.length ?? 0
  assert.equal(calls(near), 0)
  assert.ok(calls(named) > 5)
  // Home's script in another folder brings the loader there.
  const apart: Plugin = { name: 'apart', outputOptions: (options) => ({ ...options, entryFileNames: 'home/[name].js' }) }
  assert.ok(calls(await built([loader!, apart, viewNeeds()])) > 5)
  const without = (files: Map<string, string>) => asked(new Map([...files].map(([file, code]) => [file, code.replaceAll(/(\]),import\.meta\.url\)/g, '$1)').replaceAll('])', '],import.meta.url)')])))
  assert.deepEqual(without(near).filter(([, view]) => view), asked(named).filter(([, view]) => view))
})

test('a file with an import() of something else stays as Vite writes it, and so does a build with source maps', async () => {
  const sources = { '/made/room.js': `${made['/made/room.js']}\nexport const other = () => import('./elsewhere.js')` }
  const vite = await built([], {}, sources), panel = await built([viewNeeds()], {}, sources)
  assert.equal(panel.get('room.js'), vite.get('room.js'))
  assert.match(panel.get('room.js')!, /__vite__mapDeps/)
  assert.notEqual(panel.get('main.js'), vite.get('main.js'))
  assert.deepEqual(await built([viewNeeds()], { sourcemap: true }), await built([], { sourcemap: true }))
})
