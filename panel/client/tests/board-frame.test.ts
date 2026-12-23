import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import postcss from 'postcss'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { EVERYDAY_LAYOUT } from '../src/core/layout.ts'
import { boardDetail, boardFact, boardTime } from '../src/core/board-detail.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { HOME_GROUP_IDS, ROOM_GROUPS, boardNote, describe, parseEntry, readView, type Entry, type EntryCache } from '../src/core/view-model.ts'

// The Board's display as a grid of cells (OP1043 H12). Every frame, key and label below is made up for the test.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
const HOME = new Set(HOME_GROUP_IDS)
const ROOM = new Set(ROOM_GROUPS.map(([id]) => id))
const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')

// The alphabet is the configuration card's own: its character codes as written, and its eight colours as a to h.
const cardSource = read('../../../appdaemon/apps/vestaboard_apps/vestaboard_configuration/vestaboard-configuration-card.js')
function table(name: string): [code: number, value: string][] {
  const body = new RegExp(`const ${name} = \\{([\\s\\S]*?)\\n\\};`).exec(cardSource)?.[1] ?? ''
  return [...body.matchAll(/(\d+): (?:"([^"]*)"|'([^']*)')/g)].map((pair) => [Number(pair[1]), pair[2] ?? pair[3]])
}
const CHARACTERS = table('CODE_TO_CHAR')
const COLORS = table('COLOR_MAP')
const LETTERS = CHARACTERS.map(([, char]) => char).join('')
const CHIPS = 'abcdefgh'
const ROWS = 6
const COLUMNS = 22
const BLANK = ' '.repeat(ROWS * COLUMNS)

/** A frame of 132 cells: the text from the first cell, then blanks. */
function cells(text = ''): string {
  return text + BLANK.slice(text.length)
}

const FRAME = cells(`${'a'.repeat(COLUMNS)}b MADE-UP BOARD 2031! b${LETTERS}${CHIPS}`)

function raw(patch: Record<string, unknown> = {}): Record<string, unknown> {
  return { label: 'Made-up board', group: 'board', kind: 'sensor', state: 'ok', attributes: {}, boardFrame: FRAME, ...patch }
}

function board(patch: Record<string, unknown> = {}): Entry {
  const parsed = parseEntry('board_001', raw(patch), HOME)
  assert.ok(parsed)
  return parsed
}

const PLAIN: Entry = { key: 'board_001', label: 'Made-up board', group: 'board', kind: 'sensor', state: 'ok', attributes: {} }

test('an idle Board can report a schedule independently of its frame', () => {
  const idle = { boardFrame: undefined, boardStatus: { sleeping: true, scheduled: [] } }
  assert.deepEqual(board(idle), { ...PLAIN, hasBoardStatus: true, boardSleep: 'Sleeping' })
  assert.deepEqual(board({ ...idle, boardFrame: 'broken' }), { ...PLAIN, hasBoardStatus: true, boardSleep: 'Sleeping' })
  for (const patch of [{ state: null }, { kind: 'image' }, { group: 'health' }, { boardStatus: [] }, { boardStatus: null }]) {
    assert.equal(board({ ...idle, ...patch }).hasBoardStatus, undefined)
  }
})

// What a source may be called, and that no report stands beside another state, is the gateway's: its
// test_home_wire.py and test_board_frame.py hold that contract.
test('Board detail words the zones, orders what is scheduled and has times in milliseconds', () => {
  const summary = {
    source: 'Calendar clock', sleeping: true, wake: '7:30 AM', expires: 1735800900,
    sequence: [{ source: 'Weather', zone: 'fallback', at: 1735800120, name: 'private' }],
    scheduled: [{ source: 'AI art', at: 1735800900 }, { source: 'Manual', at: 1735800060 }],
  }
  assert.deepEqual(boardDetail(raw({ boardStatus: summary })), {
    source: 'Calendar clock', expires: 1735800900000, sleep: 'Sleeping until 7:30 AM',
    sequence: [{ source: 'Weather', zone: 'Fallback', at: 1735800120000 }],
    scheduled: [{ source: 'Manual', at: 1735800060000, zone: '' }, { source: 'AI art', at: 1735800900000, zone: '' }],
  })
  // A frame waiting for its turn has no time. A board that reports nothing has no lists, which is not the same as empty ones.
  assert.deepEqual(boardDetail(raw({ boardStatus: { sequence: [{ source: 'Manual', zone: 'pending' }], scheduled: [] } })),
    { source: undefined, expires: 0, sleep: '', sequence: [{ source: 'Manual', zone: 'Pending', at: 0 }], scheduled: [] })
  for (const nothing of [undefined, null, raw()]) {
    assert.deepEqual(boardDetail(nothing), { source: undefined, expires: 0, sleep: '', sequence: undefined, scheduled: undefined })
  }
  assert.match(boardTime(60001, 0, false), /1:01 left/)
  assert.match(boardTime(3600000, 0, false), /1:00:00 left/)
  assert.match(boardTime(60000, 61000, false), /Expired/)
  assert.deepEqual([0, 1e300, -1e300].map((at) => boardTime(at, 0, false)), ['', '', ''], 'no time, or none a calendar reaches')
  assert.equal(boardTime(60000, 61000, false, true), 'Estimate passed')
  assert.match(boardTime(60000, 0, false, true), /^Est\. .*1:00 left/)
  assert.doesNotMatch(boardTime(60000, 61000, true, true), /Expired|passed|left/)
  assert.doesNotMatch(boardTime(60000, 61000, true), /Expired|left/)
  assert.match(boardTime(Date.parse('2031-01-03T01:45:00Z'), 0, true), /Jan 2.*8:45\s*PM/)
})

test('the alphabet is the card\'s codes as written and its eight colours as a to h', () => {
  assert.equal(CHARACTERS.length, 56)
  assert.deepEqual(CHARACTERS[0], [0, ' '])
  assert.deepEqual(COLORS.map(([code]) => code), [63, 64, 65, 66, 67, 68, 69, 70])
  assert.equal(new Set(LETTERS).size, LETTERS.length)
  // No character of the card is one of the colour letters, so a cell reads one way only.
  for (const chip of CHIPS) assert.equal(LETTERS.includes(chip), false, chip)
  // Each of the card's characters and colours is accepted in a cell, and no other ASCII or wider character is.
  const allowed = new Set(LETTERS + CHIPS)
  assert.equal(allowed.size, 64)
  for (let code = 0; code < 256; code += 1) {
    const char = String.fromCharCode(code)
    assert.equal(board({ boardFrame: cells(char) }).boardFrame !== undefined, allowed.has(char), `code ${code}`)
    assert.equal(board({ boardFrame: BLANK.slice(1) + char }).boardFrame !== undefined, allowed.has(char), `last cell, code ${code}`)
  }
  for (const char of ['°', '❤', '█', 'é', 'Ａ', ' ', '﻿', ' ']) {
    assert.equal(board({ boardFrame: cells(char) }).boardFrame, undefined, char)
  }
})

test('a frame of exactly 132 allowed cells is kept as sent on an ok board sensor', () => {
  assert.equal(FRAME.length, 132)
  assert.deepEqual(board(), { ...PLAIN, boardFrame: FRAME })
  // A display that is all blank is a frame like any other.
  assert.equal(board({ boardFrame: BLANK }).boardFrame, BLANK)
  assert.equal(board({ boardFrame: 'h'.repeat(132) }).boardFrame, 'h'.repeat(132))
  // The frame adds no reading and no attribute row.
  assert.deepEqual(describe(board(), NOW), describe(PLAIN, NOW))
  assert.deepEqual(attributeRows(board(), NOW), [])
})

test('any other frame is left out and the reading stays as it was', () => {
  const grid = Array.from({ length: ROWS }, () => Array<number>(COLUMNS).fill(0))
  const refused: Record<string, unknown> = {
    missing: undefined,
    null: null,
    'a number': 132,
    true: true,
    empty: '',
    'one cell short': BLANK.slice(1),
    'one cell over': `${BLANK} `,
    'two frames': BLANK + BLANK,
    'a trailing line break': `${BLANK}\n`,
    'a line break for a cell': cells('MADE\nUP'),
    'rows on lines': Array(ROWS).fill(' '.repeat(COLUMNS)).join('\n'),
    'a tab': cells('\t'),
    'a nul': cells('\u0000'),
    'lower case': cells('made up'),
    'a colour past h': cells('i'),
    markup: cells('<b>MADE UP</b>'),
    'an entity': cells('&amp;'),
    'a surrogate pair': cells('😀').slice(0, 132),
    'the code grid': grid,
    'the code grid as text': JSON.stringify(grid),
    'a list of cells': [...BLANK],
    'a list holding the frame': [FRAME],
    'an object': { frame: FRAME },
    'a text object': new String(FRAME),
  }
  for (const [name, boardFrame] of Object.entries(refused)) {
    const entry = board({ boardFrame })
    assert.deepEqual(entry, PLAIN, name)
    assert.deepEqual(describe(entry, NOW), { title: 'Made-up board', value: 'Ok', detail: '', tone: 'on' }, name)
  }
})

test('only a Home board sensor whose state is exactly ok carries a frame', () => {
  for (const state of [null, 'unavailable', 'unknown', 'OK', 'Ok', 'ok ', ' ok', 'okay', 'error', 'on', '']) {
    const other = board({ state })
    assert.equal('boardFrame' in other, false, String(state))
    assert.equal(other.state, state)
  }
  for (const kind of ['input_text', 'binary_sensor', 'media_player', 'camera', 'Sensor']) {
    assert.equal('boardFrame' in board({ kind }), false, kind)
  }
  for (const group of HOME_GROUP_IDS.filter((id) => id !== 'board')) {
    assert.equal('boardFrame' in board({ group }), false, group)
  }
  // A room has no board group, so the entry itself is not accepted there.
  assert.equal(parseEntry('board_001', raw(), ROOM), null)
  // Only the top-level field is read. Nothing inside the attributes is a frame, and none of it is kept.
  const nested = board({ boardFrame: undefined, attributes: { boardFrame: FRAME, current_frame: '[[0]]', queue: 'made-up', library: 'made-up' } })
  assert.deepEqual(nested, PLAIN)
  for (const field of ['board_frame', 'frame', 'boardframe', 'BoardFrame', 'current_frame', 'characters']) {
    assert.equal('boardFrame' in board({ boardFrame: undefined, [field]: FRAME }), false, field)
  }
  // Nothing else the gateway might send beside the frame is copied onto the entry.
  assert.deepEqual(board({ current_frame: '[[0]]', queue: ['made-up'], library: { made: 'up' } }), { ...PLAIN, boardFrame: FRAME })
})

test('a frame that is no longer valid is cleared from the view, and the other readings are kept', () => {
  const cache: EntryCache = new WeakMap()
  const other = raw({ label: 'Made-up note', kind: 'input_text', state: 'Made-up words', boardFrame: undefined })
  const before = readView('home', { board_001: raw(), other_002: other }, cache)
  assert.equal(before.byGroup.board[0].boardFrame, FRAME)
  assert.equal(before.byGroup.board.length, 2)
  for (const next of [raw({ boardFrame: undefined }), raw({ boardFrame: '' }), raw({ state: 'error' }), raw({ state: null }), raw({ boardFrame: FRAME.slice(1) })]) {
    const after = readView('home', { board_001: next, other_002: other }, cache)
    assert.equal(after.byGroup.board.some((entry) => 'boardFrame' in entry), false)
    assert.equal(after.byGroup.board[1], before.byGroup.board[1])
    assert.equal(after.skipped, 0)
  }
  const changed = readView('home', { board_001: raw({ boardFrame: BLANK }), other_002: other }, cache)
  assert.equal(changed.byGroup.board[0].boardFrame, BLANK)
})

const view = read('../src/views/BoardFrame.svelte')
const card = read('../src/views/GroupCard.svelte')
const sheet = read('../src/views/Detail.svelte')

/** The cells the shared view draws for a frame, from its own server render: no browser and nothing fetched. */
async function drawn(frame?: string, note?: string): Promise<{ html: string; cells: { color: string | undefined; text: string }[] }> {
  const { js, warnings } = compile(view, { filename: 'BoardFrame.svelte', generate: 'server' })
  assert.deepEqual(warnings, [])
  const code = js.code.replace(/from '(svelte[^']*)'/g, (_, name: string) => `from '${import.meta.resolve(name)}'`)
  const module = await import(`data:text/javascript,${encodeURIComponent(code)}`) as { default: Component<{ frame?: string; note?: string }> }
  const html = render(module.default, { props: { frame, note } }).body.replaceAll(/<!--[^>]*-->/g, '')
  const unescape = (text: string) => text.replaceAll('&lt;', '<').replaceAll('&quot;', '"').replaceAll('&amp;', '&')
  const found = [...html.matchAll(/<span(?: data-color="([a-h])")?>([^<]*)<\/span>/g)]
  return { html, cells: found.map((cell) => ({ color: cell[1], text: unescape(cell[2]) })) }
}

