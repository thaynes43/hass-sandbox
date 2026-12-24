import assert from 'node:assert/strict'
import { mkdtempSync, readdirSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { pathToFileURL } from 'node:url'
import { build, type Plugin } from 'vite'
import { ownExports, withoutExportHelper } from '../vite.config.ts'

const helper = 'c-!~{001}~.js'
const from = `import { t as __exportAll } from "./${helper}";\n`

test('the exports of a view stand as an object where Rolldown calls its helper', () => {
  assert.equal(
    ownExports(`import { a } from "./a.js";\n${from}var One_exports = /* @__PURE__ */ __exportAll({ default: () => One, undo: () => undo$1 });\nfunction One() {}`, helper),
    'import { a } from "./a.js";\nvar One_exports = /* @__PURE__ */ { get default() { return One }, get undo() { return undo$1 } };\nfunction One() {}',
  )
  for (const same of [
    'var plain = all({ default: () => One });',
    `${from}var one = __exportAll({ default: () => One }, 1);`,
    `${from}var one = __exportAll({ default: () => One() });`,
    `${from}var one = __exportAll({ default: (a) => a });`,
    `${from}var one = __exportAll({ ...rest });`,
    `${from}var one = __exportAll({ default: () => One }), two = __exportAll;`,
    `import { t as __exportAll, n as __toESM } from "./${helper}";\nvar one = __exportAll({ default: () => One });`,
    `import all, { t as __exportAll } from "./${helper}";\nvar one = __exportAll({ default: () => One }), two = all();`,
    // What it does not know may do more than give the helper.
    'import { t as __exportAll } from "./c-other.js";\nvar one = __exportAll({ default: () => One });',
  ]) assert.equal(ownExports(same, helper), same)
})

const made: Record<string, string> = {
  '/made/main.js': `globalThis.answers = async () => {
    const one = await import('/made/one.js'), two = await import('/made/two.js'), before = one.count
    const others = [await import('/made/three.js'), await import('/made/four.js')]
    one.add()
    return [before, one.count, one.default(), two.default(), Object.keys(one).sort(), Object.keys(two), others.map((other) => other.default())]
  }`,
  '/made/one.js': 'export let count = 1\nexport const add = () => { count += 1 }\nexport default () => `one ${count}`',
  '/made/three.js': `export default () => 'three'`,
  '/made/four.js': `export default () => 'four'`,
  '/made/two.js': `import { count } from '/made/one.js'\nexport default () => 'two ' + count`,
}

async function built(plugins: Plugin[], sourcemap = false): Promise<{ files: Map<string, string>; answers: unknown }> {
  const folder = mkdtempSync(join(tmpdir(), 'export-helper-'))
  await build({
    root: folder, configFile: false, logLevel: 'silent',
    build: {
      outDir: join(folder, 'dist'), target: 'chrome134', minify: 'terser', sourcemap, modulePreload: false, manifest: 'manifest.json',
      rolldownOptions: { input: '/made/main.js', output: {
        entryFileNames: '[name].mjs', chunkFileNames: '[name]-[hash].mjs', codeSplitting: { groups: [{ name: 'views', test: /(one|two)\.js$/ }, { name: 'others', test: /(three|four)\.js$/ }] },
      } },
    },
    plugins: [{ name: 'made', enforce: 'pre', resolveId: (id) => id in made ? id : undefined, load: (id) => made[id] }, ...plugins],
  })
  const files = new Map(readdirSync(join(folder, 'dist')).map((file) => [file.replace(/-.{8}\./, '.'), readFileSync(join(folder, 'dist', file), 'utf8')]))
  const page = Object.assign(globalThis, { answers: async (): Promise<unknown> => null })
  await import(pathToFileURL(join(folder, 'dist', 'main.mjs')).href)
  return { files, answers: await page.answers() }
}

test('the views give out the same, also a value that changes later, and the file of the helper is gone', async () => {
  const plain = await built([]), panel = await built([withoutExportHelper()])
  assert.deepEqual(plain.answers, [1, 2, 'one 2', 'two 2', ['add', 'count', 'default'], ['default'], ['three', 'four']])
  assert.deepEqual(panel.answers, plain.answers)
  assert.deepEqual([...plain.files.keys()].sort(), ['main.mjs', 'manifest.json', 'others.mjs', 'rolldown-runtime.mjs', 'views.mjs'])
  assert.deepEqual([...panel.files.keys()].sort(), ['main.mjs', 'manifest.json', 'others.mjs', 'views.mjs'])
  assert.ok([...panel.files.values()].every((text) => !text.includes('rolldown-runtime')))
})

test('the file of the helper stays while another file uses it in a way of its own', async () => {
  const other: Plugin = { name: 'other', enforce: 'post', renderChunk: (code) => code.includes('three') ? `${code}\nglobalThis.helper = __exportAll` : null }
  const plain = await built([]), panel = await built([other, withoutExportHelper()])
  assert.deepEqual(panel.answers, plain.answers)
  assert.deepEqual([...panel.files.keys()].sort(), [...plain.files.keys()].sort())
})

test('a build with source maps stays as it is', async () => {
  const plain = await built([], true), panel = await built([withoutExportHelper()], true)
  assert.ok([...plain.files.keys()].some((name) => name.endsWith('.map')))
  assert.deepEqual(panel.files, plain.files)
})
