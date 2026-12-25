import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import postcss from 'postcss'
import { compile, parse } from 'svelte/compiler'
import { nowPlaying, type NowPlaying } from '../src/core/now-playing.ts'
import type { AttributeValue, Entry } from '../src/core/view-model.ts'
import { hasThemeRole } from './theme-source.ts'
import { said } from './said.ts'

// Every key, label, state, title and number below is made up for the test. Nothing here is household data.

const client = join(import.meta.dirname, '..')
const VIEW = 'src/views/NowPlaying.svelte'
const CORE = 'src/core/now-playing.ts'
const DETAIL = 'src/views/Detail.svelte'
const TRACK = { media_title: 'Made Up Song', media_artist: 'Nobody Real', volume_level: 0.4 }

function player(state: string | null, attributes: Record<string, AttributeValue> = {}, label = 'Test Speaker'): Entry {
  return { key: 'p01', label, group: 'media', kind: 'media_player', state, attributes }
}

function read(state: string | null, attributes: Record<string, AttributeValue> = {}): NowPlaying {
  return nowPlaying(said(player(state, attributes)))
}

test('unknown, unavailable, idle, paused and playing each read as themselves', () => {
  const readings = ['unknown', 'unavailable', 'idle', 'paused', 'playing'].map((state) => read(state, TRACK))
  assert.deepEqual(readings.map(({ status }) => status), ['unknown', 'unavailable', 'idle', 'paused', 'playing'])
  assert.deepEqual(readings.map(({ state }) => state), ['Unknown', 'Unavailable', 'Idle', 'Paused', 'Playing'])
  assert.deepEqual(readings.map(({ tone }) => tone), ['na', 'na', 'idle', 'idle', 'on'])
  // A state that did not arrive is unavailable. Neither it nor unknown is ever said to be idle.
  assert.deepEqual(read(null, TRACK), read('unavailable', TRACK))
  for (const absent of [read(null), read('unavailable'), read('unknown')]) assert.notEqual(absent.status, 'idle')
})

test('a playing or paused player shows the title, artist and volume it sent', () => {
  for (const state of ['playing', 'paused']) {
    const reading = read(state, TRACK)
    assert.equal(reading.title, 'Made Up Song')
    assert.equal(reading.artist, 'Nobody Real')
    assert.equal(reading.volume, '40%')
  }
  // Buffering is a player loading the track it names. Only playing takes the active tone, as on the sheets.
  assert.deepEqual(read('buffering', TRACK), { status: 'other', state: 'Buffering', title: 'Made Up Song', artist: 'Nobody Real', volume: '40%', tone: 'idle' })
})

test('a title left over on a stopped or absent player is not shown', () => {
  for (const state of ['idle', 'off', 'standby', 'on', 'unknown', 'unavailable', '', '  ', 'PLAYING', null]) {
    const reading = read(state, TRACK)
    assert.equal(reading.title, '', String(state))
    assert.equal(reading.artist, '', String(state))
  }
  // The volume is a setting, so a stopped player keeps it. An absent player reports nothing.
  for (const state of ['idle', 'off', 'standby']) assert.equal(read(state, TRACK).volume, '40%', state)
  for (const state of ['unknown', 'unavailable', '', '  ', null]) assert.equal(read(state, TRACK).volume, '', String(state))
})

test('a state that is not one of the five is shown in its own word, and a blank one is unknown', () => {
  assert.deepEqual(read('off'), { status: 'other', state: 'Off', title: '', artist: '', volume: '', tone: 'idle' })
  assert.deepEqual(read('standby').state, 'Standby')
  assert.deepEqual(read('on').status, 'other')
  for (const blank of ['', '   ', '_']) {
    assert.deepEqual(read(blank, TRACK), { status: 'unknown', state: 'Unknown', title: '', artist: '', volume: '', tone: 'na' }, blank)
  }
})

test('nothing is made up for a field that was not sent or is not text', () => {
  assert.deepEqual(read('playing'), { status: 'playing', state: 'Playing', title: '', artist: '', volume: '', tone: 'on' })
  assert.equal(read('playing', { media_artist: 'Nobody Real' }).title, '')
  assert.equal(read('playing', { media_title: 'Made Up Song' }).artist, '')
  for (const odd of [1979, true, false, '', '   ', '\n\t']) {
    const reading = read('playing', { media_title: odd, media_artist: odd })
    assert.equal(reading.title, '', String(odd))
    assert.equal(reading.artist, '', String(odd))
  }
  const words = Object.values(read('paused')).join(' ')
  assert.doesNotMatch(words, /no title|untitled|unknown|nothing|0%|undefined|null|NaN/i)
})

