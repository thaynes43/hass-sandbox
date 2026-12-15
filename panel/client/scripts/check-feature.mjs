// Render the generated view with the actual gateway projections, offline.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { render } from 'svelte/server'
import { build } from 'vite'

const view = process.argv[2]
const cases = JSON.parse(readFileSync(0, 'utf8'))
const outDir = join(view, 'dist')
await build({
  configFile: false,
  plugins: [svelte()],
  build: {
    ssr: join(view, 'Feature.svelte'),
    outDir,
    rolldownOptions: { output: { entryFileNames: 'view.mjs' } },
  },
})
const { default: Feature } = await import(pathToFileURL(join(outDir, 'view.mjs')).href)

function visible(model) {
  const body = render(Feature, { props: { model } }).body.replace(/<!--.*?-->/gs, '')
  const values = [...body.matchAll(/<p\b[^>]* data-testid="sample-value"[^>]*>([^<]*)<\/p>/g)]
  assert.equal(values.length, 1)
  return values[0][1].trim()
}

assert.deepEqual(cases.map(row => row.case), ['ready', 'unavailable', 'error', 'mismatch'])
const labels = ['3 items', 'Unavailable', 'Error', '4 items']
for (const [i, row] of cases.entries()) {
  assert.equal(visible(row.adapter), labels[i], row.case)
  assert.equal(visible(row.native), i === 3 ? '3 items' : labels[i], row.case)
}
for (const count of [0, 1, 13, 99]) {
  assert.equal(visible({ status: 'ready', count }), count + (count === 1 ? ' item' : ' items'))
}
for (const model of [null, { status: 'ready', count: true }, { status: 'ready', count: 100 }]) {
  assert.equal(visible(model), 'Error')
}
console.log('Generated feature passed both sources and retained the adapter on mismatch')
