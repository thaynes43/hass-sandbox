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
  ['BoardStudio.svelte', 'chosen', "''"], ['BoardStudio.svelte', 'subject', "''"], ['BoardStudio.svelte', 'fold', "''"], ['BoardStudio.svelte', 'later', 'false'], ['BoardStudio.svelte', 'stay', 'false'], ['BoardStudio.svelte', 'sample', "''"],
  ['BoardStudio.svelte', 'list', 'had'], ['BoardStudio.svelte', 'values', 'new Map()'], ['BoardStudio.svelte', 'every', '5'], ['BoardStudio.svelte', 'rows', ''], ['BoardStudio.svelte', 'at', '0'],
] as const
// The icons ask the page for its address.
Object.assign(globalThis, { document: { baseURI: 'https://panel.example/', getElementById: () => null, body: { classList: { toggle() {} } } } })
const taps = globalThis as { boardTaps?: Record<string, unknown>; boardWishes?: Record<string, unknown> }
/** What was asked of AI. It outlives the popup, so it is one object for all of them. */
const wishes = taps.boardWishes = {} as Record<string, unknown>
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
    if (id.endsWith('BoardStudio.svelte')) {
      const start = /let wishes = \$state\.raw<[^\n]+>\(\{\}\)\n/
      assert.match(code, start)
      code = code.replace(start, 'let wishes = globalThis.boardWishes\n')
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
    library: { message: 2, art: 1 }, creators: ['Ada', 'Guest'], ai: { picture: { asked: [], kept: {} }, message: { asked: [], kept: {} } }, grants: ['send', 'library', 'schedule'], stay: 'Then stay until replaced',
    autos: [{ auto: 'weather', name: 'Weather', about: '', show: 'Show 30 s', off: 'Turn off and remove?', frame: null, rev: token('c'), on: true, next: null, settings: { ttl_minutes: 60 }, fields: [{ key: 'ttl_minutes', label: 'Time on the board', min: 1, max: 1440, unit: 'min' }] }], ...patch,
  })
  // Drawing a tab never sends anything.
  return render(Studio, { props: { ask: () => assert.fail('asked'), first, tab, offline, paused, now: 0, source: 'Calendar clock', shown: FRAME } }).body
}
const button = (html: string, name: string) => [...html.matchAll(/<button[^>]*>[\s\S]*?<\/button>/g)].map(([tag]) => tag).find(tag => tag.includes(name))

const DUCK = 'cc'.padEnd(132), BOAT = 'bb'.padEnd(132)
/** What was asked of AI before the popup was drawn, by kind. The answers of AI are made up as well. */
function asked(tab: string, wish: Record<string, unknown>, patch: Record<string, unknown> = {}, state: Record<string, unknown> = {}) {
  const kind = tab === 'message' ? 'message' : 'picture'
  wishes[kind] = { id: 'wish01', idea: 'a duck', on: true, ...wish }
  try { return tapped(tab, state, patch) } finally { delete wishes[kind] }
}
const LIST = {
  pictures: [['Duck', DUCK, 'data:,duck'], ['Boat', BOAT, 'data:,boat']], words: [['Good night', 'GOOD NIGHT', 'f', 'M0 0h1']],
  ideas: { picture: [['AI surprise', 'M0 0h2']], message: [['A joke', 'M0 0h3']] },
}

test('nothing can be sent until there is something to preview', () => {
  for (const tab of ['pic', 'message', 'art', 'library']) assert.match(button(draw(tab), 'Send to board') ?? '', / disabled/, tab)
  assert.doesNotMatch(button(tapped('pic', { chosen: DUCK }), 'Send to board') ?? 'disabled', /disabled/)
  assert.doesNotMatch(button(asked('pic', { made: { frame: BOAT } }), 'Send to board') ?? 'disabled', /disabled/)
  for (const made of [undefined, { why: 'AI did not answer. Try again.' }]) assert.match(button(asked('pic', { made }, {}, { chosen: DUCK }), 'Send to board') ?? '', / disabled/)
  taps.boardTaps = { chosen: DUCK }
  try {
    assert.match(button(draw('pic', {}, {}, true), 'Send to board') ?? '', / disabled/, 'offline')
    assert.match(button(draw('pic', {}, {}, false, true), 'Send to board') ?? '', / disabled/, 'paused')
  } finally { delete taps.boardTaps }
})