test('the volume keeps 0 and 100 percent and leaves out a level that is not between them', () => {
  assert.equal(read('playing', { volume_level: 0 }).volume, '0%')
  assert.equal(read('playing', { volume_level: 1 }).volume, '100%')
  assert.equal(read('playing', { volume_level: 0.374 }).volume, '37%')
  assert.equal(read('playing', { volume_level: 0.005 }).volume, '1%')
  assert.equal(read('playing', { volume_level: 0.999 }).volume, '100%')
  for (const bad of [-0.01, 1.01, 40, -1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, '0.4', '', true, false]) {
    assert.equal(read('playing', { volume_level: bad }).volume, '', String(bad))
  }
  assert.equal(read('idle').volume, '')
})

test('long or broken text stays whole on one line of words, and the entry is not changed', () => {
  const long = `${'Longword'.repeat(60)}  with\n\ttabs 🎼`
  const entry = player('playing', { media_title: long, media_artist: `  ${'A'.repeat(512)}  `, volume_level: 0.5 }, 'L'.repeat(120))
  Object.freeze(entry.attributes)
  const frozen = JSON.stringify(Object.freeze(entry))
  const reading = nowPlaying(entry)
  assert.equal(reading.title, `${'Longword'.repeat(60)} with tabs 🎼`)
  assert.equal(reading.artist, 'A'.repeat(512))
  assert.doesNotMatch(reading.title + reading.artist, /[\n\t]| {2}/)
  assert.equal(JSON.stringify(entry), frozen)
  assert.deepEqual(nowPlaying(entry), reading)
})

interface Node {
  type?: string
  name?: unknown
}

function walk(node: unknown, visit: (node: Node) => void): void {
  if (!node || typeof node !== 'object') return
  if (Array.isArray(node)) return node.forEach((each) => walk(each, visit))
  const item = node as Node
  if (typeof item.type === 'string') visit(item)
  for (const [key, value] of Object.entries(item)) if (key !== 'loc' && key !== 'metadata') walk(value, visit)
}

const source = readFileSync(join(client, VIEW), 'utf8')
const core = readFileSync(join(client, CORE), 'utf8')
const ast = parse(source, { filename: VIEW, modern: true })

