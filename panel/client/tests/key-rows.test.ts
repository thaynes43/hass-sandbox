import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'

// The one row of keys in the client, as the gateway's `details.keys` describes it. Every name is made up.

let vite: ViteDevServer
let render: typeof import('svelte/server').render
let KeyRows: Component<Record<string, unknown>>
let drawing: unknown
before(async () => {
  vite = await createServer({ appType: 'custom', logLevel: 'error', server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  render = (await vite.ssrLoadModule('svelte/server')).render
  KeyRows = (await vite.ssrLoadModule('/src/views/KeyRows.svelte')).default
  const { createRawSnippet } = await vite.ssrLoadModule('svelte')
  drawing = createRawSnippet((path: () => string) => ({ render: () => `<svg><path d="${path()}"></path></svg>` }))
})
after(() => vite?.close())

/** Each button as `test id | label | pressed | busy | disabled | drawing`. */
function keys(rows: unknown[], asked?: Record<string, string>, more: Record<string, unknown> = { drawing }) {
  const html = render(KeyRows, { props: { rows, of: 'Hall', asked, press: () => {}, ...more } }).body.replaceAll(/<!--[^>]*-->/g, '')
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

test('a row is named for a screen reader with its device, and shows its own name only when it has one', () => {
  assert.match(keys([PRESET]).html, /role="group" aria-label="Preset of Hall"[\s\S]*<span[^>]*>Preset<\/span>/)
  const { html } = keys([{ all: [['louder', 'Louder']] }])
  assert.match(html, /role="group" aria-label="Hall"/)
  assert.doesNotMatch(html, /<span/)
})

test('a long row is closed behind its name and what it is at, and has the same keys', () => {
  const { html, buttons } = keys([{ ...PRESET, fold: true }])
  assert.match(html, /<details[^>]*><summary[^>]*>Preset<span[^>]*>Home<\/span><\/summary>/)
  assert.doesNotMatch(html, /<details[^>]* open/)
  assert.deepEqual(buttons, keys([PRESET]).buttons)
  assert.doesNotMatch(keys([{ ...PRESET, fold: true, now: null }]).html, /undefined|null/, 'a light that names no effect says nothing')
  assert.doesNotMatch(keys([PRESET]).html, /<details/)
})

test('without a way to draw, a key has its word alone', () => {
  assert.deepEqual(keys([{ all: [['louder', 'Louder', { draw: 'M5 12h14' }]] }], {}, {}).buttons, ['louder | Louder | - | false | false | '])
})

test('a label is text', () => assert.match(keys([{ op: 'source', all: [['0', '<b>One & two']] }]).html, /&lt;b>One &amp; two/))
