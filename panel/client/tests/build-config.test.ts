import assert from 'node:assert/strict'
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { pathToFileURL } from 'node:url'
import { compile } from 'svelte/compiler'
import { build, type Plugin, type UserConfig } from 'vite'
import { trimmed } from '../svelte-runtime.ts'
import config, { asCalled, callsToLeaveOut, chunkGroups, collectEvents, componentScope, failuresOutside, mountOnly, onlyHydrates, storeKeys, templatesTogether, usesDeepState } from '../vite.config.ts'

test('the build targets chrome134 and leaves out the modulepreload polyfill it does not need', () => {
  assert.equal(typeof config, 'function')
  const resolved = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  assert.equal(resolved.build?.target, 'chrome134')
  assert.deepEqual(resolved.build?.modulePreload, { polyfill: false })
})

test('every built file has a name that the server serves', () => {
  const server = readFileSync(join(import.meta.dirname, '..', '..', 'runtime', 'serve.py'), 'utf8')
  const pattern = /^_ASSET = re\.compile\(r"(.+)"\)$/m.exec(server)?.[1]
  assert.ok(pattern)
  const { build } = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  const output = build?.rolldownOptions?.output as { chunkFileNames: string; assetFileNames(asset: { names: string[] }): string }
  const named = (rule: string, name: string) => rule.replace('[name]', name.replace(/\.\w+$/, '')).replace('[hash]', 'aB3_-xY9').replace('[extname]', /\.\w+$/.exec(name)?.[0] ?? '')
  for (const file of [
    ...['ConnectedRoom', 'sheet'].map(name => named(output.chunkFileNames, name)),
    ...['index.css', 'room-styles.css', 'sheet-styles.css', 'Roboto.woff2'].map(name => named(output.assetFileNames({ names: [name] }), name)),
  ]) {
    assert.match(file, /^assets\//)
    assert.match(file.slice(7), new RegExp(`^(?:${pattern})$`), file)
  }
})

test('what a view does when it cannot load stands behind the loader, also inside another view', () => {
  assert.equal(
    failuresOutside('void load(() => import("./a.js").then((n) => n.t).then((m) => ok(m), () => fail()), __VITE_PRELOAD__047d, import.meta.url);'),
    'void load(() => import("./a.js").then((n) => n.t), __VITE_PRELOAD__047d, import.meta.url).then((m) => ok(m), () => fail());',
  )
  assert.equal(
    failuresOutside('load(() => import("./a.js").then(() => load(() => import("./b.js").then(b, c), __VITE_PRELOAD__047d), d), __VITE_PRELOAD__047d)'),
    'load(() => import("./a.js"), __VITE_PRELOAD__047d).then(() => load(() => import("./b.js"), __VITE_PRELOAD__047d).then(b, c), d)',
  )
  for (const same of ['load(() => import("./a.js").then((m) => m.t), __VITE_PRELOAD__047d)', 'load(() => import("./a.js"), __VITE_PRELOAD__047d).then(a, b)', 'all(() => one().then(a, b), 2)']) {
    assert.equal(failuresOutside(same), same)
  }
})

// Builds a page of one lazy view with the Panel's own plugin, then opens the view as a browser would.
test('in the built files a view hears that its styles are missing, and opens when they come', async (t) => {
  const root = mkdtempSync(join(tmpdir(), 'panel-view-'))
  t.after(() => rmSync(root, { recursive: true }))
  writeFileSync(join(root, 'view.css'), '.view { color: red }')
  writeFileSync(join(root, 'view.js'), "import './view.css'\nexport default 'view'")
  writeFileSync(join(root, 'page.js'), "export const open = () => new Promise(tell => { void import('./view.js').then(module => tell(module.default), () => tell('failed')) })")
  const { plugins } = (config as (env: { command: 'build'; mode: string }) => UserConfig)({ command: 'build', mode: 'production' })
  const runtime = (plugins?.flat() as Plugin[]).find(plugin => plugin.name === 'panel-browser-runtime')
  assert.ok(runtime)
  await build({
    root, base: './', configFile: false, logLevel: 'error', plugins: [runtime],
    build: { target: 'chrome134', minify: 'terser', modulePreload: { polyfill: false }, rolldownOptions: {
      input: join(root, 'page.js'), preserveEntrySignatures: 'allow-extension', output: { entryFileNames: 'page.js', minify: true },
    } },
  })
  const asked: string[] = []
  let answer: 'onload' | 'onerror' = 'onerror'
  const link = () => ({ rel: '', href: '', remove() {}, onload() {}, onerror() {} })
  Object.defineProperty(globalThis, 'document', { configurable: true, value: {
    querySelectorAll: () => [], createElement: link, head: { append(file: ReturnType<typeof link>) {
      if (file.rel !== 'stylesheet') return
      asked.push(file.href.slice(file.href.lastIndexOf('.')))
      queueMicrotask(() => file[answer]())
    } },
  } })
  const { open } = await import(pathToFileURL(join(root, 'dist', 'page.js')).href) as { open: () => Promise<string> }
  assert.equal(await open(), 'failed')
  answer = 'onload'
  assert.equal(await open(), 'view')
  assert.deepEqual(asked, ['.css', '.css'])
})

// This reads the rules. `check:bundle` and `check:controls` prove the result on the built files.
test('Home, the first touch, the timers and the sheets group apart, leaving Theme, Diagnostics and the ring independent', () => {
  const [home, ...others] = [...chunkGroups].sort((a, b) => b.priority - a.priority)
  // Only Home's rule is a function.
  const groups = others as { name: string; priority: number; minShareCount?: number; test?: RegExp }[]
  const { test: inHome, ...rule } = home
  assert.deepEqual(rule, { name: 'panel-initial', priority: 4, tags: ['$initial'], includeDependenciesRecursively: false })
  assert.ok(groups.every(group => group.priority < home.priority), 'no group takes a module from Home')
  const groupOf = (file: string) => groups.find(({ test }) => test?.test('/panel/client/src/' + file))?.name
  // These load without the sheets, so a sheet that fails to load cannot stop them.
  for (const view of ['Theme', 'ConnectedRoom', 'Room']) assert.equal(groupOf(`views/${view}.svelte`), undefined, view)
  for (const view of ['Diagnostics', 'MusicAssistant']) assert.equal(groupOf(`views/${view}.svelte`), 'apart', view)
  // A display with a dressed palette loads Theme at once. It must not bring what waits for the first touch,
  // nor may the first touch bring the dresses. So the names come before that file.
  for (const dress of ['glass', 'christmas', 'princess']) assert.equal(groupOf(`styles/${dress}.css`), undefined, dress)
  assert.equal(groupOf('core/theme-choices.ts'), 'theme-names')
  assert.ok(groups.findIndex(group => group.name === 'theme-names') < groups.findIndex(group => group.name === 'common'))
  // The ring and its sound load together with Home once a timer runs, in one file that no sheet has a part in.
  for (const file of ['views/TimerAlarm.svelte', 'core/timer-chime.ts', 'core/timer-facts.ts', 'views/device-press.ts']) assert.equal(groupOf(file), 'timers', file)
  // Nor do they share a file with a sheet through the parts they have in common.
  // Every component imports all of Svelte's index, so the first group that holds one takes the form fields.
  const views = readdirSync(join(import.meta.dirname, '..', 'src', 'views')).filter(file => file.endsWith('.svelte'))
  assert.equal(groups.find(({ test }) => views.some(file => test?.test('/panel/client/src/views/' + file)))?.name, 'common')
  for (const file of ['views/Facts.svelte', 'shell/arrange.ts', 'core/layout-change.ts']) assert.equal(groupOf(file), 'common', file)
  // Home draws the speaker's controls by itself. What they do waits for a touch, and brings no sheet.
  // Every display with grants draws them, so they are packed with Home and not in a file of their own.
  assert.match(readFileSync(join(import.meta.dirname, '..', 'src', 'views', 'MusicGlance.svelte'), 'utf8'), /^ {2}import MusicTile from '\.\/MusicTile\.svelte'$/m)
  for (const name of ['card-actions', 'photo-play', 'timer-send', 'timer-actions', 'notice-share', 'notice-tile', 'music-home', 'music-sheet', 'music-volume']) {
    assert.equal(groupOf(`core/${name}.ts`), 'common', name)
  }
  for (const name of ['MusicTile.svelte', 'MusicDeck.svelte', 'VolumeSlider.svelte', 'MusicLaunch.svelte', 'volume-touch.ts']) {
    const text = readFileSync(join(import.meta.dirname, '..', 'src', 'views', name), 'utf8')
    for (const [, type, file] of text.matchAll(/import (type )?[^\n]*from '\.\.\/core\/([\w-]+)\.ts'/g)) {
      assert.ok(type || ['card-epoch', 'music-rest'].includes(file), `${name} loads ${file} with Home`)
    }
  }
  // Home keeps all it imports, but for the two Svelte modules that only a form field uses.
  const binding = (name: string) => `/panel/client/node_modules/svelte/src/internal/client/dom/elements/bindings/${name}.js`
  const takes = inHome as (id: string) => boolean
  for (const name of ['input', 'select']) {
    assert.ok(!takes(binding(name)), name)
    assert.equal(groups.find(({ test }) => test?.test(binding(name)))?.name, 'common', name)
  }
  for (const id of [binding('shared'), binding('size'), '/panel/client/src/main.ts', '/panel/client/src/core/select.js']) assert.ok(takes(id), id)
  // The editor and the timers it belongs to are one tap.
  for (const view of ['TimerDetail', 'CountdownDetail', 'CountdownEditor']) assert.equal(groupOf(`views/${view}.svelte`), 'board', view)
  const root = join(import.meta.dirname, '..', 'src')
  const sheets = readdirSync(join(root, 'views')).filter(file => ['day', 'status', 'media', 'board'].includes(groupOf('views/' + file) ?? ''))
  assert.ok(sheets.length > 10 && sheets.every(file => file.endsWith('.svelte')))
  // Two files of styles for all of them and the rooms, each whole group in one, so that no tap loads both.
  // Home and what loads without the sheets keep their own.
  const styled = (view: string) => groupOf(`views/${view}.svelte?svelte&type=style&lang.css`)
  for (const file of sheets) assert.equal(styled(file.slice(0, -7)), groupOf('views/' + file) === 'day' ? 'room-styles' : 'sheet-styles', file)
  for (const file of ['room', 'yard']) assert.equal(groupOf(`styles/${file}.css`), 'room-styles', file)
  for (const view of ['CalendarBrowser', 'CalendarEditor', 'Room', 'RoomBank', 'RoomEdit', 'DeviceTile', 'DeviceDetail', 'ColorWheel']) assert.equal(styled(view), 'room-styles', view)
  for (const view of ['Detail', 'FactCard', 'EntryControls', 'Slider', 'History', 'ConnectedRoom', 'TimerAlarm', 'Theme', 'Diagnostics']) {
    assert.equal(styled(view), undefined, view)
  }
  // Only the speaker's sheet still has these buttons. In a file of their own their styles took twice the bytes.
  const users = readdirSync(join(root, 'views')).filter(file => /from '\.\/DeviceActions\.svelte'/.test(readFileSync(join(root, 'views', file), 'utf8')))
  assert.deepEqual([users, styled('DeviceActions')], [['MusicControls.svelte'], 'sheet-styles'])
  assert.deepEqual(groups.filter(group => !group.test), [{ name: 'sheet', priority: 2, minShareCount: 2 }])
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

test('the build leaves out only calls that do nothing on a page that no server rendered', () => {
  // This reads the installed Svelte, so an update that gives one of them more to do fails here and in the build.
  assert.deepEqual(callsToLeaveOut(), ['$.reset', '$.next', '$.remove_input_defaults', '$.replay_events', '$.remove_textarea_child'])
  const installed = (file: string) => readFileSync(join(import.meta.dirname, '..', 'node_modules/svelte/src/internal/client', file), 'utf8')
  const changed = (file: string, from: string, to: string) => () => callsToLeaveOut(name => {
    const code = installed(name)
    assert.ok(name !== file || code.includes(from), from)
    return name === file ? code.replace(from, to) : code
  })
  assert.doesNotThrow(changed('dom/hydration.js', 'export function reset(node) {', 'export function reset(node, more) {'))
  assert.throws(changed('dom/hydration.js', 'export function reset(node) {', 'export function reset(node) { release(node);'), /Svelte's reset may do more than hydrate/)
  assert.throws(changed('dom/hydration.js', 'export function next(', 'export function step('), /Svelte's next may do more/)
  assert.throws(changed('dom/elements/misc.js', 'if (hydrating && get_first_child(dom) !== null)', 'if (get_first_child(dom) !== null)'), /Svelte's remove_textarea_child may do more/)
  // The components call what the index names. That must be the function that was read.
  assert.throws(changed('index.js', "'./dom/hydration.js'", "'./dom/mounting.js'"), /Svelte's reset may do more/)
  for (const [body, idle] of [
    ['if (!hydrating) return; node = value', true],
    ['if (hydrating) { node = value }', true],
    ['if (hydrating && node !== null) { node = value }', true],
    ['node = value; if (!hydrating) return', false],
    ['if (!hydrating) return value', false],
    ['if (!hydrating) { node = value; return }', false],
    ['if (hydrating) { node = value } release(node)', false],
    ['if (hydrating) { node = value } else { release(node) }', false],
    ['if (hydrating || node !== null) { node = value }', false],
    ['if (node && hydrating) { node = value }', false],
    ['if (!mounting) return', false],
  ] as const) assert.equal(onlyHydrates(`export function act(value) { ${body} }`, 'act'), idle, body)
  // What a parameter runs comes before the question.
  for (const [parameter, idle] of [['count = 1', true], ['count = take()', false], ['{ count }', false]] as const) {
    assert.equal(onlyHydrates(`export function act(${parameter}) { if (!hydrating) return }`, 'act'), idle, parameter)
  }
  assert.equal(onlyHydrates('export function other() { if (!hydrating) return }', 'act'), false)
})

test('a view keeps what a mounted page needs of its templates and nodes', () => {
  assert.equal(mountOnly('const a = $.from_html(`<p class="</b>">a\\`</i><b> </b></p>`), b = $.from_html(`<!> <br/>`, 1), c = $.from_html(`</p>` + rest)'),
    'const a = $.from_html(`<p class="</b>">a\\`</i><b> `), b = $.from_html(`<!> <br/>`, 1), c = $.from_html(`</p>` + rest)')
  assert.equal(mountOnly('$.sibling($.child(p, true), 2, true); $.only_child(q, true); $.only_child(q); $.first_child(f, true); $.child(p, more); child(p, true)'),
    '$.sibling($.child(p), 2); $.child(q); $.child(q); $.first_child(f); $.child(p, more); child(p, true)')
  // The list of slots goes, wherever it stands. What a view passes stays, a snippet of that name in a text too.
  assert.equal(mountOnly('Card(a, { title, children: ($$anchor) => b(), $$slots: { default: true } }); Row(a, { row, $$slots: { row: true }, $$legacy: true }); c("$$slots: {}")'),
    'Card(a, { title, children: ($$anchor) => b() }); Row(a, { row, $$legacy: true }); c("$$slots: {}")')
  for (const reads of ['<slot />', '{#if $$slots.head}<b></b>{/if}']) {
    const { code } = compile(reads, { filename: 'Old.svelte', generate: 'client' }).js
    assert.throws(() => mountOnly(code), /Pass a snippet instead/, reads)
  }
  // A button needs its type only in a form. The words of a text and the other fields keep theirs.
  assert.equal(mountOnly('$.from_html(`<button class="a > b" type="button" aria-label="x">type="button" </button><input type="button"/><button type="button" disabled> </button>`)'),
    '$.from_html(`<button class="a > b" aria-label="x">type="button" </button><input type="button"/><button disabled> `)')
  const form = '$.from_html(`<div><form><button type="button">One`)'
  assert.throws(() => mountOnly(form), /in a form/)
  assert.equal(mountOnly(form, false), form, 'a test bundle may have one, and keeps the types')
  for (const tag of ['"form"', '{tag}']) {
    const { code } = compile(`<script>let { tag } = $props()</script><svelte:element this=${tag}><button type="button">{tag}</button></svelte:element>`, { filename: 'Any.svelte', generate: 'client' }).js
    assert.throws(() => mountOnly(code), /<svelte:element> may be a form/, tag)
    assert.match(mountOnly(code, false), /<button type="button">/)
  }
  // Every view, with nothing but these four gone.
  const root = join(import.meta.dirname, '..', 'src')
  let ends = 0
  let lists = 0
  let types = 0
  for (const file of readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(name => name.endsWith('.svelte'))) {
    const { code } = compile(readFileSync(join(root, file), 'utf8'), { filename: file, generate: 'client' }).js
    const plain = (text: string) => text.replace(/(?:<\/[\w-]+>)+`(?=[,)])/g, () => { ends += 1; return '`' })
      .replaceAll('$.only_child(', '$.child(').replace(/(\$\.(?:child|first_child|sibling)\((?:[^()]|\([^()]*\))*), true\)/g, '$1)')
      .replace(/,\s*\$\$slots: \{[^{}]*\}/g, () => { lists += 1; return '' })
      .replace(/(<button\b[^<>]*?) type="button"/g, (_, before) => { types += 1; return before })
    assert.equal(plain(mountOnly(code)), plain(code), file)
  }
  assert.ok(ends > 300)
  assert.ok(lists > 0)
  assert.ok(types > 100)
})

test('a handler is called with its event, and a snippet has defaults only where one may be missing', () => {
  assert.equal(asCalled("$.delegated('click', a, function (...$$args) {\n\t$$props.act.stop?.apply(this, $$args);\n});\n$.event('blur', a, function (...$$args) {\n\t(on() ? stop : undefined)?.apply(this, $$args);\n});\n$.event('focus', a, (e) => go(e));"),
    "$.delegated('click', a, ($$event) => $$props.act.stop?.($$event));\n$.event('blur', a, ($$event) => (on() ? stop : undefined)?.($$event));\n$.event('focus', a, (e) => go(e));")
  assert.throws(() => asCalled("$.event('blur', a, function (...$$args) { $.apply(() => stop, this, $$args); });"), /Revalidate the handlers/)
  const row = 'const row = ($$anchor, name = $.noop, more = $.noop, note = () => 1) => {};\n'
  // The least that any place passes counts, and a place that hands the snippet on may pass nothing.
  assert.equal(asCalled(row + 'row(a, () => 1, () => 2, () => 3);'), row.replaceAll(' = $.noop', '') + 'row(a, () => 1, () => 2, () => 3);')
  assert.equal(asCalled(row + 'row(a, () => 1, () => 2); if (b) row(c, () => 1);'), row.replace('name = $.noop', 'name') + 'row(a, () => 1, () => 2); if (b) row(c, () => 1);')
  for (const same of ['row(a);', 'row(a, () => 1, () => 2); $.snippet(b, () => row, () => 1);', 'row(a, () => 1, () => 2); Card(b, { get row() { return row; } });', 'row(a, () => 1, () => 2); Card(b, { row });', 'row(...list);', '']) {
    assert.equal(asCalled(row + same), row + same, same)
  }
  // In every view: no handler reads `this`, and what is left out was passed at each place that draws the snippet.
  const root = join(import.meta.dirname, '..', 'src')
  let handlers = 0, defaults = 0
  for (const file of readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(name => name.endsWith('.svelte'))) {
    const source = readFileSync(join(root, file), 'utf8')
    const { code } = compile(source, { filename: file, generate: 'client' }).js
    const short = asCalled(code)
    handlers += code.split('...$$args').length - short.split('...$$args').length
    defaults += code.split(' = $.noop').length - short.split(' = $.noop').length
    assert.doesNotMatch(short, /\$\$args/, file)
    assert.doesNotMatch(source.replace(/<style>[^]*<\/style>|\/\/.*|<!--[^]*?-->/g, ''), /(?<![\w$'"> -])this(?:\.|\[|,|\))/, file)
  }
  assert.ok(handlers > 20)
  assert.ok(defaults > 40)
  // The proof build cannot see what follows. A handler may also stand in a script file: TypeScript lets it read `this`
  // only if it says so. And no style or script may look for the `type="button"` that the build takes away.
  const reads = /\(\s*this\s*:|\[\s*type\s*=\s*["']?button|\.type\s*[!=]==?\s*["']button/
  for (const one of ['function go(this: HTMLElement) {', 'button[type="button"] {', "closest('[type=button]')", "if (node.type === 'button')"]) assert.match(one, reads)
  for (const file of readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(name => /\.(?:svelte|ts|css)$/.test(name))) {
    assert.doesNotMatch(readFileSync(join(root, file), 'utf8'), reads, file)
  }
})

test('a Set and an iterator that a view takes apart give their values', async () => {
  // What the build makes of a row of `{#each}` and of `$derived`, with Svelte's own `to_array` after the build's cuts.
  const view = `<script>const ages = new Map([['front', 1], ['back', 2]]); const [first, second] = $derived(ages.keys())</script>
    <p>{first},{second}</p>{#each [new Set(['left', 'right']), ['up', 'down'], ages.values()] as [one, two]}<p>{one},{two}</p>{/each}`
  const code = storeKeys(asCalled(mountOnly(compile(view, { filename: 'Pairs.svelte', generate: 'client' }).js.code)))
  const file = 'shared/utils.js'
  const utils = readFileSync(join(import.meta.dirname, '..', 'node_modules/svelte/src/internal', file), 'utf8')
  const { to_array } = await import(`data:text/javascript,${encodeURIComponent(trimmed(file, utils))}`)
  const shown: string[] = []
  const runtime: Record<string, unknown> = {
    to_array, derived: (make: () => unknown) => { let made: unknown; return () => made ??= make() }, get: (made: () => unknown) => made(),
    each: (_node: unknown, _flags: number, rows: () => unknown[], _key: unknown, draw: (anchor: null, row: () => unknown) => void) => rows().forEach(row => draw(null, () => row)),
    template_effect: (draw: () => void) => draw(), set_text: (_node: unknown, text: string) => shown.push(text),
  }
  const $ = new Proxy(runtime, { get: (known, name: string) => known[name] ?? (() => () => null) })
  new Function('$', `${code.replace(/^import .*$/gm, '').replace('export default function Pairs', 'return function Pairs')}`)($)(null, {})
  assert.deepEqual(shown.sort(), ['1,2', 'front,back', 'left,right', 'up,down'])
})

test('a component keeps its stores by number, one number for each', () => {
  assert.equal(storeKeys("const $now = () => $.store_get(now, '$now', $$stores), $live = () => $.store_get(live, '$live', $$stores);\n$.store_unsub(now = other, '$now', $$stores); say('$now', stores);"),
    "const $now = () => $.store_get(now, 0, $$stores), $live = () => $.store_get(live, 1, $$stores);\n$.store_unsub(now = other, 0, $$stores); say('$now', stores);")
  const root = join(import.meta.dirname, '..', 'src')
  let reads = 0
  for (const file of readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(name => name.endsWith('.svelte'))) {
    const { code } = compile(readFileSync(join(root, file), 'utf8'), { filename: file, generate: 'client' }).js
    const keys = new Map<string, string>()
    const names = [...code.matchAll(/(\w+), '(\$\w+)', \$\$stores\)/g)], numbers = [...storeKeys(code).matchAll(/(\w+), (\d+), \$\$stores\)/g)]
    assert.equal(names.length, numbers.length, file)
    names.forEach(([, , name = ''], at) => {
      const [, , number = ''] = numbers[at] ?? []
      assert.equal(keys.get(name) ?? number, number, file)
      keys.set(name, number)
    })
    assert.equal(new Set(keys.values()).size, keys.size, file)
    // Any other use of the names would have to change with them.
    assert.doesNotMatch(storeKeys(code), /'\$\w+'|\$\$stores\[/, file)
    reads += names.length
  }
  assert.ok(reads > 100)
})

test('one list names every event that a view hears at the root', () => {
  const heard = new Set<string>()
  assert.equal(collectEvents("a();\n\n$.delegate(['click']);", heard), 'a();\n\n')
  assert.equal(collectEvents("$.delegate([\n\t'pointerdown',\n\t'click'\n]);\nb();", heard), '\nb();')
  assert.deepEqual([...heard], ['click', 'pointerdown'])
  // What it cannot read stays, and so does a call that is made later.
  for (const code of ['$.delegate(names);', "$.delegate(['click', ...names]);", "  $.delegate(['input']);"]) assert.equal(collectEvents(code, heard), code)
  assert.equal(heard.size, 2)
  heard.clear()
  const root = join(import.meta.dirname, '..', 'src')
  const used = new Set<string>()
  for (const file of readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(name => name.endsWith('.svelte'))) {
    const code = collectEvents(compile(readFileSync(join(root, file), 'utf8'), { filename: file, generate: 'client' }).js.code, heard)
    assert.doesNotMatch(code, /\$\.delegate\(/, file)
    for (const [, name = ''] of code.matchAll(/\$\.delegated\(\s*'(\w+)'/g)) used.add(name)
  }
  assert.ok(used.has('click') && used.size > 5)
  assert.deepEqual([...heard].sort(), [...used].sort())
})

test('the templates of a file stand together, before Home is drawn', () => {
  const code = 'import { from_html } from "./a.js";\nvar one = /* @__PURE__ */ from_html(`<p>var two = from_html(\\`</p>`);\nfunction One() { one(); }\n' +
    'var two = from_html$1(`<b> `, 1);\nfunction Two() { two(); }\nvar other = from_html(text), third = from_html(`<i>`);\nmount(Two);\nexport { One };'
  const [one, two] = ['\nvar one = /* @__PURE__ */ from_html(`<p>var two = from_html(\\`</p>`);', '\nvar two = from_html$1(`<b> `, 1);']
  const without = code.replace(one, '').replace(two, '')
  assert.equal(templatesTogether(code, false), without.replace('\nexport', one + two + '\nexport'))
  assert.equal(templatesTogether(code, true), without.replace('\nfunction Two', one + two + '\nfunction Two'))
  for (const plain of ['', 'mount(App);']) for (const home of [true, false]) assert.equal(templatesTogether(plain, home), plain)
})

// Svelte resolves class={value} with clsx, which any one view would put into Home for all. In quotes
// the same string is set as it is.
test('a computed class is written in quotes, so Home carries no clsx', () => {
  const root = join(import.meta.dirname, '..', 'src')
  const resolves = (source: string) => compile(source, { filename: 'One.svelte', generate: 'client' }).js.code.includes('$.clsx(')
  assert.ok(resolves('<script lang="ts">let { a }: { a: string } = $props()</script><p class={a}></p>'))
  assert.ok(!resolves('<script lang="ts">let { a }: { a: string } = $props()</script><p class="{a}"></p>'))
  assert.deepEqual(readdirSync(root, { recursive: true, encoding: 'utf8' })
    .filter(file => file.endsWith('.svelte') && resolves(readFileSync(join(root, file), 'utf8'))), [])
})

// One such component anywhere puts Svelte's proxy, bindable property and snapshot code in the Home
// chunk, 900 or more gzip bytes. Use $state.raw with a replacement value, a callback in place of
// $bindable, no default for an optional property, and name each property taken from $props().
test('no component needs deep state, so Home carries no proxy code', () => {
  const root = join(import.meta.dirname, '..', 'src')
  const components = readdirSync(root, { recursive: true, encoding: 'utf8' }).filter(file => file.endsWith('.svelte'))
  assert.ok(components.length > 50)
  // Taking the properties as one object, or its rest, compiles to a proxy of its own.
  const proxied = (code: string) => usesDeepState(code) || /\$\.rest_props\(/.test(code)
  assert.ok(proxied(compile('<script lang="ts">const props: { a?: string } = $props()</script>{props.a}', { filename: 'One.svelte', generate: 'client' }).js.code))
  assert.deepEqual(components.filter(file =>
    proxied(compile(readFileSync(join(root, file), 'utf8'), { filename: file, generate: 'client' }).js.code)), [])
})

test('scoped styles match the compiled component and cannot collide across lazy views', () => {
  const source = '<p>Row</p><style>p { color: blue }</style>'
  const cssHash = componentScope()
  const render = (filename: string) => {
    const { js, css } = compile(source, { filename, cssHash })
    const name = css?.code.match(/p\.(_[a-zA-Z]{1,2})\s*\{/)?.[1]
    assert.ok(name)
    assert.ok(js.code.includes(name))
    return name
  }
  const room = render('src/views/Room.svelte')
  const school = render('src/views/SchoolDetail.svelte')
  assert.notEqual(room, school)
  assert.equal(render('src/views/Room.svelte'), room)
  // Each component with styles has a name of its own, and nobody writes a class like it by hand.
  const views = readdirSync(join(import.meta.dirname, '..', 'src'), { recursive: true, encoding: 'utf8' }).filter(file => /\.(svelte|css)$/.test(file))
    .map(file => ({ file: `src/${file}`, code: readFileSync(join(import.meta.dirname, '..', 'src', file), 'utf8') }))
  const styled = views.filter(({ file, code }) => file.endsWith('.svelte') && code.includes('<style'))
  assert.ok(styled.length > 52)
  assert.equal(new Set(styled.map(({ file }) => render(file))).size, styled.length)
  for (const { file, code } of views) assert.doesNotMatch(code, /(?:\.|class:|class="(?:[^"]* )?)_[a-zA-Z]{1,2}(?![\w-])/, file)
})
