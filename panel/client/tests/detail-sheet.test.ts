import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'
import type { Model } from '../src/core/protocol.ts'
import { readView } from '../src/core/view-model.ts'
import { said } from './said.ts'

// What a sheet shows before its own file has arrived (OP1451). Every reading here is made up.
const source = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
const START = 'let coming = $state.raw(true)'
const LOST = 'let lost = $state.raw(false)'
const PAST = 'let past = $state.raw(false)'
const OWN = ['calendar', 'notifications', 'countdown', 'timers', 'weather', 'health', 'climate', 'music', 'garage', 'locks', 'lunch', 'schedule']

let vite: ViteDevServer
let Detail: Component
let render: typeof import('svelte/server').render
let stores: Record<'detail' | 'route' | 'view', { set: (value: unknown) => void }>
const waits = globalThis as { sheetComing?: boolean; sheetLost?: boolean; sheetPast?: boolean }
Object.assign(globalThis, { document: { baseURI: 'https://panel.example/', activeElement: null, getElementById: () => null } })

before(async () => {
  const shell = { name: 'made-up-shell', enforce: 'pre' as const,
    resolveId: (id: string) => /\/runtime\.ts$/.test(id) ? '\0shell' : undefined,
    load: (id: string) => id !== '\0shell' ? undefined : `
      import { writable } from '/src/core/store.ts'
      export const detail = writable(null), route = writable({ kind: 'home', label: 'Home' }), view = writable(null)
      export const now = writable(${Date.UTC(2031, 0, 6, 17)}), themeOpen = writable(false), foreground = writable(true)
      export const version = { fileLate() {}, again() {} }, notice = writable(null)
      export const session = { state: writable({ epoch: 1, phase: 'live', available: true, stale: false, denied: false, model: {} }) }`,
    // The wait ends in the browser. Here the test says whether it has.
    transform: (code: string, id: string) => id.endsWith('/Detail.svelte')
      ? code.replace(START, 'let coming = $state.raw(globalThis.sheetComing)').replace(LOST, 'let lost = $state.raw(!!globalThis.sheetLost)').replace(PAST, 'let past = $state.raw(!!globalThis.sheetPast)')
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

/** The sheet of one group, as text. */
function draw(coming: boolean, group: string, model: Model, { viewId = 'home', ...target }: { viewId?: string; key?: string; boardInfo?: boolean } = {}): string {
  waits.sheetComing = coming
  stores.route.set({ kind: viewId === 'home' ? 'home' : 'room', label: 'Made up' })
  stores.view.set(readView(viewId, model))
  stores.detail.set({ title: 'Made up', group, ...target })
  const html = render(Detail).body
  assert.match(html, /data-testid="back"/, 'the way back is there from the first frame')
  return html
}

/** Without what Svelte adds to it. */
const plain = (html: string) => html.replace(/<!--.*?-->| svelte-\w+/g, '')

/** The names of the plain rows in it. */
const rows = (...open: Parameters<typeof draw>): string[] => [...draw(...open).matchAll(/data-testid="detail-([^"]+)"/g)].map(([, name]) => name)

const reading = (group: string) => group === 'timers' ? board
  : { a: raw(group, group === 'music' ? 'media_player' : group === 'weather' ? 'weather' : 'sensor') }

test('a sheet with its own layout shows only its header while its file is on the way', () => {
  for (const group of OWN) assert.deepEqual(rows(true, group, reading(group)), [], group)
  // One player opened by itself has its own sheet in a room too.
  assert.deepEqual(rows(true, 'media', { a: raw('media', 'media_player') }, { viewId: 'rooms/shed', key: 'a' }), [])
})

test('the plain rows come when that file is late', () => {
  for (const group of OWN) assert.ok(rows(false, group, reading(group)).includes('a'), group)
  assert.equal(source.split(START).length, 2)
  assert.match(source, /onMount\(\(\) => \{\s*setTimeout\(\(\) => \{ coming = false \}, 1000\)/)
})

test('a sheet whose file is lost says so, offers another try and a way back, and nothing in place of its layout', () => {
  assert.equal(source.split(LOST).length, 2)
  const picture = { a: raw('cameras', 'camera', 'idle', { cameraRevision: 'a'.repeat(16) }) }
  const own: [string, Model][] = [...OWN, 'movies', 'board'].map(group => [group, reading(group)])
  waits.sheetLost = true
  try {
    for (const coming of [true, false]) for (const [group, model] of [...own, ['cameras', picture] as [string, Model]]) {
      const html = draw(coming, group, model)
      assert.match(html, /class="[^"]*\blost\b[^"]*" role="alert"[^]*<h2>(Made up|Family Calendar|Media &amp; Movies) is unavailable<\/h2>[^]*It could not be loaded\.[^]*>Try again<[^]*>Back to Made up</, group)
      assert.doesNotMatch(html, /Opening|Loading|data-testid="detail-/, group)
    }
    // A file that this sheet does not need takes nothing away.
    assert.deepEqual(rows(false, 'timers', { a: raw('timers', 'timer', 'idle') }), ['a'])
    assert.deepEqual(rows(false, 'photos', { a: raw('photos', 'sensor') }), ['a'])
    // More info on the board is made of the plain rows.
    assert.deepEqual(rows(false, 'board', reading('board'), { boardInfo: true }), ['a'])
  } finally {
    delete waits.sheetLost
  }
})

test('every file that a sheet asks for ends the wait: it comes, it fails, or ten seconds pass', () => {
  const files = [...source.matchAll(/void import\('\.\/(\w+)\.svelte'\)\.then\(module => \1 = module\.default, (.+)\)$/gm)].map(([, name, failed]) => [name, failed])
  assert.equal(files.length, source.match(/^ +void import\(/gm)?.length)
  assert.deepEqual(files.filter(([, failed]) => failed === 'lose).then(came').map(([name]) => name).sort(), ['AccessDetail', 'BoardDetail', 'CalendarAgenda', 'CameraDetail', 'ClimateDetail',
    'CountdownDetail', 'HealthDetail', 'MovieDetail', 'NoticeDetail', 'NowPlaying', 'SchoolDetail', 'TimerDetail', 'WeatherDetail'])
  // Without its settings the Photos sheet still shows the photo.
  assert.deepEqual(files.filter(([, failed]) => failed !== 'lose).then(came'), [['PhotoSettings', '() => photoAsking = false']])
  assert.match(source, /const late = own \? setTimeout\(lose, 10_000\) : undefined/)
})

test('where that layout does not apply the plain rows are there at once', () => {
  assert.deepEqual(rows(true, 'timers', { a: raw('timers', 'timer', 'idle') }), ['a'], 'timers that are not the board')
  assert.deepEqual(rows(true, 'music', { a: raw('music', 'media_player'), b: raw('music', 'media_player') }), ['a', 'b'], 'two players')
  assert.deepEqual(rows(true, 'photos', { a: raw('photos', 'sensor') }), ['a'])
  assert.deepEqual(rows(true, 'cameras', { a: raw('cameras', 'sensor') }), ['a'], 'a camera without a picture')
  assert.deepEqual(rows(true, 'board', reading('board'), { boardInfo: true }), ['a'], 'more info on the board')
  // A list in a room, and one reading opened from a sheet.
  assert.deepEqual(rows(true, 'media', { a: raw('media', 'media_player') }, { viewId: 'rooms/shed' }), ['a'])
  assert.deepEqual(rows(true, 'health', { a: raw('health', 'sensor') }, { key: 'a' }), ['a'])
})

test('the last day has one part for each device the gateway lets this display ask about', () => {
  assert.equal(source.split(PAST).length, 2)
  const past = (model: Model, more = {}) => {
    waits.sheetPast = true
    try {
      rows(false, 'locks', model, more)
      const html = render(Detail).body
      return [html.includes('data-testid="switch-history"'), ...[...html.matchAll(/data-past="([^"]+)"[^>]*>([^<]*)/g)].map(match => match.slice(1).join(' '))]
    } finally {
      waits.sheetPast = false
    }
  }
  const lock = (label: string, more = {}) => ({ ...raw('locks', 'lock'), label, ...more })
  assert.deepEqual(past({ a: lock('Front', { past: true }), b: lock('Helper'), c: lock('Side', { past: true }) }), [true, 'a Front', 'c Side'])
  assert.deepEqual(past({ a: lock('Front'), b: lock('Helper') }), [false])
  // In a room the history stands below the device itself.
  assert.deepEqual(past({ a: lock('Front', { past: true }) }, { viewId: 'rooms/shed' }), [false])
})

test('a room draws the line of each reading the gateway calls power, and asks for no other', async () => {
  const [{ default: RoomBank }, { planRoom }] = [await vite.ssrLoadModule('/src/views/RoomBank.svelte'), await vite.ssrLoadModule('/src/core/room-plan.ts')]
  const { entries } = readView('rooms/shed', {
    a: raw('sensors', 'sensor', '85', { power: true, past: true, attributes: { unit_of_measurement: 'W' } }),
    b: raw('sensors', 'sensor', '85', { attributes: { unit_of_measurement: 'W' } }), c: raw('lights', 'light', 'on', { past: true }),
  })
  const section = { id: 'overview', label: 'Made up', entries }
  const plan = planRoom('shed', [section], 900, () => false).bands[0][0][0]
  const { body } = render(RoomBank as Component<Record<string, unknown>>, { props: { plan } })
  assert.deepEqual([...body.matchAll(/data-past="([^"]+)"/g)].map(([, key]) => key), ['a'])
  const room = readFileSync(new URL('../src/views/Room.svelte', import.meta.url), 'utf8')
  assert.match(room, /\{#if entry\.past\}<History \{entry\} few \/>\{\/if\}/)
})

test('without a link an open sheet says so beside its title, and no door or lock is shown as if it still held', async () => {
  const { notice } = await vite.ssrLoadModule('/src/shell/runtime.ts') as { notice: { set: (words: string | null) => void } }
  const words = 'Reconnecting. Values may be out of date.'
  const lamp = { a: raw('lights', 'light') }
  assert.doesNotMatch(draw(false, 'lights', lamp), /banner|Reconnecting/)
  notice.set(words)
  assert.ok(plain(draw(false, 'lights', lamp)).includes(`<h1 class="grow ell">Made up</h1> <span class="banner warn" role="status">${words}</span>`), 'in the title line')
  // The camera wall has no such line.
  assert.match(plain(draw(false, 'cameras', { a: raw('cameras', 'camera', 'idle') })), /<\/button> <span class="banner warn" role="status">/)
  notice.set(null)

  const show = async (file: string, props: object) =>
    plain(render((await vite.ssrLoadModule('/src/views/' + file)).default as Component<Record<string, unknown>>, { props: { now: Date.UTC(2031, 0, 6, 17), ...props } }).body)
  const read = (model: Model, gone?: true) => { const view = readView('home', model, new WeakMap(), gone); stores.view.set(view); return view.entries }
  const four = { ...Object.fromEntries(['a', 'b', 'c'].map(key => [key, raw('locks', 'lock', 'locked')])), d: raw('locks', 'lock', 'unlocked', { expectUnlocked: true }) }
  const known = await show('AccessDetail.svelte', { group: 'locks', epoch: 1, entries: read(four) })
  assert.match(known, />All OK</)
  assert.match(known, /<p class="big">Locked</)
  assert.doesNotMatch(known, /Last known|class="[^"]*\bgone/)
  const old = await show('AccessDetail.svelte', { group: 'locks', epoch: 1, entries: read(four, true) })
  assert.doesNotMatch(old, /All OK|>(?:Locked|Unlocked)</)
  assert.match(old, /data-testid="access-summary"><span class="title" data-status="unknown">Last known</)
  assert.equal(old.match(/<article class="[^"]* gone"/g)?.length, 4)
  assert.equal(old.match(/<p class="big">Last known: (?:Locked|Unlocked)</g)?.length, 4)

  const door = { a: said(raw('garage', 'cover', 'open', { attributes: { device_class: 'garage', current_position: 40, last_changed: '2031-01-06T16:00:00Z' } })) }
  const doors = async (gone?: true) => show('AccessDetail.svelte', { group: 'garage', epoch: null, entries: read(door, gone) })
  assert.match(await doors(), /for 1h 0m · 40% open/)
  assert.doesNotMatch(await doors(true), /for 1h|40% open/, 'how long it has been so does not count on')
  assert.match(await doors(true), />Last known: Open</)

  // Every other place reads the same words: the sheet of one device, its tile in a room and a door contact.
  for (const [file, kind, state, attributes, text] of [
    ['DeviceDetail.svelte', 'cover', 'closed', { device_class: 'garage' }, 'Closed'], ['DeviceDetail.svelte', 'lock', 'locked', {}, 'Locked'],
    ['DeviceTile.svelte', 'cover', 'closed', { device_class: 'garage' }, 'Closed'], ['DeviceTile.svelte', 'lock', 'locked', {}, 'Locked'],
    ['FactCard.svelte', 'binary_sensor', 'off', { device_class: 'door' }, 'Closed'], ['RoomBank.svelte', 'cover', 'closed', { device_class: 'garage' }, 'Closed'],
  ] as const) {
    const [now, then] = [undefined, true as const].map(gone => read({ a: raw('doors', kind, state, { attributes }) }, gone)[0])
    const [current, last] = await Promise.all([now, then].map(entry => show(file, { entry, plan: { section: { id: 'doors', label: 'Doors', entries: [entry] }, cols: 1, spans: [1], rows: 1, headed: true } })))
    assert.match(current, new RegExp(`>${text}\\b`), file)
    assert.doesNotMatch(current, /class="[^"]*\bgone/, file)
    assert.match(last, new RegExp(`>Last known: ${text}\\b`), file)
    assert.match(last, /<\w+ [^>]*class="[^"]* gone"/, file)
  }
})
