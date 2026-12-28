import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import postcss from 'postcss'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'

// The Board popup as a viewer sees it, and which tabs a display may open (OP1437). Every reading here is made up.

const NOW = Date.UTC(2031, 0, 6, 17)
const FRAME = 'MADE UP'.padEnd(132)
let vite: ViteDevServer
let render: typeof import('svelte/server').render
let Detail: Component<Record<string, unknown>>
let boardTabs: (can: (grant: string) => boolean) => [string, string, boolean, string?, string?][]
before(async () => {
  // The page's own session needs a document. A viewer never asks it for anything.
  const session = { name: 'no-session', enforce: 'pre' as const,
    resolveId: (id: string) => id.endsWith('/card-actions.ts') ? '\0session' : undefined,
    load: (id: string) => id === '\0session' ? 'export const cardEpoch = () => 1; export const cardRequest = () => { throw new Error("asked") }' : undefined }
  // A plugin makes another configuration, and two of those side by side rebuild one cache under each other.
  vite = await createServer({ appType: 'custom', logLevel: 'error', cacheDir: 'node_modules/.vite-session', plugins: [session], server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  render = (await vite.ssrLoadModule('svelte/server')).render
  const module = await vite.ssrLoadModule('/src/views/BoardDetail.svelte')
  Detail = module.default
  boardTabs = module.boardTabs
})
after(() => vite?.close())

/** What the program that keeps the board tells, as the gateway sends it to a display with controls. A viewer gets the rows, bare. */
const PLAN = {
  why: 'Right on time', tip: 'Tap a card to change it',
  keys: [['Skip this one', '', 'remove one'], ['No school today', 'No school today?', 'no_school']],
  rows: [{ id: 'made-up', name: 'Weather', note: 'Continues at 1:00 PM', does: ['show made-up', null, null, 'remove made-up'] }, { name: 'The board sleeps', note: '10:00 PM' }],
  all: [['Show it now', '', null], ['Sooner', '', null], ['Later', '', null], ['Remove', '', null], ['Clear the queue', 'Remove all that waits?', 'empty all']],
}
function draw(status: Record<string, unknown> = {}, props: Record<string, unknown> = {}) {
  const raw = { kind: 'sensor', group: 'board', state: 'ok', boardStatus: {
    source: 'Calendar clock', expires: NOW / 1000 + 300, sleeping: false,
    sequence: [{ source: 'Weather', zone: 'pending' }], scheduled: [{ source: 'AI art', at: NOW / 1000 + 900 }, { source: 'Holidays', at: NOW / 1000 - 60 }], ...status,
  } }
  return render(Detail, { props: { frame: FRAME, raw, now: NOW, offline: false, more: () => {}, ...props } }).body.replaceAll(/<!--[^>]*-->/g, '')
}

test('a viewer sees the board, its source, time left and queue, and no way to change it', () => {
  const html = draw()
  assert.match(html, /On the board now[\s\S]*Calendar clock[\s\S]*5 min left[\s\S]*data-testid="board-frame"/)
  assert.match(html, /Queue · 2/)
  assert.match(html, /Up next[\s\S]*Weather[\s\S]*1 · Pending<[\s\S]*Upcoming automations[\s\S]*AI art/)
  assert.doesNotMatch(html, /Holidays/, 'a time that has passed is not upcoming')
  assert.doesNotMatch(html, /board-tabs|board-studio|did not load|<input|<textarea/)
  assert.deepEqual([...html.matchAll(/<button[^>]*data-testid="([^"]+)"/g)].map(match => match[1]), ['board-info', 'board-queue'])
})

test('with the other program there is one list only, and no key without the tabs', () => {
  // The gateway sends one of the two. Were there both, the old one would stay away.
  const html = draw({ source: 'School day', now: 'School day, until 12:05 PM. Then Weather', plan: PLAN })
  assert.match(html, /On the board now · Right on time[\s\S]*School day[\s\S]*5 min left[\s\S]*Coming\sup[\s\S]*Weather<span class="muted[^"]*">Continues at 1:00 PM<[\s\S]*The board sleeps<span class="muted[^"]*">10:00 PM</)
  assert.doesNotMatch(html, /Up next|Upcoming automations|AI art|Queue ·|board-queue|board-schedule/)
  // Nothing to tap but what everybody has, and no word of keys that are not there.
  const bare = draw({ source: 'School day', plan: { why: '', keys: [], all: [], rows: PLAN.rows.map(({ name, note }) => ({ name, note })) } })
  assert.deepEqual([...bare.matchAll(/<button(?![^>]* disabled)[^>]*>([^<]*)/g)].map(match => match[1]), ['More info'])
  assert.match(bare, /On the board now<\/p>[\s\S]*School day[\s\S]*Weather<span class="muted[^"]*">Continues at 1:00 PM</)
  assert.doesNotMatch(html, /Skip|Remove|No school|Show it now|Clear the queue|Tap a card/)
})

test('missing, sleeping and offline readings are said plainly', () => {
  assert.match(draw({ sleeping: true, wake: '7:30 AM' }), /class="warn[^"]*">Sleeping until 7:30 AM/)
  const offline = draw({}, { offline: true })
  assert.match(offline, /Last reported frame/)
  assert.doesNotMatch(offline, /On the board now|\bleft\b/)
  // The flaps say why they are blank, and the line beneath does not say it again.
  const asleep = draw({ sleeping: true, wake: '7:30 AM' }, { frame: undefined, note: 'Sleeping until 7:30 AM' })
  assert.equal(asleep.match(/Sleeping until 7:30 AM/g)?.length, 2, 'one line, and the name of the picture')
  assert.match(asleep, /<span class="say[^"]*">Sleeping until 7:30 AM<\/span>/)
  const empty = draw({ source: undefined, expires: undefined, sequence: undefined, scheduled: [] }, { frame: undefined, note: 'No frame available' })
  assert.match(empty, /No frame available/)
  assert.match(empty, /No expiry reported/)
  assert.match(empty, /Up next<\/h2> ?<p class="muted[^"]*">Unavailable/)
  assert.match(empty, /Nothing scheduled/)
  assert.doesNotMatch(empty, /Show less|Show all/, 'an empty queue has nothing to fold')
})

test('each tab follows its own grant and a display without one gets only the queue', () => {
  const ids = (...grants: string[]) => boardTabs(grant => grants.includes(grant)).map(([id]) => id)
  assert.deepEqual(ids(), [''])
  assert.deepEqual(ids('send'), ['pic', 'message', 'art', ''])
  assert.deepEqual(ids('library'), ['library', ''])
  assert.deepEqual(ids('send', 'library', 'schedule'), ['pic', 'message', 'art', 'library', 'schedule', ''])
  // The three for everybody have a drawing, and the others stand back.
  assert.deepEqual(boardTabs(() => true).map(([, , , icon]) => !!icon), [true, true, true, false, false, false])
})

test('a selected or open control never looks like its neighbours', () => {
  const source = readFileSync(new URL('../src/views/BoardDetail.svelte', import.meta.url), 'utf8')
  const rules: { selector: string; background: string }[] = []
  postcss.parse(source.slice(source.indexOf('<style>') + 7, source.lastIndexOf('</style>'))).walkDecls('background', declaration => {
    const { selector } = declaration.parent as postcss.Rule
    if (/\.chip|\.calm|\[aria-/.test(selector)) rules.push({ selector, background: declaration.value })
  })
  // The plain chip comes first and adds no weight for what it leaves out, so the selected state wins.
  assert.deepEqual(rules.map(rule => rule.background), ['var(--high)', 'var(--selected)', 'none'])
  // A quiet one has no colour of its own, and leaves the chosen and the open ones theirs.
  assert.match(rules[2].selector, /\.calm:where\(:not\(\[aria-pressed='true'\], \[aria-expanded='true'\]\)\)/)
  assert.match(rules[0].selector, /\.chip:where\(:not\(/)
  for (const state of ['pressed', 'checked', 'expanded']) assert.ok(rules[1].selector.includes(`[aria-${state}='true']`), state)
})
