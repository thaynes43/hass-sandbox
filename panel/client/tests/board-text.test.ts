import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { BLANK, CHARACTERS, frameText, isFrame, layoutText, minutesOf, paint, SWATCHES } from '../src/core/board-text.ts'

// Drawing with characters and opening a saved frame as text (OP1437). Every frame here is made up.

test('the drawing keys are the original card\'s character palette', () => {
  const card = readFileSync(new URL('../../../appdaemon/apps/vestaboard_apps/vestaboard_configuration/vestaboard-configuration-card.js', import.meta.url), 'utf8')
  const table = /const CODE_TO_CHAR = \{([\s\S]*?)\n\};/.exec(card)?.[1] ?? ''
  const original = [...table.matchAll(/\d+: (?:"([^"]*)"|'([^']*)')/g)].map(pair => pair[1] ?? pair[2]).filter(char => char !== ' ')
  assert.equal(original.length, 55)
  assert.deepEqual([...CHARACTERS].sort(), original.sort())
})

test('every character and colour can be painted, and nothing else', () => {
  for (const cell of [...CHARACTERS, ...SWATCHES.map(([code]) => code)]) {
    const next = paint(BLANK, 131, cell)
    assert.equal(next, BLANK.slice(1) + cell, cell)
    assert.equal(paint(next, 131, ' '), BLANK)
  }
  for (const cell of ['i', 'z', '*', 'é', '', 'AB', '\n']) assert.equal(paint(BLANK, 0, cell), BLANK, cell)
  for (const at of [-2, -1, 132, 1.5, NaN]) assert.equal(paint(BLANK, at, 'A'), BLANK, String(at))
})

test('a degree sign can be typed and drawn over', () => {
  const { frame, missing } = layoutText('Shed 27°')
  assert.deepEqual([frame.trim(), missing], ['SHED 27°', []])
  assert.ok(isFrame(paint(frame, 0, 'A')))
})

test('a saved message opens as the text and border that draw it again', () => {
  for (const [text, border] of [['MADE UP', ''], ['SHED 27°', 'c'], ['ONE\n\nTWO, THREE', ''], ['MADE UP', 'c'], ['A\nB\nC\nD', 'h'], ['', 'a'], ['', '']] as const) {
    const { frame } = layoutText(text, border)
    assert.ok(isFrame(frame))
    assert.deepEqual(frameText(frame), { text, border })
  }
  // A full board never comes back longer than the board.
  const full = 'X'.repeat(132)
  assert.equal(layoutText(frameText(full)?.text ?? '').frame, full)
})

test('colours that are not a whole border send the copy to the drawing editor', () => {
  const { frame } = layoutText('MADE UP', 'c')
  assert.equal(frameText(paint(frame, 30, 'a')), undefined)
  assert.equal(frameText(paint(frame, 0, 'a')), undefined)
  assert.equal(frameText(paint(frame, 131, ' ')), undefined)
  assert.equal(frameText(paint(BLANK, 60, 'e')), undefined)
})

test('typed minutes are whole and within the gateway bounds, or refused', () => {
  for (const [text, minutes] of [['1', 1], [' 45 ', 45], ['1440', 1440]] as const) assert.equal(minutesOf(text), minutes)
  for (const text of ['', '0', '1441', '-5', '1.5', '1e3', '5 min']) assert.equal(minutesOf(text), 0, text)
})

// The gateway's test_board_live.py runs the same cases through the controller's own code, so what is drawn here is what hangs.
interface Case { about: string; text: string; border: string; values: Record<string, string | null>; rows: string[] }
const CASES = JSON.parse(readFileSync(new URL('board-live.json', import.meta.url), 'utf8')) as Case[]

test('a line with live values is drawn as the controller will lay it out', () => {
  assert.ok(CASES.length >= 7)
  for (const { about, text, border, values, rows } of CASES) {
    const drawn = layoutText(text, border, new Map(Object.entries(values)))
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
  // Without one a long word is still split. With one it is cut, as the controller does.
  const words = (text: string) => layoutText(text, '', values).frame.trim().split(/ +/)
  assert.deepEqual(words('x'.repeat(23)), ['X'.repeat(22), 'X'])
  assert.deepEqual(words('x'.repeat(23) + ' [Shed]'), ['X'.repeat(22), '69°F'])
  assert.equal(layoutText('[Shed]\n'.repeat(7), '', values).over, 1)
})