test('the board shows one player and leaves every action to the gated controls', () => {
  const elements = new Set<string>()
  const tags = new Set<string>()
  const components: string[] = []
  walk(ast.fragment, (node) => {
    if (node.type === 'Component') components.push(String(node.name))
    else if (node.type === 'RegularElement') elements.add(String(node.name))
    else if (node.type && node.type !== 'Attribute') tags.add(node.type)
  })
  assert.deepEqual([...elements].sort(), ['article', 'div', 'h2', 'p', 'span'])
  // A display that only looks sees how far the track is. No control comes with that.
  assert.deepEqual(components, ['Icon', 'Photo', 'MusicTrack', 'MusicControls'])
  assert.match(source, /\{#if controls\}\{@render controls\(\)\}\{:else\}<MusicTrack entry=\{shown\} \/>\{\/if\}/)
  assert.match(source, /\{#if import\.meta\.env\.VITE_PANEL_CONTROLS === '1'\}\s*<MusicControls \{entry\} \{board\} \/>\s*\{:else\}\s*\{@render board\(entry\)\}/)
  for (const type of ['OnDirective', 'BindDirective', 'UseDirective', 'HtmlTag', 'SvelteElement', 'StyleDirective', 'EachBlock']) {
    assert.ok(!tags.has(type), type)
  }
  assert.match(source, /<div class="now" data-testid="now-playing" data-state=\{playing\.status\}>/)
  assert.deepEqual([...core.matchAll(/from '([^']+)'/g)].map((match) => match[1]), ['./view-model.ts'])
  for (const text of [source, core]) {
    assert.doesNotMatch(text, /shell\/runtime|fetch|WebSocket|setTimeout|setInterval|requestAnimationFrame|addEventListener|Date\.now|new Date/)
    assert.doesNotMatch(text, /callService|\.command\(|\$effect|\$state|onMount|onclick|href=|https?:|url\(|entity_picture|<img|<button|<input/)
  }
})

test('the sheet has the whole title and artist, however long, and a cover only from the gateway', () => {
  assert.match(source, /\{#if playing\.title\}\s*<p class="track">\{playing\.title\}<\/p>\s*\{\/if\}/)
  assert.match(source, /\{#if playing\.artist\}\s*<p class="artist">\{playing\.artist\}<\/p>\s*\{\/if\}/)
  assert.match(source, /\{#if shown\.art\}<Photo keep revision=\{shown\.art\} \/>\{\/if\}/)
  const style = ast.css?.content.styles ?? ''
  assert.doesNotMatch(style, /line-clamp|text-overflow|nowrap/)
  assert.match(style, /\.words \{[^}]*max-height: 100%; overflow-y: auto;/)
  for (const state of ['playing', 'idle', 'unavailable', 'unknown']) assert.match(style, new RegExp(`\\[data-state='${state}'\\] \\.state`))
})

test('the scoped style uses only role tokens every palette defines', () => {
  const style = postcss.parse(ast.css?.content.styles ?? '')
  let declarations = 0
  style.walkDecls((declaration) => {
    declarations += 1
    assert.doesNotMatch(declaration.value, /#|rgb|hsl|light-dark|\b(?:white|black|red|green|blue|gray|grey)\b/i, declaration.prop)
    for (const [, token] of declaration.value.matchAll(/var\((--[\w-]+)\)/g)) {
      assert.ok(hasThemeRole(token), token)
    }
    if (declaration.prop === 'font') assert.match(declaration.value, /^var\(--(?:display|headline|value)\)$/, 'big type from the shared scale')
  })
  assert.ok(declarations > 0)
  assert.ok([...style.toString().matchAll(/color:\s*([^;]+)/g)].every(([, value]) => value.trim().startsWith('var(--')))
})

test('once mounted from the detail, the view holds the Home and idle guardrails', async () => {
  const { inspectPanel } = await import(new URL('./panel-guardrails.mjs', import.meta.url).href)
  const files = new Map<string, string>([['index.html', readFileSync(join(client, 'index.html'), 'utf8')]])
  for (const entry of readdirSync(join(client, 'src'), { recursive: true, withFileTypes: true })) {
    if (!entry.isFile() || !/\.(svelte|[cm]?[jt]sx?|css)$/.test(entry.name)) continue
    const file = join(entry.parentPath, entry.name).slice(client.length + 1).replaceAll('\\', '/')
    files.set(file, readFileSync(join(client, file), 'utf8'))
  }
  const detail = files.get(DETAIL) ?? ''
  assert.match(detail, /<NowPlaying entry=\{entries\[0\]\} \/>/)
  const { violations, coverage } = inspectPanel(files)
  assert.deepEqual(violations, [])
  const without = detail.replace("void import('./NowPlaying.svelte')", 'void Promise.resolve()')
  // The view itself, its controls, the volume keys in them and the line of the track.
  assert.equal(coverage.homeTemplatesInspected, inspectPanel(new Map(files).set(DETAIL, without)).coverage.homeTemplatesInspected + 4)
})

test('the music views compile without warnings and reach nothing but the card route', () => {
  const view = (name: string) => readFileSync(join(client, `src/views/${name}.svelte`), 'utf8')
  for (const name of ['NowPlaying', 'MusicControls', 'MusicDeck', 'MusicTile', 'MusicTrack', 'SpeakerRows', 'MusicLaunch', 'MusicAssistant', 'VolumeSlider']) {
    const text = view(name)
    assert.deepEqual(compile(text, { filename: name + '.svelte', generate: 'client' }).warnings, [], name)
    assert.doesNotMatch(text, /media_player\.|fetch\(|callService|WebSocket|href=|https?:|window\.open/, name)
  }
  // Each surface may act only while it is in front, and only in the session it was admitted to: music-connection.test.ts.
  for (const name of ['MusicControls', 'SpeakerRows']) assert.match(view(name), /onMount\(sheet\.open\)/, name)
  assert.match(view('MusicTrack'), /window\.clearInterval\(timer\)/)
  assert.match(readFileSync(join(client, 'src/core/music-home.ts'), 'utf8'), /assistant\.get\(\) \? undefined : stands\(sent\?\.epoch\) \? sent!\.epoch : tileEpoch\(\)/)
  assert.match(view('VolumeSlider'), /onpointercancel=\{cancel\} onlostpointercapture=\{cancel\} onblur=\{cancel\}/)
  assert.match(view('VolumeSlider'), /const cancel = \(\) => step\(drag => drag\.cancel\(\)\)/)
  assert.ok(view('VolumeSlider').includes('<span class="volume-fill" style:width="{shown}%"></span>'))
})

test('Music Assistant stays open until someone leaves it, and Back always works', () => {
  const layer = readFileSync(join(client, 'src/views/MusicAssistant.svelte'), 'utf8')
  assert.doesNotMatch(layer, /setTimeout|setInterval|visibilitychange|document\.hidden/)
  assert.deepEqual([...layer.matchAll(/\bclose\b/g)].length, 3, 'only its own definition, Back and Escape close it')
  assert.match(layer, /data-testid="music-return" bind:this=\{back\} onclick=\{close\}/)
  // A new client waits two hours for it at most, and a refused display loses it.
  const runtime = readFileSync(join(client, 'src/shell/runtime.ts'), 'utf8')
  assert.match(runtime, /const assistantHolds = heldFor\(assistant, 2 \* 3_600_000\)/)
  assert.match(runtime, /isBusy: \(\) => assistantHolds\(\) \|\|/)
  assert.match(runtime, /if \(state\.denied\) assistant\.set\(null\)/)
})
