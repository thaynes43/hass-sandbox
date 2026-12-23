import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { createTimerControls, readGrants, type TimerOp } from '../src/core/timer-actions.ts'
import { timerBoard, type SlottedEntry, type TimerSlot } from '../src/core/timer-view.ts'
import { read } from './helpers.ts'

// Kitchen timer buttons (OP1418). Every reading and answer here is made up.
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
  const controls = createTimerControls({
    epoch,
    current: () => link.epoch,
    onStop: slot => quieted.push(slot),
    request: (at, body) => new Promise((resolve, reject) => sent.push({
      epoch: at, body,
      reply: async (value) => { resolve(value); await settle() },
      fail: async (code) => { reject(new Error(code)); await settle() },
    })),
  })
  return {
    controls, sent, link, quieted,
    show: (...entries: SlottedEntry[]) => controls.observe(timerBoard(entries, 0).slots),
    slot: (slot: TimerSlot) => {
      const view = read(controls.view).slots[slot]
      return { ...view, ops: Object.keys(view.act), stop: view.act.stop }
    },
    mode: () => read(controls.view).mode,
    writes: () => sent.map(({ body }) => body).filter(({ op }) => op !== 'read'),
  }
}

/** Slot 1 runs, slot 2 is paused, slot 3 rings, and the gateway has answered. */
async function ready() {
  const r = rig()
  r.show(...pair(1, 'active', 'off', running()), ...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on'))
  await r.sent[0].reply(answer({ 1: ['active', 'a'], 2: ['paused', 'b'], 3: ['ringing', 'c'] }))
  return r
}

test('a display that cannot act asks nothing and stays view only', async () => {
  const r = rig({ epoch: undefined })
  r.show(...pair(1, 'active', 'off', running()))
  assert.equal(r.mode(), 'view')
  assert.equal(await r.controls.press(1, 'add'), false)
  assert.equal(r.sent.length, 0)
})

test('nothing takes a press before the first answer, and a gateway that gives none is asked again at the next change', async () => {
  for (const end of [(r: ReturnType<typeof rig>) => r.sent.at(-1)!.fail('unavailable'), (r: ReturnType<typeof rig>) => r.sent.at(-1)!.reply({ slots: [] })]) {
    const r = rig()
    r.show(...pair(1, 'active', 'off', running()))
    assert.deepEqual([r.mode(), r.slot(1).ops, r.sent[0].body], ['loading', [], { op: 'read' }])
    // Home Assistant away for a moment must not cost the card its buttons.
    for (let tries = 1; tries <= 7; tries += 1) {
      assert.deepEqual([r.sent.length, r.mode()], [tries, 'loading'])
      await end(r)
      mock.timers.tick(2000)
      await settle()
    }
    assert.deepEqual([r.sent.length, r.mode()], [7, 'view'])
    r.show(...pair(1, 'active', 'off', running('b')))
    assert.equal(await r.controls.press(1, 'add'), false)
    await r.sent[7].reply(answer({ 1: ['active', 'b'] }))
    assert.deepEqual([r.mode(), r.slot(1).ops], ['ready', ['add', 'cancel']])
  }
})

test('a busy gateway is asked for the reading again, for twelve seconds at most', async () => {
  const r = rig()
  r.show(...pair(1, 'active', 'off', running()))
  for (const count of [1, 2, 3, 4, 5, 6, 7]) {
    assert.equal(r.sent.length, count)
    await r.sent[count - 1].fail('busy')
    mock.timers.tick(2000)
    await settle()
  }
  assert.deepEqual([r.sent.length, r.mode()], [7, 'view'])
})

test('each press sends its exact slot and run once, on the epoch the sheet opened with', async () => {
  const r = await ready()
  assert.deepEqual(([1, 2, 3] as const).map((slot) => r.slot(slot).ops), [['add', 'cancel'], ['add', 'cancel'], ['stop']])
  const stop = r.controls.press(3, 'stop')
  await settle()
  assert.deepEqual([r.sent[1].epoch, r.sent[1].body], [7, { op: 'stop', slot: 3, episode: token('c') }])
  assert.equal(r.slot(3).sending, 'stop')
  // One Stop for one ring.
  assert.equal(await r.controls.press(3, 'stop'), false)
  await r.sent[1].reply(answer({ 1: ['active', 'a'], 2: ['paused', 'b'] }, { confirmed: true }))
  assert.equal(await stop, true)
  // Confirmed, but the reported state still rings: no button, and nothing claimed.
  assert.deepEqual([r.slot(3).ops, r.slot(3).sending, r.slot(3).note], [[], null, ''])
  assert.deepEqual(r.slot(1).ops, ['add', 'cancel'])
  assert.equal(r.writes().length, 1)
})

test('cancel needs a second tap strictly inside three seconds', async () => {
  for (const [wait, sends] of [[0, 1], [2999, 1], [3000, 0], [9000, 0]]) {
    const r = await ready()
    assert.equal(await r.controls.press(1, 'cancel'), false)
    assert.deepEqual([r.slot(1).armed, r.slot(1).note], [true, 'Tap again to cancel'])
    assert.equal(r.writes().length, 0)
    mock.timers.tick(wait)
    assert.equal(r.slot(1).armed, wait < 3000)
    void r.controls.press(1, 'cancel')
    await settle()
    assert.equal(r.writes().length, sends, `after ${wait} ms`)
    assert.equal(r.slot(1).armed, sends === 0)
    r.controls.destroy()
  }
})

test('an armed cancel holds for one run of one slot only', async () => {
  const r = await ready()
  await r.controls.press(1, 'cancel')
  await r.controls.press(2, 'cancel')
  assert.deepEqual([r.slot(1).armed, r.slot(2).armed], [false, true])
  await r.controls.press(1, 'cancel')
  assert.equal(r.writes().length, 0)
  // The timer was extended elsewhere: the first tap no longer counts.
  r.show(...pair(1, 'active', 'off', running('later')))
  assert.equal(r.slot(1).armed, false)
  await r.sent[1].reply(answer({ 1: ['active', 'd'] }))
  await r.controls.press(1, 'cancel')
  assert.deepEqual([r.slot(1).armed, r.writes().length], [true, 0])
})

test('+1 min on a timer that just changed waits for its new reading, and goes out once', async () => {
  const r = await ready()
  r.show(...pair(1, 'active', 'off', running('later')), ...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on'))
  assert.deepEqual([r.slot(1).ops, r.slot(3).ops], [['add', 'cancel'], ['stop']])
  void r.controls.press(1, 'add')
  // It changes once more before the answer: that answer is not about it either.
  r.show(...pair(1, 'active', 'off', running('latest')))
  await r.sent[1].reply(answer({ 1: ['active', 'd'] }))
  assert.deepEqual([r.writes(), r.sent.length], [[], 3])
  await r.sent[2].reply(answer({ 1: ['active', 'e'] }))
  assert.deepEqual(r.writes(), [{ op: 'add', slot: 1, episode: token('e') }])
})

test('another timer in the same slot takes no press until the gateway has spoken of it', async () => {
  for (const next of [pair(1, 'idle', 'on'), pair(1, 'active', 'off', running('b')).map((entry) => ({ ...entry, label: 'Rice' }))]) {
    const r = await ready()
    const { add } = r.slot(1).act
    r.show(...next)
    assert.deepEqual(r.slot(1).ops, [])
    add?.()
    assert.equal(await r.controls.press(1, 'add'), false)
    await r.sent[1].reply(answer({ 1: [next[1].state === 'on' ? 'ringing' : 'active', 'd'] }))
    assert.deepEqual([r.writes(), r.slot(1).ops], [[], next[1].state === 'on' ? ['stop'] : ['add', 'cancel']])
    add?.()
    await settle()
    assert.deepEqual(r.writes(), [])
  }
})

/** What HA shows of slot 1 after so many added minutes, and the answer that confirms the last one. */
const extended = (count: number) => pair(1, 'active', 'off', { duration: `0:0${5 + count}:00`, finishes_at: `a+${count}` })
const confirmed = (episode: string) => answer({ 1: ['active', episode], 2: ['paused', 'b'], 3: ['ringing', 'c'] }, { confirmed: true })
const others = [...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on')]

test('every +1 min tap is sent once, in order, each for the reading the one before it made', async () => {
  const r = await ready()
  const taps = [1, 2, 3].map(() => r.controls.press(1, 'add'))
  await settle()
  assert.deepEqual([r.writes().length, r.slot(1).adding, r.slot(1).ops], [1, 3, ['add', 'cancel']])
  // HA may report the new end before or after the gateway answers.
  r.show(...extended(1), ...others)
  await r.sent[1].reply(confirmed('d'))
  assert.equal(r.slot(1).adding, 2)
  await r.sent[2].reply(confirmed('e'))
  r.show(...extended(2), ...others)
  await r.sent[3].reply(confirmed('f'))
  r.show(...extended(3), ...others)
  assert.deepEqual(await Promise.all(taps), [true, true, true])
  assert.deepEqual(r.sent.slice(1).map(({ body }) => body), ['a', 'd', 'e'].map((from) => ({ op: 'add', slot: 1, episode: token(from) })))
  assert.deepEqual([r.slot(1).adding, r.slot(1).sending, r.slot(1).note], [0, null, ''])
})

test('presses on several timers all go out, one at a time', async () => {
  const r = await ready()
  const presses = [r.controls.press(2, 'add'), r.controls.press(3, 'stop'), r.controls.press(1, 'add')]
  await settle()
  for (const [at, op] of (['add', 'stop', 'add'] as const).entries()) {
    assert.deepEqual([r.writes().length, r.writes()[at].op], [at + 1, op])
    await r.sent.at(-1)!.reply(answer({ 1: ['active', 'a'], 2: ['paused', 'b'], 3: at ? ['idle', '0'] : ['ringing', 'c'] }, { confirmed: true }))
  }
  assert.deepEqual(await Promise.all(presses), [true, true, true])
})

test('our own +1 min leaves Cancel armed, and the cancel is for the timer as it is then', async () => {
  const r = await ready()
  void r.controls.press(1, 'add')
  await r.controls.press(1, 'cancel')
  assert.equal(r.slot(1).armed, true)
  r.show(...extended(1), ...others)
  assert.equal(r.slot(1).armed, true)
  void r.controls.press(1, 'cancel')
  assert.deepEqual(r.slot(1).ops, [])
  await r.sent[1].reply(confirmed('d'))
  assert.deepEqual(r.writes().at(-1), { op: 'cancel', slot: 1, episode: token('d') })
  // A second thought ends it: +1 min after the first Cancel tap.
  const again = await ready()
  await again.controls.press(1, 'cancel')
  void again.controls.press(1, 'add')
  assert.equal(again.slot(1).armed, false)
})

test('a busy gateway sent nothing, so the press goes out again, for twelve seconds at most', async () => {
  const r = await ready()
  const add = r.controls.press(1, 'add')
  await settle()
  await r.sent.at(-1)!.fail('busy')
  assert.deepEqual([r.writes().length, r.slot(1).sending], [1, 'add'])
  mock.timers.tick(2000)
  await settle()
  await r.sent.at(-1)!.reply(answer({ 1: ['active', 'a'] }))
  await r.sent.at(-1)!.reply(confirmed('d'))
  assert.equal(await add, true)
  assert.equal(r.writes().length, 2)

  const full = await ready()
  const lost = full.controls.press(1, 'add')
  await settle()
  for (let tries = 1; tries <= 7; tries += 1) {
    assert.equal(full.writes().length, tries)
    await full.sent.at(-1)!.fail('busy')
    mock.timers.tick(2000)
    await settle()
    await full.sent.at(-1)!.reply(answer({ 1: ['active', 'a'] }))
  }
  assert.equal(await lost, false)
  assert.deepEqual([full.writes().length, full.slot(1).note], [7, 'Busy. Try again.'])
})

test('an answer that never came drops what waited behind it on that timer, and says so', async () => {
  const r = await ready()
  const [first, second, other] = [r.controls.press(1, 'add'), r.controls.press(1, 'add'), r.controls.press(2, 'add')]
  await settle()
  await r.sent[1].fail('unconfirmed')
  assert.deepEqual([await first, await second, r.slot(1).note, r.slot(1).adding], [false, false, 'Not confirmed. Check the timer.', 0])
  await r.sent[2].reply(answer({ 1: ['active', 'd'], 2: ['paused', 'b'] }))
  assert.deepEqual(r.writes().map(({ slot }) => slot), [1, 2])
  await r.sent[3].reply(answer({ 1: ['active', 'd'], 2: ['paused', 'e'] }, { confirmed: true }))
  assert.equal(await other, true)
})

test('a press during a reading waits for it, and is dropped if the run changed', async () => {
  for (const [episode, sends] of [['c', 1], ['f', 0]] as const) {
    const r = await ready()
    r.show(...pair(1, 'idle', 'off'), ...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on'))
    const stop = r.controls.press(3, 'stop')
    await settle()
    assert.equal(r.writes().length, 0)
    await r.sent[1].reply(answer({ 2: ['paused', 'b'], 3: ['ringing', episode] }))
    assert.equal(r.writes().length, sends)
    if (!sends) {
      assert.equal(await stop, false)
      assert.match(r.slot(3).note, /changed/)
    }
  }
})

test('a failure says so, is never sent again, and only the reading is refreshed', async () => {
  for (const [code, note] of [
    ['rejected', 'Not accepted'], ['unavailable', 'Not available'], ['conflict', 'Timer changed. Check it and try again.'],
    ['unconfirmed', 'Not confirmed. Check the timer.'], ['<b>raw</b>', 'Not confirmed. Check the timer.'],
    ['constructor', 'Not confirmed. Check the timer.'],
  ]) {
    const r = await ready()
    await r.controls.press(1, 'cancel')
    const cancel = r.controls.press(1, 'cancel')
    await settle()
    await r.sent[1].fail(code)
    assert.equal(await cancel, false)
    assert.equal(r.slot(1).note, note)
    mock.timers.tick(60_000)
    await settle()
    assert.equal(r.writes().length, 1)
    assert.deepEqual(r.sent[2].body, { op: 'read' })
  }
})

test('+1 min refused for an old reading was not sent, so it goes out for the new one', async () => {
  const r = await ready()
  const add = r.controls.press(1, 'add')
  await settle()
  await r.sent[1].fail('conflict')
  await r.sent[2].reply(answer({ 1: ['active', 'd'] }))
  assert.deepEqual(r.writes().map(({ episode }) => episode), [token('a'), token('d')])
  await r.sent[3].reply(confirmed('e'))
  assert.equal(await add, true)
  // The timer ended meanwhile: the minute is not added to anything else.
  const late = await ready()
  const lost = late.controls.press(1, 'add')
  await settle()
  await late.sent[1].fail('conflict')
  late.show(...pair(1, 'idle', 'on'))
  await late.sent[2].reply(answer({ 1: ['ringing', 'd'] }))
  await late.sent.at(-1)!.reply(answer({ 1: ['ringing', 'd'] }))
  assert.deepEqual([await lost, late.writes().length, late.slot(1).note], [false, 1, 'Timer changed. Check it and try again.'])
})

test('an answer without a confirmation is not a success', async () => {
  for (const reply of [null, {}, answer({}), answer({}, { confirmed: 'true' }), { confirmed: true }, { confirmed: true, slots: [] }]) {
    const r = await ready()
    const stop = r.controls.press(3, 'stop')
    await settle()
    await r.sent[1].reply(reply)
    assert.equal(await stop, false)
    assert.equal(r.slot(3).note, 'Not confirmed. Check the timer.')
  }
})

test('a sheet from an earlier connection sends nothing and turns view only', async () => {
  for (const epoch of [undefined, 8]) {
    const r = await ready()
    await r.controls.press(1, 'cancel')
    r.link.epoch = epoch
    assert.equal(await r.controls.press(1, 'cancel'), false)
    assert.deepEqual([r.mode(), r.writes().length], ['view', 0])
    r.link.epoch = 7
    assert.equal(await r.controls.press(3, 'stop'), false)
    assert.equal(r.writes().length, 0)
  }
})

test('a closed sheet takes no more presses, and still sends those made before', async () => {
  const r = await ready()
  r.show(...pair(1, 'idle', 'off'), ...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on'))
  const stop = r.controls.press(3, 'stop')
  const add = [r.controls.press(2, 'add'), r.controls.press(2, 'add')]
  r.controls.destroy()
  assert.equal(await r.controls.press(2, 'add'), false)
  await r.sent[1].reply(answer({ 2: ['paused', 'b'], 3: ['ringing', 'c'] }))
  await r.sent[2].reply(answer({ 2: ['paused', 'b'] }, { confirmed: true }))
  await r.sent[3].reply(answer({ 2: ['paused', 'd'] }, { confirmed: true }))
  await r.sent[4].reply(answer({ 2: ['paused', 'e'] }, { confirmed: true }))
  assert.deepEqual(await Promise.all([stop, ...add]), [true, true, true])
  assert.deepEqual(r.writes(), [{ op: 'stop', slot: 3, episode: token('c') }, ...['b', 'd'].map((from) => ({ op: 'add', slot: 2, episode: token(from) }))])
  // Nothing is read for a sheet that is gone.
  assert.equal(r.sent.length, 5)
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

test('the Home stop handle captures one exact ring and quiets it once on dispatch', async () => {
  const r = await ready()
  assert.equal(r.slot(1).stop, undefined)
  const stop = r.slot(3).stop
  assert.ok(stop)
  stop()
  stop()
  assert.equal(r.slot(3).stop, undefined)
  assert.deepEqual(r.writes(), [{ op: 'stop', slot: 3, episode: token('c') }])
  assert.deepEqual(r.quieted, [3])
  await r.sent[1].reply(answer({ 3: ['ringing', 'c'] }, { confirmed: true }))
  assert.match(r.slot(3).note, /Not confirmed/)
  assert.equal(r.slot(3).stop, undefined)
  stop()
  await r.sent[2].reply(answer({ 3: ['ringing', 'c'] }))
  assert.ok(r.slot(3).stop)
  assert.equal(r.writes().length, 1)
})

test('off and back on during a press cannot reuse a previous ring, even while a read is pending', async () => {
  const r = await ready()
  const held = r.slot(3).stop
  assert.ok(held)
  r.show(...pair(3, 'idle', 'off'))
  r.show(...pair(3, 'idle', 'on'))
  assert.equal(r.slot(3).stop, undefined)
  await r.sent[1].reply(answer({ 3: ['ringing', 'c'] }))
  assert.equal(r.slot(3).stop, undefined)
  await r.sent[2].reply(answer({ 3: ['ringing', 'd'] }))
  held()
  assert.deepEqual([r.writes(), r.quieted], [[], []])
  r.slot(3).stop?.()
  assert.deepEqual(r.writes(), [{ op: 'stop', slot: 3, episode: token('d') }])
})

test('no tile stop on unknown timer state, closed surface, stale epoch or loss of display access', async () => {
  for (const revoke of [
    (r: ReturnType<typeof rig>) => r.show(...pair(3, 'unknown', 'on')),
    (r: ReturnType<typeof rig>) => r.controls.destroy(),
    (r: ReturnType<typeof rig>) => { r.link.epoch = 8 },
    (r: ReturnType<typeof rig>) => { r.link.epoch = undefined },
  ]) {
    const r = await ready()
    const held = r.slot(3).stop
    assert.ok(held)
    revoke(r)
    held()
    await settle()
    assert.deepEqual([r.writes(), r.quieted], [[], []])
  }
})
