import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'
import { readBoard } from '../src/core/board-actions.ts'

// The automation rows as first drawn (OP1437). Every reading here is made up.

let vite: ViteDevServer
let render: typeof import('svelte/server').render
let Schedule: Component<Record<string, unknown>>
before(async () => {
  // A test says which settings somebody has opened.
  const plugin = { name: 'made-up-opened', enforce: 'pre' as const, transform(code: string, id: string) {
    if (!id.endsWith('BoardSchedule.svelte')) return code
    for (const [from, to] of [['$state.raw<BoardAuto | undefined>()', '$state.raw<BoardAuto | undefined>(globalThis.boardOpened)'], ['$state.raw<Record<string, Setting>>({})', '$state.raw<Record<string, Setting>>(globalThis.boardOpened?.settings ?? {})']]) {
      assert.ok(code.includes(from), from)
      code = code.replace(from, to)
    }
    return code
  } }
  // A plugin makes another configuration, and two of those side by side rebuild one cache under each other.
  vite = await createServer({ appType: 'custom', logLevel: 'error', cacheDir: 'node_modules/.vite-opened', plugins: [plugin], server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  // The page and the renderer must share one copy of Svelte.
  render = (await vite.ssrLoadModule('svelte/server')).render
  Schedule = (await vite.ssrLoadModule('/src/views/BoardSchedule.svelte')).default
})
after(() => vite?.close())

const taps = globalThis as { boardOpened?: unknown }
const NOW = Date.parse('2031-01-06T17:00:00Z')
const token = (char: string) => char.repeat(24)
const auto = (patch: Record<string, unknown>) => ({ auto: 'weather', name: 'Weather', about: 'Made-up words', show: 'Show 30 s', off: 'Turn off and remove?', frame: null, rev: token('c'), on: true, next: NOW / 1000 + 3600, settings: { ttl_minutes: 60 }, fields: [{ key: 'ttl_minutes', label: 'Time on the board', min: 1, max: 1440, unit: 'min' }], ...patch })
/** `opened` is the one whose settings somebody has opened. */
function rows(autos: unknown[], locked = false, opened?: unknown) {
  taps.boardOpened = opened
  const read = readBoard({
    board: { rev: token('a'), source: 'clock', frame: null, sleeping: false, manual: false }, library: null, creators: ['Guest'], art: null, grants: ['schedule'], autos,
  })
  // Drawing the rows never sends anything.
  const { body } = render(Schedule, { props: { read, now: NOW, locked, run: () => assert.fail('sent') } })
  return [...body.matchAll(/<article[\s\S]*?<\/article>/g)].map(([row]) => row)
}

test('each automation says whether it is on and when it shows next, beside its own controls', () => {
  const [weather, art, other] = rows([
    auto({}), auto({ auto: 'art', name: 'Art library', on: false }), auto({ auto: 'made-up', name: 'Made up', next: NOW / 1000 - 60 }),
  ])
  assert.match(weather, /On · next Jan 6, 1:00\sPM · 1:00:00 left/)
  // An automation that is off has no next time to promise, and a time already past is not one.
  assert.match(art, />Off</)
  assert.doesNotMatch(art, /next|left/)
  assert.match(other, />On</)
  assert.doesNotMatch(other, /next|Expired|undefined/)
  for (const [row, name, turn] of [[weather, 'Weather', 'off'], [art, 'Art library', 'on']]) {
    for (const label of [`${name}: Show 30 s`, `${name} settings`, `Turn ${turn} ${name}`]) assert.ok(row.includes(`aria-label="${label}"`), label)
  }
})

test('each automation shows its example and says what it does', () => {
  const [plain, drawn] = rows([auto({}), auto({ auto: 'art', frame: 'MADE UP'.padEnd(132) })])
  for (const row of [plain, drawn]) assert.match(row, /Made-up words/)
  assert.doesNotMatch(plain, /board-frame/)
  assert.match(drawn, /data-testid="board-frame"[^>]*aria-label="MADE UP"|aria-label="MADE UP"[^>]*data-testid="board-frame"/)
})

test('while a change is in progress nothing can be sent, but settings can be read', () => {
  const tags = (rows([auto({})], true)[0].match(/<button[^>]*>/g) ?? []).map(tag => [/aria-label="([^"]*)"/.exec(tag)?.[1], / disabled/.test(tag)])
  assert.deepEqual(tags, [['Weather: Show 30 s', true], ['Weather settings', false], ['Turn off Weather', true]])
})

test('quiet hours have no picture to show, only two times to set', () => {
  const quiet = auto({ auto: 'quiet', name: 'Quiet hours', show: '', off: 'Turn off?', next: null, settings: { from: '22:00', to: '06:00' }, fields: [{ key: 'from', label: 'From' }, { key: 'to', label: 'To' }] })
  const [row] = rows([quiet], false, quiet)
  assert.deepEqual([...row.matchAll(/<button[^>]*aria-label="([^"]*)"/g)].map(match => match[1]), ['Quiet hours settings', 'Turn off Quiet hours'])
  assert.deepEqual([...row.matchAll(/<label[^>]*>([^<]*)<input type="time" value="([^"]*)"/g)].map(match => match.slice(1)), [['From', '22:00'], ['To', '06:00']])
})
