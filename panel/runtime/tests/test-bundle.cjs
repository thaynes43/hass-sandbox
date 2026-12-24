// Build a test-only entry in memory without adding a route or a shipped asset.
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { resolve } = require('node:path')
const { pathToFileURL } = require('node:url')

/**
 * Vite leaves out the styles of a component that is not used. app-styles.ts brings Detail.svelte for its styles alone:
 * the rules that every sheet shares, its width among them. Without them a suite measures a sheet that no display shows.
 */
const sharedStyles = {
  name: 'shared-sheet-styles',
  transform: {
    order: 'post',
    handler: (code, id) => /\/Detail\.svelte\?.*type=style/.test(id) ? { code, map: null, meta: { vite: { cssScopeTo: undefined } } } : null,
  },
}

async function script(entry) {
  const root = resolve('panel/client')
  const { createRequire } = require('node:module')
  const fromClient = createRequire(resolve(root, 'package.json'))
  const { build } = await import(pathToFileURL(fromClient.resolve('vite')))
  // Mount the complete Room against isolated stores. Never substitute a
  // transport or include the lazy detail chunks in any other build.
  const pilot = entry === 'pilot-driver.ts'
  // These two operate the rooms' own controls, which the viewer build leaves out.
  const controls = pilot || entry === 'device-driver.ts'
  const config = await build({
    root, logLevel: 'error', plugins: [sharedStyles],
    ...(controls && { define: { 'import.meta.env.VITE_PANEL_CONTROLS': '"1"' } }),
    ...(pilot && { resolve: { alias: { '../shell/runtime.ts': resolve(root, 'tests/pilot/runtime.ts') } } }),
    build: {
      write: false, minify: false,
      ...(pilot && { rolldownOptions: { output: { codeSplitting: false } } }),
      lib: { entry: resolve(root, 'tests', entry), formats: ['iife'], name: 'lab' },
    },
  })
  const outputs = (Array.isArray(config) ? config : [config]).flatMap((result) => result.output)
  const code = outputs.filter(item => item.type === 'chunk')
  assert.equal(code.length, 1)
  assert.deepEqual(code[0].imports, [])
  const css = outputs.filter(item => item.fileName.endsWith('.css')).map(item => item.source).join('\n')
  const source = readFileSync(resolve(root, 'tests', entry), 'utf8')
  if (source.includes("'./app-styles.ts'")) assert.ok(css.includes('.sheet-handle'), 'the rules that every sheet shares are in this bundle')
  return { js: code[0].code, css }
}

module.exports = { script }
if (require.main === module) throw new Error('This file only helps other checks. It runs nothing by itself.')
