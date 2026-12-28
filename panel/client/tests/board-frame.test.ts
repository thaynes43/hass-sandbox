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
import { boardNote, describe, parseEntry, readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { sent } from './helpers.ts'
import { said } from './said.ts'

// The Board's display as a grid of cells (OP1043 H12). Every frame, key and label below is made up for the test.
// Which frames, states and publishers may carry a grid or a schedule is the gateway's: its test_board_frame.py and
// test_home_wire.py hold that contract, with the card's own alphabet. This file reads what may arrive.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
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
  return sent({ label: 'Made-up board', group: 'board', kind: 'sensor', state: 'ok', attributes: {}, boardFrame: FRAME, ...patch })
}

function board(patch: Record<string, unknown> = {}): Entry {
  const parsed = parseEntry('board_001', raw(patch))
  assert.ok(parsed)
  return parsed
}

const PLAIN: Entry = { key: 'board_001', label: 'Made-up board', group: 'board', kind: 'sensor', state: 'ok', attributes: {} }

test('an idle Board can report a schedule independently of its frame', () => {
  const idle = board({ boardFrame: undefined, boardStatus: { sleeping: true, scheduled: [] } })
  assert.deepEqual([idle.boardFrame, boardNote(idle)], [undefined, 'Sleeping'])
  // The sheet shows the grid's screen for either of the two.
  assert.ok(read('../src/views/Detail.svelte').includes('entries.find(entry => entry.boardFrame || entry.boardStatus) ?? entries[0]'))
})

test('Board detail words the zones, orders what is scheduled and has times in milliseconds', () => {
  const summary = {
    source: 'Calendar clock', sleeping: true, wake: '7:30 AM', waits: 'It shows later.', expires: 1735800900,
    sequence: [{ source: 'Weather', zone: 'fallback', at: 1735800120, name: 'private' }],
    scheduled: [{ source: 'AI art', at: 1735800900 }, { source: 'Manual', at: 1735800060 }],
  }
  assert.deepEqual(boardDetail(raw({ boardStatus: summary })), {
    source: 'Calendar clock', now: 'Calendar clock', plan: undefined, expires: 1735800900000, sleep: 'Sleeping until 7:30 AM', waits: 'It shows later.',
    sequence: [{ source: 'Weather', zone: 'Fallback', at: 1735800120000 }],
    scheduled: [{ source: 'Manual', at: 1735800060000, zone: '' }, { source: 'AI art', at: 1735800900000, zone: '' }],
  })
  // A frame waiting for its turn has no time. A board that reports nothing has no lists, which is not the same as empty ones.
  assert.deepEqual(boardDetail(raw({ boardStatus: { sequence: [{ source: 'Manual', zone: 'pending' }], scheduled: [] } })),
    { source: undefined, now: undefined, plan: undefined, expires: 0, sleep: '', waits: undefined, sequence: [{ source: 'Manual', zone: 'Pending', at: 0 }], scheduled: [] })
  for (const nothing of [undefined, null, raw()]) {
    assert.deepEqual(boardDetail(nothing), { source: undefined, now: undefined, plan: undefined, expires: 0, sleep: '', waits: undefined, sequence: undefined, scheduled: undefined })
  }
  // The program that keeps the board says it all itself, with one line for whoever sends something.
  const told = { source: 'Weather', now: 'Weather, until 1:00 PM. Then Clock', plan: { why: 'Its turn', keys: [], rows: [], all: [] } }
  const { source, now, plan } = boardDetail(raw({ boardStatus: told }))
  assert.deepEqual({ source, now, plan }, told)
  // One minute runs until it is over. The day stands there only if it is another one, by the clocks of the house.
  const at = (hour: string, day = '06') => Date.parse(`2031-01-${day}T${hour}:00-05:00`)
  assert.equal(boardTime(at('08:00'), at('07:31'), false), '8:00 AM · 29 min left')
  assert.equal(boardTime(at('08:00'), at('07:59') + 1, false), '8:00 AM · 1 min left')
  assert.equal(boardTime(at('08:00'), at('07:00'), false), '8:00 AM · 1 h left')
  assert.equal(boardTime(at('08:05'), at('06:00') - 1, false), '8:05 AM · 2 h 6 min left')
  assert.equal(boardTime(at('06:45', '07'), at('23:45'), false), 'Jan 7, 6:45 AM · 7 h left')
  assert.equal(boardTime(at('23:50'), at('23:45'), false), '11:50 PM · 5 min left', 'it is another day in Greenwich')
  assert.match(boardTime(60000, 61000, false), /Expired/)
  assert.deepEqual([0, 1e300, -1e300].map((at) => boardTime(at, 0, false)), ['', '', ''], 'no time, or none a calendar reaches')
  assert.equal(boardTime(60000, 61000, false, true), 'Estimate passed')
  assert.match(boardTime(60000, 0, false, true), /^Est\. .* · 1 min left$/)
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
  assert.equal(new Set(LETTERS + CHIPS).size, 64)
})

