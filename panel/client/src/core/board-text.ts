// Frames as the gateway names them: 132 cells in row order, a character as written and a to h for the eight colours.
export const COLUMNS = 22
export const ROWS = 6
export const BLANK = ' '.repeat(COLUMNS * ROWS)
export const SWATCHES = [
  ['a', 'Red'], ['b', 'Orange'], ['c', 'Yellow'], ['d', 'Green'],
  ['e', 'Blue'], ['f', 'Violet'], ['g', 'White'], ['h', 'Black'],
] as const
/** Typed length. Names of readings are longer than what they show, so this is well above the board's 132 cells. */
export const MAX_TEXT = 1000

/** A live value in a message is the name of its reading in brackets, as the gateway lists it. */
const MARK = /\[([^[\]\n]+)\]/
/** What each reading shows now, or null when it cannot be read here. */
export type Values = ReadonlyMap<string, string | null>

/** Every tile with a character, in the order the drawing keys show them. */
export const CHARACTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#$()-+&=;:\'"%,./?'

/** Typed minutes as the gateway takes them, or 0 when it would refuse them. */
export const minutesOf = (text: string) => /^\d{1,4}$/.test(text.trim()) && +text <= 1440 ? +text : 0

// The degree sign has a tile but no key, as on the original card.
const TILES = ' °' + CHARACTERS
// What a phone keyboard types for characters the board does have.
const SAME: Record<string, string> = { '‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-', '…': '...', '\t': ' ', '\u00a0': ' ' }

export const isFrame = (value: unknown): value is string =>
  typeof value === 'string' && value.length === BLANK.length && [...value].every(cell => (TILES + 'abcdefgh').includes(cell))

export interface Layout {
  frame: string
  /** Rows of text that did not fit. Nothing with a row missing is offered to send. */
  over: number
  /** Characters the board has no tile for, each once. */
  missing: string[]
  /** The text with its names, as the gateway takes it. Empty without a live value. */
  live: string
}

/** With `cut` a word longer than the line loses its end, as in the controller, which lays out live values itself. */
function wrap(line: string, width: number, cut: boolean) {
  const rows: string[] = []
  let row = ''
  for (let word of line.split(' ').filter(Boolean)) {
    if (row && row.length + 1 + word.length > width) {
      rows.push(row)
      row = ''
    }
    if (cut) word = word.slice(0, width)
    for (; word.length > width; word = word.slice(width)) rows.push(word.slice(0, width))
    row = row ? row + ' ' + word : word
  }
  return [...rows, row]
}

/** Text centered on the board, inside a one-tile border when a colour is given, with live values as they are now. */
export function layoutText(text: string, border = '', values: Values = new Map()): Layout {
  const missing = new Set<string>()
  let clean = ''
  let names = ''
  let live = false
  function type(typed: string) {
    for (const raw of typed.normalize('NFD').replace(/[\p{M}\u200d]/gu, '')) {
      for (const char of (SAME[raw] ?? raw).toUpperCase()) {
        const known = char === '\n' || TILES.includes(char)
        if (!known) missing.add(raw)
        clean += known ? char : ' '
        names += known ? char : ' '
      }
    }
  }
  for (const [at, part] of text.replace(/\r\n?/g, '\n').trimEnd().split(MARK).entries()) {
    const value = at % 2 ? values.get(part) : undefined
    if (value === undefined) type(at % 2 ? `[${part}]` : part)
    else {
      live = true
      names += `[${part}]`
      // The controller leaves a sign without a tile blank, but does not break the line there.
      for (const char of (value ?? '???').toUpperCase()) clean += TILES.includes(char) ? char : '\u00a0'
    }
  }
  const edge = SWATCHES.some(([code]) => code === border) ? 1 : 0
  const width = COLUMNS - 2 * edge
  const height = ROWS - 2 * edge
  const rows = clean.trim() ? clean.split('\n').flatMap(line => wrap(line, width, live)) : []
  const shown = rows.slice(0, height)
  const top = edge + Math.floor((height - shown.length) / 2)
  let frame = ''
  for (let at = 0; at < ROWS; at += 1) {
    if (edge && (at === 0 || at === ROWS - 1)) {
      frame += border.repeat(COLUMNS)
      continue
    }
    const row = shown[at - top] ?? ''
    const side = edge ? border : ''
    frame += side + (' '.repeat(Math.floor((width - row.length) / 2)) + row).padEnd(width) + side
  }
  return { frame: frame.replaceAll('\u00a0', ' '), over: rows.length - shown.length, missing: [...missing], live: live ? names : '' }
}

/** The border the controller puts around live values: it goes by the first row of the saved frame. */
export const borderOf = (frame: string | null) => /^([a-h])\1{21}/.exec(frame ?? '')?.[1] ?? ''

/** `text` with a live value at the cursor, or after the one the cursor is in, and the cursor behind it. */
export function putMark(text: string, at: number, name: string): [text: string, at: number] {
  for (const mark of text.matchAll(new RegExp(MARK, 'g'))) {
    const end = mark.index + mark[0].length
    if (mark.index < at && at < end) at = end
  }
  const head = text.slice(0, at).replace(/[^\s("']$/, '$& ') + `[${name}]`
  return [head + text.slice(at).replace(/^[\w[]/, ' $&'), head.length]
}

/** A live value is deleted whole: when `text` is `was` without its last bracket, its name goes too. */
export function dropMark(was: string, text: string, at: number, values: Values): [text: string, at: number] | undefined {
  if (was !== text.slice(0, at) + ']' + text.slice(at)) return
  const start = text.lastIndexOf('[', at - 1)
  return start >= 0 && values.has(text.slice(start + 1, at)) ? [text.slice(0, start) + text.slice(at), start] : undefined
}

/** A saved frame as text to type over, or undefined when colours inside it need the drawing editor. */
export function frameText(frame: string) {
  const border = /^([a-h])\1{21}(?:\1.{20}\1){4}\1{22}$/.exec(frame)?.[1] ?? ''
  const rows = (frame.match(/.{22}/g) ?? []).map(row => border ? row.slice(1, -1) : row)
  const text = (border ? rows.slice(1, -1) : rows).map(row => row.trim()).join('\n').replace(/^\n+|\n+$/g, '')
  return /[a-h]/.test(text) ? undefined : { text, border }
}

/** Put a character or colour in one cell. Anything off the board or unknown leaves the frame as it was. */
export function paint(frame: string, at: number, cell: string) {
  const next = frame.slice(0, at) + cell + frame.slice(at + 1)
  return Number.isInteger(at) && at >= 0 && isFrame(next) ? next : frame
}

/** The cell under a point in the drawing area, or -1. */
export function cellAt(x: number, y: number, box: { left: number; top: number; width: number; height: number }) {
  const column = Math.floor((x - box.left) / box.width * COLUMNS)
  const row = Math.floor((y - box.top) / box.height * ROWS)
  return column >= 0 && column < COLUMNS && row >= 0 && row < ROWS ? row * COLUMNS + column : -1
}
