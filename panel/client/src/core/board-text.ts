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

/** Every tile with a character, in the order the drawing keys show them. */
export const CHARACTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#$()-+&=;:\'"%,./?'

/** Typed minutes as the gateway takes them, or 0 when it would refuse them. */
export const minutesOf = (text: string) => /^\d{1,4}$/.test(text.trim()) && +text <= 1440 ? +text : 0

// The degree sign has a tile but no key, as on the original card. The last one is only in a value from the gateway:
// a sign that the controller leaves empty, without ending the word there.
const TILES = ' °\ue000' + CHARACTERS
// What a phone keyboard types for characters the board does have.
const SAME: Record<string, string> = { '‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-', '…': '...', '\t': ' ', '\u00a0': ' ' }

export interface Layout {
  frame: string
  /**
   * Rows of text that did not fit. Nothing with a row missing is offered to send. It is 1 as well when text and live
   * values fill every row but have, with the gaps, more characters than the board has cells: the controller cuts the values then.
   */
  over: number
  /** Characters the board has no tile for, each once. */
  missing: string[]
  /** Whether it has a live value. */
  live: boolean
}

/** A word longer than the line goes on in the next one, or stays `whole`. */
function wrap(line: string, width: number, whole: boolean) {
  const rows: string[] = []
  let row = ''
  for (let word of line.split(' ').filter(Boolean)) {
    if (row && row.length + 1 + word.length > width) {
      rows.push(row)
      row = ''
    }
    for (; !whole && word.length > width; word = word.slice(width)) rows.push(word.slice(0, width))
    row = row ? row + ' ' + word : word
  }
  return [...rows, row]
}

/**
 * Text centered on the board, inside a one-tile border when a colour is given. A name in brackets that is in
 * `values` is a live value: it shows what that has now, in tiles as the gateway sends it.
 */
export function layoutText(text: string, border = '', values: ReadonlyMap<string, string> = new Map()): Layout {
  const missing = new Set<string>()
  let clean = ''
  let live = false
  const filled = text.replace(/\r\n?/g, '\n').trimEnd().replace(/\[([^[\]\n]+)\]/g, (typed, name) => {
    live ||= values.has(name)
    return values.get(name) ?? typed
  })
  for (const raw of filled.normalize('NFD').replace(/[\p{M}\u200d]/gu, '')) {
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
  const rows = clean.trim() ? clean.split('\n').flatMap(line => wrap(line, width, live)) : []
  const shown = rows.slice(0, height)
  const top = edge + Math.floor((height - shown.length) / 2)
  let frame = ''
  for (let at = 0; at < ROWS; at += 1) {
    if (edge && (at === 0 || at === ROWS - 1)) {
      frame += border.repeat(COLUMNS)
      continue
    }
    // The controller lays out live values itself, and a word longer than the line loses its end there.
    const row = (shown[at - top] ?? '').slice(0, width)
    const side = edge ? border : ''
    frame += side + (' '.repeat(Math.floor((width - row.length) / 2)) + row).padEnd(width) + side
  }
  const over = rows.length - shown.length || +(live && rows.join(' ').length > BLANK.length)
  return { frame: frame.replaceAll('\ue000', ' '), over, missing: [...missing], live }
}

/** Put one of the characters or colours in a cell. Off the board (-1) it leaves the frame as it was. */
export const paint = (frame: string, at: number, cell: string) => at < 0 ? frame : frame.slice(0, at) + cell + frame.slice(at + 1)

/** The cell under a point in the drawing area, or -1. */
export function cellAt(x: number, y: number, box: { left: number; top: number; width: number; height: number }) {
  const column = Math.floor((x - box.left) / box.width * COLUMNS)
  const row = Math.floor((y - box.top) / box.height * ROWS)
  return column >= 0 && column < COLUMNS && row >= 0 && row < ROWS ? row * COLUMNS + column : -1
}
