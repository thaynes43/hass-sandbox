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
    slot: (slot: TimerSlot) => read(controls.view).slots[slot],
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

test('nothing takes a press before the first answer, and a failed one leaves the sheet view only', async () => {
  for (const end of [(r: ReturnType<typeof rig>) => r.sent[0].fail('unavailable'), (r: ReturnType<typeof rig>) => r.sent[0].reply({ slots: [] })]) {
    const r = rig()
    r.show(...pair(1, 'active', 'off', running()))
    assert.deepEqual([r.mode(), r.slot(1).ops, r.sent[0].body], ['loading', [], { op: 'read' }])
    await end(r)
    assert.equal(r.mode(), 'view')
    r.show(...pair(1, 'active', 'off', running('b')))
    assert.equal(await r.controls.press(1, 'add'), false)
    assert.equal(r.sent.length, 1)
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
  // One at a time, for every slot.
  assert.equal(await r.controls.press(3, 'stop'), false)
  assert.equal(await r.controls.press(1, 'add'), false)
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

test('a changed timer takes no press until the gateway has spoken of it again', async () => {
  const r = await ready()
  r.show(...pair(1, 'active', 'off', running('later')), ...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on'))
  assert.deepEqual([r.slot(1).ops, r.slot(3).ops], [[], ['stop']])
  assert.equal(await r.controls.press(1, 'add'), false)
  // It changes once more before the answer: that answer is not about it either.
  r.show(...pair(1, 'active', 'off', running('latest')))
  await r.sent[1].reply(answer({ 1: ['active', 'd'] }))
  assert.deepEqual([r.slot(1).ops, r.sent.length], [[], 3])
  await r.sent[2].reply(answer({ 1: ['active', 'e'] }))
  void r.controls.press(1, 'add')
  await settle()
  assert.deepEqual(r.writes(), [{ op: 'add', slot: 1, episode: token('e') }])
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
    ['busy', 'Busy. Try again.'], ['unconfirmed', 'Not confirmed. Check the timer.'], ['<b>raw</b>', 'Not confirmed. Check the timer.'],
    ['constructor', 'Not confirmed. Check the timer.'],
  ]) {
    const r = await ready()
    const add = r.controls.press(1, 'add')
    await settle()
    await r.sent[1].fail(code)
    assert.equal(await add, false)
    assert.equal(r.slot(1).note, note)
    mock.timers.tick(60_000)
    await settle()
    assert.equal(r.writes().length, 1)
    assert.deepEqual(r.sent[2].body, { op: 'read' })
  }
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

test('a closed sheet sends nothing, even for a press that was waiting', async () => {
  const r = await ready()
  r.show(...pair(1, 'idle', 'off'), ...pair(2, 'paused', 'off', { remaining: '0:01:00' }), ...pair(3, 'idle', 'on'))
  const stop = r.controls.press(3, 'stop')
  r.controls.destroy()
  await r.sent[1].reply(answer({ 3: ['ringing', 'c'] }))
  assert.equal(await stop, false)
  assert.equal(r.sent.length, 2)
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
