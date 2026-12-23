// Frames as the gateway names them: 132 cells in row order, a character as written and a to h for the eight colours.
export const COLUMNS = 22
export const ROWS = 6
export const BLANK = ' '.repeat(COLUMNS * ROWS)
export const SWATCHES = [
  ['a', 'Red'], ['b', 'Orange'], ['c', 'Yellow'], ['d', 'Green'],
  ['e', 'Blue'], ['f', 'Violet'], ['g', 'White'], ['h', 'Black'],
] as const
export const MAX_TEXT = 200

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
}

function wrap(line: string, width: number) {
  const rows: string[] = []
  let row = ''
  for (let word of line.split(' ').filter(Boolean)) {
    if (row && row.length + 1 + word.length > width) {
      rows.push(row)
      row = ''
    }
    for (; word.length > width; word = word.slice(width)) rows.push(word.slice(0, width))
    row = row ? row + ' ' + word : word
  }
  return [...rows, row]
}

/** Text centered on the board, inside a one-tile border when a colour is given. */
export function layoutText(text: string, border = ''): Layout {
  const missing = new Set<string>()
  let clean = ''
  for (const raw of text.replace(/\r\n?/g, '\n').trimEnd().normalize('NFD').replace(/[\p{M}\u200d]/gu, '')) {
    for (const char of (SAME[raw] ?? raw).toUpperCase()) {
      if (char === '\n' || TILES.includes(char)) clean += char
      else {
        missing.add(raw)
        clean += ' '
      }
    }
  }
  const edge = SWATCHES.some(([code]) => code === border) ? 1 : 0
  const width = COLUMNS - 2 * edge
  const height = ROWS - 2 * edge
  const rows = clean.trim() ? clean.split('\n').flatMap(line => wrap(line, width)) : []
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
  return { frame, over: rows.length - shown.length, missing: [...missing] }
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
