import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'
import type { Model } from '../src/core/protocol.ts'
import { readView } from '../src/core/view-model.ts'

// What a sheet shows before its own file has arrived (OP1451). Every reading here is made up.
const source = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
const START = 'let coming = $state.raw(true)'
const PAST = 'let past = $state.raw(false)'
const OWN = ['calendar', 'notifications', 'countdown', 'timers', 'weather', 'health', 'climate', 'music', 'garage', 'locks', 'lunch', 'schedule']

let vite: ViteDevServer
let Detail: Component
let render: typeof import('svelte/server').render
let stores: Record<'detail' | 'homeActs' | 'route' | 'view', { set: (value: unknown) => void }>
const waits = globalThis as { sheetComing?: boolean; sheetPast?: boolean }
Object.assign(globalThis, { document: { baseURI: 'https://panel.example/', activeElement: null, getElementById: () => null } })

before(async () => {
  const shell = { name: 'made-up-shell', enforce: 'pre' as const,
    resolveId: (id: string) => id.endsWith('/shell/runtime.ts') ? '\0shell' : undefined,
    load: (id: string) => id !== '\0shell' ? undefined : `
      import { writable } from '/src/core/store.ts'
      export const detail = writable(null), route = writable({ kind: 'home', label: 'Home' }), view = writable(null)
      export const now = writable(${Date.UTC(2031, 0, 6, 17)}), themeOpen = writable(false), homeActs = writable(false), foreground = writable(true)
      export const session = { state: writable({ epoch: 1, phase: 'live', available: true, stale: false, denied: false, model: {} }) }`,
    // The wait ends in the browser. Here the test says whether it has.
    transform: (code: string, id: string) => id.endsWith('/Detail.svelte')
      ? code.replace(START, 'let coming = $state.raw(globalThis.sheetComing)').replace(PAST, 'let past = $state.raw(!!globalThis.sheetPast)')
      : id.endsWith('/History.svelte') ? '<script>let { entry, title } = $props()</script><p data-past={entry.key}>{title}</p>' : undefined }
  // A plugin makes another configuration, and two of those side by side rebuild one cache under each other.
  vite = await createServer({ appType: 'custom', logLevel: 'error', cacheDir: 'node_modules/.vite-shell', plugins: [shell], server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  render = (await vite.ssrLoadModule('svelte/server')).render
  Detail = (await vite.ssrLoadModule('/src/views/Detail.svelte')).default
  stores = await vite.ssrLoadModule('/src/shell/runtime.ts') as typeof stores
})
after(() => vite?.close())

const raw = (group: string, kind: string, state = 'on', more = {}) => ({ label: 'Made up', group, kind, state, attributes: {}, ...more })
const board = { a: raw('timers', 'timer', 'idle', { timerSlot: 1 }), b: raw('timers', 'input_boolean', 'off', { timerSlot: 1 }) }

/** The names of the plain rows in the sheet of one group. */
function rows(coming: boolean, group: string, model: Model, { viewId = 'home', key }: { viewId?: string; key?: string } = {}): string[] {
  waits.sheetComing = coming
  stores.route.set({ kind: viewId === 'home' ? 'home' : 'room', label: 'Made up' })
  stores.view.set(readView(viewId, model))
  stores.detail.set({ title: 'Made up', group, ...key && { key } })
  const html = render(Detail).body
  assert.match(html, /data-testid="back"[^]*<h1/, 'the header is there from the first frame')
  return [...html.matchAll(/data-testid="detail-([^"]+)"/g)].map(([, name]) => name)
}

const reading = (group: string) => group === 'timers' ? board
  : { a: raw(group, group === 'music' ? 'media_player' : group === 'weather' ? 'weather' : 'sensor') }

test('a sheet with its own layout shows only its header while its file is on the way', () => {
  for (const group of OWN) assert.deepEqual(rows(true, group, reading(group)), [], group)
  // One player opened by itself has its own sheet in a room too.
  assert.deepEqual(rows(true, 'media', { a: raw('media', 'media_player') }, { viewId: 'rooms/shed', key: 'a' }), [])
})

test('the plain rows come when that file fails or is late', () => {
  for (const group of OWN) assert.ok(rows(false, group, reading(group)).includes('a'), group)
  // Every one of those files ends the wait when it fails, and one second ends it for all.
  const files = [...source.matchAll(/void import\('\.\/(\w+)\.svelte'\)\.then\(module => \1 = module\.default, \(\) => (.+)\)$/gm)]
  assert.deepEqual(files.filter(([, , failed]) => failed === 'coming = false').map(([, name]) => name).sort(), [
    'AccessDetail', 'CalendarAgenda', 'ClimateDetail', 'CountdownDetail', 'HealthDetail', 'NoticeDetail', 'NowPlaying', 'SchoolDetail', 'TimerDetail', 'WeatherDetail',
  ])
  assert.deepEqual(files.filter(([, , failed]) => failed !== 'coming = false').map(([, , failed]) => failed).sort(),
    ['boardFailed = true', 'cameraFailed = true', 'movieFailed = true', 'photoAsking = false'])
  assert.equal(source.split(START).length, 2)
  assert.match(source, /onMount\(\(\) => \{\s*setTimeout\(\(\) => \{ coming = false \}, 1000\)/)
})

test('where that layout does not apply the plain rows are there at once', () => {
  assert.deepEqual(rows(true, 'timers', { a: raw('timers', 'timer', 'idle') }), ['a'], 'timers that are not the board')
  assert.deepEqual(rows(true, 'music', { a: raw('music', 'media_player'), b: raw('music', 'media_player') }), ['a', 'b'], 'two players')
  assert.deepEqual(rows(true, 'photos', { a: raw('photos', 'sensor') }), ['a'])
  assert.deepEqual(rows(true, 'cameras', { a: raw('cameras', 'sensor') }), ['a'], 'a camera without a picture')
  // A list in a room, and one reading opened from a sheet.
  assert.deepEqual(rows(true, 'media', { a: raw('media', 'media_player') }, { viewId: 'rooms/shed' }), ['a'])
  assert.deepEqual(rows(true, 'health', { a: raw('health', 'sensor') }, { key: 'a' }), ['a'])
})

test('the last day has one part for each device, and a display that only looks has none for doors and locks', () => {
  assert.equal(source.split(PAST).length, 2)
  const group = (name: string, ...kinds: string[]) => Object.fromEntries(kinds.map((kind, at) => [kind, { ...raw(name, kind), label: `Made up ${at}` }]))
  const past = (name: string, model: Model, wall: boolean, more = {}) => {
    stores.homeActs.set(wall)
    waits.sheetPast = true
    try {
      rows(false, name, model, more)
      const html = render(Detail).body
      return [html.includes('data-testid="switch-history"'), ...[...html.matchAll(/data-past="([^"]+)"[^>]*>([^<]*)/g)].map(match => match.slice(1).join(' '))]
    } finally {
      waits.sheetPast = false
      stores.homeActs.set(false)
    }
  }
  // The helper that says what a lock was asked for is no device.
  const locks = group('locks', 'lock', 'input_text', 'binary_sensor', 'input_select')
  assert.deepEqual(past('locks', locks, true), [true, 'binary_sensor Made up 2', 'lock Made up 0'])
  assert.deepEqual(past('garage', group('garage', 'cover'), true), [true, 'cover Made up 0'])
  for (const [name, model] of [['locks', locks], ['garage', group('garage', 'cover')]] as const) assert.deepEqual(past(name, model, false), [false], name)
  assert.deepEqual(past('music', group('music', 'media_player'), false), [true, 'media_player Made up 0'])
  assert.deepEqual(past('health', group('health', 'sensor'), true), [false])
})
