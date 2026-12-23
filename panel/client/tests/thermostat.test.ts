import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { fit, offers, reported, scale, step } from '../src/core/thermostat.ts'
import { LATE, NOTHING, thermostatControl, type Asked } from '../src/core/thermostat-control.ts'
import { readView } from '../src/core/view-model.ts'

// Several degrees in one gesture, presets, the fan and the full scale (parity B-01 to B-06). Made-up readings.
const details = ({ preset = 'home', fan = 'auto' } = {}) => ({
  keys: [
    { op: 'mode', name: 'Mode', now: null, all: [['off', 'Off'], ['heat', 'Heat'], ['cool', 'Cool'], ['heat_cool', 'Heat/Cool']] },
    { op: 'preset', name: 'Preset', now: preset, all: [['home', 'Home'], ['away', 'Away'], ['sleep', 'Sleep']] },
    { op: 'fan', name: 'Fan', now: fan, all: [['auto', 'Auto'], ['on', 'On']] },
  ],
  target: { min: 45, max: 95, step: 0.5, one: true, two: true }, rows: [['Program', 'Home']],
})
const heat = (temperature: number, more = {}, says = {}, state = 'heat') => ({
  label: 'Lower', group: 'climate', kind: 'climate', state,
  attributes: { temperature, current_temperature: 68, ...more }, details: details(says),
})
const auto = (low: number, high: number) => ({
  label: 'Upper', group: 'climate', kind: 'climate', state: 'heat_cool',
  attributes: { target_temp_low: low, target_temp_high: high, current_temperature: 68 }, details: details(),
})
const read = (model: Record<string, unknown>) => readView('home', model).entries
const one = (row: unknown) => read({ a: row })[0]

const SETTLE_MS = 1000
beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }))
afterEach(() => mock.timers.reset())
const settle = async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve() }

function rig(model: Record<string, unknown>) {
  const sent: Record<string, unknown>[] = []
  const answers: { ok(value?: unknown): Promise<void>; fail(why: string): Promise<void> }[] = []
  let state: Record<string, Asked> = {}
  let shown = 0
  const control = thermostatControl(body => new Promise((resolve, reject) => {
    sent.push(body)
    answers.push({
      ok: async (value = { status: 'sent' }) => { resolve(value); await settle() },
      fail: async why => { reject(new Error(why)); await settle() },
    })
  }), next => { state = next; shown += 1 })
  let entries = read(model)
  control.observe(entries)
  return {
    control, sent, answers,
    entry: (key = 'a') => entries.find(entry => entry.key === key)!,
    say(next: Record<string, unknown>) { entries = read(next); control.observe(entries) },
    asked: (key = 'a') => state[key] ?? NOTHING,
    shown: () => shown,
  }
}

test('a thermostat is read with its own scale, choices and one or two targets', () => {
  const scaled = (row: ReturnType<typeof heat | typeof auto>, target: unknown) => scale(one({ ...row, details: { target } }))
  assert.equal(scale(one(heat(70)))?.min, 45)
  const single = { min: 46, max: 92, step: 1, one: true, two: false }
  assert.deepEqual([scaled(heat(70), single), scaled(auto(66, 74), single)], [single, undefined])
  assert.equal(scaled(heat(70), { ...single, one: false, two: true }), undefined)
  assert.deepEqual([reported(one(heat(70))), reported(one(auto(66, 74))), reported(one(heat(70, {}, {}, 'off'))), reported(one(auto(74, 66)))],
    [{ temperature: 70 }, { low: 66, high: 74 }, {}, {}])
  assert.deepEqual(offers(one(heat(70, {}, { preset: 'temp' }))).keys.map(({ now }) => now), ['heat', 'temp', 'auto'], 'the mode is its own state')
  for (const odd of [undefined, null, 7, []]) {
    const bare = one({ ...heat(70), details: odd })
    assert.deepEqual([offers(bare), scale(bare)], [{ keys: [], target: undefined, rows: [] }, undefined])
  }
})

