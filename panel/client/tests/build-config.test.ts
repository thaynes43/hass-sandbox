import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { UserConfig } from 'vite'
import config, { chunkGroups, componentScope, usesDeepState } from '../vite.config.ts'

test('the build targets chrome134 and leaves out the modulepreload polyfill it does not need', () => {
  assert.equal(typeof config, 'function')
  const resolved = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  assert.equal(resolved.build?.target, 'chrome134')
  assert.deepEqual(resolved.build?.modulePreload, { polyfill: false })
})

test('only the initial graph is grouped, leaving sheets, rooms, chime and Diagnostics independent', () => {
  assert.deepEqual(chunkGroups, [{ name: 'panel-initial', tags: ['$initial'] }])
  const glance = readFileSync(new URL('../src/views/TimerGlance.svelte', import.meta.url), 'utf8')
  assert.ok(glance.replace(/\s+/g, '').includes(
    "if(import.meta.env.VITE_PANEL_CONTROLS==='1'&&ringing){voidimport('../core/timer-chime.ts')",
  ))
  assert.ok(!glance.includes("from '../core/timer-chime.ts'"))
  assert.ok(!glance.includes("import('../shell/runtime.ts')"))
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

// One such component anywhere puts Svelte's proxy, bindable property and snapshot code in the Home
// chunk, 900 or more gzip bytes. Use $state.raw with a replacement value, a callback in place of
// $bindable, and no default for an optional property.
test('no component needs deep state, so Home carries no proxy code', () => {
  const root = join(import.meta.dirname, '..', 'src')
  const components = readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(file => file.endsWith('.svelte'))
  assert.ok(components.length > 50)
  assert.deepEqual(components.filter(file =>
    usesDeepState(compile(readFileSync(join(root, file), 'utf8'), { filename: file, generate: 'client' }).js.code)), [])
})

test('scoped styles match the compiled component and cannot collide across lazy views', () => {
  const source = '<p>Row</p><style>p { color: blue }</style>'
  const cssHash = componentScope()
  const render = (filename: string) => {
    const { js, css } = compile(source, { filename, cssHash })
    const name = css?.code.match(/p\.(_s[0-9a-z]+)\s*\{/)?.[1]
    assert.ok(name)
    assert.ok(js.code.includes(name))
    return name
  }
  const room = render('src/views/Room.svelte')
  const school = render('src/views/SchoolDetail.svelte')
  assert.notEqual(room, school)
  assert.equal(render('src/views/Room.svelte'), room)
})
