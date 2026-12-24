import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import type { Component } from 'svelte'
import { createServer, type ViteDevServer } from 'vite'
import { readBoard } from '../src/core/board-actions.ts'
import { layoutText } from '../src/core/board-text.ts'

// The Board controls as first drawn (OP1417). Every reading here is made up.

const TAPS = [
  ['BoardStudio.svelte', 'text', "''"], ['BoardStudio.svelte', 'forms', '{}'],
  ['BoardStudio.svelte', 'art', 'BLANK'], ['BoardStudio.svelte', 'picked', ''], ['BoardLibrary.svelte', 'list', ''],
  ['BoardStudio.svelte', 'values', 'new Map()'], ['BoardStudio.svelte', 'every', '5'], ['BoardStudio.svelte', 'rows', ''],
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
function draw(tab: string, board: Record<string, unknown> = {}, patch: Record<string, unknown> = {}, offline = false, paused = false) {
  const first = readBoard({
    board: { rev: token('a'), source: 'clock', frame: FRAME, sleeping: false, manual: false, ...board },
    library: { message: 2, art: 1 }, creators: ['Ada', 'Guest'], art: null, grants: ['send', 'library', 'art', 'message', 'schedule'],
    autos: [{ auto: 'weather', name: 'Weather', about: '', frame: null, rev: token('c'), on: true, next: null, settings: { ttl_minutes: 60 }, fields: [{ key: 'ttl_minutes', label: 'Time on the board', min: 1, max: 1440, unit: 'min' }] }], ...patch,
  })
  // Drawing a tab never sends anything.
  return render(Studio, { props: { ask: () => assert.fail('asked'), first, tab, offline, paused, now: 0 } }).body
}
const button = (html: string, name: string) => [...html.matchAll(/<button[^>]*>[\s\S]*?<\/button>/g)].map(([tag]) => tag).find(tag => tag.includes(name))

test('nothing can be sent until there is something to preview', () => {
  for (const tab of ['message', 'art', 'library', 'ai']) assert.match(button(draw(tab), 'Send to board') ?? '', / disabled/, tab)
  const art = { token: token('d'), subject: 'kite', frame: FRAME }
  assert.doesNotMatch(button(draw('ai', {}, { art }), 'Send to board') ?? 'disabled', /disabled/)
  assert.match(button(draw('ai', {}, { art }, true), 'Send to board') ?? '', / disabled/)
  assert.match(draw('ai', {}, { art: { ...art, frame: null } }), /could not be drawn/)
})

test('words, a drawing and an open form are marked as not saved, on every tab, and nothing else is', () => {
  const marked = (tab: string) => / data-testid="board-studio"[^>]* data-unsaved=""/.test(draw(tab))
  const form = { name: '', by: 'Ada', rating: 5 }
  try {
    for (const [state, expected] of [
      [{}, false], [{ text: 'Copied from the library' }, true], [{ art: 'r'.padEnd(132) }, true], [{ art: ' '.repeat(132) }, false],
      // Only a creator and stars were tapped, and then it was saved.
      [{ forms: { art: { ...form, open: {} } } }, true], [{ forms: { art: { ...form, open: undefined } } }, false],
    ] as const) {
      taps.boardTaps = state
      for (const tab of ['message', 'art', 'library', 'schedule', '']) assert.equal(marked(tab), expected, `${tab} ${JSON.stringify(state)}`)
    }
  } finally {
    delete taps.boardTaps
  }
})

test('until a new session has answered everything stays in its place and nothing can be sent', () => {
  taps.boardTaps = { text: 'Half a message', forms: { message: { name: 'Mine', by: 'Ada', rating: 4, open: {} } } }
  try {
    const [free, paused] = [false, true].map(wait => draw('message', {}, {}, false, wait))
    for (const name of ['Send to board', 'Save to library']) {
      assert.doesNotMatch(button(free, name) ?? 'disabled', /disabled/, name)
      assert.match(button(paused, name) ?? '', / disabled/, name)
    }
    // The connection is there, so it is not called offline.
    assert.doesNotMatch(paused, /Offline|data-testid="board-note"/)
    assert.equal(paused.replaceAll(' disabled=""', ''), free.replaceAll(' disabled=""', ''))
  } finally {
    delete taps.boardTaps
  }
  for (const name of ['Turn off', 'Show 30 s']) assert.match(button(draw('schedule', {}, {}, false, true), name) ?? '', / disabled/, name)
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
const saved = { item: token('e'), name: 'Kite', by: 'Ada', rating: 4, note: 'Ada · 2 days ago · 4 ★', frame: FRAME, words: { text: 'MADE UP', border: '' }, live: null }
// The form that is open on a tab, what is in it, and the saved item it changes.
const form = (tab: string, name = '', old?: object) => ({ forms: { [tab]: { name, by: 'Guest', rating: 3, open: {}, old } } })
const words = (html: string) => html.replace(/<!--[\s\S]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')

test('a new item is saved with its name, creator and rating', () => {
  const html = tapped('message', { text: 'made up', ...form('message') })
  assert.match(button(html, 'Guest') ?? '', /aria-pressed="true"/)
  assert.match(button(html, 'Ada') ?? '', /aria-pressed="false"/)
  assert.match(button(html, '3 ★') ?? '', /aria-pressed="true"/)
  assert.match(button(html, 'Save to library') ?? '', / disabled/)
  assert.doesNotMatch(button(tapped('message', { text: 'made up', ...form('message', 'Kite') }), 'Save to library') ?? 'disabled', /disabled/)
  assert.doesNotMatch(html, /Change library item|Save as new/)
})

test('each tab has a form of its own, with the name that was typed there and the item it changes', () => {
  const field = (html: string) => /<input[^>]*aria-label="Name in the library"[^>]*>/.exec(html)?.[0]
  const old = { item: saved, category: 'message', cells: FRAME }, drawn = { item: { ...saved, name: 'Boat', words: null }, category: 'art', cells: FRAME }
  const forms = { ...form('art', 'Boat', drawn).forms, ...form('message', 'Kite', old).forms }
  for (const [tab, name, other] of [['message', 'Kite', 'Boat'], ['art', 'Boat', 'Kite']] as const) {
    const html = tapped(tab, { text: 'made up', forms })
    assert.match(field(html) ?? '', new RegExp(`value="${name}"`))
    assert.match(words(html), new RegExp(`Changes “${name}” in the library`))
    assert.doesNotMatch(html, new RegExp(other))
  }
  assert.equal(field(tapped('message', { text: 'made up', ...form('art', 'Boat', drawn) })), undefined, 'and does not open another')
})

test('a saved item that is being changed is named, and can become a new one instead', () => {
  const old = { item: saved, category: 'message', cells: FRAME }
  const html = tapped('message', { text: 'made up', ...form('message', 'Kite', old) })
  assert.match(words(html), /Changes “Kite” in the library Save as new/)
  assert.doesNotMatch(button(html, 'Change library item') ?? 'disabled', /disabled/)
  // Without anything to draw there is nothing to save, and another tab still makes something new.
  assert.match(button(tapped('message', form('message', 'Kite', old)), 'Change library item') ?? '', / disabled/)
  assert.ok(button(tapped('art', { forms: { ...form('message', 'Kite', old).forms, ...form('art', 'Kite').forms } }), 'Save to library'))
  // Of an item that cannot be drawn only the name, creator and rating change, where it was chosen.
  const live = { ...saved, frame: null }
  const kept = tapped('library', { ...form('library', 'Kite', { item: live, category: 'message', cells: false }), picked: live })
  assert.doesNotMatch(button(kept, 'Change library item') ?? 'disabled', /disabled/)
  assert.doesNotMatch(kept, /Save as new/)
})

test('the cells of a saved message stay as they are until its words are changed', () => {
  // Laid out anew, two words in columns would move together and into the middle.
  const columns = 'MON   72'.padEnd(132)
  const text = 'MON   72'
  const old = { item: { ...saved, frame: columns, words: { text, border: '' } }, category: 'message', cells: layoutText(text).frame }
  assert.notEqual(old.cells, columns)
  const preview = (typed: string) => shown(tapped('message', { text: typed, ...form('message', 'Kite', old), values: new Map([['Shed', '72']]) }))
  assert.equal(preview(text), columns)
  assert.equal(preview('MON 73'), layoutText('MON 73').frame)
  // The board lays out live values itself, also when they are the same cells now.
  assert.equal(preview('MON [Shed]'), layoutText(text).frame)
})

test('the library shows the choices and words the gateway sent, and what can be done with the chosen item', () => {
  const list = {
    page: 1, pages: 3, items: [saved, { ...saved, item: token('f'), name: 'Load', note: 'Guest', frame: null }],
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

test('a live value is chosen from the rows the gateway sends', () => {
  assert.match(button(draw('message'), 'Live value') ?? '', /aria-expanded="false"/)
  assert.equal(button(draw('art'), 'Live value'), undefined)
  const html = tapped('message', { rows: [['', '‹ All', 'Weather'], ['[Outside]', 'Outside', '41°F']] })
  assert.match(button(html, 'Live value') ?? '', /aria-expanded="true"/)
  assert.match(words(button(html, '‹ All') ?? ''), /‹ All Weather/)
  assert.match(words(button(html, 'Outside') ?? ''), /Outside 41°F/)
  // The border makes room for the list, and the text stays above it.
  assert.doesNotMatch(html, /Border|aria-label="Red"/)
  assert.match(html, /data-testid="board-text"/)
})

test('the preview is the line as it will hang, with the minutes between new values', () => {
  const values = new Map([['Shed', '69°F'], ['Load', '???']])
  const html = tapped('message', { text: 'Shed [Shed]', values })
  assert.equal(shown(html).trim(), 'SHED 69°F')
  assert.match(html, /<input(?=[^>]*aria-label="Minutes between new values")(?=[^>]*value="5")/)
  assert.doesNotMatch(button(html, 'Send to board') ?? 'disabled', /disabled/)
  const unread = tapped('message', { text: 'Load [Load]%', values, every: null })
  assert.equal(shown(unread).trim(), 'LOAD ???%')
  assert.doesNotMatch(unread, /<input(?=[^>]*aria-label="Minutes between new values")(?=[^>]*value="\d)/)
  assert.doesNotMatch(button(unread, 'Send to board') ?? 'disabled', /disabled/)
  assert.doesNotMatch(tapped('message', { text: 'made up', values }), /new values/i)
})

test('a saved message with live values shows them, and can be opened', () => {
  const live = { every: 5, values: [['Shed', '69°F']], note: 'Made up of live values.' }
  const item = { ...saved, name: 'Load', words: { text: 'SHED [Shed]', border: '' }, live, frame: 'SHED 69°F'.padEnd(132) }
  const html = tapped('library', { list: { page: 0, pages: 1, items: [item], filters: [] }, picked: item })
  assert.equal(shown(html).trim(), 'SHED 69°F')
  assert.match(words(html), /Made up of live values\./)
  assert.doesNotMatch(html, /Then stay until replaced/)
  for (const name of ['Send to board', '>Edit<', 'Edit a copy']) assert.doesNotMatch(button(html, name) ?? 'disabled', /disabled/, name)
})
