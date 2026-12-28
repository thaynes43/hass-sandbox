import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { svelte } from '@sveltejs/vite-plugin-svelte'
import { parse, VERSION } from 'svelte/compiler'
import ts from 'typescript'
import { build } from 'vite'
import { DOORS, FACTS, FIXED, FOR_UNMOUNT, proofCode, REVIEWED, svelteRuntime, trimmed, UNCALLED, uncalled } from '../svelte-runtime.ts'

const root = join(import.meta.dirname, '..')
const source = (file: string) => readFileSync(join(root, 'node_modules/svelte/src/internal', file), 'utf8')

/** Builds one component the way the panel is built, and gives the code. */
async function built(component: string, { version = VERSION, proof = false, lib = false } = {}): Promise<string> {
  const made: Record<string, string> = { '/made/main.js': `import { mount } from 'svelte'\nimport One from '/made/One.svelte'\nmount(One, { target: document.body })`, '/made/One.svelte': component }
  const result = await build({
    root, configFile: false, logLevel: 'silent',
    build: { write: false, target: 'chrome134', minify: false, modulePreload: false, ...(lib ? { lib: { entry: '/made/main.js', formats: ['es'] } } : { rolldownOptions: { input: '/made/main.js' } }) },
    plugins: [{ name: 'made', enforce: 'pre', resolveId: (id) => id in made ? id : undefined, load: (id) => made[id] }, svelte({ configFile: false }), svelteRuntime(version, proof)],
  })
  const [first] = [result].flat()
  assert.ok('output' in first)
  return first.output.map((file) => file.type === 'chunk' ? file.code : '').join('\n')
}

test('the lists were read from the installed version of Svelte, and another one stops the build', async () => {
  // The panel's Svelte changed. The first comment of svelte-runtime.ts says what to do before you change REVIEWED.
  assert.equal(REVIEWED, VERSION)
  assert.equal(JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')).devDependencies.svelte, REVIEWED)
  await assert.rejects(built('<p>One</p>', { version: '5.999.0' }), /was read from Svelte 5\.61\.0, and this is 5\.999\.0/)
})

test('each place is still in Svelte, and what the lists make of a file is whole', () => {
  for (const file of new Set([...FACTS, ...FIXED].map(([name]) => name).concat(Object.keys(DOORS), Object.keys(UNCALLED)))) {
    for (const proof of [false, true]) {
      const { diagnostics } = ts.transpileModule(trimmed(file, source(file), proof), { reportDiagnostics: true, fileName: 'file.js', compilerOptions: { allowJs: true, target: ts.ScriptTarget.ESNext } })
      assert.deepEqual(diagnostics?.map(({ messageText }) => messageText), [], file)
    }
  }
  assert.throws(() => trimmed('client/reactivity/batch.js', 'export let batch_values = null;'), /no longer has/)
  // A longer name that ends or starts like one on the lists is another one.
  const each = source('client/dom/blocks/each.js')
  for (const other of ['undone.length === length', 'done.length === lengths', 'row.done.length === length']) {
    assert.ok(trimmed('client/dom/blocks/each.js', `${each}\nif (${other}) {}`).includes(other), other)
  }
})

test('a method that is left out may not be reached in any way', () => {
  for (const code of ['batch.settled()', 'batch?.settled()', 'batch?.settled?.()', "batch['settled']", 'const { is_ready } = b; b.is_ready']) assert.match(code, uncalled)
  for (const code of ['Promise.allSettled(rows)', 'rows.unsettled()', 'row.settled_at', '"settled"']) assert.doesNotMatch(code, uncalled)
  // Svelte itself reaches them by name only, so the look at the built files finds every use.
  for (const file of Object.keys(UNCALLED)) assert.doesNotMatch(source(file), /\b(?:this|batch|boundary|current_batch)\[/)
})

test('the way to unmount goes, and what mounts the page stays', () => {
  const files = [...new Set(FOR_UNMOUNT.map(([file]) => file))]
  const [render, events, effects] = files.map((file) => trimmed(file, source(file)))
  assert.equal(files.length, 3)
  assert.doesNotMatch(render, /stop_listening\?\.|mounted_components\.set/)
  assert.match(render, /var stop_listening = renderer\s+\? null\s+: listen_to_delegated_events\(.*\);\s+\}\);\s+return component;\n\}/)
  assert.match(events, /root_event_handles\.add\(event_handle\);\n\}/)
  assert.match(effects, /export function component_root\(fn\) \{\n\tBatch\.ensure\(\);\n\tcreate_effect\(ROOT_EFFECT \| EFFECT_PRESERVED, fn\);\n\}/)
  // An effect root of its own can still be ended.
  assert.match(effects, /export function effect_root\(fn\) \{[^}]*return \(\) => \{\s+destroy_effect\(effect\);/)
})

