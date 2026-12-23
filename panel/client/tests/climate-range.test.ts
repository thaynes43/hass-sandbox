import assert from 'node:assert/strict'
import test from 'node:test'
import { climateSession, matches, readFloors, type ClimateState, type Floor, type Targets } from '../src/core/climate-range.ts'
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
