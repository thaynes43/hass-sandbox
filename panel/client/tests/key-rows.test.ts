import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'

// The one row of keys in the client, as the gateway's `details.keys` describes it. Every name is made up.

let vite: ViteDevServer
let render: typeof import('svelte/server').render
let KeyRows: Component<Record<string, unknown>>
before(async () => {
  vite = await createServer({ appType: 'custom', logLevel: 'error', server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  render = (await vite.ssrLoadModule('svelte/server')).render
  KeyRows = (await vite.ssrLoadModule('/src/views/KeyRows.svelte')).default
})
after(() => vite?.close())

/** Each button as `test id | label | pressed | busy | disabled | drawing`. */
function keys(rows: unknown[], asked?: Record<string, string>) {
  const html = render(KeyRows, { props: { rows, of: 'Hall', asked, press: () => {} } }).body.replaceAll(/<!--[^>]*-->/g, '')
  const buttons = [...html.matchAll(/<button([^>]*)>([\s\S]*?)<\/button>/g)].map(([, tag, inside]) => {
    const read = (name: string) => tag.match(new RegExp(`${name}="([^"]*)"`))?.[1]
    return [read('data-testid'), inside.replaceAll(/<svg[\s\S]*<\/svg>/g, '').trim(), read('aria-pressed') ?? '-', read('aria-busy'),
      / disabled/.test(tag), inside.match(/ d="([^"]+)"/)?.[1] ?? ''].join(' | ')
  })
  return { html, buttons }
}
const PRESET = { op: 'preset', name: 'Preset', now: 'home', all: [['home', 'Home'], ['away', 'Away']] }

test('a choice shows where the device is, and what was asked in its place until it says so', () => {
  assert.deepEqual(keys([PRESET]).buttons, ['preset-home | Home | true | false | false | ', 'preset-away | Away | false | false | false | '])
  assert.deepEqual(keys([PRESET], { preset: 'away' }).buttons, ['preset-home | Home | false | false | false | ', 'preset-away | Away | true | true | false | '])
  assert.deepEqual(keys([PRESET], { fan: 'away' }).buttons, keys([PRESET]).buttons, 'what was asked of another row is not its own')
})

test('a device that is at none of its choices presses none', () => {
  for (const now of ['temp', null, undefined]) assert.ok(keys([{ ...PRESET, now }]).buttons.every(key => key.includes('| false | false | false')))
})

test('keys of different commands say each whether they are on, asked or cannot be pressed', () => {
  const row = { all: [['quieter', 'Quieter', { draw: 'M5 12h14', off: true }], ['mute', 'Mute', { on: true, with: { on: false } }], ['shuffle', 'Shuffle', { on: false }], ['louder', 'Louder']] }
  assert.deepEqual(keys([row], { louder: 'louder' }).buttons, [
    'quieter | Quieter | - | false | true | M5 12h14', 'mute | Mute | true | false | false | ', 'shuffle | Shuffle | false | false | false | ', 'louder | Louder | - | true | false | ',
  ])
})

test('a row where several can be on says it of each, and what was asked does not show as done', () => {
  const group = { op: 'group', name: 'Group', now: null, all: [['a1', 'Study', { on: true, with: { at: 1, on: false } }], ['b2', 'Porch', { on: false, with: { at: 2, on: true } }], ['c3', 'Attic', { on: false, off: true }]] }
  const [study, porch, attic] = ['group-a1 | Study | true | false | false | ', 'group-b2 | Porch | false | false | false | ', 'group-c3 | Attic | false | false | true | ']
  assert.deepEqual(keys([group]).buttons, [study, porch, attic])
  assert.deepEqual(keys([group], { group: 'b2' }).buttons, [study, porch.replace('false | false | false', 'false | true | false'), attic])
})

test('a second line says what the press will do, and belongs to the name of the key', () => {
  const { html } = keys([{ op: 'group', name: 'Group', now: null, all: [['a1', 'Study', { on: false, says: 'Stops its own <music>' }], ['b2', 'Porch', { on: false }]] }])
  assert.match(html, /Study<span[^>]*>Stops its own &lt;music><\/span>\s*<\/button>/)
  assert.equal(html.match(/&lt;music/g)?.length, 1)
})

test('a row is named for a screen reader with its device, and shows its own name only when it has one', () => {
  assert.match(keys([PRESET]).html, /role="group" aria-label="Preset of Hall"[\s\S]*<span[^>]*>Preset<\/span>/)
  const { html } = keys([{ all: [['louder', 'Louder']] }])
  assert.match(html, /role="group" aria-label="Hall"/)
  assert.doesNotMatch(html, /<span/)
})

test('a long row is closed behind its name and what it is at', () => {
  const { html, buttons } = keys([{ ...PRESET, fold: true }])
  assert.match(html, /<button[^>]* aria-expanded="false"[^>]*>\s*Preset<span[^>]*>Home<\/span>/)
  assert.equal(buttons.length, 1, 'its keys are drawn when it is opened')
  assert.doesNotMatch(keys([{ ...PRESET, fold: true, now: null }]).html, /undefined|null/, 'a light that names no effect says nothing')
  assert.doesNotMatch(keys([PRESET]).html, /aria-expanded/)
})

test('a label is text', () => assert.match(keys([{ op: 'source', all: [['0', '<b>One & two']] }]).html, /&lt;b>One &amp; two/))
