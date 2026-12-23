import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'
import { readBoard } from '../src/core/board-actions.ts'

// The Board controls as first drawn (OP1417). Every reading here is made up.

const TAPS = [
  ['BoardStudio.svelte', 'text', "''"], ['BoardStudio.svelte', 'naming', "''"], ['BoardStudio.svelte', 'name', "''"],
  ['BoardStudio.svelte', 'editing', ''], ['BoardStudio.svelte', 'picked', ''], ['BoardLibrary.svelte', 'list', ''],
  ['BoardStudio.svelte', 'values', 'new Map()'], ['BoardStudio.svelte', 'every', "'5'"], ['BoardStudio.svelte', 'told', ''],
  ['BoardStudio.svelte', 'picking', 'false'], ['BoardReadings.svelte', 'group', 'last'], ['BoardReadings.svelte', 'groups', ''], ['BoardReadings.svelte', 'rows', ''],
] as const
const taps = globalThis as { boardTaps?: Record<string, unknown> }
let vite: ViteDevServer
let render: typeof import('svelte/server').render
let Studio: Component<Record<string, unknown>>
before(async () => {
  // A test sets what a person would have typed, tapped or been sent.
  const plugin = { name: 'made-up-taps', enforce: 'pre' as const, transform(code: string, id: string) {
    for (const [file, name, from] of TAPS) {
      if (!id.endsWith(file)) continue
      const start = new RegExp(`(let ${name} = \\$state\\.raw(?:<[^\\n]+>)?)\\(${from.replace(/[()]/g, '\\$&')}\\)\\n`)
      assert.match(code, start, name)
      code = code.replace(start, (_, head: string) => `${head}('${name}' in (globalThis.boardTaps ?? {}) ? globalThis.boardTaps.${name} : ${from ? `(${from})` : 'undefined'})\n`)
    }
    return code
  } }
  // A plugin makes another configuration, and two of those side by side rebuild one cache under each other.
  vite = await createServer({ appType: 'custom', logLevel: 'error', cacheDir: 'node_modules/.vite-taps', plugins: [plugin], server: { middlewareMode: true, ws: false, watch: null }, optimizeDeps: { noDiscovery: true } })
  // The page and the renderer must share one copy of Svelte.
  render = (await vite.ssrLoadModule('svelte/server')).render
  Studio = (await vite.ssrLoadModule('/src/views/BoardStudio.svelte')).default
})
after(() => vite?.close())

