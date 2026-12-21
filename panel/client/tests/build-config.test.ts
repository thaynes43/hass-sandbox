import assert from 'node:assert/strict'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { UserConfig } from 'vite'
import config, { usesDeepState } from '../vite.config.ts'

test('the build targets chrome134 and leaves out the modulepreload polyfill it does not need', () => {
  assert.equal(typeof config, 'function')
  const resolved = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  assert.equal(resolved.build?.target, 'chrome134')
  assert.deepEqual(resolved.build?.modulePreload, { polyfill: false })
})

test('only replacement state can use the smaller Svelte setter', () => {
  const component = (state: string) => compile(`
    <script>let value = ${state};</script>
    <button onclick={() => value = Object.assign({}, value)}>{value?.label}</button>
  `, { generate: 'client' }).js.code
  assert.equal(usesDeepState(component('$state.raw(null)')), false)
  assert.equal(usesDeepState(component('$state(null)')), true)
  assert.equal(usesDeepState(component('$state({ label: "Initial" })')), true)
  assert.equal(usesDeepState("import { set } from 'svelte/internal/client'; export { set };"), true)
})
