import assert from 'node:assert/strict'
import test from 'node:test'
import { climateSession, matches, readFloors, thermostatKeys, type ClimateState, type Floor, type Modes, type Targets } from '../src/core/climate-range.ts'
import { comfortView, groupReadings } from '../src/core/comfort-view.ts'
import type { Entry } from '../src/core/view-model.ts'

const key = (i: number) => 'item_' + i.toString(16).padStart(24, '0')
const entry = (i: number, low = 67): Entry => ({
  key: key(i), label: 'Sample', kind: 'climate', group: 'climate', state: 'auto',
  attributes: { target_temp_low: low, target_temp_high: 73 },
})
const range = (): Targets => ({
  mode: 'auto', low: 67, high: 73, revision: 'a'.repeat(32),
  choices: { lowDown: 66.5, lowUp: 67.5, highDown: 72.5, highUp: 73.5 },
})
const floor = (i = 1): Floor => ({ key: key(i), members: [key(10 + i)], range: range() })
const sheet = () => ({ zones: [floor(), floor(2)] })
const settle = () => new Promise(resolve => setImmediate(resolve))

test('two floors follow membership, including unavailable tiles, with every other reading kept once', () => {
  const sensors = Array.from({ length: 13 }, (_, index) => ({
    ...entry(index + 3), kind: index % 6 < 2 ? 'sensor' : 'binary_sensor',
    state: index === 1 ? null : 'on', attributes: {},
  }))
  const first = sensors.slice(0, 6).map(row => row.key)
  const second = sensors.slice(6, 12).map(row => row.key)
  const rows = [{ key: key(1), members: first }, { key: key(2), members: second }]
  const entries = [entry(2), ...sensors.toReversed(), entry(1)]
  const view = comfortView(entries, 0)
  const { grouped, sections } = groupReadings(view, rows)
  assert.deepEqual(grouped.get(key(1)), sensors.slice(0, 6))
  assert.deepEqual(grouped.get(key(2)), sensors.slice(6, 12))
  assert.deepEqual(sections.flatMap(section => section.entries), [sensors[12]])
  const remaining = groupReadings(comfortView(entries.slice(1), 0), rows)
  assert.equal(remaining.grouped.size, 1)
  assert.equal(remaining.sections.flatMap(section => section.entries).length, 7)
  assert.equal(groupReadings(view, []).sections.flatMap(section => section.entries).length, 13)
})

test('fail closed on ambiguous membership, unsafe choices, and malformed ranges', () => {
  assert.deepEqual(readFloors(sheet()), sheet().zones)
  assert.deepEqual(readFloors({ zones: [{ ...floor(), range: null }] }), [{ ...floor(), range: null }])
  for (const invalid of [
    undefined, true, [], {}, { zones: [floor(), floor()] }, { zones: [floor(), floor(2), floor(3)] },
    { zones: [{ ...floor(), members: [key(1)] }] }, { zones: [{ ...floor(), members: ['other'] }] },
    { zones: [{ ...floor(), key: 'other' }] }, { zones: [floor(), { ...floor(2), members: [key(11)] }] },
    ...[
      { low: '67' }, { low: true }, { low: 59 }, { high: 81 }, { high: NaN }, { high: 68 },
      { revision: 'a' }, { mode: 'heat' }, { choices: { turnOn: 68 } }, { choices: { lowUp: 69 } },
      { choices: { highDown: 73.5 } }, { choices: { lowDown: 66.7 } }, { choices: { lowUp: 67 } },
      { low: 71, choices: { highDown: 72.5 } }, { choices: null },
    ].map(change => ({ zones: [{ ...floor(), range: { ...range(), ...change } }] })),
  ]) assert.equal(readFloors(invalid), undefined)
  const live = entry(1)
  assert.ok(matches(live, range()))
  for (const change of [{ state: 'heat_cool' }, { kind: 'sensor' }, { group: 'other' },
    { attributes: { ...live.attributes, temperature: 70 } }, { attributes: { ...live.attributes, target_temp_low: '67' } },
  ]) assert.ok(!matches({ ...live, ...change }, range()))
})