test('a board with nothing to show says why, and never shows a raw reading', async () => {
  // As on the wall when AppDaemon stops: the status is gone and the picture's own state is a moment.
  const image = parseEntry('board_002', raw({ kind: 'image', state: '2031-01-06T09:15:42.123456+00:00', boardFrame: undefined }), HOME)
  assert.ok(image)
  assert.doesNotMatch(describe(image, NOW).value, /\d{4}-\d\d|T\d\d:|\+00/)
  assert.match(describe(image, NOW).value, /\d{1,2}:\d\d/)
  assert.equal(boardNote(undefined), 'Vestaboard is not reporting')
  assert.equal(boardNote(board({ state: null, boardFrame: undefined })), 'Vestaboard is not reporting')
  assert.equal(boardNote(board({ boardFrame: undefined, boardStatus: {} })), 'No frame available')
  // A sleeping board is blank on purpose. A wake time that is not one is left out.
  const asleep = (wake: unknown, boardFrame?: string) => boardNote(board({ boardFrame, boardStatus: { sleeping: true, wake } }))
  assert.equal(asleep('7:30 AM', BLANK), 'Sleeping until 7:30 AM')
  assert.equal(asleep('7:30 AM'), 'Sleeping until 7:30 AM')
  assert.equal(asleep('<b>soon</b>', BLANK), 'Sleeping')
  // A message still up, or a blank frame someone sent, needs no explanation.
  assert.equal(asleep('7:30 AM', FRAME), '')
  assert.equal(boardNote(board({ boardFrame: BLANK, boardStatus: { sleeping: false } })), '')
  // The line sits on blank flaps, which are all still there, and names the picture.
  const { html } = await drawn(undefined, 'Vestaboard is not reporting')
  assert.match(html, /aria-label="Vestaboard is not reporting">(?:<span> <\/span>){132}<span class="say">Vestaboard is not reporting<\/span><\/span>$/)
})

