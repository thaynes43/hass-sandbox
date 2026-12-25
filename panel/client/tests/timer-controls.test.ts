import assert from 'node:assert/strict'
import { Buffer } from 'node:buffer'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { createTimerControls, readGrants, type TimerOp } from '../src/core/timer-actions.ts'
import { timerBoard, type SlottedEntry, type TimerSlot } from '../src/core/timer-view.ts'
import { read } from './helpers.ts'

// Kitchen timer buttons (OP1418). Every reading and answer here is made up.
// The first tap on Cancel also ends the mark of a press that did not count (core/opening.ts).
Object.assign(globalThis, { document: { body: { toggleAttribute() {} } } })
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

type Body = Record<string, unknown>
const token = (letter: string) => letter.repeat(32)
const settle = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve() }

const pair = (slot: TimerSlot, state: string, ring = 'off', attributes: Body = {}): SlottedEntry[] => [
  { key: `t${slot}`, group: 'timers', label: `Timer ${slot}`, kind: 'timer', state, attributes, timerSlot: slot },
  { key: `r${slot}`, group: 'timers', label: `Timer ${slot}`, kind: 'input_boolean', state: ring, attributes: {}, timerSlot: slot },
] as unknown as SlottedEntry[]
const running = (end = 'a') => ({ duration: '0:05:00', finishes_at: end })

const OPS: Record<string, TimerOp[]> = { active: ['add', 'cancel'], paused: ['add', 'cancel'], ringing: ['stop'], idle: [] }
const answer = (rows: Record<number, [string, string]>, extra: Body = {}) => ({
  ...extra,
  slots: [1, 2, 3].map((slot) => {
    const [state, episode] = rows[slot] ?? ['idle', '0']
    return { slot, state, episode: token(episode), actions: OPS[state] }
  }),
})

