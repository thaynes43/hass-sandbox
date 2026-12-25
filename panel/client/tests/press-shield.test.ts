import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { dropEarly, ending, left, opening, OPENING_MS, quiet } from '../src/core/opening.ts'
import { cover, coverOpening } from '../src/views/press-shield.ts'
import { sheet, sheetSpace } from '../src/views/sheet.ts'

// Only what the shield and the sheet use of a page.
interface Motion {
  frames: Record<string, string[]>; timing: KeyframeAnimationOptions; playing: boolean; ended: boolean
  done: () => void; cancel: () => void
}
let motions: Motion[] = []
class Node extends EventTarget {
  className = ''
  inert = false
  isConnected = true
  parentElement = null
  style: Record<string, string> = {}
  classes = new Set<string>()
  classList = {
    add: (...names: string[]) => names.forEach(name => this.classes.add(name)),
    remove: (...names: string[]) => names.forEach(name => this.classes.delete(name)),
    contains: (name: string) => this.classes.has(name),
  }
  setAttribute() {}
  closest(selector: string): Node | null { return this.within ? this.within[selector] ?? null : this }
  within?: Record<string, Node>
  contains(other: unknown) { return other === this }
  fields: string[] = []
  querySelector(selector: string) { return selector.split(/,(?![^(]*\))/).some(part => this.fields.includes(part)) || null }
  removeAttribute(name: string) { if (name === 'style') this.style = {} }
  animate(frames: Record<string, string[]>, timing: KeyframeAnimationOptions) {
    let done = () => {}
    let stop = () => {}
    const finished = new Promise<void>((resolve, reject) => { done = resolve; stop = () => reject(new Error('cancelled')) })
    finished.catch(() => {}) // As in a browser, a cancelled motion is no error of the page.
    const motion: Motion = {
      frames, timing, playing: true, ended: false, done, cancel: () => { motion.playing = motion.ended = false; stop() },
    }
    motions.push(motion)
    return { ready: Promise.resolve(), finished, cancel: motion.cancel, finish: () => { motion.ended = true; done() } }
  }
  remove() { page = page.filter(node => node !== this) }
}
let page: Node[] = []
let reduced = false
let scrim: Node | null = null
let early = false
const shields = () => page.filter(node => node.className === 'sheet-exit').length
/** The attributes of the body. */
const marks = new Set<string>()
/** What waits for the browser to take a finger for a scroll. */
const scrolls: (() => void)[] = []
Object.assign(globalThis, { addEventListener: (type: string, does: () => void) => { if (type === 'pointercancel') scrolls.push(does) } })
const doc = Object.assign(new EventTarget(), {
  hidden: false,
  createElement: () => new Node(),
  querySelector: (): Node | null => scrim,
  elementFromPoint: (x: number): unknown => x < 0 || null,
  body: {
    append: (node: Node) => { page.push(node) }, toggleAttribute: (name: string, on: boolean) => { marks[on ? 'add' : 'delete'](name) },
    classList: { toggle: (_name: string, on: boolean) => { early = on } },
  },
})
const show = (hidden: boolean) => {
  doc.hidden = hidden
  doc.dispatchEvent(new Event('visibilitychange'))
}
const win = Object.assign(new EventTarget(), { matchMedia: () => ({ matches: reduced }), innerHeight: 720 })
const names = { document: doc, window: win, Element: Node, getComputedStyle: () => ({ transform: 'none' }) }

