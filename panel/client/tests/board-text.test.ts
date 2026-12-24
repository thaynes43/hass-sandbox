import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { BLANK, CHARACTERS, layoutText, minutesOf, paint, SWATCHES } from '../src/core/board-text.ts'

// Drawing with characters and opening a saved frame as text (OP1437). Every frame here is made up.

test('the drawing keys are the original card\'s character palette', () => {
  const card = readFileSync(new URL('../../../appdaemon/apps/vestaboard_apps/vestaboard_configuration/vestaboard-configuration-card.js', import.meta.url), 'utf8')
  const table = /const CODE_TO_CHAR = \{([\s\S]*?)\n\};/.exec(card)?.[1] ?? ''
  const original = [...table.matchAll(/\d+: (?:"([^"]*)"|'([^']*)')/g)].map(pair => pair[1] ?? pair[2]).filter(char => char !== ' ')
  assert.equal(original.length, 55)
  assert.deepEqual([...CHARACTERS].sort(), original.sort())
})

/** 132 cells that the gateway takes. It refuses all else (test_board_actions.py). */
const isFrame = (frame: string) => frame.length === BLANK.length && [...frame].every(cell => (' °abcdefgh' + CHARACTERS).includes(cell))

test('every character and colour can be painted, and nothing off the board', () => {
  for (const cell of [...CHARACTERS, ...SWATCHES.map(([code]) => code)]) {
    const next = paint(BLANK, 131, cell)
    assert.equal(next, BLANK.slice(1) + cell, cell)
    assert.equal(paint(next, 131, ' '), BLANK)
  }
  assert.equal(paint(BLANK, -1, 'A'), BLANK)
})

test('a degree sign can be typed and drawn over', () => {
  const { frame, missing } = layoutText('Shed 27°')
  assert.deepEqual([frame.trim(), missing], ['SHED 27°', []])
  assert.ok(isFrame(paint(frame, 0, 'A')))
})

// The gateway tells what a saved message says. Its test_board_live.py gets the same text and border from the same frames.
test('a saved message is drawn again from its text and border', () => {
  const cases = JSON.parse(readFileSync(new URL('board-words.json', import.meta.url), 'utf8')) as { text: string; border: string; rows: string[] }[]
  assert.ok(cases.length >= 8)
  for (const { text, border, rows } of cases) {
    const { frame, over } = layoutText(text, border)
    assert.ok(isFrame(frame))
    assert.deepEqual([frame.match(/.{22}/g), over], [rows, 0], text)
  }
})

test('typed minutes are whole and within the gateway bounds, or refused', () => {
  for (const [text, minutes] of [['1', 1], [' 45 ', 45], ['1440', 1440]] as const) assert.equal(minutesOf(text), minutes)
  for (const text of ['', '0', '1441', '-5', '1.5', '1e3', '5 min']) assert.equal(minutesOf(text), 0, text)
})

// The gateway's test_board_live.py runs the same cases through the controller's own code, so what is drawn here is what hangs.
// Of a value the first is what Home Assistant has, and the second what the gateway makes of it for the display.
interface Case { about: string; text: string; border: string; values: Record<string, [string | null, string]>; rows: string[] }
const CASES = JSON.parse(readFileSync(new URL('board-live.json', import.meta.url), 'utf8')) as Case[]

test('a line with live values is drawn as the controller will lay it out', () => {
  assert.ok(CASES.length >= 9)
  for (const { about, text, border, values, rows } of CASES) {
    const drawn = layoutText(text, border, new Map(Object.entries(values).map(([name, [, tiles]]) => [name, tiles])))
    assert.deepEqual(drawn.frame.match(/.{22}/g), rows, about)
    assert.ok(drawn.live && isFrame(drawn.frame), about)
  }
})

test('brackets are a live value only around a name the gateway gave', () => {
  const values = new Map([['Shed', '69°F']])
  const typed = layoutText('[Shed door] [Shed', '', values)
  assert.deepEqual([typed.live, typed.missing, typed.frame.trim()], [false, ['[', ']'], 'SHED DOOR SHED'])
  for (const text of ['Shed', '[Shed', 'Shed]', 'xShedx', '[Shedx', '(Shed)', '[[Shed', '[Sh\ned]', '[ Shed]', '[constructor]', '[]']) assert.equal(layoutText(text, '', values).live, false, text)
  const mixed = layoutText('{sensor.made_up} [Other] [Shed] é', '', values)
  assert.deepEqual([mixed.live, mixed.missing], [true, ['{', '_', '}', '[', ']']])
  assert.equal(layoutText('[Shed] [Other]', '', values).live, true)
  // Without one a long word is still split. With one it is cut, as the controller does.
  const words = (text: string) => layoutText(text, '', values).frame.trim().split(/ +/)
  assert.deepEqual(words('x'.repeat(23)), ['X'.repeat(22), 'X'])
  assert.deepEqual(words('x'.repeat(23) + ' [Shed]'), ['X'.repeat(22), '69°F'])
  assert.equal(layoutText('[Shed]\n'.repeat(7), '', values).over, 1)
  // Six rows filled to the last cell are more with their gaps than the controller takes, and it cuts the values.
  // The gateway's tests have the same two through the controller.
  const full = (first: number, name = '[Shed]') => layoutText(`${'x'.repeat(first)}\n${('x'.repeat(21) + '\n').repeat(4)}${'y'.repeat(17)}     ${name}`, '', values).over
  assert.deepEqual([full(21), full(22), full(22, '69°F')], [0, 1, 0])
  // A word that loses its end counts whole.
  const long = (word: number) => layoutText(`${'x'.repeat(word)}\n[Shed]`, '', values).over
  assert.deepEqual([long(127), long(128)], [0, 1])
})