test('the preview always says whether that is on the board', () => {
  const hung = words(draw('pic'))
  assert.match(hung, /On the board now Calendar clock/)
  assert.equal(shown(draw('pic')), FRAME)
  for (const html of [tapped('pic', { chosen: DUCK }), tapped('message', { text: 'made up' }), asked('pic', { made: { frame: BOAT } }), tapped('art', { art: DUCK })]) {
    assert.match(words(html), /Not on the board yet/)
    assert.doesNotMatch(words(html), /On the board now/)
    assert.match(html, /class="card stack compose[^"]* draft/, 'and has a mark around it')
  }
  assert.equal(shown(asked('pic', { made: { frame: BOAT } }, {}, { chosen: DUCK })), BOAT)
  // What was sent hangs there now, whoever made it.
  const same = tapped('pic', { chosen: FRAME })
  assert.match(words(same), /On the board now/)
  assert.doesNotMatch(same, /class="card stack compose[^"]* draft/)
})

test('while AI works the screen says so, for how long, and how to stop it, and the other choices stay', () => {
  for (const [tab, doing] of [['pic', 'AI is drawing'], ['message', 'AI is writing']]) {
    const html = asked(tab, {}, {}, { list: LIST })
    assert.match(words(html), new RegExp(doing))
    assert.match(words(html), /About 10 seconds\. You can do something else meanwhile\./)
    // It comes up where the key was that asked, so a slow second tap must not end that at once.
    assert.match(button(html, '>Stop<') ?? '', / disabled/)
    assert.doesNotMatch(button(asked(tab, {}, {}, { list: LIST, at: 1 }), '>Stop<') ?? 'disabled', /disabled/)
    assert.doesNotMatch(html, /Another one|Not on the board yet|On the board now/)
    assert.match(button(html, 'Save idea') ?? '', / disabled/, 'its place is kept')
    for (const name of tab === 'pic' ? ['Duck', 'AI surprise'] : ['Good night', 'A joke']) assert.doesNotMatch(button(html, name) ?? 'disabled', /disabled/, name)
  }
  // Elsewhere a key leads back to it, and says when it is ready.
  assert.match(words(asked('art', {})), /AI makes a picture/)
  assert.match(words(asked('art', { made: { frame: BOAT } })), /See the AI picture/)
  assert.doesNotMatch(words(asked('pic', { made: { frame: BOAT } })), /See the AI picture/)
  assert.match(words(asked('pic', { on: false, made: { frame: BOAT } })), /See the AI picture/)
  assert.doesNotMatch(words(asked('pic', { on: false, made: { frame: FRAME } })), /See the AI picture/, 'it hangs there already')
})

test('while AI makes another one the first one stays, and cannot be sent by mistake', () => {
  for (const [tab, doing] of [['pic', 'AI is drawing another one'], ['message', 'AI is writing another one']]) {
    const html = asked(tab, { old: { frame: BOAT } })
    assert.equal(shown(html), BOAT, tab)
    assert.match(words(html), new RegExp(`${doing} About 10 seconds`))
    assert.doesNotMatch(html, /class="say"|do something else|Not on the board yet|On the board now|Another one/)
    assert.match(button(html, '>Stop<') ?? '', / disabled/)
    assert.doesNotMatch(button(asked(tab, { old: { frame: BOAT } }, {}, { at: 1 }), '>Stop<') ?? 'disabled', /disabled/)
    assert.match(button(html, 'Send to board') ?? '', / disabled/, 'the next one could come under the finger')
  }
  // It did not come: the first one is as it was, the reason beside it. The key for another stays, closed where that would end the same way.
  for (const over of [false, true]) {
    const html = asked('pic', { made: { frame: BOAT, fault: 'Synthetic reason.', over } }, {}, { at: 1 })
    assert.equal(shown(html), BOAT)
    assert.match(html, /Not on the board yet<\/p> *<span class="[^"]*\bwarn">Synthetic reason\.<\/span>/)
    assert.equal(/ disabled/.test(button(html, 'Another one') ?? ''), over)
    assert.doesNotMatch(button(html, 'Send to board') ?? 'disabled', / disabled/)
  }
})

