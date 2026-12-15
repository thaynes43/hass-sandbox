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
  return render(Feature, { props: { model } }).body
    .replace(/<!--.*?-->/gs, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
}

assert.deepEqual(cases.map(row => row.case), ['ready', 'unavailable', 'error', 'mismatch'])
const labels = ['3 items', 'Unavailable', 'Error', '4 items']
for (const [i, row] of cases.entries()) {
  assert.ok(visible(row.adapter).includes(labels[i]), row.case)
  assert.ok(visible(row.native).includes(i === 3 ? '3 items' : labels[i]), row.case)
}
for (const model of [null, { status: 'ready', count: true }, { status: 'ready', count: 100 }]) {
  assert.ok(visible(model).includes('Error'))
}
console.log('Generated feature passed both sources and retained the adapter on mismatch')
