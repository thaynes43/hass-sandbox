import assert from 'node:assert/strict'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { UserConfig } from 'vite'
import config, { componentScope, sheetEntry, usesDeepState } from '../vite.config.ts'

test('the build targets chrome134 and leaves out the modulepreload polyfill it does not need', () => {
  assert.equal(typeof config, 'function')
  const resolved = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  assert.equal(resolved.build?.target, 'chrome134')
  assert.deepEqual(resolved.build?.modulePreload, { polyfill: false })
})

test('on-demand sheets share a chunk and keep Diagnostics independent', () => {
  for (const controls of [false, true]) {
    const grouped = (name: string) => sheetEntry(`/panel/client/src/views/${name}.svelte`, controls)
    for (const name of ['CalendarAgenda', 'NoticeDetail', 'CountdownDetail', 'TimerDetail', 'BoardDetail', 'AccessDetail']) {
      assert.ok(grouped(name), name)
    }
    assert.equal(grouped('ConnectedRoom'), controls)
    assert.equal(grouped('PhotoSettings'), controls)
    for (const name of ['Diagnostics', 'Home', 'GroupCard', 'Detail']) assert.equal(grouped(name), false, name)
  }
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