test('More info names the board\'s connection in words, and never the publisher\'s own state', () => {
  const board = parseEntry('board_001', raw(), HOME)
  assert.ok(board)
  const shown = describe(boardFact(board), NOW)
  assert.deepEqual([shown.title, shown.value], ['Board connection', 'Working'])
  assert.equal(boardFact(board).boardFrame, board.boardFrame)
  const lost = describe(boardFact({ ...board, state: null }), NOW)
  assert.deepEqual([lost.title, lost.value, lost.tone], ['Board connection', 'Unavailable', 'na'])
  const image = parseEntry('board_002', raw({ kind: 'image', boardFrame: undefined }), HOME)
  assert.ok(image)
  assert.deepEqual(boardFact(image), { ...image, label: 'Last changed' })
})

test('the grid has 132 cells in order: one character each, and a colour in place of its letter', async () => {
  const { html, cells: shown } = await drawn(FRAME)
  assert.match(html, /^<span class="vb" data-testid="board-frame" role="img" aria-label="[^"]+">(?:<span(?: data-color="[a-h]")?>[^<]*<\/span>){132}<\/span>$/)
  assert.match(html.replace(/ +/g, ' '), /aria-label="red orange MADE-UP BOARD 2031!.*red orange yellow green blue violet white black"/)
  assert.ok(card.includes("aria-label={group === 'board' ? blank || label : undefined}"))
  assert.equal(shown.length, 132)
  for (const [at, char] of [...FRAME].entries()) {
    const chip = CHIPS.includes(char)
    assert.deepEqual(shown[at], { color: chip ? char : undefined, text: chip ? '' : char }, `cell ${at}`)
  }
  // A blank cell holds its space, and every colour is drawn at least once.
  assert.equal(shown.filter((cell) => cell.text === ' ').length, [...FRAME].filter((char) => char === ' ').length)
  assert.deepEqual([...new Set(shown.flatMap((cell) => cell.color ?? []))].sort(), [...CHIPS])
  // An all-blank display is 132 cells of one space.
  const blank = await drawn(BLANK)
  assert.match(blank.html, /aria-label="Blank board"/)
  assert.deepEqual(blank.cells, Array(132).fill({ color: undefined, text: ' ' }))
})