test('a failure is told with its reason, and nothing stands in for the result', () => {
  const html = asked('pic', { made: { why: 'No picture came out right. Try again.' } }, {}, { chosen: DUCK })
  assert.match(words(html), /That did not work/)
  assert.match(words(html), /No picture came out right\. Try again\./)
  assert.equal(shown(html).trim(), '')
  assert.ok(button(html, 'Try again'))
  assert.doesNotMatch(html, /Another one|Save idea|Paint on it|Not on the board yet|On the board now/)
  // Another try today would end the same way.
  const over = (made: Record<string, unknown>) => button(asked('pic', { made }, {}, { at: 1 }), 'Try again') ?? ''
  assert.match(over({ why: 'AI has drawn enough for today.', over: true }), / disabled/)
  assert.doesNotMatch(over({ why: 'AI did not answer.' }), / disabled/)
})

test('after a failure or Stop the preview goes back, and no key comes up in the place of another', () => {
  // What the timer and Stop leave behind. It is also marked as sent, so whoever opens the popup later does not find it.
  const back = { id: '', on: false, made: {} }
  const later = (tab: string, state: Record<string, unknown> = {}) => asked(tab, back, {}, { at: 1, ...state })
  assert.equal(shown(later('pic')), FRAME)
  assert.match(words(later('pic')), /On the board now Calendar clock/)
  assert.match(button(later('pic'), 'Send to board') ?? '', / disabled/)
  for (const html of [later('pic', { chosen: DUCK }), later('message', { text: 'a typed idea' })]) {
    assert.match(words(html), /Not on the board yet/)
    assert.doesNotMatch(button(html, 'Send to board') ?? 'disabled', / disabled/)
    // The key that asked stands before Send to board, which has not moved to its place.
    assert.match(html, /Try again<\/button>.*Send to board/)
    assert.doesNotMatch(button(html, 'Try again') ?? 'disabled', / disabled/)
    assert.doesNotMatch(html, /(See the|No) AI|AI makes/, 'nothing is left to look at')
  }
  // It says something else than a moment ago, so a tap that is on its way does not count.
  assert.match(button(later('pic', { at: 0 }), 'Try again') ?? '', / disabled/)
  // Somebody chose something else meanwhile: then it is gone, and whatever AI answers brings no key back beside Send to board.
  for (const [tab, state] of [['pic', { chosen: DUCK }], ['message', { text: 'a typed idea' }]] as const) {
    for (const made of [undefined, { frame: BOAT }, { why: 'AI did not answer. Try again.' }, { why: 'AI has drawn enough for today.', over: true }]) {
      assert.doesNotMatch(asked(tab, { on: false, made }, {}, { at: 1, ...state }), /Another one|Try again<|Stop<|Save idea/, tab)
    }
  }
})

test('what AI made can be had anew, kept as an idea, and changed', () => {
  const picture = asked('pic', { made: { frame: BOAT } })
  for (const name of ['Another one', 'Save idea', 'Paint on it']) assert.ok(button(picture, name), name)
  assert.match(button(picture, 'Save idea') ?? '', /aria-pressed="false"/)
  assert.doesNotMatch(picture, /Also by itself/)
  const message = asked('message', { idea: 'Random film quote', made: { frame: BOAT, from: 'A made-up film', words: { text: 'HELLO', border: '' } } })
  assert.match(words(message), /Not on the board yet A made-up film/)
  assert.ok(button(message, 'Change the words'))
})

