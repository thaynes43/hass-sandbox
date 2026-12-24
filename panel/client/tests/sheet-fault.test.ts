import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import type { ViewData } from '../src/core/view-model.ts'

// One open sheet, drawn on its own. The page's wiring needs a browser, so a stand-in gives what the sheet reads,
// and its parts are stand-ins too. The text card throws when the made-up reading says so.
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    const module = (source: string) => ({ format: 'module' as const, shortCircuit: true, source })
    if (pathname.endsWith('/shell/runtime.ts')) {
      return module(`import { writable } from '${new URL('../src/core/store.ts', import.meta.url).href}'
        export const session = { state: writable({ phase: 'live', viewId: 'home', requestedViewId: 'home', epoch: 1, available: true }) }
        export const [detail, notice, now, themeOpen, view] = [null, null, 0, false, null].map(writable)
        export const route = writable({ kind: 'home', viewId: 'home', label: 'Home' })
        export const [noteFault, version] = [() => {}, {}]`)
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    const source = pathname.endsWith('/FactCard.svelte')
      ? `<script>let { entry } = $props(); if (entry.label === 'Broken') throw new Error('made up')</script><p>{entry.label}</p>`
      : pathname.endsWith('/Detail.svelte') ? readFileSync(fileURLToPath(url), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
      : pathname.endsWith('/Lost.svelte') ? readFileSync(fileURLToPath(url), 'utf8')
      : '<i></i>'
    return module(compile(source, { filename: pathname, generate: 'server' }).js.code)
  },
})

async function sheet(label: string): Promise<string> {
  const { detail, view } = await import('../src/shell/runtime.ts')
  const { default: Detail } = await import('../src/views/Detail.svelte')
  const entry = { key: 'made_up', label, group: 'photos', kind: 'sensor', state: 'idle', attributes: {} }
  view.set({ viewId: 'home', entries: [entry], byGroup: { photos: [entry] }, skipped: 0 } satisfies ViewData)
  detail.set({ title: 'Photos', group: 'photos' })
  return render(Detail, { props: {}, transformError: (error: unknown) => error }).body
}

test('a fault in an open sheet takes its content only: the sheet can be closed, and Home stays', async () => {
  const whole = await sheet('Made-up frame')
  assert.match(whole, /Made-up frame/)
  assert.doesNotMatch(whole, /role="alert"/)

  // Without a boundary of its own this would throw out of the sheet, into Home or the room behind it.
  const broken = await sheet('Broken')
  assert.match(broken, /role="alert"[^]*Photos is unavailable[^]*Everything else keeps working\.[^]*>Try again<\/button>[^]*>Back to Home<\/button>/)
  assert.match(broken, /data-testid="back"[^]*Photos<\/h1>/)
  assert.doesNotMatch(broken, /made up/, 'the error stays in the console')
})

test('Timers and Countdown share a sheet, and each has a boundary of its own', () => {
  const source = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
  assert.match(source, /\{#key homeGroup\}\s*<svelte:boundary onerror=\{onContentFault\}>[^]*<\/svelte:boundary>\s*\{\/key\}/)
})