test('a test bundle can still take its views down, and the page cannot', async () => {
  const view = `<script>import { mount, unmount } from 'svelte'; const down = (one) => unmount(one)</script><button onclick={() => down(mount({}, { target: document.body }))}>One</button>`
  await assert.rejects(built(view), /needs Svelte's unmount/)
  assert.match(await built(view, { lib: true }), /mounted_components\.set\(component, unmount\)/)
})

test('a component that starts to use a feature which is left out stops the build', async () => {
  const uses = {
    transition: `<script>import { fade } from 'svelte/transition'; let on = $state(true)</script>{#if on}<p transition:fade onclick={() => on = false}>One</p>{/if}`,
    animation: `<script>import { flip } from 'svelte/animate'; let rows = $state([1, 2])</script>{#each rows as row (row)}<p animate:flip onclick={() => rows = []}>{row}</p>{/each}`,
    await_block: `<script>let { row } = $props()</script>{#await row}<p>One</p>{:then value}{value}{/await}`,
    eager: `<script>let row = $state(0)</script><button onclick={() => row++}>{$state.eager(row)}</button>`,
    get_abort_signal: `<script>import { getAbortSignal } from 'svelte'; let row = $state(0); $effect(() => { fetch('/' + row, { signal: getAbortSignal() }) })</script><button onclick={() => row++}>One</button>`,
    settled: `<script>import { settled } from 'svelte'; let row = $state(0)</script><button onclick={async () => { row++; await settled() }}>{row}</button>`,
    fork: `<script>import { fork } from 'svelte'; let row = $state(0)</script><button onclick={() => fork(() => { row++ })}>{row}</button>`,
    unmount: `<script>import { unmount } from 'svelte'; let { app } = $props()</script><button onclick={() => unmount(app)}>One</button>`,
    set_default_select_value: `<script>let { row } = $props()</script><select defaultValue={row}><option>1</option></select>`,
  }
  for (const [name, component] of Object.entries(uses)) await assert.rejects(built(component), new RegExp(`needs Svelte's ${name}, which`), name)
  for (const both of ['style="color: red" style:width="1px"', 'style="color: {row}" style:width="1px"', 'style={row} style:--width={row}', '{...row} style:width="1px"']) {
    await assert.rejects(built(`<script>let { row } = $props()</script><p style:color={row}>One</p><p ${both}>Two</p>`), /One\.svelte has style: beside style=/, both)
  }
  await assert.rejects(built('<script>let { row } = $props()</script><p style:color|important={row}>One</p>'), /One\.svelte has style:…\|important/)
  for (const many of ['multiple', 'multiple={row}', 'title="a > b" multiple']) await assert.rejects(built(`<script>let { row } = $props()</script><select ${many} value={row}><option>1</option></select>`), /One\.svelte has a <select multiple>/, many)
  await assert.rejects(built('<svelte:options runes /><script>let row = await Promise.resolve(1)</script>{row}'), /experimental\.async/)
  // And what the panel does use builds.
  const plain = await built(`<script>let on = $state(true), rows = $state.raw([1])</script>
    <svelte:boundary>{#if on}<p style:width="{rows.length}%">One</p>{/if}{#each rows as row (row)}<i>{row}</i>{/each}{#snippet failed()}<b>No</b>{/snippet}</svelte:boundary>
    <button style="color: red" onclick={() => { on = !on; rows = [2, 1] }}>Two</button><i style={on ? 'color: red' : ''}></i><i style:width="{rows.length}px"></i><select title="multiple" value={rows[0]}><option>1</option></select>`)
  assert.doesNotMatch(plain, /outrogroups !== null|transitions\.length > 0|strip comments|select_multiple|__defaultValue/)
})

test('a proof build compares every value on the list', async () => {
  const code = await built('<script>let on = $state(true)</script>{#each [1] as row (row)}{#if on}<p style:width="{row}%">One</p>{/if}{/each}<button onclick={() => on = !on}>Two</button>', { proof: true })
  for (const [file, name] of FIXED) assert.ok(trimmed(file, source(file), true).includes(`$$written["${file}: ${name}"] = ${name} = `), name)
  for (const [file, text] of FACTS) {
    const found = typeof text === 'string' ? text : source(file).match(text)![0]
    assert.ok(trimmed(file, source(file), true).includes(`$$same(${JSON.stringify(`${file}: ${found}`)}, `), String(text))
  }
  assert.match(code, /Not true of Svelte/)
  // The size checks know a proof build by this name and refuse it.
  assert.match(code, /__PANEL_SVELTE_PROOF__/)
  assert.doesNotMatch(await built('<p>One</p>'), /__PANEL_SVELTE_PROOF__/)

  // A wrong value empties the page and stops what was running.
  const page = { documentElement: { textContent: 'Home' } }
  const { $$same, $$keep, $$written, seen } = new Function('document', `${proofCode.replaceAll('export ', '')}; return { $$same, $$keep, $$written, seen }`)(page)
  assert.equal($$same('one', false, false), false)
  $$keep('two', null)
  $$written.two = null
  assert.deepEqual([...seen], [['one', 1], ['two', 1]])
  assert.equal(page.documentElement.textContent, 'Home')
  assert.throws(() => { $$written.two = new Map() }, /Not true of Svelte: two/)
  assert.equal(page.documentElement.textContent, 'Not true of Svelte: two')
  assert.throws(() => $$same('one', false, true), /Not true of Svelte: one/)
})

// With both, Svelte has to take the text of the attribute apart, and the build leaves that out.
test('no element has a style: directive beside a style attribute or a spread', () => {
  const mixed = (code: string) => {
    let found = false
    JSON.stringify(parse(code, { modern: true }).fragment, (_, node) => {
      const attributes = Array.isArray(node?.attributes) ? node.attributes as { type: string; name?: string }[] : []
      found ||= attributes.some(({ type }) => type === 'StyleDirective') && attributes.some(({ type, name }) => type === 'SpreadAttribute' || type === 'Attribute' && name === 'style')
      return node
    })
    return found
  }
  assert.ok(mixed('<p><b style="color: red" style:width="1px">One</b></p>'))
  assert.ok(mixed('{#if on}<b {...row} style:width="1px">One</b>{/if}'))
  assert.ok(!mixed('<p style="color: red"><b style:width="1px">One</b></p>'))
  const views = readdirSync(join(root, 'src'), { recursive: true, encoding: 'utf8' }).filter((file) => file.endsWith('.svelte'))
  assert.ok(views.length > 50)
  assert.deepEqual(views.filter((file) => mixed(readFileSync(join(root, 'src', file), 'utf8'))), [])
})