test('a step and a place stay on the grid, inside the limits and clear of the other end', () => {
  const limits = { min: 45, max: 95, step: 0.5 }
  assert.deepEqual([step(limits, { temperature: 70 }, 'temperature', 1), step(limits, { temperature: 70 }, 'temperature', -1)], [70.5, 69.5])
  assert.deepEqual([step(limits, { temperature: 67.2 }, 'temperature', 1), step(limits, { temperature: 67.2 }, 'temperature', -1)], [67.5, 67])
  // On the far side of the middle as well, the next mark and not the one after it.
  assert.deepEqual([step(limits, { temperature: 67.3 }, 'temperature', 1), step(limits, { temperature: 67.7 }, 'temperature', -1)], [67.5, 67.5])
  assert.deepEqual([step(limits, { temperature: 95 }, 'temperature', 1), step(limits, { temperature: 45 }, 'temperature', -1)], [undefined, undefined])
  assert.deepEqual([step(limits, { low: 70, high: 72 }, 'low', 1), step(limits, { low: 70, high: 72 }, 'high', -1), step(limits, { low: 70, high: 72 }, 'high', 1)],
    [undefined, undefined, 72.5])
  // Reported closer than two degrees: neither end moves the other way than its key says.
  assert.deepEqual([step(limits, { low: 70, high: 71 }, 'low', 1), step(limits, { low: 70, high: 71 }, 'low', -1)], [undefined, 69])
  assert.deepEqual([fit(limits, { temperature: 70 }, 'temperature', 20), fit(limits, { temperature: 70 }, 'temperature', 120), fit(limits, { temperature: 70 }, 'temperature', 71.3)],
    [45, 95, 71.5])
  assert.deepEqual([fit(limits, { low: 66, high: 74.2 }, 'low', 90), fit(limits, { low: 66.3, high: 74 }, 'high', 50)], [72, 68.5])
})

test('three degrees are six presses and one command', async () => {
  const r = rig({ a: heat(67.5) })
  for (let press = 1; press <= 6; press += 1) {
    r.control.nudge(r.entry(), 'temperature', 1)
    assert.equal(r.asked().target.temperature, 67.5 + press / 2, 'and each shows at once')
    mock.timers.tick(SETTLE_MS - 1)
  }
  assert.equal(r.sent.length, 0)
  mock.timers.tick(1)
  assert.deepEqual(r.sent, [{ op: 'target', key: 'a', mode: 'heat', temperature: 70.5 }])
  assert.equal(r.asked().busy, true)
  // The report can come before the answer.
  r.say({ a: heat(70.5) })
  assert.deepEqual(r.asked().target, {})
  await r.answers[0].ok()
  assert.deepEqual(r.asked(), NOTHING)
  mock.timers.tick(400_000)
  assert.deepEqual([r.sent.length, r.asked().note], [1, ''])
})

test('a finger that lets go sends at once, whatever it crossed', async () => {
  const r = rig({ a: auto(66, 74) })
  r.control.place(r.entry(), 'high', 82.7)
  assert.deepEqual(r.sent, [{ op: 'target', key: 'a', mode: 'heat_cool', high: 82.5 }])
  await r.answers[0].ok()
  // The other end, while the first is not reported yet, takes it along and may use the room it made.
  r.control.place(r.entry(), 'low', 80)
  assert.deepEqual(r.sent[1], { op: 'target', key: 'a', mode: 'heat_cool', high: 82.5, low: 80 })
  await r.answers[1].ok()
  r.say({ a: auto(66, 82.5) })
  assert.deepEqual(r.asked().target, { low: 80 })
  r.say({ a: auto(80, 82.5) })
  assert.deepEqual(r.asked(), NOTHING)
})

test('there and back before anything left is no change', () => {
  const r = rig({ a: heat(70) })
  r.control.nudge(r.entry(), 'temperature', 1)
  r.control.nudge(r.entry(), 'temperature', -1)
  mock.timers.tick(5000)
  assert.deepEqual([r.sent, r.asked()], [[], NOTHING])
  r.control.place(r.entry(), 'temperature', 70.1)
  assert.equal(r.sent.length, 0)
})

test('presses while a command is out make one more, and its own earlier value is nobody else’s', async () => {
  const r = rig({ a: heat(70) })
  r.control.place(r.entry(), 'temperature', 72)
  r.control.nudge(r.entry(), 'temperature', 1)
  r.control.nudge(r.entry(), 'temperature', 1)
  mock.timers.tick(SETTLE_MS)
  assert.equal(r.sent.length, 1, 'one at a time')
  r.control.place(r.entry(), 'temperature', 74)
  assert.deepEqual(r.asked().target, { temperature: 74 }, 'and it shows at once')
  r.control.place(r.entry(), 'temperature', 73)
  await r.answers[0].ok()
  assert.deepEqual(r.sent[1], { op: 'target', key: 'a', mode: 'heat', temperature: 73 })
  r.say({ a: heat(72) })
  assert.deepEqual(r.asked().target, { temperature: 73 })
  await r.answers[1].ok()
  r.say({ a: heat(72, { current_temperature: 69 }) })
  assert.deepEqual(r.asked().target, { temperature: 73 })
  r.say({ a: heat(73) })
  assert.deepEqual(r.asked(), NOTHING)
})