test('a frame of 132 cells is kept as sent, and changes nothing of the reading', () => {
  assert.equal(FRAME.length, 132)
  assert.equal(board().boardFrame, FRAME)
  // A display that is all blank is a frame like any other.
  assert.equal(board({ boardFrame: BLANK }).boardFrame, BLANK)
  // The frame adds no reading and no attribute row.
  assert.deepEqual(describe(board(), NOW), describe(PLAIN, NOW))
  assert.deepEqual(attributeRows(board(), NOW), [])
})

test('a frame that is no longer sent is cleared from the view, and the other readings are kept', () => {
  const cache: EntryCache = new WeakMap()
  const other = raw({ label: 'Made-up note', kind: 'input_text', state: 'Made-up words', boardFrame: undefined })
  const before = readView('home', { board_001: raw(), other_002: other }, cache)
  assert.equal(before.byGroup.board[0].boardFrame, FRAME)
  assert.equal(before.byGroup.board.length, 2)
  for (const state of ['ok', 'error', null]) {
    const next = raw({ state, boardFrame: undefined })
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
  const image = parseEntry('board_002', raw({ kind: 'image', state: '2031-01-06T09:15:42.123456+00:00', boardFrame: undefined }))
  assert.ok(image)
  assert.doesNotMatch(describe(image, NOW).value, /\d{4}-\d\d|T\d\d:|\+00/)
  assert.match(describe(image, NOW).value, /\d{1,2}:\d\d/)
  assert.equal(boardNote(undefined), 'Vestaboard is not reporting')
  assert.equal(boardNote(board({ state: null, boardFrame: undefined })), 'Vestaboard is not reporting')
  assert.equal(boardNote(board({ boardFrame: undefined, boardStatus: {} })), 'No frame available')
  // A sleeping board is blank on purpose. A wake time is said when one is sent.
  const asleep = (wake: unknown, boardFrame?: string) => boardNote(board({ boardFrame, boardStatus: { sleeping: true, wake } }))
  assert.equal(asleep('7:30 AM', BLANK), 'Sleeping until 7:30 AM')
  assert.equal(asleep('7:30 AM'), 'Sleeping until 7:30 AM')
  assert.equal(asleep(undefined, BLANK), 'Sleeping')
  // A message still up, or a blank frame someone sent, needs no explanation.
  assert.equal(asleep('7:30 AM', FRAME), '')
  assert.equal(boardNote(board({ boardFrame: BLANK, boardStatus: { sleeping: false } })), '')
  // The line sits on blank flaps, which are all still there, and names the picture.
  const { html } = await drawn(undefined, 'Vestaboard is not reporting')
  assert.match(html, /aria-label="Vestaboard is not reporting">(?:<span> <\/span>){132}<span class="say">Vestaboard is not reporting<\/span><\/span>$/)
})

test('More info names the board\'s connection in words, and never the publisher\'s own state', () => {
  const board = said(parseEntry('board_001', raw())!)
  const shown = describe(boardFact(board), NOW)
  assert.deepEqual([shown.title, shown.value], ['Board connection', 'Working'])
  assert.equal(boardFact(board).boardFrame, board.boardFrame)
  const lost = describe(boardFact({ ...board, state: null, said: undefined }), NOW)
  assert.deepEqual([lost.title, lost.value, lost.tone], ['Board connection', 'Unavailable', 'na'])
  const image = parseEntry('board_002', raw({ kind: 'image', boardFrame: undefined }))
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
  // The board itself can also show a degree sign, which is a letter and no colour.
  assert.deepEqual((await drawn('72°'.padEnd(132))).cells.slice(0, 4).map(({ color, text }) => color ?? text), ['7', '2', '°', ' '])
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
  assert.ok(markup.includes('<span data-color={color ? cell : undefined}>{color ? \'\' : cell}</span>'))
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
  assert.match(sheet, /<BoardDetail [^>]*?more=[^\n]+\/>/)
  assert.match(sheet, /\{:else if [^\n]*!lost && \(cctv [^\n]*\|\| board && !\$detail\?\.boardInfo\)\}\s*<p class="muted wait" role="status">Opening \{title\}…<\/p>/)
  assert.ok(sheet.includes("import('./BoardDetail.svelte').then(module => BoardDetail = module.default, lose)"))
  assert.equal(card.match(/<button\b/g)?.length, 1)
  assert.match(card, /<span class="title grow ell" class:old>\{old \?\? title\}<\/span>/)
  // The same tap opens the group's detail. There the entry keeps its usual reading, and the grid has the card after it.
  assert.ok(card.includes('detail.set({ title, group, from: target })'))
  assert.match(sheet, /\{#each entries as entry \(entry\.key\)\}\s*<FactCard \{entry\} now=\{\$now\} \/>\s*\{#if entry\.boardFrame\}\s*<article class="card"><BoardFrame frame=\{entry\.boardFrame\} \/><\/article>\s*\{\/if\}\s*\{#if entry\.photoRevision\}/)
  // What the flaps showed today stands under the cards, over the whole width.
  assert.match(sheet, /\{\/each\}\s*\{#if board\?\.boardFrame\}<div class="empty"><History entry=\{board\} \/><\/div>\{\/if\}\s*<\/div>/)
  assert.match(card, /const title = group === 'movies' \? 'Media & Movies' : group === 'calendar' \? 'Family Calendar' : label\n/)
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
  // The popup sizes the board from the height it has, by the same shape, less the room for its frame and mark.
  const studio = Number(/100cqh \* ([\d.]+) - 56px\)/.exec(read('../src/views/BoardDetail.svelte'))?.[1])
  assert.ok(Math.abs(studio - Number(fit?.[1]) / Number(fit?.[2])) < 0.001)

  // The colours of the physical flaps, as the board's own integration draws them.
  const colors = ['#da291c', '#fa7400', '#fcb81b', '#1f9a44', '#2083d5', '#702f8a', '#fff', '#000']
  assert.deepEqual([...CHIPS].map((chip) => rules.get(`.vb > [data-color='${chip}']`)), colors.map((color) => ({ 'background-color': color })))
  for (const found of rules.values()) {
    assert.doesNotMatch(Object.values(found).join(' '), /url\(|transition|animation|blur|filter/)
  }
})

test('a note wraps inside a narrow board, and while arranging the card is drawn in dark colors on its black', () => {
  const rules = new Map<string, Record<string, string>>()
  postcss.parse(/<style>([\s\S]*)<\/style>/.exec(view)?.[1] ?? '').walkRules((rule) => {
    const found: Record<string, string> = {}
    rule.walkDecls((declaration) => { found[declaration.prop] = declaration.value })
    rules.set(/^:global\((.*)\)$/.exec(rule.selector)?.[1] ?? '', found)
  })
  // On one line "Vestaboard is not reporting" ran past a half-width place at 1280x720 and 1920x1080 (measured). As
  // wide as its words and no wider than the board, it keeps one line where that fits and wraps where it does not.
  const say = rules.get('.vb > .say') ?? {}
  assert.equal(say.width, 'max-content')
  assert.equal(say['max-width'], '90%')
  assert.equal(say['white-space'], undefined)
  // Its sides are 1em on a full place and narrower on a half one, so the words take two lines there and the note stays
  // inside the card: 47 px of 53 at 1280x720 and 62 of 64 at 1920x1080 (measured).
  assert.equal(say.padding, '0.5em min(1em, 5cqw)')
  // Its heading shows only while arranging, on #101112: the page's light-mode words were 1.97 to 2.75:1 there and its
  // dashed outline 2.03 to 2.91:1 (measured). In the dark mode's colors they hold, in every theme.
  assert.equal(rules.get(".home .group[data-slot='home.board']:has(> .vb)")?.background, '#101112')
  assert.deepEqual(rules.get(".home .group[data-slot='home.board']:has(> .vb)[data-arr]"), { 'color-scheme': 'dark' })
  assert.deepEqual(rules.get(".home .group[data-slot='home.board']:has(> .vb):not([data-arr]) > .head"), { display: 'none' })
})