function setup(epoch: number | undefined) {
  const requests: Record<string, unknown>[] = []
  const replies: PromiseWithResolvers<unknown>[] = []
  let state: ClimateState = { ready: false, zones: [] }
  const session = climateSession(() => epoch, (name, opened, body) => {
    assert.equal(name, 'climate')
    assert.equal(opened, 4)
    requests.push(body)
    const reply = Promise.withResolvers<unknown>()
    replies.push(reply)
    return reply.promise
  }, next => state = next)
  const live = entry(1)
  session.observe([live])
  return { ...session, requests, replies, state: () => state, live, change: () => epoch = 5 }
}

test('viewers, initial failure and stale reads remain read only for this sheet', async () => {
  const viewer = setup(undefined)
  viewer.change()
  viewer.observe([viewer.live])
  await viewer.step(viewer.live, range(), 'lowUp')
  assert.deepEqual(viewer.requests, [])
  for (const failure of ['failed', 'bad', 'epoch', 'closed']) {
    const s = setup(4)
    if (failure === 'epoch') s.change()
    if (failure === 'closed') s.close()
    if (failure === 'failed') s.replies[0].reject(new Error('private'))
    else s.replies[0].resolve(failure === 'bad' ? {} : sheet())
    await settle()
    s.observe([entry(2)])
    assert.equal(s.state().ready, false)
    assert.ok(!s.state().note?.includes('private'))
    assert.deepEqual(s.requests, [{ op: 'read' }])
  }
})

test('only the current handle can step once and an ACK never changes the pair', async () => {
  const s = setup(4)
  const data = sheet()
  const pair = data.zones[0].range!
  delete pair.choices.lowDown
  s.replies[0].resolve(data)
  await settle()
  const next = entry(1)
  s.observe([next])
  await s.step(s.live, pair, 'lowUp')
  await s.step(next, range(), 'lowUp')
  await s.step(next, pair, 'lowDown')
  assert.equal(s.requests.length, 1)
  const sent = s.step(next, pair, 'lowUp')
  await s.step(next, pair, 'highUp')
  assert.deepEqual(s.requests, [{ op: 'read' }, { op: 'range', key: key(1), revision: pair.revision, action: 'lowUp' }])
  s.replies[1].resolve({ status: 'sent' })
  await sent
  assert.equal(s.state().ready, false)
  assert.equal(s.state().pending, key(1))
  assert.equal(s.state().zones[0].range?.low, 67)
  s.observe([next, entry(2, 68)])
  assert.equal(s.requests.length, 2)
  s.observe([entry(1, 67.5), entry(2, 68)])
  assert.deepEqual(s.requests[2], { op: 'read' })
  assert.ok(!s.state().ready)
  s.close()
})

test('a report before ACK waits for the request, stale epochs never submit, and reads coalesce', async () => {
  const s = setup(4)
  const data = sheet()
  s.observe([s.live, entry(2)])
  assert.equal(s.requests.length, 1)
  s.replies[0].resolve(sheet())
  await settle()
  assert.deepEqual(s.requests[1], { op: 'read' })
  s.replies[1].resolve(data)
  await settle()
  const sent = s.step(s.live, data.zones[0].range!, 'highUp')
  s.observe([entry(1, 68)])
  assert.equal(s.requests.length, 3)
  s.replies[2].resolve({ status: 'sent' })
  await sent
  assert.deepEqual(s.requests[3], { op: 'read' })
  s.close()

  const other = setup(4)
  other.replies[0].resolve(data)
  await settle()
  other.change()
  await other.step(other.live, data.zones[0].range!, 'lowUp')
  assert.deepEqual(other.requests, [{ op: 'read' }])
  assert.equal(other.state().ready, false)
})

test('no replay on timeout, conflict, malformed ACK or failure', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const scenario of ['sent', 'conflict', 'malformed', 'failed']) {
    const s = setup(4)
    const data = sheet()
    const pair = data.zones[0].range!
    s.replies[0].resolve(data)
    await settle()
    const sent = s.step(s.live, pair, 'highDown')
    if (scenario === 'conflict' || scenario === 'failed') s.replies[1].reject(new Error(scenario))
    else s.replies[1].resolve({ status: scenario })
    await sent
    t.mock.timers.tick(3000)
    assert.match(s.state().note ?? '', /not confirmed|target changed/)
    await s.step(s.live, pair, 'highDown')
    s.observe([entry(1, 68)])
    assert.equal(s.requests.length, 2)
  }
})

const options = (): Modes => ({
  mode: 'auto', choices: ['off', 'heat', 'auto', 'heat_cool'], targets: [null, 67, 73], revision: 'b'.repeat(32),
})