test('a refused change does not take back the newer one that waits behind it', async () => {
  const r = rig({ a: heat(70) })
  r.control.choose(r.entry(), 'preset', 'away')
  r.control.choose(r.entry(), 'preset', 'sleep')
  await r.answers[0].fail('rejected')
  assert.deepEqual([r.sent[1], r.asked().choice, r.asked().note], [{ op: 'preset', key: 'a', value: 'sleep' }, { preset: 'sleep' }, ''])
  await r.answers[1].fail('rejected')
  assert.deepEqual([r.asked().choice, r.asked().note], [{}, 'Not changed. The thermostat did not take it.'])
})

test('someone else’s target ends the wait, but not a choice that is being made', async () => {
  const r = rig({ a: heat(70) })
  r.control.place(r.entry(), 'temperature', 72)
  await r.answers[0].ok()
  r.say({ a: heat(65) })
  assert.deepEqual(r.asked(), NOTHING)
  r.control.nudge(r.entry(), 'temperature', 1)
  r.say({ a: heat(64) })
  assert.deepEqual(r.asked().target, { temperature: 65.5 })
  mock.timers.tick(SETTLE_MS)
  assert.equal(r.sent[1].temperature, 65.5)
})

test('a target for Heat is not sent to Cool', async () => {
  const r = rig({ a: heat(70) })
  const before = r.entry()
  r.control.nudge(before, 'temperature', 1)
  r.say({ a: heat(75, {}, {}, 'cool') })
  assert.deepEqual([r.asked().target, r.asked().note], [{}, 'Not changed. The thermostat is in another mode now.'])
  mock.timers.tick(5000)
  // Nor is a finger that was down as the mode changed.
  r.control.nudge(before, 'temperature', 1)
  r.control.place(before, 'temperature', 80)
  r.control.place(r.entry(), 'low', 60)
  mock.timers.tick(5000)
  assert.deepEqual(r.sent, [])
  r.control.nudge(r.entry(), 'temperature', 1)
  assert.equal(r.asked().note, '')
  mock.timers.tick(SETTLE_MS)
  assert.deepEqual(r.sent, [{ op: 'target', key: 'a', mode: 'cool', temperature: 75.5 }])
})

test('mode, preset and fan go out at once, one command for each press, in the order pressed', async () => {
  const r = rig({ a: heat(70), b: heat(68) })
  r.control.choose(r.entry(), 'preset', 'away')
  r.control.choose(r.entry(), 'fan', 'on')
  r.control.choose(r.entry(), 'preset', 'away')
  r.control.choose(r.entry(), 'mode', 'heat')
  for (const [op, value] of [['mode', 'dry'], ['preset', 'vacation'], ['fan', 'low']] as const) r.control.choose(r.entry(), op, value)
  assert.deepEqual([r.sent, r.asked().choice], [[{ op: 'preset', key: 'a', value: 'away' }], { preset: 'away', fan: 'on' }])
  // The other thermostat does not wait for this one.
  r.control.choose(r.entry('b'), 'mode', 'off')
  assert.deepEqual(r.sent[1], { op: 'mode', key: 'b', value: 'off' })
  await r.answers[0].ok()
  assert.deepEqual(r.sent[2], { op: 'fan', key: 'a', value: 'on' })
  await r.answers[2].ok()
  r.say({ a: heat(62, {}, { preset: 'away' }), b: heat(68) })
  assert.deepEqual(r.asked().choice, { fan: 'on' })
  r.say({ a: heat(62, {}, { preset: 'away', fan: 'on' }), b: heat(68) })
  assert.deepEqual(r.asked(), NOTHING)
  assert.equal(r.sent.length, 3)
})

test('degrees set just before another mode leave first, for the mode they were meant for', async () => {
  const r = rig({ a: heat(70) })
  r.control.nudge(r.entry(), 'temperature', 1)
  r.control.choose(r.entry(), 'mode', 'cool')
  assert.deepEqual(r.sent, [{ op: 'target', key: 'a', mode: 'heat', temperature: 70.5 }])
  await r.answers[0].ok()
  assert.deepEqual(r.sent[1], { op: 'mode', key: 'a', value: 'cool' })
  r.say({ a: heat(76, {}, {}, 'cool') })
  assert.deepEqual([r.asked().target, r.asked().choice, r.asked().note], [{}, {}, ''])
})