beforeEach(() => {
  page = []
  motions = []
  reduced = false
  scrim = new Node()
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

const turn = () => new Promise(resolve => setImmediate(resolve))
/** A finger that goes down the sheet and lifts there. */
function pull(node: Node, distance: number, ms: number) {
  const touch = (type: string, y: number, time: number) => {
    const finger = { identifier: 1, clientX: 600, clientY: 40 + y }
    const event = Object.assign(new Event(type, { cancelable: true }), { touches: type === 'touchend' ? [] : [finger], changedTouches: [finger] })
    Object.defineProperty(event, 'timeStamp', { value: 1000 + time })
    Object.defineProperty(event, 'target', { value: node })
    node.dispatchEvent(event)
  }
  touch('touchstart', 0, 0)
  for (let step = 1; step <= 5; step++) touch('touchmove', distance * step / 5, ms * step / 5)
  touch('touchend', distance, ms + 5)
}
const px = (frame: string) => Number(/^translateY\(([\d.]+)px\)$/.exec(frame)?.[1])

test('a sheet that is let go moves on from there, and nothing is taken away before it is gone', async () => {
  for (const [distance, ms, shortest, longest] of [[180, 900, 150, 300], [120, 60, 90, 299]] as const) {
    motions = []
    let closed = 0
    const { node, sheet: opened } = open(() => { closed++; opened.destroy() })
    mock.timers.tick(350)
    pull(node, distance, ms)
    assert.equal(motions.length, 2, 'the sheet and what dims the page, and no other motion')
    const [slide, fade] = motions
    const [from, to] = slide.frames.transform.map(px)
    assert.ok(from > distance && from <= distance + 16 * Math.max(720 / 280, distance / ms), 'it goes on from ' + from)
    assert.equal(to, 720)
    assert.deepEqual(fade.timing, slide.timing, 'both keep time')
    assert.equal(fade.frames.opacity[1] as unknown, 0)
    const time = Number(slide.timing.duration)
    assert.ok(time >= shortest && time <= longest, distance + ' px: ' + time)
    assert.deepEqual([closed, shields()], [0, 1])
    await turn()
    assert.equal(node.inert, true)
    pull(node, 100, 100)
    node.dispatchEvent(new Event('sheet-dismiss', { cancelable: true }))
    assert.deepEqual([motions.length, closed], [2, 0], 'nothing starts it again')
    slide.done()
    await turn()
    assert.deepEqual([closed, shields()], [1, 0])
    assert.ok(motions.every(motion => !motion.playing), 'what dimmed the page is as before for the next sheet')
  }
})

test('a faster finger is followed at its own speed and gone sooner', () => {
  const time = (distance: number, ms: number) => {
    motions = []
    const { node, sheet: opened } = open()
    mock.timers.tick(350)
    pull(node, distance, ms)
    const [slide] = motions
    opened.destroy()
    return [Number(slide.timing.duration), (720 - px(slide.frames.transform[0])) / Number(slide.timing.duration), slide.timing.easing] as const
  }
  const [slow, , gentle] = time(150, 1500)
  const [quick, speed, even] = time(150, 30)
  assert.ok(quick < slow)
  assert.ok(Math.abs(speed - 5) < .5, 'as fast as the finger: ' + speed)
  assert.equal(even, 'cubic-bezier(.4,0.4,.7,0.7)', 'without a change of speed')
  assert.notEqual(gentle, even)
})

test('a sheet that is taken away while it leaves closes nothing else', async () => {
  let closed = 0
  const { node, sheet } = open(() => { closed++ })
  node.dispatchEvent(new Event('sheet-dismiss', { cancelable: true }))
  assert.equal(shields(), 1)
  sheet.destroy()
  await turn()
  assert.deepEqual([closed, shields(), motions.some(motion => motion.playing)], [0, 0, false])
  show(true)
  mock.timers.tick(5000)
  assert.equal(closed, 0, 'nor later')
})

test('a sheet that leaves always closes, once, whatever becomes of its motion', async () => {
  const ends: [string, () => void][] = [
    ['it ends', () => motions[0].done()],
    ['something cancels it', () => motions[0].cancel()],
    ['the page is hidden in the middle', () => show(true)],
    ['it never ends', () => mock.timers.tick(80)],
  ]
  for (const [name, happens] of ends) {
    // A detail is taken away at once, a room only when its address has changed.
    for (const room of [false, true]) {
      motions = []
      doc.hidden = false
      let closed = 0
      const { node, sheet: opened } = open(() => { closed++; if (!room) opened.destroy() })
      mock.timers.tick(350)
      node.dispatchEvent(new Event('sheet-dismiss', { cancelable: true }))
      await turn()
      mock.timers.tick(700)
      assert.deepEqual([closed, shields()], [0, 1], name + ': not before, even on a display that starts late')
      happens()
      await turn()
      assert.deepEqual([closed, shields()], [1, 0], name)
      if (room) assert.ok(motions.every(motion => motion.ended), name + ': out of sight until it is taken away')
      node.dispatchEvent(new Event('sheet-dismiss', { cancelable: true }))
      motions[0].done()
      show(true)
      mock.timers.tick(5000)
      await turn()
      assert.equal(closed, 1, name + ': only once')
      if (room) opened.destroy()
      assert.deepEqual([shields(), motions.length], [0, 2], name + ': nothing is left behind')
    }
  }
})

test('a sheet is a layer of its own only while a finger on it may move it', () => {
  const touch = (node: Node, type: string) => {
    const at = [{ identifier: 1, clientX: 300, clientY: 0 }]
    node.dispatchEvent(Object.assign(new Event(type, { cancelable: true }), { touches: type === 'touchend' ? [] : at, changedTouches: at }))
  }
  const { node } = open()
  const close = new Node()
  node.within = { '[data-sheet]': node, '[data-sheet-close]': close, 'button': close }
  mock.timers.tick(350)
  touch(node, 'touchstart')
  assert.equal(node.style.willChange, 'transform', 'before Close is let go')
  touch(node, 'touchend')
  assert.equal(node.style.willChange, '', 'a press that slid off Close leaves nothing')
  // The room hears a press in a detail on top of it.
  node.within = { '[data-sheet]': new Node(), '[data-sheet-close]': close }
  touch(node, 'touchstart')
  assert.ok(!node.style.willChange, 'a room never holds the detail in it')
})

test('a touch whose place leaves the page still ends for the sheet', async () => {
  const send = (to: EventTarget, target: Node, type: string, y: number, time: number) => {
    const finger = [{ identifier: 1, clientX: 600, clientY: 40 + y }]
    const event = Object.assign(new Event(type, { cancelable: true }), { touches: /end|cancel/.test(type) ? [] : finger, changedTouches: finger })
    Object.defineProperties(event, { timeStamp: { value: 1000 + time }, target: { value: target } })
    to.dispatchEvent(event)
  }
  for (const [last, moved] of [['touchend', 1], ['touchcancel', 0]] as const) {
    motions = []
    const { node, sheet } = open()
    mock.timers.tick(350)
    const card = new Node()
    Object.assign(card, { parentElement: node, within: { '[data-sheet]': node } })
    send(node, card, 'touchstart', 0, 0)
    send(node, card, 'touchmove', 60, 30)
    assert.equal(node.style.transform, 'translateY(60px)')
    // It has left the page. What follows of the touch is told to it alone.
    send(card, card, 'touchmove', 160, 80)
    assert.equal(node.style.transform, 'translateY(160px)', 'the sheet goes on with the finger')
    send(card, card, last, 160, 90)
    assert.equal(motions.length > 0, !!moved, last + ': only a finger that is lifted closes it')
    if (!moved) assert.equal(node.style.transform, '', 'and nothing stays halfway')
    sheet.destroy()
  }
})

test('while there is something to type, a swipe starts at the handle alone', () => {
  const root = new Node()
  const free = new Node()
  const handle = new Node()
  free.within = { '[data-sheet]': root }
  handle.within = { '[data-sheet]': root, '[data-sheet-handle]': handle }
  const space = (target: Node) => sheetSpace(target as unknown as Element, root as unknown as HTMLElement)
  Object.assign(free, { parentElement: root })
  assert.deepEqual([space(free), space(handle)], [true, true])
  for (const field of ['input[type=number]', 'select']) {
    root.fields = [field]
    assert.deepEqual([space(free), space(handle)], [true, true], 'a setting on show is not in the way')
  }
  for (const field of ['textarea', 'input:not([type=range],[type=checkbox],[type=number])', '[data-unsaved]']) {
    root.fields = [field]
    assert.deepEqual([space(free), space(handle)], [false, true], field)
  }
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
    dropEarly({ timeStamp, detail, stopPropagation: () => { stops++ }, preventDefault() {} } as unknown as MouseEvent)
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

test('for 2.5 seconds after a view opens or a key is pressed nothing says that it waits', () => {
  const click = () => dropEarly({ type: 'click', timeStamp: 90_000, clientX: 0, clientY: 0, detail: 1 } as unknown as MouseEvent)
  scrim = null
  quiet()
  mock.timers.tick(2499)
  assert.equal(early, true)
  mock.timers.tick(1)
  assert.equal(early, false, 'the words come')
  click()
  assert.equal(early, true, 'a key can ask for something, too')
  mock.timers.tick(1000)
  scrim = new Node() // something on the page waits by now
  click()
  mock.timers.tick(1500)
  assert.equal(early, false, 'whoever presses meanwhile does not wait longer for the words')
  click()
  assert.equal(early, false, 'and does not take them away')
  quiet()
  mock.timers.tick(2000)
  quiet()
  mock.timers.tick(2499)
  assert.equal(early, true, 'the next view has its own time')
  mock.timers.tick(1)
  assert.equal(early, false)
})

test('a press that comes too early is stopped with its click, for a bar starts with the press', () => {
  let time = 1000
  const clock = mock.method(performance, 'now', () => time)
  const does = (type: string, timeStamp: number, clientX = 600, detail = type === 'click' ? 1 : 0) => {
    const did: string[] = []
    dropEarly({ type, timeStamp, clientX, clientY: 500, detail, target: new Node(), stopPropagation: () => { did.push('stopped') }, preventDefault: () => { did.push('no focus') } } as unknown as MouseEvent)
    return did.join()
  }
  const tap = (at: number, x = 600) => [does('pointerdown', at, x), does('click', at + 40, x)]
  const no = 'no focus,stopped'
  assert.deepEqual(tap(960), ['', ''], 'the tap that closes a list')
  ending()
  assert.deepEqual(tap(1080), [no, no], 'the volume bar stands there now. A label there gives its field no click either')
  assert.deepEqual(tap(1340, 620), [no, no], 'the time of the press decides, also for a click after it')
  assert.deepEqual(tap(1350), ['', ''], 'the next one counts')
  time = 2000
  ending()
  assert.deepEqual([does('pointerdown', 2100), does('pointerdown', 2400), does('pointerdown', 2500)], [no, '', ''], 'a finger that scrolls has no click, and holds up nothing')
  time = 3000
  tap(2990)
  ending()
  assert.deepEqual([tap(3100, 700), tap(3200, 700), tap(3300)], [['', ''], ['', ''], ['', '']], 'a bar at another place works at once, and ends it')
  time = 4000
  tap(3990)
  assert.equal(does('pointerdown', 3995, 700), '')
  ending()
  assert.equal(does('click', 4050, 700), '', 'also when the finger came down before the end')
  time = 5000
  opening(true)
  assert.deepEqual([tap(5100, 100), does('click', 5200, 0, 0)], [[no, no], ''], 'what opens takes no press anywhere. The keyboard always counts')
  opening(false)
  // Longer where another key there would send, move or replace something.
  time = 6000
  tap(5990)
  ending(1000)
  assert.deepEqual([tap(6450), tap(6999), tap(7000)], [[no, no], [no, no], ['', '']], 'a slow second tap')
  tap(7990)
  time = 8000
  ending(1000)
  assert.deepEqual([tap(8100, 700), tap(8200)], [['', ''], ['', '']], 'a key at another place works at once all the same')
  clock.mock.restore()
})

test('a quick second tap counts only where the same key still lies under the finger', () => {
  let now = 1000
  const clock = mock.method(performance, 'now', () => now)
  class Key {
    isConnected = true
    ariaLabel: string | null = null
    textContent
    within
    constructor(words: string, within = '') { this.textContent = words; this.within = within }
    closest(selector: string) { return selector.startsWith('[class') ? this.within.startsWith(selector.slice(9, -2)) || null : this }
  }
  // What lies in the row at y 500: every key is 48 wide.
  const row: (Key | null)[] = [], lies = mock.method(doc, 'elementFromPoint', (x: number) => row[Math.floor(x / 48)] ?? null)
  const counts = (at: number, x = 24) => {
    let stops = 0
    const does = (type: string, timeStamp: number) => dropEarly({
      type, timeStamp, clientX: x, clientY: 500, detail: type === 'click' ? 1 : 0, target: row[Math.floor(x / 48)] ?? new Key(''),
      stopPropagation: () => { stops++ }, preventDefault() {},
    } as unknown as MouseEvent)
    does('pointerdown', at)
    assert.equal(marks.has('data-stopped'), stops > 0, 'a press that does not count makes no key look pressed')
    does('click', at + 30)
    assert.equal(marks.size, 0, 'and the next one finds its key')
    assert.ok(stops === 0 || stops === 2, 'a press and its click go together')
    return stops === 0
  }
  /** Puts another key there. The one before is gone from the page. */
  const put = (words: string, at = 0) => { if (row[at]) row[at].isConnected = false; return row[at] = new Key(words) }
  opening(false)

  put('+')
  assert.deepEqual([11000, 11110, 11220, 11330, 11440].map(at => counts(at)), Array(5).fill(true), 'five quick taps on the same key')

  assert.ok(counts(12000))
  put('Save')
  assert.deepEqual([counts(12120), counts(12300), counts(12640), counts(13000)], [false, false, false, true], 'Save has come up there, and takes a press 350 ms after the last one that was dropped')

  assert.ok(counts(13400))
  row[0]!.textContent = 'Saved'
  assert.deepEqual([counts(13520), counts(13880)], [false, true], 'the same key means something else now')
  row[0]!.ariaLabel = 'Turn on Lamp'
  assert.ok(counts(14300))
  row[0]!.ariaLabel = 'Turn off Lamp'
  assert.ok(!counts(14420), 'a lamp that was switched on stays on')

  put('+1 min')
  assert.deepEqual([14800, 14910, 15020].map((at, n) => { const did = counts(at); row[0]!.textContent = `+${n + 2} min`; return did }), [true, true, true],
    'a number in the text changes with each tap, or by itself')
  put('70°').ariaLabel = 'Raise Target'
  assert.ok(counts(15500))
  row[0]!.textContent = 'Heating to 71°'
  assert.ok(counts(15620), 'and what stands beside a label is not its name')
  put('').ariaLabel = 'Cancel Timer 1'
  assert.ok(counts(16100))
  put('').ariaLabel = 'Cancel Timer 2'
  assert.ok(!counts(16220), 'but a number in a label tells two keys apart')

  put('Next')
  assert.deepEqual([16700, 16810, 16920].map(at => { const did = counts(at); put('Next'); return did }), [true, true, true], 'a key that is drawn anew')
  const icon = put('')
  icon.ariaLabel = 'Next'
  assert.ok(counts(17400))
  put('').ariaLabel = 'Remove'
  assert.ok(!counts(17520), 'a key with an icon is known by its label')

  put('Edit')
  assert.ok(counts(17900))
  put('Save')
  assert.ok(counts(18020, 300), 'a key at any other place works at once')

  // The lists of a room move by a row, and the key that was there is still on the page.
  row[0] = new Key('Lamp')
  assert.ok(counts(18400))
  row[0] = new Key('Lamp')
  assert.ok(!counts(18520), 'another lamp of the same name')

  Object.assign(row, [new Key('-'), new Key('+')])
  assert.deepEqual([[19000, 40], [19110, 60], [19220, 40], [19330, 60]].map(([at, x]) => counts(at, x)), Array(4).fill(true), 'two keys side by side, in turn')

  row.length = 0
  assert.ok(counts(20000), 'beside every key')
  put('Lamp')
  assert.ok(!counts(20120), 'a key has come up where nothing was')

  // Open becomes Cancel, and Lock becomes Unlock. These rows say themselves which second tap counts, and Stop always does.
  row[0] = new Key('Open', 'entry-buttons')
  assert.ok(counts(21000))
  row[0].isConnected = false
  row[0] = new Key('Cancel', 'entry-buttons')
  assert.ok(counts(21120), 'the row of a door or a lock')
  row[0] = new Key('Confirm stop', 'entry-ask')
  assert.ok(counts(21240), 'and its question')

  // A sheet takes 280 ms to leave after "Close", or longer on a busy display. Its place is guarded from then on.
  const leaves = (at: number) => { now = at; left() }
  put('Close')
  assert.ok(counts(22000))
  put('Weather')
  leaves(22320)
  assert.deepEqual([counts(22660), counts(23020)], [false, true], 'what lies under the sheet')
  put('Close')
  assert.ok(counts(23400))
  put('Weather')
  leaves(23440)
  assert.ok(counts(23500, 300), 'any other place works at once')
  put('Photos')
  assert.ok(counts(24000))
  leaves(24800)
  assert.ok(counts(24850), 'the same card again, after a swipe')
  assert.ok(counts(25400))
  put('Lunch')
  leaves(26400)
  assert.ok(counts(26450), 'a sheet that no tap has closed')

  // A child taps on and on. What comes up there gets none of it, however many there are.
  let at = 30000
  /** This many taps, one every `gap` ms, with `then` after the first. Which of them count? */
  const taps = (many: number, gap: number, then: () => void) => {
    at += 5000
    return Array.from({ length: many }, (_, n) => {
      now = at + n * gap
      const did = counts(now)
      if (!n) then()
      return did
    })
  }
  const first = (many: number) => Array.from({ length: many }, (_, n) => !n)
  for (const gap of [150, 300]) for (const many of [3, 4, 6]) {
    put('Close')
    assert.deepEqual(taps(many, gap, () => put('Lamp')), first(many), `${many} taps, ${gap} ms apart, where another key comes up`)
    put('Cancel Bread')
    assert.deepEqual(taps(many, gap, ending), first(many), `${many} taps, ${gap} ms apart, on a key that asks and keeps its name`)
    put('Close')
    assert.deepEqual(taps(many, gap, () => { put('Lamp'); leaves(at + 20) }), first(many), `${many} taps, ${gap} ms apart, on a sheet that leaves`)
    put('Next')
    assert.deepEqual(taps(many, gap, () => put('Next')), Array(many).fill(true), `${many} taps, ${gap} ms apart, on a key for quick ones`)
    put('Close')
    taps(many, gap, () => put('Lamp'))
    assert.ok(counts(at + (many - 1) * gap + 360), 'a slow tap after that')
  }
  put('Close')
  const long = taps(13, 300, () => put('Lamp'))
  assert.deepEqual(long.flatMap((did, n) => did ? n * 300 : []), [0, 1800, 2100, 2400, 2700, 3000, 3300, 3600], 'no key is dead for longer than 1.6 s')
  put('Close')
  taps(6, 300, () => put('Lamp'))
  leaves(at + 1560)
  assert.ok(counts(at + 1700), 'nor when a sheet leaves late')
  put('Close')
  taps(3, 300, () => put('Lamp'))
  assert.ok(counts(at + 700, 300), 'a key at any other place, meanwhile')
  put('Weather')
  taps(1, 0, () => { put('Lamp'); opening(true) })
  assert.ok(!counts(at + 200, 300), 'a sheet that has just opened takes no press anywhere')
  assert.ok(counts(at + 500), 'and one at another place does not hold this one')
  put('Kitchen')
  taps(3, 300, () => row[0] = new Key('Stop', 'entry-buttons'))
  assert.ok(counts(at + 700), 'Stop of a door')
  // The guard of a key that asks leaves with its own time, so a door's key never waits longer than it did.
  put('Lock')
  assert.deepEqual(taps(3, 300, () => { row[0] = new Key('Unlock', 'entry-buttons'); ending() }), [true, false, true], 'and a lock beside such a key')
  lies.mock.restore()
  clock.mock.restore()
})

test('a press that does not count takes the keys away only while it lasts', () => {
  const clock = mock.method(performance, 'now', () => 1000)
  const press = (type = 'pointerdown', className = '') => dropEarly({
    type, timeStamp: 1100, clientX: 600, clientY: 500, detail: 1, target: Object.assign(new Node(), { className }), stopPropagation() {}, preventDefault() {},
  } as unknown as MouseEvent)
  const gone = () => !marks.has('data-stopped')
  opening(true)
  press()
  assert.ok(!gone())
  press('click')
  assert.ok(gone(), 'its click ends it')

  // The other ways have no click.
  scrolls.length = 0
  press()
  assert.ok(!gone())
  scrolls.splice(0).forEach(scroll => scroll())
  assert.ok(gone(), 'a scroll')
  press()
  opening(true)
  assert.ok(gone(), 'a sheet comes up under the finger, and has a shield of its own')
  press()
  mock.timers.tick(1000)
  assert.ok(gone(), 'a finger that stays')
  // The shield of a sheet stops the touch itself, so no click follows. The keys of the sheet count as soon as it is gone.
  coverOpening()
  press('pointerdown', page.at(-1)!.className)
  assert.ok(gone(), 'a press on the shield')
  press('click')
  opening(false)
  clock.mock.restore()
})

test('where something ends, only a second tap in the same place is stopped', () => {
  const clock = mock.method(performance, 'now', () => 1000)
  const stopped = (timeStamp: number, clientX: number, clientY: number, detail = 1) => {
    let stops = 0
    dropEarly({ timeStamp, clientX, clientY, detail, stopPropagation: () => { stops++ }, preventDefault() {} } as unknown as MouseEvent)
    return stops === 1
  }
  // Done ends Arrange, and Theme stands there now.
  assert.equal(stopped(1000, 1670, 40), false)
  ending()
  assert.deepEqual([stopped(1100, 1700, 40), stopped(1200, 1640, 40)], [true, true], 'also a third one')
  assert.equal(stopped(1205, 1720, 40), false, 'the place is that of the first')
  ending()
  assert.equal(stopped(1210, 1540, 40), false, 'the key beside it works at once')
  // Arrange is that key, and Reset comes up in its place.
  assert.equal(stopped(1220, 1540, 40), false, 'and so does the one that takes its place')
  ending()
  assert.equal(stopped(1349, 1540, 40), true)
  assert.equal(stopped(1350, 1540, 40), false, 'every place works after that')
  assert.equal(stopped(1100, 1540, 40, 0), false, 'the keyboard always counts')
  opening(true)
  assert.equal(stopped(1100, 300, 700), true, 'what has just opened takes no press anywhere')
  clock.mock.restore()
})