test('the view is text in spans only: nothing to press, load or inject', () => {
  assert.deepEqual(compile(view, { filename: 'BoardFrame.svelte', generate: 'client' }).warnings, [])
  const markup = view.replace(/<(script|style)[\s\S]*?<\/\1>/g, '')
  assert.deepEqual([...new Set([...markup.matchAll(/<([A-Za-z][\w-]*)/g)].map((tag) => tag[1]))], ['span'])
  assert.doesNotMatch(view, /\bon[a-z]+=|href|src=|tabindex|style=|url\(|\{@html|innerHTML|\bfetch\b|import\(|https?:|console/)
  assert.ok(markup.includes('{#each frame as cell, at (at)}'))
  assert.ok(markup.includes("<span data-color={cell > 'Z' ? cell : undefined}>{cell > 'Z' ? '' : cell}</span>"))
  // Every allowed character sorts at or before Z, and every colour letter after it.
  for (const char of LETTERS) assert.ok(char <= 'Z', char)
  for (const chip of CHIPS) assert.ok(chip > 'Z', chip)
})

test('Home and the detail it opens draw the same view with the same words', () => {
  for (const [name, source] of [['GroupCard.svelte', card], ['Detail.svelte', sheet]] as const) {
    assert.deepEqual(compile(source, { filename: name, generate: 'client' }).warnings.map((warning) => warning.code), [], name)
    assert.match(source, /^\s*import BoardFrame from '\.\/BoardFrame\.svelte'$/m, name)
    assert.equal(source.match(/<BoardFrame\b/g)?.length, 1, name)
  }
  // The card keeps its heading and its one button. The grid always stands in for the rows.
  assert.match(card, /\{:else if group === 'board'\}\s*<BoardFrame frame=\{board\?\.boardFrame\} note=\{blank\} \/>\s*\{:else if weather\}/)
  assert.ok(card.includes("const blank = $derived(group === 'board' ? boardNote(board) : '')"))
  assert.ok(sheet.includes('<BoardDetail frame={board.boardFrame} note={boardNote(board)} '))
  // Until its file is here the sheet says so. The plain cards would flash up and be replaced.
  assert.match(sheet, /<BoardDetail [^>]*?more=[^\n]+\/>\s*\{:else if board && !boardFailed && !\$detail\?\.boardInfo\}\s*<p class="muted wait" role="status">Opening the board…<\/p>/)
  assert.ok(sheet.includes("import('./BoardDetail.svelte').then(module => BoardDetail = module.default, () => boardFailed = true)"))
  assert.equal(card.match(/<button\b/g)?.length, 1)
  assert.match(card, /<span class="title grow ell" class:old>\{old \?\? title\}<\/span>/)
  // The same tap opens the group's detail. There the entry keeps its usual reading, and the grid has the card after it.
  assert.ok(card.includes('detail.set({ title: label, group })'))
  assert.match(sheet, /\{#each entries as entry \(entry\.key\)\}\s*<FactCard \{entry\} now=\{\$now\} \/>\s*\{#if entry\.boardFrame\}\s*<article class="card"><BoardFrame frame=\{entry\.boardFrame\} \/><\/article>\s*\{\/if\}\s*\{#if entry\.photoRevision\}/)
  assert.match(sheet, /homeGroup === 'calendar' \? 'Family Calendar' : \$detail\?\.title/)
  assert.match(sheet, /<h1 class="grow ell">\{title\}<\/h1>/)
  // The grid is the same in each of the twelve places: nothing in the card sizes it by place.
  assert.equal(EVERYDAY_LAYOUT.slots.length, 12)
  assert.ok(EVERYDAY_LAYOUT.slots.some((slot) => slot.id === 'board'))
  assert.doesNotMatch(card, /board[^\n]*\b(place|room|perLine)\b/)
})

test('the board is 22 by 6 separate flaps that fill their space in its real shape and colours', () => {
  const rules = new Map<string, Record<string, string>>()
  const style = /<style>([\s\S]*)<\/style>/.exec(view)?.[1] ?? ''
  postcss.parse(style).walkRules((rule) => {
    const found: Record<string, string> = {}
    rule.walkDecls((declaration) => { found[declaration.prop] = declaration.value })
    rules.set(/^:global\((.*)\)$/.exec(rule.selector)?.[1] ?? '', found)
  })
  // The rules live with the view and nowhere else, so no second copy can drift.
  for (const name of ['app', 'kitchen', 'glass', 'glance', 'christmas']) {
    assert.doesNotMatch(read(`../src/styles/${name}.css`), /\.vb [>{]|\.vb\)[^,]*\{\s*background/, name)
  }
  assert.equal(rules.get('.vb')?.['grid-template'], 'repeat(6, auto) / repeat(22, auto)')
  assert.equal(rules.get('.vb')?.['container-type'], 'inline-size')
  // On Home the grid takes the rows' space and is measured both ways.
  assert.deepEqual(rules.get('.group > .vb'), { flex: '1', width: '100%', 'min-height': '0', 'container-type': 'size' })

  const flap = rules.get('.vb > span') ?? {}
  const times = (value: string) => Number(/^calc\(var\(--flap\) \* (-?[\d.]+)\)/.exec(value)?.[1])
  const squeeze = Number(/^scaleX\(([\d.]+)\)$/.exec(flap.transform)?.[1])
  const [down, across] = flap.margin.split(/ (?=calc)/).map(times)
  const layout = times(flap.width), width = layout * squeeze, height = times(flap.height)
  const [columns, rows] = [layout + 2 * across, height + 2 * down]
  // A flap keeps the real proportions (1 3/16 by 2 1/32 inches), with frame showing on every side of it.
  assert.ok(Math.abs(width - 1) < 0.01, `flap width ${width}`)
  assert.ok(Math.abs(height / width - (2 + 1 / 32) / (1 + 3 / 16)) < 0.02, `flap shape ${height / width}`)
  assert.ok(columns - width >= 0.2, `gap across ${columns - width}`)
  assert.ok(rows - height >= 0.4, `gap down ${rows - height}`)
  // 22 columns and 6 rows with their gaps are exactly the space the flap is sized from.
  const fit = /^min\(100cqw \/ ([\d.]+), 100cqh \/ ([\d.]+)\)$/.exec(flap['--flap'])
  assert.ok(Math.abs(Number(fit?.[1]) - COLUMNS * columns) < 0.05)
  assert.ok(Math.abs(Number(fit?.[2]) - ROWS * rows) < 0.05)
  // The editors size the board from the height they have, by the same shape.
  const studio = Number(/100cqh \* ([\d.]+)\)/.exec(read('../src/views/BoardStudio.svelte'))?.[1])
  assert.ok(Math.abs(studio - Number(fit?.[1]) / Number(fit?.[2])) < 0.001)

  // The colours of the physical flaps, as the board's own integration draws them.
  const colors = ['#da291c', '#fa7400', '#fcb81b', '#1f9a44', '#2083d5', '#702f8a', '#fff', '#000']
  assert.deepEqual([...CHIPS].map((chip) => rules.get(`.vb > [data-color='${chip}']`)), colors.map((color) => ({ 'background-color': color })))
  for (const found of rules.values()) {
    assert.doesNotMatch(Object.values(found).join(' '), /url\(|transition|animation|blur|filter/)
  }
})