test('a saved idea says when AI uses it by itself', () => {
  const kept = (by_itself: boolean, when?: string[]) =>
    asked('pic', { idea: 'A Duck', made: { frame: BOAT } }, { ai: { picture: { asked: [], kept: { 'a duck': by_itself }, when }, message: { asked: [], kept: {} } } })
  const when = ['Now and then.', 'The next one comes at 5 PM.']
  const off = kept(false, when)
  assert.match(button(off, 'Idea saved') ?? '', /aria-pressed="true"/)
  assert.match(button(off, 'Also by itself') ?? '', /role="switch"[^>]*aria-checked="false"/)
  assert.match(words(off), /Now and then\./)
  assert.doesNotMatch(words(off), /5 PM/)
  assert.match(words(off.slice(off.indexOf('class="tiles pics'))), /^[^<]*a duck/, 'and it is the first tile')
  const on = kept(true, when)
  assert.match(button(on, 'Also by itself') ?? '', /aria-checked="true"/)
  assert.match(words(on), /The next one comes at 5 PM\./)
  // No such automation: there is nothing that could use it by itself.
  assert.equal(button(kept(false), 'Also by itself'), undefined)
})

test('a ready idea that is saved too keeps its one tile and its picture', () => {
  const html = tapped('message', { list: LIST }, { ai: { picture: { asked: [], kept: {} }, message: { asked: [], kept: { 'Kind words': false, 'a joke': true } } } })
  assert.equal(html.match(/a joke/gi)?.length, 1)
  assert.match(html, /M0 0h3"[^]{0,60}A joke/)
  assert.ok(button(html, 'Kind words'))
})

test('when one kind is used up its keys are closed, and the reason stands where an idea would be typed', () => {
  const out = 'AI is done for today', none = { asked: [], kept: {} }
  const of = (tab: string, state: Record<string, unknown>, gone: string) =>
    tapped(tab, { list: LIST, ...state }, { ai: { picture: none, message: none, [gone]: { ...none, kept: { 'a duck': false }, out } } })
  const closed = (html: string, name: string) => / disabled/.test(button(html, name) ?? '')
  const pictures = of('pic', { subject: 'a typed idea' }, 'picture')
  for (const name of ['Draw it', 'AI surprise', 'a duck']) assert.ok(closed(pictures, name), name)
  assert.match(pictures, /<input[^>]*aria-label="Picture subject"[^>]*value="AI is done for today"/)
  assert.ok(!closed(pictures, 'Boat'), 'a ready drawing needs no AI')
  const message = of('message', { text: 'HELLO' }, 'message')
  for (const name of ['AI, write this', 'A joke', 'a duck']) assert.ok(closed(message, name), name)
  assert.match(message, /<h2[^>]*>AI is done for today</)
  assert.match(message, /placeholder="Type your words"/)
  for (const name of ['Good night', 'Send to board']) assert.ok(!closed(message, name), name)
  // The other kind goes on.
  assert.ok(!closed(of('message', { text: 'HELLO' }, 'picture'), 'AI, write this'))
  const other = of('pic', { subject: 'a typed idea' }, 'message')
  assert.ok(!closed(other, 'Draw it'))
  assert.match(other, /value="a typed idea"/)
  // What is left of an earlier answer costs nothing, so another one can still be asked for.
  assert.ok(!closed(asked('pic', { made: { frame: BOAT } }, { ai: { picture: { ...none, out }, message: none } }, { at: 1 }), 'Another one'))
  assert.match(words(asked('pic', { made: { why: 'AI has drawn enough for today.', head: out, over: true } })), /^[^.]*AI is done for today[^.]*AI has drawn enough for today\./)
})

test('what AI made goes over no saved item, and a failure is not offered as a result', () => {
  const old = { item: { item: token('d'), name: 'Kite', by: 'Ada', rating: 4, note: '', frame: DUCK, words: null, live: null }, category: 'message', cells: DUCK }
  const open = { forms: { message: { name: 'Kite', by: 'Ada', rating: 4, open: {}, old } }, text: 'HELLO' }
  assert.ok(button(tapped('message', open), 'Save changes'))
  const joke = asked('message', { made: { frame: BOAT, words: { text: 'HA', border: '' } } }, {}, open)
  assert.equal(button(joke, 'Save changes'), undefined)
  assert.doesNotMatch(joke, /Changes “Kite”/)
  const other = (made: Record<string, unknown>) => words(asked('message', { on: false, made }, {}, {}))
  assert.match(other({ frame: BOAT }), /See the AI message/)
  assert.match(other({ why: 'AI did not answer. Try again.' }), /No AI message/)
})

test('without the AI desk the screen says so once, and everything else works', () => {
  const patch = { ai: { off: 'AI ideas come with the next update.' } }
  for (const [tab, name] of [['pic', 'Duck'], ['message', 'Good night']]) {
    const html = tapped(tab, { list: LIST }, patch)
    assert.equal(html.split('AI ideas come with the next update.').length, 2, tab)
    assert.doesNotMatch(html, /Draw it|AI, write this|AI surprise|A joke|What should AI draw/)
    assert.ok(button(html, name), name)
  }
  assert.doesNotMatch(draw('pic'), /next update/)
  assert.ok(button(draw('pic'), 'Draw it') && button(draw('message'), 'AI, write this'))
})

test('an idea is sent only when there is one and AI takes it', () => {
  assert.match(button(draw('pic'), 'Draw it') ?? '', / disabled/)
  assert.doesNotMatch(button(tapped('pic', { subject: 'a duck' }), 'Draw it') ?? 'disabled', /disabled/)
  assert.match(button(draw('message'), 'AI, write this') ?? '', / disabled/)
  assert.doesNotMatch(button(tapped('message', { text: 'a joke' }), 'AI, write this') ?? 'disabled', /disabled/)
  assert.match(button(tapped('message', { text: 'x'.repeat(121) }), 'AI, write this') ?? '', / disabled/)
})

test('words, a drawing and an open form are marked as not saved, on every tab, and nothing else is', () => {
  const marked = (tab: string) => / data-testid="board-studio"[^>]* data-unsaved=""/.test(draw(tab))
  const form = { name: '', by: 'Ada', rating: 5 }
  try {
    for (const [state, expected] of [
      [{}, false], [{ text: 'Copied from the library' }, true], [{ text: 'GOOD NIGHT', sample: 'GOOD NIGHT' }, false], [{ chosen: DUCK }, false], [{ art: 'r'.padEnd(132) }, true], [{ art: ' '.repeat(132) }, false],
      // Only a creator and stars were tapped, and then it was saved.
      [{ forms: { art: { ...form, open: {} } } }, true], [{ forms: { art: { ...form, open: undefined } } }, false],
    ] as const) {
      taps.boardTaps = state
      for (const tab of ['pic', 'message', 'art', 'library', 'schedule', '']) assert.equal(marked(tab), expected, `${tab} ${JSON.stringify(state)}`)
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
    assert.doesNotMatch(paused, /Offline/)
    assert.equal(paused.replaceAll(' disabled=""', ''), free.replaceAll(' disabled=""', ''))
  } finally {
    delete taps.boardTaps
  }
  for (const name of ['Turn off', 'Show 30 s']) assert.match(button(draw('schedule', {}, {}, false, true), name) ?? '', / disabled/, name)
})

test('the screen says when a send will not behave as expected', () => {
  for (const tab of ['pic', 'message', 'art', 'library']) {
    assert.match(draw(tab, { warn: 'The board is asleep.' }), /class="warn[^"]*">The board is asleep\./, tab)
    assert.doesNotMatch(draw(tab, { warn: '' }), /class="warn/, tab)
  }
})

test('schedule controls follow what the gateway offers', () => {
  const schedule = draw('schedule')
  assert.match(schedule, /Weather/)
  assert.match(button(schedule, 'Turn off') ?? '', /aria-label="Turn off Weather"/)
  assert.match(draw('schedule', {}, { autos: [] }), /No automations reported/)
})

test('timing, warnings and actions stay outside the fitted preview', () => {
  for (const tab of ['pic', 'message', 'art', 'library']) {
    taps.boardTaps = { fold: 'time' }
    let html: string
    try { html = draw(tab, { warn: 'The board is asleep.' }) } finally { delete taps.boardTaps }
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

test('a message can wait for the present one only where the board knows how', () => {
  const time = (patch: Record<string, unknown>, state: Record<string, unknown> = {}) => {
    taps.boardTaps = { fold: 'time', ...state }
    try { return draw('pic', {}, patch) } finally { delete taps.boardTaps }
  }
  assert.doesNotMatch(time({}), /After this one/)
  const fold = time({ stay: 'Until the board sleeps', after: 'After this one' })
  assert.match(fold, /Until the board sleeps<\/button>[\s\S]*?role="switch" aria-checked="false">After this one</)
  // What was chosen stays in sight once the fold is closed.
  assert.match(time({ after: 'After this one' }, { fold: '', later: true, stay: true }), /30 min \+, later<\/button>/)
})

test('the line above the preview tells of trouble', () => {
  for (const tab of ['pic', 'message', 'art', 'library', 'schedule']) {
    assert.doesNotMatch(draw(tab), /Offline\. Changes are paused\./, tab)
    assert.match(draw(tab, {}, {}, true), /data-testid="board-note"[\s\S]*Offline\. Changes are paused\./, tab)
  }
})

test('painting starts with seven big colours, and the letters and black are one tap away', () => {
  const colors = ['Red', 'Orange', 'Yellow', 'Green', 'Blue', 'Violet', 'White']
  const html = draw('art')
  for (const name of colors) assert.ok(button(html, `aria-label="${name}"`), name)
  assert.ok(button(html, 'Erase'))
  assert.doesNotMatch(html, /Black|aria-label="Characters"/, 'nobody sees a black flap on this board')
  assert.match(words(html), /Paint with your finger/)
  const folded = tapped('art', { fold: 'keys' })
  const keys = /aria-label="Characters">([\s\S]*?)<\/div>/.exec(folded)?.[1] ?? ''
  assert.equal(keys.match(/<button/g)?.length, 55)
  assert.ok(button(folded, 'Black'))
  for (const tab of ['message', 'art']) for (const name of ['Undo', 'Clear']) assert.match(button(draw(tab), name) ?? '', / disabled/, tab + name)
})

test('the time on the board is on its key, and can be typed as well as picked behind it', () => {
  assert.match(button(draw('message'), '30 min') ?? '', /aria-expanded="false" aria-label="Time on the board: 30 min"/)
  assert.doesNotMatch(draw('message'), /Minutes on the board/)
  const html = tapped('message', { fold: 'time' })
  assert.match(html, /<input(?=[^>]*aria-label="Minutes on the board")(?=[^>]*inputmode="numeric")(?=[^>]*value="30")/)
  const timing = html.slice(html.indexOf('data-testid="board-timing"'))
  assert.match(button(timing, '30 min') ?? '', /aria-pressed="true"/)
  assert.match(button(timing, '5 min') ?? '', /aria-pressed="false"/)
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
  assert.doesNotMatch(html, /Save changes|Save as new/)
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
  assert.doesNotMatch(button(html, 'Save changes') ?? 'disabled', /disabled/)
  // Without anything to draw there is nothing to save, and another tab still makes something new.
  assert.match(button(tapped('message', form('message', 'Kite', old)), 'Save changes') ?? '', / disabled/)
  assert.ok(button(tapped('art', { forms: { ...form('message', 'Kite', old).forms, ...form('art', 'Kite').forms } }), 'Save to library'))
  // Of an item that cannot be drawn only the name, creator and rating change, where it was chosen.
  const live = { ...saved, frame: null }
  const kept = tapped('library', { ...form('library', 'Kite', { item: live, category: 'message', cells: false }), picked: live })
  assert.doesNotMatch(button(kept, 'Save changes') ?? 'disabled', /disabled/)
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