test('mode choices require a known current mode and match the projected setpoints', () => {
  const modes = options()
  const row = { ...floor(), modes }
  assert.deepEqual(readFloors({ zones: [row] }), [row])
  assert.ok(matches(entry(1), modes))
  assert.ok(!matches(entry(1, 68), modes))
  assert.ok(!matches({ ...entry(1), state: 'heat_cool' }, modes))
  for (const change of [
    { choices: [] }, { choices: ['auto'] }, { choices: ['auto', 'auto'] }, { choices: ['auto', 'dry'] },
    { choices: ['auto', 'toString'] }, { choices: ['auto', null] }, { choices: ['heat', 'cool'] },
    { mode: 'heat_cool' }, { revision: 'bad' }, { targets: [] }, { targets: [null, null, NaN] },
    { targets: [null, 68, 73] }, { targets: [68, 67, 73] }, { targets: ['70', null, null] },
  ]) assert.equal(readFloors({ zones: [{ ...row, modes: { ...modes, ...change } }] }), undefined)
  const off = { ...modes, mode: 'off', targets: [null, null, null] } as const
  assert.ok(readFloors({ zones: [{ ...row, range: null, modes: off }] }))
})

test('mode submits once for the current floor and waits for the exact mode report as well as the ACK', async () => {
  for (const before of [false, true]) {
    const s = setup(4)
    const modes = options()
    const row = { ...floor(), modes }
    s.replies[0].resolve({ zones: [row] })
    await settle()
    await s.setMode(s.live, modes, 'auto')
    await s.setMode(s.live, modes, 'cool')
    await s.setMode(s.live, options(), 'heat_cool')
    await s.setMode(entry(1), modes, 'heat_cool')
    s.observe([s.live], [key(1)])
    await s.setMode(s.live, modes, 'heat_cool')
    assert.equal(s.requests.length, 1)
    s.observe([s.live])
    const sent = s.setMode(s.live, modes, 'heat_cool')
    await s.setMode(s.live, modes, 'heat')
    await s.step(s.live, row.range!, 'lowUp')
    assert.deepEqual(s.requests, [{ op: 'read' }, { op: 'mode', key: key(1), revision: modes.revision, action: 'heat_cool' }])
    const reported = { ...entry(1), state: 'heat_cool' }
    if (before) s.observe([reported])
    assert.equal(s.requests.length, 2)
    s.replies[1].resolve({ status: 'sent' })
    await sent
    if (!before) {
      assert.equal(s.state().zones[0].modes?.mode, 'auto')
      s.observe([entry(1, 68), { ...entry(2), state: 'heat_cool' }])
      s.observe([{ ...entry(1), state: 'heat' }])
      assert.equal(s.state().pending, key(1))
      assert.equal(s.requests.length, 2)
      s.observe([reported])
    }
    assert.deepEqual(s.requests[2], { op: 'read' })
    assert.equal(s.state().ready, false)
    s.close()
  }
})

test('no mode write from a viewer, a revoked floor, a different epoch or an inconsistent reading', async () => {
  const modes = options()
  const viewer = setup(undefined)
  await viewer.setMode(viewer.live, modes, 'off')
  assert.deepEqual(viewer.requests, [])
  for (const guard of ['revoke', 'epoch', 'mode', 'target']) {
    const s = setup(4)
    const reading = { ...modes }
    if (guard === 'mode') reading.mode = 'heat_cool'
    if (guard === 'target') reading.targets = [null, 68, 73]
    s.replies[0].resolve({ zones: [{ ...floor(), range: null, modes: reading }] })
    await settle()
    if (guard === 'epoch') s.change()
    if (guard === 'revoke') {
      s.observe([])
      s.replies[1].resolve({ zones: [{ ...floor(), range: null, modes: reading }] })
      await settle()
      assert.equal(s.allowed(s.live), false)
    }
    await s.setMode(s.live, reading, 'off')
    assert.ok(s.requests.every(request => request.op === 'read'))
    s.close()
  }
})

