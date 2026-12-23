import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'

// The Board popup as a viewer sees it, and which tabs a display may open (OP1437). Every reading here is made up.

const NOW = Date.UTC(2031, 0, 6, 17)
const FRAME = 'MADE UP'.padEnd(132)
let vite: ViteDevServer
let render: typeof import('svelte/server').render
let Detail: Component<Record<string, unknown>>
let boardTabs: (can: (grant: string) => boolean) => [string, string, boolean, string?][]
before(async () => {
  // The page's own session needs a document. A viewer never asks it for anything.
  const session = { name: 'no-session', enforce: 'pre' as const,
    resolveId: (id: string) => id.endsWith('/card-actions.ts') ? '\0session' : undefined,
    load: (id: string) => id === '\0session' ? 'export const cardEpoch = () => 1; export const cardRequest = () => { throw new Error("asked") }' : undefined }
  vite = await createServer({ appType: 'custom', logLevel: 'error', plugins: [session], server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  render = (await vite.ssrLoadModule('svelte/server')).render
  const module = await vite.ssrLoadModule('/src/views/BoardDetail.svelte')
  Detail = module.default
  boardTabs = module.boardTabs
})
after(() => vite?.close())

function draw(status: Record<string, unknown> = {}, props: Record<string, unknown> = {}) {
  const raw = { kind: 'sensor', group: 'board', state: 'ok', boardStatus: {
    source: 'Calendar clock', expires: NOW / 1000 + 300, sleeping: false,
    sequence: [{ source: 'Weather', zone: 'pending' }], scheduled: [{ source: 'AI art', at: NOW / 1000 + 900 }, { source: 'Holidays', at: NOW / 1000 - 60 }], ...status,
  } }
  return render(Detail, { props: { frame: FRAME, raw, now: NOW, offline: false, more: () => {}, ...props } }).body.replaceAll(/<!--[^>]*-->/g, '')
}

test('a viewer sees the board, its source, time left and queue, and no way to change it', () => {
  const html = draw()
  assert.match(html, /On the board now[\s\S]*Calendar clock[\s\S]*5:00 left[\s\S]*data-testid="board-frame"/)
  assert.match(html, /Queue · 2/)
  assert.match(html, /Up next[\s\S]*Weather[\s\S]*1 · Pending<[\s\S]*Upcoming automations[\s\S]*AI art/)
  assert.doesNotMatch(html, /Holidays/, 'a time that has passed is not upcoming')
  assert.doesNotMatch(html, /board-tabs|board-studio|did not load|<input|<textarea/)
  assert.deepEqual([...html.matchAll(/<button[^>]*data-testid="([^"]+)"/g)].map(match => match[1]), ['board-info', 'board-queue'])
})

test('missing, sleeping and offline readings are said plainly', () => {
  assert.match(draw({ sleeping: true, wake: '7:30 AM' }), /class="warn[^"]*">Sleeping until 7:30 AM/)
  const offline = draw({}, { offline: true })
  assert.match(offline, /Last reported frame/)
  assert.doesNotMatch(offline, /On the board now|\bleft\b/)
  const empty = draw({ source: undefined, expires: undefined, sequence: undefined, scheduled: [] }, { frame: undefined })
  assert.match(empty, /No frame available/)
  assert.match(empty, /No expiry reported/)
  assert.match(empty, /Up next<\/h2> ?<p class="muted[^"]*">Unavailable/)
  assert.match(empty, /Nothing scheduled/)
})

test('each tab follows its own grant and a display without one gets only Now', () => {
  const ids = (...grants: string[]) => boardTabs(grant => grants.includes(grant)).map(([id]) => id)
  assert.deepEqual(ids(), [''])
  assert.deepEqual(ids('send'), ['', 'message', 'art'])
  assert.deepEqual(ids('art'), ['', 'ai'])
  assert.deepEqual(ids('message'), ['', 'ai'])
  assert.deepEqual(ids('library'), ['', 'library'])
  assert.deepEqual(ids('send', 'art', 'message', 'library', 'schedule'), ['', 'message', 'art', 'ai', 'library', 'schedule'])
})