test('a refused change goes back to the reading and says why; silence says that it can take a while', async () => {
  for (const [why, note] of [
    ['rejected', 'Not changed. The thermostat did not take it.'], ['conflict', 'Not changed. The thermostat is in another mode now.'],
    ['unavailable', 'Not sent. Try again.'], ['busy', 'Not sent. Try again.'],
  ]) {
    const r = rig({ a: heat(70) })
    r.control.place(r.entry(), 'temperature', 72)
    await r.answers[0].fail(why)
    assert.deepEqual(r.asked(), { ...NOTHING, note })
    r.control.choose(r.entry(), 'preset', 'sleep')
    assert.equal(r.asked().note, '')
    await r.answers[1].fail(why)
    assert.deepEqual(r.asked(), { ...NOTHING, note })
    mock.timers.tick(400_000)
    assert.equal(r.sent.length, 2, 'and nothing is sent again by itself')
  }
  for (const answer of ['unconfirmed', 'odd', 'ok']) {
    const r = rig({ a: heat(70) })
    r.control.place(r.entry(), 'temperature', 72)
    await (answer === 'ok' ? r.answers[0].ok() : answer === 'odd' ? r.answers[0].ok({ status: 'done' }) : r.answers[0].fail(answer))
    assert.equal(r.asked().note, answer === 'ok' ? '' : LATE)
    mock.timers.tick(3000)
    assert.deepEqual(r.asked(), { target: { temperature: 72 }, choice: {}, busy: false, late: true, note: LATE })
    r.say({ a: heat(72) })
    assert.deepEqual(r.asked(), NOTHING, 'the poll brings it')
  }
})

test('what is never reported is given up after five minutes', async () => {
  const r = rig({ a: heat(70) })
  r.control.place(r.entry(), 'temperature', 72)
  r.control.choose(r.entry(), 'fan', 'on')
  await r.answers[0].ok()
  await r.answers[1].ok()
  mock.timers.tick(299_999)
  assert.deepEqual([r.asked().target, r.asked().note], [{ temperature: 72 }, LATE])
  mock.timers.tick(1)
  assert.deepEqual(r.asked(), { ...NOTHING, note: 'Not confirmed. Check the thermostat.' })
})

test('back to what it says already needs no report', async () => {
  const r = rig({ a: heat(70) })
  r.control.choose(r.entry(), 'preset', 'away')
  await r.answers[0].ok()
  r.control.choose(r.entry(), 'preset', 'home')
  assert.equal(r.sent[1].value, 'home', 'it is sent, for the first may have been taken')
  await r.answers[1].ok()
  mock.timers.tick(3000)
  assert.deepEqual(r.asked(), NOTHING)
})

test('a lost link takes back what had not left, says so, and keeps what had', async () => {
  const r = rig({ a: heat(70) })
  r.control.nudge(r.entry(), 'temperature', 1)
  r.say({})
  assert.deepEqual([r.asked().target, r.asked().note], [{}, 'Not sent. The connection was lost.'])
  mock.timers.tick(5000)
  assert.equal(r.sent.length, 0)
  r.say({ a: heat(70) })
  assert.equal(r.asked().note, 'Not sent. The connection was lost.')
  r.control.place(r.entry(), 'temperature', 72)
  r.say({})
  await r.answers[0].fail('unconfirmed')
  assert.deepEqual([r.asked().target, r.asked().note], [{ temperature: 72 }, LATE])
  r.say({ a: heat(72) })
  assert.deepEqual(r.asked(), NOTHING)
})

test('a change made just before the sheet closes still goes out, once, and after what is out already', async () => {
  const r = rig({ a: heat(70) })
  r.control.nudge(r.entry(), 'temperature', 1)
  r.control.close()
  assert.deepEqual(r.sent.map(({ temperature }) => temperature), [70.5])
  const shown = r.shown()
  await r.answers[0].ok()
  mock.timers.tick(400_000)
  r.control.nudge(r.entry(), 'temperature', 1)
  r.control.choose(r.entry(), 'fan', 'on')
  mock.timers.tick(400_000)
  assert.deepEqual([r.sent.length, r.shown()], [1, shown])

  const next = rig({ a: heat(70) })
  next.control.choose(next.entry(), 'preset', 'sleep')
  next.control.choose(next.entry(), 'fan', 'on')
  next.control.nudge(next.entry(), 'temperature', -1)
  next.control.close()
  await next.answers[0].ok()
  await next.answers[1].ok()
  assert.deepEqual(next.sent.map(({ op }) => op), ['preset', 'fan', 'target'])
})
