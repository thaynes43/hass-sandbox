import assert from 'node:assert/strict'
import { mkdtempSync, readdirSync, readFileSync } from 'node:fs'
import { SourceMap } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { pathToFileURL } from 'node:url'
import { build, type BuildEnvironmentOptions, type Plugin } from 'vite'
import config, { exportNames, sharedNames } from '../vite.config.ts'

// Home, and two files that load later. They use the same words for other things wherever that is allowed.
const count = 130
const each = (text: (n: number) => string) => Array.from({ length: count }, (_, n) => text(n)).join('\n')
// More variables than there are letters, so that some get a name of two. One function has nothing from Home, the other one has.
const many = Array.from({ length: 200 }, (_, n) => `v${n}`).join(', ')
const made: Record<string, string> = {
  '/made/main.js': `import { f1 } from '/made/home.js'
    globalThis.answers = () => Promise.all([import('/made/one.js'), import('/made/two.js')]).then((all) => [f1(0), ...all.map((file) => file.default())])`,
  '/made/home.js': each((n) => `export let f${n} = (value) => { globalThis.calls.push(${n}); return value + ${n} }`),
  '/made/one.js': `import * as home from '/made/home.js'
    const tn = Date.now() && 1000, props = { tn, f3: 3, $t: 4 }
    const own = (${many}) => [${many}].reverse(), both = (${many}) => [${many}].map((value, n) => n ? value : home.f7(value) + home.f8(value) + home.f9(value))
    const values = Array.from({ length: 200 }, (empty, n) => n + Date.now() * 0)
    export default () => { globalThis.props = props; globalThis.lists = [own(...values), both(...values)]; const nn = (f5) => f5 + props.f3 + tn; let sum = nn(1) + nn(2); ${each((n) => `sum = home.f${n}(sum)`)}; return [...[sum, tn, 2].map((rn) => rn * 2 + nn(rn)), globalThis.lists.join()] }`,
  '/made/two.js': `import { ${Array.from({ length: count }, (_, n) => `f${count - 1 - n}`).join(', ')} } from '/made/home.js'
    const all = { ${Array.from({ length: count }, (_, n) => `f${n}`).join(', ')} }
    export default () => Object.entries(all).map(([name, f]) => name + ':' + f(0)).join() + typeof tn + \`\${f9(1)}\``,
}

async function built(plugins: Plugin[], output: object = {}): Promise<{ files: Map<string, string>; answers: unknown; calls: number[]; warned: string[] }> {
  const { terserOptions, rolldownOptions } = (await (config as (env: object) => { build: BuildEnvironmentOptions })({ mode: 'production', command: 'build' })).build
  const folder = mkdtempSync(join(tmpdir(), 'shared-names-')), warned: string[] = []
  const { minify } = rolldownOptions!.output as { minify: object }
  await build({
    root: folder, configFile: false, logLevel: 'silent',
    build: {
      outDir: join(folder, 'dist'), target: 'chrome134', minify: 'terser', terserOptions, modulePreload: false,
      rolldownOptions: { input: '/made/main.js', onLog: (_, log) => { warned.push(log.message) }, output: { minify, entryFileNames: '[name].mjs', chunkFileNames: '[name]-[hash].mjs', ...output } },
    },
    plugins: [{ name: 'made', enforce: 'pre', resolveId: (id) => id in made ? id : undefined, load: (id) => made[id] }, ...plugins],
  })
  const files = new Map(readdirSync(join(folder, 'dist')).map((file) => [file, readFileSync(join(folder, 'dist', file), 'utf8')]))
  const page = Object.assign(globalThis, { calls: [] as number[], answers: async (): Promise<unknown> => null })
  await import(pathToFileURL(join(folder, 'dist', 'main.mjs')).href)
  return { files, answers: await page.answers(), calls: page.calls, warned }
}
const imports = ({ files }: { files: Map<string, string> }, name: string) =>
  [...files].find(([file]) => file.startsWith(name))![1].match(/import\{([^}]*)\}/)![1].split(',').map((pair) => pair.split(' as '))

test('a lazy file calls what Home exports by its exported name, and does the same as before', async () => {
  const plain = await built([]), shared = await built([sharedNames()])
  assert.deepEqual(shared.answers, plain.answers)
  assert.deepEqual(shared.calls, plain.calls)
  assert.equal(shared.calls.length, 2 * count + 5)
  assert.deepEqual(shared.warned, plain.warned)
  // A function that has nothing from Home may give the names of exports to its own variables. The other one gives none that it calls.
  const lists = [...[...shared.files].find(([file]) => file.startsWith('one'))![1].matchAll(/\(((?:[\w$]+,){199}[\w$]+)\)=>/g)].map(([, names]) => names.split(','))
  assert.equal(lists.length, 2)
  for (const list of lists) assert.ok(list.some((name) => exportNames.includes(name)))
  // A word that a file uses for something else keeps a letter of its own there.
  for (const [file, own] of [['one', ['$t', 'nn', 'rn', 'tn']], ['two', ['tn']]] as const) {
    assert.ok(imports(plain, file).filter(([, letter]) => letter).length > count / 2)
    const names = imports(shared, file).filter(([name]) => exportNames.includes(name))
    assert.ok(names.length > 90)
    assert.deepEqual(names.filter(([, letter]) => letter).map(([name]) => name).sort(), own)
  }
})

test('with exports of other names the build only gets larger, and says so', async () => {
  const plain = await built([]), other = await built([sharedNames()], { minifyInternalExports: false })
  assert.deepEqual(other.answers, plain.answers)
  assert.deepEqual(other.calls, plain.calls)
  assert.match(other.warned.join(), /names exports in another way now/)
})

test('a source map still leads from a built file to its source', async () => {
  const { files } = await built([sharedNames()], { sourcemap: true })
  const [file, code] = [...files].find(([name]) => /^one.*\.mjs$/.test(name))!
  const at = code.indexOf('Date.now()'), map = new SourceMap(JSON.parse(files.get(`${file}.map`)!))
  const found = map.findEntry(code.slice(0, at).split('\n').length - 1, at - code.lastIndexOf('\n', at) - 1)
  assert.ok('originalLine' in found)
  assert.match(found.originalSource, /made\/one\.js$/)
  assert.equal(made['/made/one.js'].split('\n')[found.originalLine].slice(found.originalColumn, found.originalColumn + 4), 'Date')
})
