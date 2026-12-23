import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'
import { readBoard } from '../src/core/board-actions.ts'

// The Board controls as first drawn (OP1417). Every reading here is made up.

let vite: ViteDevServer
let render: typeof import('svelte/server').render
let Studio: Component<Record<string, unknown>>
before(async () => {
  vite = await createServer({ appType: 'custom', logLevel: 'error', server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  // The page and the renderer must share one copy of Svelte.
  render = (await vite.ssrLoadModule('svelte/server')).render
  Studio = (await vite.ssrLoadModule('/src/views/BoardStudio.svelte')).default
})
after(() => vite?.close())

const token = (char: string) => char.repeat(24)
const FRAME = 'MADE UP'.padEnd(132)
function draw(tab: string, board: Record<string, unknown> = {}, patch: Record<string, unknown> = {}, offline = false) {
  const first = readBoard({
    board: { rev: token('a'), shown: token('b'), source: 'clock', frame: FRAME, sleeping: false, manual: false, wrote: true, ...board },
    library: { message: 2, art: 1 }, art: null, grants: ['send', 'library', 'art', 'message', 'schedule'],
    autos: [{ auto: 'weather', name: 'Weather', rev: token('c'), on: true, next: null, settings: { ttl_minutes: 60 } }], ...patch,
  })
  assert.ok(first)
  // Drawing a tab never sends anything.
  return render(Studio, { props: { ask: () => assert.fail('asked'), first, tab, offline, now: 0 } }).body
}
const button = (html: string, name: string) => [...html.matchAll(/<button[^>]*>[\s\S]*?<\/button>/g)].map(([tag]) => tag).find(tag => tag.includes(name))

test('nothing can be sent until there is something to preview', () => {
  for (const tab of ['message', 'art', 'library', 'ai']) assert.match(button(draw(tab), 'Send to board') ?? '', / disabled/, tab)
  const art = { token: token('d'), subject: 'kite', frame: FRAME }
  assert.doesNotMatch(button(draw('ai', {}, { art }), 'Send to board') ?? 'disabled', /disabled/)
  assert.match(button(draw('ai', {}, { art }, true), 'Send to board') ?? '', / disabled/)
  assert.match(draw('ai', {}, { art: { ...art, frame: null } }), /could not be drawn/)
})

test('the screen says when a send will not behave as expected', () => {
  assert.doesNotMatch(draw('message'), /asleep|keeps its start time/)
  assert.match(draw('message', { sleeping: true }), /asleep/)
  assert.match(draw('message', { manual: true }), /keeps its start time/)
  assert.match(draw('message', { wrote: false }), /last write to the board failed/)
  assert.match(draw('ai'), /There is no preview\. It goes straight to the board\./)
})

test('AI and schedule controls follow what the gateway offers', () => {
  assert.doesNotMatch(draw('ai', {}, { grants: ['send', 'art'] }), /Write and show/)
  assert.doesNotMatch(draw('ai', {}, { grants: ['send', 'message'] }), /Make a picture/)
  const schedule = draw('schedule')
  assert.match(schedule, /Weather/)
  assert.match(button(schedule, 'Turn off') ?? '', /aria-label="Turn off Weather"/)
  assert.match(draw('schedule', {}, { autos: [] }), /No automations reported/)
})