test('before the answer every key stands in its place and none of them can act', async () => {
  const heat: Entry = { ...entry(1), state: 'heat', attributes: { temperature: 70 } }
  const none = { ready: false, zones: [] }
  assert.deepEqual(thermostatKeys(heat, none, true), {
    range: undefined, modes: { mode: 'heat', choices: ['off', 'heat', 'cool', 'heat_cool'], targets: [], revision: '' },
  })
  const auto = thermostatKeys(entry(1), none, true)
  assert.deepEqual(auto.range, { mode: 'auto', low: 67, high: 73, revision: '', choices: {} })
  assert.deepEqual(auto.modes?.choices, ['off', 'heat', 'cool', 'auto'])
  // Without the grant, and for a thermostat that cannot be read, nothing is drawn.
  assert.deepEqual(thermostatKeys(heat, none, false), {})
  assert.deepEqual(thermostatKeys({ ...heat, state: 'unavailable' }, none, true), { range: undefined, modes: undefined })
  assert.deepEqual(thermostatKeys({ ...heat, state: null }, none, true), { range: undefined, modes: undefined })

  // What was read stays the only thing that counts once there is an answer.
  const row = { ...floor(), modes: options() }
  assert.deepEqual(thermostatKeys(entry(1), { ready: true, zones: [row] }, true), { range: row.range, modes: row.modes })
  assert.deepEqual(thermostatKeys(entry(1, 68), { ready: true, zones: [row] }, true), { range: undefined, modes: undefined })
  // While it is read again the same keys stay, also for a target that has moved since.
  const moved = thermostatKeys(entry(1, 68), { ready: false, zones: [row] }, true)
  assert.deepEqual(moved.modes?.choices, row.modes.choices)
  assert.deepEqual(moved.range, { mode: 'auto', low: 68, high: 73, revision: '', choices: {} })
  // A thermostat that got no modes, or was not named, does not grow keys at each reading.
  for (const zones of [[floor(2)], [{ ...floor(), range: null, modes: null }]]) {
    assert.deepEqual(thermostatKeys(entry(1), { ready: false, zones }, true), { range: undefined, modes: undefined })
  }

  const s = setup(4)
  await s.step(s.live, auto.range!, 'lowUp')
  await s.setMode(s.live, auto.modes!, 'off')
  s.replies[0].resolve({ zones: [row] })
  await settle()
  await s.step(s.live, { ...auto.range!, choices: { lowUp: 67.5 } }, 'lowUp')
  await s.setMode(s.live, auto.modes!, 'off')
  assert.deepEqual(s.requests, [{ op: 'read' }])
  s.close()
})

test('the next sheet starts from the last answer, and is not ready before its own', async () => {
  const first = setup(4)
  const row = { ...floor(), modes: options() }
  first.replies[0].resolve({ zones: [row] })
  await settle()
  first.close()

  const s = setup(4)
  assert.deepEqual([s.state().zones, s.state().ready, s.state().placing], [[row], false, false])
  const { range, modes } = thermostatKeys(s.live, s.state(), true)
  await s.step(s.live, range!, 'lowUp')
  await s.setMode(s.live, modes!, 'off')
  assert.deepEqual(s.requests, [{ op: 'read' }], 'a remembered key sends nothing')
  // Nor does it after the answer: that brings its own.
  s.replies[0].resolve(structuredClone({ zones: [row] }))
  await settle()
  assert.equal(s.state().ready, true)
  await s.setMode(s.live, modes!, 'off')
  assert.equal(s.requests.length, 1)
  s.close()
  // A display without grants gets none of it, and asks for nothing.
  const viewer = setup(undefined)
  assert.deepEqual([viewer.state().zones, viewer.requests], [[], []])
})

test('sensors wait for the first answer that places them, and for three seconds at most', async (t) => {
  // An answer without a floor leaves nothing for the sheets below to start from.
  const before = setup(4)
  before.replies[0].resolve({ zones: [] })
  await settle()
  assert.ok(!before.state().placing)
  before.observe([entry(1, 68)])
  assert.ok(!before.state().placing, 'an answer without a floor is an answer')
  before.close()

  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const end of ['answer', 'failure', 'close', 'late']) {
    const s = setup(4)
    assert.equal(s.state().placing, true, end)
    t.mock.timers.tick(2999)
    assert.equal(s.state().placing, true, end)
    if (end === 'answer') s.replies[0].resolve({ zones: [] })
    if (end === 'failure') s.replies[0].reject(new Error('failed'))
    if (end === 'close') s.close()
    if (end === 'late') t.mock.timers.tick(1)
    await settle()
    assert.ok(!s.state().placing, end)
    const seen = s.state()
    t.mock.timers.tick(5000)
    assert.equal(s.state(), seen, end + ': no timer is left behind')
    s.close()
  }
})