const token = (char: string) => char.repeat(24)
const FRAME = 'MADE UP'.padEnd(132)
function draw(tab: string, board: Record<string, unknown> = {}, patch: Record<string, unknown> = {}, offline = false) {
  const first = readBoard({
    board: { rev: token('a'), source: 'clock', frame: FRAME, sleeping: false, manual: false, ...board },
    library: { message: 2, art: 1 }, creators: ['Ada', 'Guest'], art: null, grants: ['send', 'library', 'art', 'message', 'schedule'],
    autos: [{ auto: 'weather', name: 'Weather', about: '', frame: null, rev: token('c'), on: true, next: null, settings: { ttl_minutes: 60 }, fields: [{ key: 'ttl_minutes', label: 'Time on the board', min: 1, max: 1440, unit: 'min' }] }], ...patch,
  })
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

test('timing, warnings and actions stay outside the fitted preview', () => {
  for (const tab of ['message', 'art', 'library', 'ai']) {
    const html = draw(tab, { sleeping: true })
    const compose = html.slice(html.indexOf('data-testid="board-compose"'))
    const timingAt = compose.indexOf('data-testid="board-timing"')
    assert.ok(timingAt > compose.indexOf('data-testid="board-preview"'), tab)
    const preview = compose.slice(0, timingAt)
    assert.doesNotMatch(preview, /Minutes on the board|Then stay until replaced|Send to board/, tab)
    assert.match(compose.slice(timingAt), /Minutes on the board/, tab)
    assert.ok(timingAt < compose.indexOf('Then stay until replaced'), tab)
    assert.ok(compose.indexOf('is asleep') < compose.indexOf('Send to board'), tab)
  }
})

test('feedback takes space only when there is something to report', () => {
  for (const tab of ['message', 'art', 'library', 'ai', 'schedule']) {
    assert.doesNotMatch(draw(tab), /data-testid="board-note"/, tab)
    assert.match(draw(tab, {}, {}, true), /data-testid="board-note"[\s\S]*Offline\. Changes are paused\./, tab)
  }
})

test('the empty library preview explains how to choose and send an item', () => {
  const html = draw('library')
  assert.match(html, /Choose a saved message or artwork/)
  assert.match(html, /Select an item in the library to preview it here/)
  assert.match(button(html, 'Send to board') ?? '', / disabled/)
})

test('artwork offers every character and colour, and an empty drawing has nothing to undo or clear', () => {
  const html = draw('art')
  const keys = /aria-label="Characters">([\s\S]*?)<\/div>/.exec(html)?.[1] ?? ''
  assert.equal(keys.match(/<button/g)?.length, 55)
  for (const name of ['Erase', 'aria-label="Red"', 'aria-label="Black"']) assert.ok(button(html, name), name)
  for (const tab of ['message', 'art']) for (const name of ['Undo', 'Clear']) assert.match(button(draw(tab), name) ?? '', / disabled/, tab + name)
})

test('the time on the board can be typed as well as picked', () => {
  const html = draw('message')
  assert.match(html, /<input(?=[^>]*aria-label="Minutes on the board")(?=[^>]*inputmode="numeric")(?=[^>]*value="30")/)
  assert.match(button(html, '30 min') ?? '', /aria-pressed="true"/)
  assert.match(button(html, '5 min') ?? '', /aria-pressed="false"/)
  assert.doesNotMatch(html, /Use 1 to 1440/)
})

function tapped(tab: string, given: Record<string, unknown>, patch: Record<string, unknown> = {}) {
  taps.boardTaps = given
  try { return draw(tab, {}, patch) } finally { taps.boardTaps = undefined }
}
const saved = { item: token('e'), name: 'Kite', by: 'Ada', rating: 4, note: 'Ada · 2 days ago · 4 ★', frame: FRAME, live: false }
const words = (html: string) => html.replace(/<!--[\s\S]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

test('a new item is saved with its name, creator and rating', () => {
  const html = tapped('message', { text: 'made up', naming: 'message' })
  assert.match(button(html, 'Guest') ?? '', /aria-pressed="true"/)
  assert.match(button(html, 'Ada') ?? '', /aria-pressed="false"/)
  assert.match(button(html, '3 ★') ?? '', /aria-pressed="true"/)
  assert.match(button(html, 'Save to library') ?? '', / disabled/)
  assert.doesNotMatch(button(tapped('message', { text: 'made up', naming: 'message', name: 'Kite' }), 'Save to library') ?? 'disabled', /disabled/)
  assert.doesNotMatch(html, /Change library item|Save as new/)
})

test('a saved item that is being changed is named, and can become a new one instead', () => {
  const editing = { tab: 'message', item: saved, category: 'message', cells: true }
  const html = tapped('message', { text: 'made up', naming: 'message', name: 'Kite', editing })
  assert.match(words(html), /Changes “Kite” in the library Save as new/)
  assert.doesNotMatch(button(html, 'Change library item') ?? 'disabled', /disabled/)
  // Without anything to draw there is nothing to save, and another tab still makes something new.
  assert.match(button(tapped('message', { naming: 'message', name: 'Kite', editing }), 'Change library item') ?? '', / disabled/)
  assert.ok(button(tapped('art', { naming: 'art', name: 'Kite', editing }), 'Save to library'))
  // An item whose live values cannot be read keeps its text: only its name, creator and rating change, where it was chosen.
  const live = { ...saved, live: true, frame: null }
  const kept = tapped('library', { naming: 'library', name: 'Kite', picked: live, editing: { tab: 'library', item: live, category: 'message', cells: false } })
  assert.doesNotMatch(button(kept, 'Change library item') ?? 'disabled', /disabled/)
  assert.doesNotMatch(kept, /Save as new/)
})

test('the library shows the choices and words the gateway sent, and what can be done with the chosen item', () => {
  const list = {
    page: 1, pages: 3, items: [saved, { ...saved, item: token('f'), name: 'Load', note: 'Guest · live values', live: true, frame: null }],
    filters: [{ key: 'sort', label: 'Order', value: 'best', options: [['new', 'Newest'], ['best', 'Top rated']] }, { key: 'creator', label: 'Creator', value: '', options: [['', 'All creators'], ['Ada', 'Ada']] }],
  }
  const html = tapped('library', { list })
  assert.match(html, /<select aria-label="Order"[^>]*>[\s\S]*?<option value="best"[^>]* selected[^>]*>Top rated<\/option>/)
  assert.match(words(html), /Ada · 2 days ago · 4 ★/)
  assert.match(words(html), /Page 2 of 3/)
  assert.doesNotMatch(html, /Edit a copy/)
  const chosen = tapped('library', { list, picked: saved })
  for (const name of ['Edit', 'Edit a copy', 'Move to Artwork', 'Delete']) assert.ok(button(chosen, name), name)
  const live = words(tapped('library', { list, picked: list.items[1] }))
  assert.match(live, / Edit Move to Artwork /)
  assert.match(words(tapped('library', { list: { ...list, items: [] } })), /Nothing saved here with this creator and rating/)
  assert.match(words(tapped('library', { list: { ...list, items: [] } }, { library: { message: 0, art: 0 } })), /Nothing saved here yet/)
})

/** What the preview shows, a row at a time. */
function shown(html: string) {
  const cells = html.slice(html.indexOf('data-testid="board-frame"')).matchAll(/<span(?: data-color="(\w)")? class="svelte-\w+">([^<]*)<\/span>/g)
  return [...cells].slice(0, 132).map(([, color, char]) => color ?? char).join('')
}

test('a live value is chosen by card or room first, then by name with its value now', () => {
  const groups = ['Weather', 'Kitchen & Dining']
  assert.match(button(draw('message'), 'Live value') ?? '', /aria-expanded="false"/)
  assert.equal(button(draw('art'), 'Live value'), undefined)
  const first = tapped('message', { picking: true, groups })
  assert.match(button(first, 'Live value') ?? '', /aria-expanded="true"/)
  for (const name of ['Weather', 'Kitchen &amp; Dining']) assert.ok(button(first, name), name)
  // The border makes room for the list, and the text stays above it.
  assert.doesNotMatch(first, /Border|aria-label="Red"/)
  assert.match(first, /data-testid="board-text"/)
  const second = tapped('message', { picking: true, groups, group: 'Weather', rows: [['Outside', '41°F'], ['Pollen', 'Low']] })
  assert.ok(button(second, 'aria-label="All cards and rooms"'))
  assert.match(words(button(second, 'Outside') ?? ''), /Outside\s?41°F/)
  assert.equal(button(second, 'Kitchen'), undefined)
  assert.match(words(tapped('message', { picking: true, groups, group: 'Weather' })), /Loading…/)
  assert.match(words(tapped('message', { picking: true, groups, group: 'Weather', rows: [] })), /Nothing to read here now/)
})

test('the preview is the line as it will hang, and new values come every 1 to 60 minutes or never', () => {
  const values = new Map<string, string | null>([['Shed', '69°F'], ['Load', null]])
  const html = tapped('message', { text: 'Shed [Shed]', values })
  assert.equal(shown(html).trim(), 'SHED 69°F')
  assert.match(html, /<input(?=[^>]*aria-label="Minutes between new values")(?=[^>]*value="5")/)
  assert.match(button(html, 'Only when sent') ?? '', /aria-pressed="false"/)
  assert.doesNotMatch(button(html, 'Send to board') ?? 'disabled', /disabled/)
  assert.doesNotMatch(html, /cannot be read here/)
  const unread = tapped('message', { text: 'Load [Load]%', values })
  assert.equal(shown(unread).trim(), 'LOAD ???%')
  assert.match(unread, /\?\?\? cannot be read here\. The board fills it in\./)
  assert.doesNotMatch(button(unread, 'Send to board') ?? 'disabled', /disabled/)
  for (const [every, able] of [['1', true], ['60', true], ['', true], ['0', false], ['61', false], ['1.5', false]] as const) {
    const now = tapped('message', { text: '[Shed]', values, every })
    assert.equal(/ disabled/.test(button(now, 'Send to board') ?? ''), !able, every)
    assert.equal(/Use 1 to 60 minutes/.test(now), !able, every)
    assert.match(button(now, 'Only when sent') ?? '', every ? /aria-pressed="false"/ : /aria-pressed="true"/)
  }
  // A message without one says nothing of it, and is not held back by its minutes.
  const plain = tapped('message', { text: 'made up', values, every: '0' })
  assert.doesNotMatch(plain, /new values|Only when sent|1 to 60/i)
  assert.doesNotMatch(button(plain, 'Send to board') ?? 'disabled', /disabled/)
})

test('a saved message with live values shows them, and opens as its text', () => {
  const item = { ...saved, name: 'Load', live: true, frame: `${'c'.repeat(22)}${`c${' '.repeat(20)}c`.repeat(4)}${'c'.repeat(22)}` }
  const list = { page: 0, pages: 1, items: [item], filters: [] }
  const told = { text: 'LOAD [Other reading]%, [Shed]', every: 5, values: [['Other reading', null], ['Shed', '69°F']] }
  const html = tapped('library', { list, picked: item, told })
  assert.match(shown(html), /^c{23} {20}c{2} {2}LOAD \?\?\?%, 69°F {3}c/)
  assert.match(words(html), /Live values are filled in when it is sent, and again every 5 min\. \?\?\? cannot be read here\./)
  assert.match(words(tapped('library', { list, picked: item, told: { ...told, every: null } })), /filled in when it is sent\. /)
  for (const name of ['Send to board', '>Edit<', 'Edit a copy']) assert.doesNotMatch(button(html, name) ?? 'disabled', /disabled/, name)
  // Until its text is read it cannot be opened, and when it cannot be read its name still can be changed.
  const waiting = tapped('library', { list, picked: item })
  assert.match(button(waiting, '>Edit<') ?? '', / disabled/)
  assert.doesNotMatch(button(waiting, 'Send to board') ?? 'disabled', /disabled/)
  const failed = tapped('library', { list, picked: item, told: null })
  assert.doesNotMatch(button(failed, '>Edit<') ?? 'disabled', /disabled/)
  assert.equal(button(failed, 'Edit a copy'), undefined)
})
