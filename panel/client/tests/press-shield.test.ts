import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { dropEarly, opening, OPENING_MS } from '../src/core/opening.ts'
import { cover, coverOpening } from '../src/views/press-shield.ts'
import { sheet } from '../src/views/sheet.ts'

// Only what the shield and the sheet use of a page.
class Node extends EventTarget {
  className = ''
  inert = false
  isConnected = true
  clientHeight = 700
  parentElement = null
  style: Record<string, string> = {}
  classes = new Set<string>()
  classList = {
    add: (...names: string[]) => names.forEach(name => this.classes.add(name)),
    remove: (...names: string[]) => names.forEach(name => this.classes.delete(name)),
    contains: (name: string) => this.classes.has(name),
  }
  setAttribute() {}
  remove() { page = page.filter(node => node !== this) }
}
let page: Node[] = []
let reduced = false
const shields = () => page.filter(node => node.className === 'sheet-exit').length
const doc = Object.assign(new EventTarget(), {
  hidden: false,
  createElement: () => new Node(),
  querySelector: () => null,
  body: { append: (node: Node) => { page.push(node) } },
})
const show = (hidden: boolean) => {
  doc.hidden = hidden
  doc.dispatchEvent(new Event('visibilitychange'))
}
const win = Object.assign(new EventTarget(), { matchMedia: () => ({ matches: reduced }), location: { hash: '#/' } })
const names = { document: doc, window: win }

beforeEach(() => {
  page = []
  reduced = false
  doc.hidden = false
  mock.timers.enable({ apis: ['setTimeout'] })
  for (const [name, value] of Object.entries(names)) Object.defineProperty(globalThis, name, { configurable: true, value })
})
afterEach(() => {
  mock.timers.reset()
  for (const name of Object.keys(names)) delete (globalThis as Record<string, unknown>)[name]
})

const open = (close = () => {}) => {
  const node = new Node()
  return { node, sheet: sheet(node as unknown as HTMLElement, { close }) }
}

test('a sheet takes no press for its first 350 ms, and every press after that', () => {
  assert.equal(OPENING_MS, 350)
  for (const still of [false, true]) {
    reduced = still
    const { sheet } = open()
    assert.equal(shields(), 1, 'reduced motion ' + still)
    for (const type of ['pointerdown', 'touchstart', 'click']) {
      const press = new Event(type, { cancelable: true, bubbles: true })
      page[0].dispatchEvent(press)
      assert.equal(press.defaultPrevented, true, type + ' is swallowed')
    }
    mock.timers.tick(349)
    assert.equal(shields(), 1)
    mock.timers.tick(1)
    assert.equal(shields(), 0, 'the shield goes on time')
    sheet.destroy()
    assert.equal(shields(), 0)
  }
})

test('the shield goes with a sheet that closes early, and a replacement brings its own full time', () => {
  const first = open()
  mock.timers.tick(100)
  first.sheet.destroy()
  assert.equal(shields(), 0, 'nothing covers Home after an early close')

  const old = open()
  mock.timers.tick(200)
  const next = open()
  assert.equal(shields(), 1, 'two sheets share one shield')
  old.sheet.destroy()
  assert.equal(shields(), 1, 'the old sheet cannot take the shield of the new one')
  mock.timers.tick(349)
  assert.equal(shields(), 1)
  mock.timers.tick(1)
  assert.equal(shields(), 0)
  next.sheet.destroy()
})

test('Escape during the entrance closes the sheet and leaves no shield', () => {
  reduced = true
  let closed = 0
  const { node, sheet } = open(() => { closed++; sheet.destroy() })
  node.dispatchEvent(new Event('sheet-dismiss', { cancelable: true }))
  assert.equal(closed, 1)
  assert.equal(shields(), 0)
  mock.timers.tick(1000)
  assert.equal(shields(), 0)
})

test('a page in the background never keeps a shield', () => {
  const opened = open()
  assert.equal(shields(), 1)
  show(false)
  assert.equal(shields(), 1, 'news that the page is in view does not end it early')
  show(true)
  assert.equal(shields(), 0, 'it goes as the page is hidden, not when a slow timer runs')
  opened.sheet.destroy()
  open()
  assert.equal(shields(), 0, 'a sheet that opens while hidden needs none')
  show(false)
  assert.equal(shields(), 0)
})

test('the way out and the way in share one shield, which stays until both have let go', () => {
  const leaving = cover()
  const opening = coverOpening()
  assert.equal(shields(), 1)
  leaving()
  leaving()
  assert.equal(shields(), 1, 'letting go twice counts once')
  mock.timers.tick(350)
  assert.equal(shields(), 0)
  opening()
  assert.equal(shields(), 0)
  cover()()
  assert.equal(shields(), 0)
})

test('until the sheet is there, an early pointer click is stopped and the keyboard still works', () => {
  let time = 1000
  const clock = mock.method(performance, 'now', () => time)
  const stopped = (timeStamp: number, detail: number) => {
    let stops = 0
    dropEarly({ timeStamp, detail, stopPropagation: () => { stops++ } } as unknown as MouseEvent)
    return stops === 1
  }
  opening(true)
  assert.deepEqual([stopped(1120, 1), stopped(1250, 2), stopped(1349, 1)], [true, true, true])
  assert.equal(stopped(1120, 0), false, 'Enter on a button is a click without detail')
  assert.equal(stopped(1350, 1), false, 'the first tap after the time works')
  time = 5000
  opening(true)
  assert.deepEqual([stopped(5349, 1), stopped(5350, 1)], [true, false], 'the next sheet has its own time')
  time = 9000
  opening(true)
  opening(false)
  assert.equal(stopped(9200, 1), false, 'Escape closed the sheet, so the next tap on Home counts')
  clock.mock.restore()
})