function rig({ epoch }: { epoch: number | undefined } = { epoch: 7 }) {
  const sent: { epoch: number; body: Body; reply: (value: unknown) => Promise<void>; fail: (code: string) => Promise<void> }[] = []
  const quieted: TimerSlot[] = []
  const link: { epoch: number | undefined } = { epoch }
  const held: Promise<boolean>[] = []
  const controls = createTimerControls({
    epoch,
    current: () => link.epoch,
    finish: press => {
      held.push(press)
      return press
    },
    onStop: slot => quieted.push(slot),
    request: (at, body) => new Promise((resolve, reject) => sent.push({
      epoch: at, body,
      reply: async (value) => { resolve(value); await settle() },
      fail: async (code) => { reject(new Error(code)); await settle() },
    })),
  })
  return {
    controls, sent, link, quieted, held,
    show: (...entries: SlottedEntry[]) => controls.observe(timerBoard(entries, 0).slots),
    slot: (slot: TimerSlot) => {
      const view = read(controls.view).slots[slot]
      return { ...view, ops: Object.keys(view.act), stop: view.act.stop }
    },
    mode: () => read(controls.view).mode,
    writes: () => sent.map(({ body }) => body).filter(({ op }) => op !== 'read'),
    /** The gateway answers the reading that was just asked for. */
    tell: async (rows: Rows = ALL) => {
      assert.deepEqual(sent.at(-1)?.body, { op: 'read' })
      await sent.at(-1)!.reply(answer(rows))
    },
    /** The gateway answers the press that was just sent. */
    confirm: (rows: Rows) => sent.at(-1)!.reply(answer(rows, { confirmed: true })),
  }
}
type Rows = Record<number, [string, string]>
const ALL: Rows = { 1: ['active', 'a'], 2: ['paused', 'b'], 3: ['ringing', 'c'] }
const others = [...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on')]

/** Slot 1 runs, slot 2 is paused, slot 3 rings, and nothing was asked. */
function ready() {
  const r = rig()
  r.show(...pair(1, 'active', 'off', running()), ...others)
  return r
}

test('a display that cannot act asks nothing and stays view only', async () => {
  const r = rig({ epoch: undefined })
  r.show(...pair(1, 'active', 'off', running()))
  assert.equal(r.mode(), 'view')
  assert.equal(await r.controls.press(1, 'add'), false)
  assert.equal(r.sent.length, 0)
})

test('the buttons follow the reported state, and the gateway is asked nothing until one is pressed', async () => {
  const r = ready()
  assert.deepEqual(([1, 2, 3] as const).map((slot) => r.slot(slot).ops), [['add', 'cancel'], ['add', 'cancel'], ['stop']])
  r.show(...pair(1, 'active', 'off', running('b')), ...others)
  assert.equal(r.sent.length, 0)
  const add = r.controls.press(1, 'add')
  assert.deepEqual([r.slot(1).adding, r.slot(1).sending, r.sent.length], [1, 'add', 1], 'felt at once')
  await r.tell()
  assert.deepEqual(r.writes(), [{ op: 'add', slot: 1, episode: token('a') }])
  await r.confirm({ ...ALL, 1: ['active', 'd'] })
  assert.equal(await add, true)
  assert.equal(r.sent.length, 2)
})

test('a press is given up with a note when the gateway gives no reading, and the next one asks again', async () => {
  for (const [tries, end] of [
    [7, (r: ReturnType<typeof rig>) => r.sent.at(-1)!.fail('busy')],
    [1, (r: ReturnType<typeof rig>) => r.sent.at(-1)!.fail('unavailable')],
    [1, (r: ReturnType<typeof rig>) => r.sent.at(-1)!.reply({ slots: [] })],
  ] as const) {
    const r = ready()
    const presses = [r.controls.press(1, 'add'), r.controls.press(3, 'stop')]
    for (let count = 1; count <= tries; count += 1) {
      assert.equal(r.sent.length, count)
      await end(r)
      mock.timers.tick(2000)
      await settle()
    }
    assert.deepEqual(await Promise.all(presses), [false, false])
    assert.deepEqual([r.sent.length, r.writes().length, r.slot(1).note, r.slot(3).note], [tries, 0, 'Not available', 'Not available'])
    assert.deepEqual([r.slot(1).ops, r.slot(3).ops], [['add', 'cancel'], ['stop']])
    void r.controls.press(3, 'stop')
    await r.tell()
    assert.deepEqual(r.writes(), [{ op: 'stop', slot: 3, episode: token('c') }])
  }
})

test('each press sends its exact slot and run once, on the epoch the buttons were drawn with', async () => {
  const r = ready()
  const stop = r.controls.press(3, 'stop')
  await r.tell()
  assert.deepEqual([r.sent[1].epoch, r.sent[1].body], [7, { op: 'stop', slot: 3, episode: token('c') }])
  assert.equal(r.slot(3).sending, 'stop')
  // One Stop for one ring.
  assert.equal(await r.controls.press(3, 'stop'), false)
  await r.confirm({ ...ALL, 3: ['idle', '0'] })
  assert.equal(await stop, true)
  // Confirmed, but the reported state still rings: no button, and nothing claimed.
  assert.deepEqual([r.slot(3).ops, r.slot(3).sending, r.slot(3).note], [[], null, ''])
  assert.deepEqual(r.slot(1).ops, ['add', 'cancel'])
  assert.equal(r.writes().length, 1)
})

test('what the gateway does not allow is not sent, and the button says so', async () => {
  const r = ready()
  const add = r.controls.press(1, 'add')
  const { slots } = answer(ALL)
  // Twelve hours at most: only Cancel is left.
  await r.sent[0].reply({ slots: [{ ...slots[0], actions: ['cancel'] }, slots[1], slots[2]] })
  assert.equal(await add, false)
  assert.deepEqual([r.writes(), r.slot(1).note], [[], 'Not available'])
})

test('cancel needs a second tap strictly inside three seconds', async () => {
  for (const [wait, sends] of [[0, 1], [2999, 1], [3000, 0], [9000, 0]]) {
    const r = ready()
    assert.equal(await r.controls.press(1, 'cancel'), false)
    assert.deepEqual([r.slot(1).armed, r.slot(1).note], [true, 'Tap again to cancel'])
    assert.equal(r.sent.length, 0)
    mock.timers.tick(wait)
    assert.equal(r.slot(1).armed, wait < 3000)
    void r.controls.press(1, 'cancel')
    await settle()
    assert.equal(r.sent.length, sends, `after ${wait} ms`)
    if (sends) await r.tell()
    assert.equal(r.writes().length, sends)
    assert.equal(r.slot(1).armed, sends === 0)
    r.controls.destroy()
  }
})

test('an armed cancel holds for one timer in one slot only', async () => {
  const r = ready()
  await r.controls.press(1, 'cancel')
  await r.controls.press(2, 'cancel')
  assert.deepEqual([r.slot(1).armed, r.slot(2).armed], [false, true])
  await r.controls.press(1, 'cancel')
  // Longer or paused, it is the same timer.
  r.show(...pair(1, 'active', 'off', running('later')), ...others)
  r.show(...pair(1, 'paused', 'off', { remaining: '0:04:00' }), ...others)
  assert.equal(r.slot(1).armed, true)
  for (const next of [pair(1, 'active', 'off', running()).map((entry) => ({ ...entry, label: 'Rice' })), pair(1, 'idle', 'on'), pair(1, 'idle')]) {
    const other = ready()
    await other.controls.press(1, 'cancel')
    other.show(...next, ...others)
    assert.equal(other.slot(1).armed, false)
    void other.controls.press(1, 'cancel')
    assert.equal(other.sent.length, 0)
  }
})

test('+1 min on a timer that changes before the answer waits for the reading of it, and goes out once', async () => {
  const r = ready()
  void r.controls.press(1, 'add')
  r.show(...pair(1, 'active', 'off', running('later')), ...others)
  await r.tell({ ...ALL, 1: ['active', 'd'] })
  assert.deepEqual([r.writes(), r.sent.length], [[], 2])
  await r.tell({ ...ALL, 1: ['active', 'e'] })
  assert.deepEqual(r.writes(), [{ op: 'add', slot: 1, episode: token('e') }])
})

test('a touch acts on the timer that was there as the finger landed, or says that it changed', async () => {
  for (const next of [pair(1, 'idle', 'on'), pair(1, 'active', 'off', running('b')).map((entry) => ({ ...entry, label: 'Rice' }))]) {
    const r = ready()
    const lifted = r.controls.hold(1, 'add')
    r.show(...next, ...others)
    lifted()
    await settle()
    assert.deepEqual([r.sent.length, r.slot(1).note], [0, 'Timer changed. Check it and try again.'])
    // A new touch is for the timer that is there now, and is not lost while the gateway is asked.
    const op = next[1].state === 'on' ? 'stop' : 'add'
    r.controls.hold(1, op)()
    await r.tell({ ...ALL, 1: [op === 'stop' ? 'ringing' : 'active', 'd'] })
    assert.deepEqual(r.writes(), [{ op, slot: 1, episode: token('d') }])
  }
  // It ended while the gateway was asked.
  const late = ready()
  const add = late.controls.press(1, 'add')
  late.show(...pair(1, 'idle', 'on'), ...others)
  await late.tell({ ...ALL, 1: ['ringing', 'd'] })
  assert.deepEqual([await add, late.writes(), late.slot(1).note], [false, [], 'Timer changed. Check it and try again.'])
})

/** What HA shows of slot 1 after so many added minutes, and the answer that confirms the last one. */
const extended = (count: number) => pair(1, 'active', 'off', { duration: `0:0${5 + count}:00`, finishes_at: `a+${count}` })
const added = (episode: string): Rows => ({ ...ALL, 1: ['active', episode] })

test('every +1 min tap is sent once, in order, each for the reading the one before it made', async () => {
  const r = ready()
  const taps = [1, 2, 3].map(() => r.controls.press(1, 'add'))
  await r.tell()
  assert.deepEqual([r.writes().length, r.slot(1).adding, r.slot(1).ops], [1, 3, ['add', 'cancel']])
  // HA may report the new end before or after the gateway answers.
  r.show(...extended(1), ...others)
  await r.confirm(added('d'))
  assert.equal(r.slot(1).adding, 2)
  await r.confirm(added('e'))
  r.show(...extended(2), ...others)
  await r.confirm(added('f'))
  r.show(...extended(3), ...others)
  assert.deepEqual(await Promise.all(taps), [true, true, true])
  assert.deepEqual(r.sent.slice(1).map(({ body }) => body), ['a', 'd', 'e'].map((from) => ({ op: 'add', slot: 1, episode: token(from) })))
  assert.deepEqual([r.slot(1).adding, r.slot(1).sending, r.slot(1).note], [0, null, ''])
})

test('presses on several timers all go out, one at a time', async () => {
  const r = ready()
  const presses = [r.controls.press(2, 'add'), r.controls.press(3, 'stop'), r.controls.press(1, 'add')]
  await r.tell()
  for (const [at, op] of (['add', 'stop', 'add'] as const).entries()) {
    assert.deepEqual([r.writes().length, r.writes()[at].op], [at + 1, op])
    await r.confirm({ ...ALL, 3: at ? ['idle', '0'] : ['ringing', 'c'] })
  }
  assert.deepEqual(await Promise.all(presses), [true, true, true])
})

test('our own +1 min leaves Cancel armed, and the cancel is for the timer as it is then', async () => {
  const r = ready()
  void r.controls.press(1, 'add')
  await r.tell()
  await r.controls.press(1, 'cancel')
  assert.equal(r.slot(1).armed, true)
  r.show(...extended(1), ...others)
  assert.equal(r.slot(1).armed, true)
  void r.controls.press(1, 'cancel')
  assert.deepEqual(r.slot(1).ops, [])
  await r.confirm(added('d'))
  assert.deepEqual(r.writes().at(-1), { op: 'cancel', slot: 1, episode: token('d') })
  // A second thought ends it: +1 min after the first Cancel tap.
  const again = ready()
  await again.controls.press(1, 'cancel')
  void again.controls.press(1, 'add')
  assert.equal(again.slot(1).armed, false)
})

test('a busy gateway sent nothing, so the press goes out again, for twelve seconds at most', async () => {
  const r = ready()
  const add = r.controls.press(1, 'add')
  await r.tell()
  await r.sent.at(-1)!.fail('busy')
  assert.deepEqual([r.writes().length, r.slot(1).sending], [1, 'add'])
  mock.timers.tick(2000)
  await settle()
  await r.tell()
  await r.confirm(added('d'))
  assert.equal(await add, true)
  assert.equal(r.writes().length, 2)

  const full = ready()
  const lost = full.controls.press(1, 'add')
  for (let tries = 1; tries <= 7; tries += 1) {
    await full.tell()
    assert.equal(full.writes().length, tries)
    await full.sent.at(-1)!.fail('busy')
    mock.timers.tick(2000)
    await settle()
  }
  assert.equal(await lost, false)
  assert.deepEqual([full.writes().length, full.slot(1).note], [7, 'Busy. Try again.'])
})

test('an answer that never came drops what waited behind it on that timer, and says so', async () => {
  const r = ready()
  const [first, second, other] = [r.controls.press(1, 'add'), r.controls.press(1, 'add'), r.controls.press(2, 'add')]
  await r.tell()
  await r.sent[1].fail('unconfirmed')
  assert.deepEqual([await first, await second, r.slot(1).note, r.slot(1).adding], [false, false, 'Not confirmed. Check the timer.', 0])
  await r.tell(added('d'))
  assert.deepEqual(r.writes().map(({ slot }) => slot), [1, 2])
  await r.confirm({ 1: ['active', 'd'], 2: ['paused', 'e'] })
  assert.equal(await other, true)
})

test('a Stop for one ring is dropped when a later reading names another', async () => {
  for (const [episode, sends] of [['c', 2], ['f', 1]] as const) {
    const r = ready()
    void r.controls.press(1, 'add')
    await r.tell()
    // Pressed for ring c. The minute before it is refused, so the gateway is asked again.
    const stop = r.controls.press(3, 'stop')
    await r.sent[1].fail('unavailable')
    await r.tell({ ...ALL, 3: ['ringing', episode] })
    assert.equal(r.writes().length, sends)
    if (episode === 'c') continue
    assert.equal(await stop, false)
    assert.match(r.slot(3).note, /changed/)
  }
})

test('a failure says so, is never sent again, and the next press asks for a new reading', async () => {
  for (const [code, note] of [
    ['rejected', 'Not accepted'], ['unavailable', 'Not available'], ['conflict', 'Timer changed. Check it and try again.'],
    ['unconfirmed', 'Not confirmed. Check the timer.'], ['<b>raw</b>', 'Not confirmed. Check the timer.'],
    ['constructor', 'Not confirmed. Check the timer.'],
  ]) {
    const r = ready()
    await r.controls.press(1, 'cancel')
    const cancel = r.controls.press(1, 'cancel')
    await r.tell()
    await r.sent[1].fail(code)
    assert.equal(await cancel, false)
    assert.equal(r.slot(1).note, note)
    mock.timers.tick(60_000)
    await settle()
    assert.deepEqual([r.sent.length, r.slot(1).note], [2, ''])
    void r.controls.press(1, 'add')
    await r.tell(added('d'))
    assert.deepEqual(r.writes().at(-1), { op: 'add', slot: 1, episode: token('d') })
  }
})

test('+1 min refused for an old reading was not sent, so it goes out for the new one', async () => {
  const r = ready()
  const add = r.controls.press(1, 'add')
  await r.tell()
  await r.sent[1].fail('conflict')
  await r.tell(added('d'))
  assert.deepEqual(r.writes().map(({ episode }) => episode), [token('a'), token('d')])
  await r.confirm(added('e'))
  assert.equal(await add, true)
  // The timer ended meanwhile: the minute is not added to anything else.
  const late = ready()
  const lost = late.controls.press(1, 'add')
  await late.tell()
  await late.sent[1].fail('conflict')
  late.show(...pair(1, 'idle', 'on'), ...others)
  await late.tell({ ...ALL, 1: ['ringing', 'd'] })
  assert.deepEqual([await lost, late.writes().length, late.slot(1).note], [false, 1, 'Timer changed. Check it and try again.'])
})

test('an answer without a confirmation is not a success', async () => {
  for (const reply of [null, {}, answer({}), answer({}, { confirmed: 'true' }), { confirmed: true }, { confirmed: true, slots: [] }]) {
    const r = ready()
    const stop = r.controls.press(3, 'stop')
    await r.tell()
    await r.sent[1].reply(reply)
    assert.equal(await stop, false)
    assert.equal(r.slot(3).note, 'Not confirmed. Check the timer.')
  }
})

test('buttons from an earlier connection send nothing and turn view only', async () => {
  for (const epoch of [undefined, 8]) {
    const r = ready()
    const waiting = r.controls.press(2, 'add')
    await r.controls.press(1, 'cancel')
    r.link.epoch = epoch
    assert.equal(await r.controls.press(1, 'cancel'), false)
    await r.tell()
    assert.equal(await waiting, false)
    assert.deepEqual([r.mode(), r.writes().length], ['view', 0])
    r.link.epoch = 7
    assert.equal(await r.controls.press(3, 'stop'), false)
    assert.equal(r.writes().length, 0)
  }
})

test('a closed card takes no more presses, and still sends those made before', async () => {
  const r = ready()
  const stop = r.controls.press(3, 'stop')
  const add = [r.controls.press(2, 'add'), r.controls.press(2, 'add')]
  r.controls.destroy()
  assert.equal(await r.controls.press(2, 'add'), false)
  await r.tell()
  await r.confirm({ ...ALL, 3: ['idle', '0'] })
  await r.confirm({ ...ALL, 2: ['paused', 'd'] })
  await r.confirm({ ...ALL, 2: ['paused', 'e'] })
  assert.deepEqual(await Promise.all([stop, ...add]), [true, true, true])
  // Until then a room that opens waits for them.
  assert.deepEqual(await Promise.all(r.held), [true, true, true])
  assert.deepEqual(r.writes(), [{ op: 'stop', slot: 3, episode: token('c') }, ...['b', 'd'].map((from) => ({ op: 'add', slot: 2, episode: token(from) }))])
  assert.equal(r.sent.length, 4)
})

test('an answer is taken whole or not at all', () => {
  const good = answer({ 1: ['active', 'a'] })
  assert.deepEqual(readGrants(good)?.[1], { state: 'active', episode: token('a'), ops: ['add', 'cancel'] })
  const [one, two, three] = good.slots
  for (const slots of [
    undefined, {}, [one, two], [one, one, three], [one, two, { ...three, slot: 4 }], [one, two, { ...three, slot: '3' }], [one, two, null],
    [{ ...one, actions: ['stop'] }, two, three], [{ ...one, state: 'ringing' }, two, three],
    [{ ...one, actions: ['start'] }, two, three], [{ ...one, actions: 'add' }, two, three], [{ ...one, episode: 'a' }, two, three],
    [{ ...one, episode: null }, two, three], [{ ...one, state: 5 }, two, three],
  ]) assert.equal(readGrants({ slots }), null)
})

test('one touch stops one exact ring once, and quiets it as it is sent', async () => {
  const r = ready()
  assert.equal(r.slot(1).stop, undefined)
  const stop = r.slot(3).stop
  assert.ok(stop)
  stop()
  stop()
  assert.equal(r.slot(3).stop, undefined)
  await r.tell()
  assert.deepEqual(r.writes(), [{ op: 'stop', slot: 3, episode: token('c') }])
  assert.deepEqual(r.quieted, [3])
  await r.confirm(ALL)
  assert.match(r.slot(3).note, /Not confirmed/)
  // Not known to have stopped: the next touch asks which ring this is before anything is sent.
  r.slot(3).stop?.()
  assert.equal(r.writes().length, 1)
  await r.tell({ ...ALL, 3: ['ringing', 'd'] })
  assert.deepEqual(r.writes()[1], { op: 'stop', slot: 3, episode: token('d') })
})

test('off and back on during a press cannot reuse a previous ring', async () => {
  const r = ready()
  const held = r.slot(3).stop
  assert.ok(held)
  r.show(...pair(3, 'idle', 'off'))
  r.show(...pair(3, 'idle', 'on'))
  held()
  await settle()
  assert.deepEqual([r.sent.length, r.quieted], [0, []])
  // The same while the gateway is asked.
  const stop = r.controls.press(3, 'stop')
  r.show(...pair(3, 'idle', 'off'))
  r.show(...pair(3, 'idle', 'on'))
  await r.tell({ 3: ['ringing', 'd'] })
  assert.deepEqual([await stop, r.writes()], [false, []])
})

test('no tile stop on unknown timer state, closed surface, stale epoch or loss of display access', async () => {
  for (const revoke of [
    (r: ReturnType<typeof rig>) => r.show(...pair(3, 'unknown', 'on')),
    (r: ReturnType<typeof rig>) => r.controls.destroy(),
    (r: ReturnType<typeof rig>) => { r.link.epoch = 8 },
    (r: ReturnType<typeof rig>) => { r.link.epoch = undefined },
  ]) {
    const r = ready()
    const held = r.slot(3).stop
    assert.ok(held)
    revoke(r)
    held()
    await settle()
    assert.deepEqual([r.sent.length, r.quieted], [0, []])
  }
})

/** The card's own `hold`, taken from its source, while the code that sends takes so long to load. */
async function card(loadMs: number) {
  const r = rig()
  const source = readFileSync(new URL('../src/views/TimerAlarm.svelte', import.meta.url), 'utf8')
  const hold = /^ {2}function hold\(.*?^ {2}\}$/ms.exec(source)?.[0]
  assert.ok(hold)
  const key = `card${Math.random()}`
  const load = () => new Promise((resolve) => setTimeout(() => resolve({ timerControls: () => r.controls }), loadMs))
  Object.assign(globalThis, { [key]: load })
  const text = `import { firstTouch } from '${new URL('../src/views/device-press.ts', import.meta.url).href}'
    let controls, felt, chime, lost, slots = [], epoch = 7
    const code = firstTouch(globalThis['${key}'], state => { lost = state === 'failed' ? felt?.slot : undefined })
    export const show = next => { slots = next; controls?.observe(next) }
    export const failed = () => lost
    ${stripTypeScriptTypes(hold)}
    export { hold }`
  const { hold: made, show, failed } = await import(`data:text/javascript;base64,${Buffer.from(text).toString('base64')}`) as {
    hold: (slot: TimerSlot, op: TimerOp) => () => void; show: (slots: unknown) => void; failed: () => TimerSlot | undefined
  }
  const tap = (slot: TimerSlot, op: TimerOp) => made(slot, op)()
  const pass = async (ms: number) => { mock.timers.tick(ms); await settle() }
  show(timerBoard([...pair(1, 'active', 'off', running()), ...others], 0).slots)
  return { ...r, tap, pass, failed }
}

test('two Cancel taps made before the code was there only show the question', async () => {
  for (const [load, gap] of [[900, 400], [4500, 4000]]) {
    const c = await card(load)
    c.tap(1, 'cancel')
    await c.pass(gap)
    c.tap(1, 'cancel')
    await c.pass(load - gap)
    assert.deepEqual([c.sent.length, c.slot(1).armed, c.slot(1).note], [0, true, 'Tap again to cancel'], `loaded after ${load} ms`)
    // It stands for its three seconds from then. A tap in them confirms, and one after them asks again.
    await c.pass(load === 900 ? 2999 : 3000)
    c.tap(1, 'cancel')
    await c.pass(0)
    if (load === 900) {
      await c.tell()
      assert.deepEqual(c.writes(), [{ op: 'cancel', slot: 1, episode: token('a') }])
    } else assert.deepEqual([c.sent.length, c.slot(1).armed], [0, true])
    c.controls.destroy()
  }
})

test('every +1 min and a Stop made before the code was there still go out', async () => {
  const c = await card(900)
  for (let taps = 0; taps < 3; taps += 1) c.tap(1, 'add')
  c.tap(3, 'stop')
  assert.equal(c.sent.length, 0)
  await c.pass(900)
  assert.deepEqual([c.slot(1).adding, c.quieted], [3, [3]])
  await c.tell()
  for (const next of ['d', 'e', 'f']) await c.confirm({ ...ALL, 1: ['active', next] })
  await c.confirm({ ...ALL, 1: ['active', 'f'], 3: ['idle', '0'] })
  assert.deepEqual(c.writes().map(({ op, slot }) => [op, slot]), [['add', 1], ['add', 1], ['add', 1], ['stop', 3]])
  assert.equal(c.failed(), undefined)
})

test('a finger that landed before the question cannot confirm it', async () => {
  const r = ready()
  const [first, second] = [r.controls.hold(1, 'cancel'), r.controls.hold(1, 'cancel')]
  first()
  second()
  await settle()
  assert.deepEqual([r.sent.length, r.slot(1).armed], [0, true])
  r.controls.hold(1, 'cancel')()
  await r.tell()
  assert.deepEqual(r.writes(), [{ op: 'cancel', slot: 1, episode: token('a') }])
})
