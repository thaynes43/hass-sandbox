import assert from 'node:assert/strict'
import test from 'node:test'
import { climateSession, matches, readFloors, report, thermostatKeys, type ClimateState, type Floor, type Modes, type Targets } from '../src/core/climate-range.ts'
import { ConnectedPanelSession } from '../src/core/commands.ts'
import { comfortView, groupReadings } from '../src/core/comfort-view.ts'
import { bindRoom } from '../src/core/device-controls.ts'
import { readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { MockNet } from './helpers.ts'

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
  const observe = (entries: readonly Entry[], buttons: Parameters<typeof session.observe>[1] = () => []) => session.observe(entries, buttons)
  observe([live])
  return { ...session, step: session.press, setMode: session.press, observe, requests, replies, state: () => state, live, change: () => epoch = 5 }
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

test('no replay on a refusal, a conflict, a malformed ACK or a lost link, which end the session', async () => {
  for (const scenario of ['conflict', 'malformed', 'rejected', 'unavailable', 'busy', 'lost']) {
    const s = setup(4)
    const data = sheet()
    const pair = data.zones[0].range!
    s.replies[0].resolve(data)
    await settle()
    const sent = s.step(s.live, pair, 'highDown')
    if (scenario === 'lost') s.change()
    if (scenario === 'malformed') s.replies[1].resolve({ status: scenario })
    else s.replies[1].reject(new Error(scenario === 'lost' ? 'unconfirmed' : scenario))
    await sent
    assert.match(s.state().note ?? '', /not confirmed|target changed/, scenario)
    assert.equal(s.allowed(s.live), false)
    await s.step(s.live, pair, 'highDown')
    s.observe([entry(1, 68)])
    assert.equal(s.requests.length, 2)
  }
})

/** Whether the sheet says of this thermostat that it has not reported a change yet. */
const isLate = ({ late, pending, adjusting }: ClimateState, live: Entry) =>
  pending !== live.key && !adjusting?.[live.key] && late?.[live.key] === report(live)
const MINUTE = 60_000

test('a range or a mode that is reported late gives the keys back, says so until then, and sends nothing by itself', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const kind of ['range', 'mode']) for (const answer of ['sent', 'unconfirmed']) for (const after of [1000, 5000, MINUTE, 3 * MINUTE, 0]) {
    const name = `${kind}, ${answer}, reported after ${after || 'never'}`
    const s = setup(4)
    const zones = () => ({ zones: [{ ...floor(), modes: options() }] })
    const data = zones()
    s.replies[0].resolve(data)
    await settle()
    const sent = kind === 'range' ? s.step(s.live, data.zones[0].range!, 'lowUp') : s.setMode(s.live, data.zones[0].modes, 'heat')
    const command = s.requests[1]
    if (answer === 'sent') s.replies[1].resolve({ status: 'sent' })
    else s.replies[1].reject(new Error('unconfirmed'))
    await sent
    const next = kind === 'range' ? entry(1, 67.5) : { ...entry(1), state: 'heat', attributes: { temperature: 67 } }
    let elapsed = 0
    const wait = (ms: number) => { t.mock.timers.tick(ms); elapsed += ms }

    // The answer brings the thermostat's only report before its next poll. Three seconds cover the way here.
    if (answer === 'sent') {
      wait(after === 1000 ? 1000 : 2999)
      assert.equal(s.state().pending, key(1), name)
      assert.equal(s.state().ready, false, name)
      assert.equal(isLate(s.state(), s.live), false, name)
      assert.equal(s.requests.length, 2, name)
      if (after !== 1000) wait(1)
    }
    if (answer === 'unconfirmed' || after !== 1000) {
      assert.deepEqual(s.requests.slice(2), [{ op: 'read' }], name)
      const again = zones()
      s.replies[2].resolve(again)
      await settle()
      assert.deepEqual([s.state().ready, s.state().pending, s.state().note], [true, undefined, undefined], name)
      assert.ok(s.allowed(s.live), name)
      assert.deepEqual(thermostatKeys(s.live, s.state(), true), { range: again.zones[0].range, modes: again.zones[0].modes }, name)
      assert.equal(isLate(s.state(), s.live), true, name)
      // Another reading, or the other thermostat, is no answer to this change.
      const same = { ...entry(1), attributes: { ...entry(1).attributes, current_temperature: 69 } }
      s.observe([same])
      assert.equal(isLate(s.state(), same), true, name)
      assert.equal(s.requests.length, 3, name)
    }
    if (!after) {
      wait(30 * MINUTE)
      assert.equal(isLate(s.state(), s.live), true, name)
      assert.equal(s.requests.length, 3, name)
    } else {
      wait(after - elapsed)
      s.observe([next])
      assert.deepEqual(s.requests.at(-1), { op: 'read' }, name)
      s.replies.at(-1)!.resolve({ zones: [{ ...floor(), range: null, modes: null }] })
      await settle()
      assert.equal(s.state().ready, true, name)
      // Neither now nor when somebody sets the old value again.
      for (const seen of [next, entry(1)]) {
        s.observe([seen])
        assert.equal(isLate(s.state(), seen), false, name)
      }
    }
    assert.deepEqual(s.requests.filter(({ op }) => op !== 'read'), [command], name)
    s.close()
  }
})

test('a report that comes while the answer is still out is no late one, however the answer ends', async () => {
  for (const kind of ['range', 'mode']) for (const answer of ['sent', 'unconfirmed']) {
    const s = setup(4)
    const data = { zones: [{ ...floor(), modes: options() }] }
    s.replies[0].resolve(data)
    await settle()
    const sent = kind === 'range' ? s.step(s.live, data.zones[0].range!, 'lowUp') : s.setMode(s.live, data.zones[0].modes, 'heat')
    const next = kind === 'range' ? entry(1, 67.5) : { ...entry(1), state: 'heat', attributes: { temperature: 67 } }
    s.observe([next])
    if (answer === 'sent') s.replies[1].resolve({ status: 'sent' })
    else s.replies[1].reject(new Error('unconfirmed'))
    await sent
    assert.deepEqual([isLate(s.state(), next), s.state().pending, s.requests.length], [false, undefined, 3], `${kind}, ${answer}`)
    s.close()
  }
})

test('a person can press again after a late report, against a fresh revision, and may then be refused', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const s = setup(4)
  const data = sheet()
  s.replies[0].resolve(data)
  await settle()
  const first = s.step(s.live, data.zones[0].range!, 'lowUp')
  s.replies[1].resolve({ status: 'sent' })
  await first
  t.mock.timers.tick(3000)
  const again = sheet()
  again.zones[0].range!.revision = 'c'.repeat(32)
  s.replies[2].resolve(again)
  await settle()
  await s.step(s.live, data.zones[0].range!, 'lowUp')
  assert.equal(s.requests.length, 3, 'the keys of before the read are gone')
  const second = s.step(s.live, again.zones[0].range!, 'lowUp')
  assert.deepEqual(s.requests[3], { op: 'range', key: key(1), revision: 'c'.repeat(32), action: 'lowUp' })
  s.replies[3].reject(new Error('conflict'))
  await second
  assert.match(s.state().note ?? '', /target changed/)
  assert.equal(s.allowed(s.live), false)
})

/** The keys of Heat and Cool with the real command desk behind them, as `connectClimate` joins the two. */
function half() {
  const net = new MockNet()
  const panel = new ConnectedPanelSession({ connect: net.connect, initialViewId: 'home' })
  const id = key(1) + '.temperature'
  const item = (temperature: number, current = 68) => ({
    label: 'Sample', kind: 'climate', group: 'climate', state: 'heat', attributes: { temperature, current_temperature: current },
  })
  panel.start()
  net.last.open()
  net.last.push({
    type: 'snapshot', requestId: net.last.sent[0].requestId, viewId: 'home', schemaVersion: 1, epoch: 7, seq: 0,
    available: true, grants: [id], model: { [key(1)]: item(70) },
  })
  const binding = bindRoom('home', (action, args) => panel.sendGranted(action, args))
  const requests: unknown[] = []
  let state: ClimateState = { ready: false, zones: [] }
  let live!: Entry
  let press!: (direction: number) => void
  let note = ''
  const session = climateSession(() => 4, async (_name, _epoch, body) => { requests.push(body); return { zones: [] } }, next => state = next)
  const cache: EntryCache = new WeakMap()
  const stop = panel.state.subscribe(now => {
    const { entries } = readView('home', now.model, cache)
    const controls = binding.update(now, entries, now.grants ?? [])
    live = entries[0]
    press = direction => controls.adjustments(live)[direction].invoke()
    note = controls.adjustments(live)[1].note
    session.observe(entries, entry => controls.adjustments(entry))
  })
  let seq = 0
  return {
    requests, state: () => state, late: () => isLate(state, live), target: () => live.attributes.temperature,
    lower: () => press(0), raise: () => press(1), note: () => note,
    commands: () => net.last.sent.filter(({ type }) => type === 'command').map(({ args }) => args),
    answer: (status: string) => net.last.push({ type: 'result', requestId: net.last.sent.findLast(({ type }) => type === 'command')!.requestId, status }),
    report: (temperature: number, current?: number) => net.last.push({
      type: 'diff', epoch: 7, seq: ++seq, changes: { [key(1)]: item(temperature, current) }, removed: [],
    }),
    beat: () => net.last.push({ type: 'heartbeat', id: 'up', available: true }),
    end() { session.close(); stop(); binding.clear(); panel.stop() },
  }
}

test('the half-degree keys of Heat say the same of a target that is reported late', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  for (const after of [5000, 30_000, MINUTE, 3 * MINUTE, 0]) {
    const s = half()
    await settle()
    s.raise()
    assert.deepEqual(s.commands(), [{ step: 21 }])
    assert.deepEqual(Object.keys(s.state().adjusting!), [key(1)])
    s.answer('accepted')
    // The gateway waits three seconds for the report, and then says that it saw none.
    t.mock.timers.tick(3000)
    assert.equal(s.late(), false)
    s.answer('error')
    const wait = (ms: number) => { for (let left = ms; left > 0; left -= 1000) { t.mock.timers.tick(1000); s.beat() } }
    for (const elapsed of [3000, 4000]) {
      assert.deepEqual([s.late(), s.state().adjusting, s.state().ready, s.target()], [true, {}, true, 70], `after ${elapsed}`)
      wait(1000)
    }
    // The desk drops its own note after five seconds. This stays.
    wait((after || 10 * MINUTE) - 5000)
    s.report(70, 69)
    assert.equal(s.late(), true, `${after}: another reading is no report of the target`)
    assert.equal(s.target(), 70)
    if (after) {
      s.report(70.5)
      assert.equal(s.late(), false)
      assert.equal(s.target(), 70.5)
      s.report(70)
      assert.equal(s.late(), false, 'set back by somebody else')
    }
    assert.deepEqual(s.commands(), [{ step: 21 }], 'nothing is sent again by itself')
    await settle()
    assert.ok(s.state().ready && s.requests.every(body => (body as { op: string }).op === 'read'))
    s.end()
  }
})

test('a second press before the late report asks for the same target, and only a missing answer is called late', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  const s = half()
  await settle()
  s.raise()
  s.answer('accepted')
  s.answer('error')
  s.raise()
  assert.deepEqual(s.commands(), [{ step: 21 }, { step: 21 }], 'never a step further than was read')
  s.answer('accepted')
  s.report(70.5)
  s.answer('confirmed')
  assert.equal(s.late(), false)
  // A refusal is an answer. So is a value other than the one asked for.
  s.lower()
  s.answer('rejected')
  assert.equal(s.late(), false)
  s.lower()
  s.answer('accepted')
  s.report(71)
  s.answer('error')
  assert.equal(s.late(), false)
  // No answer at all: the desk gives up by itself.
  s.lower()
  t.mock.timers.tick(5000)
  s.beat()
  t.mock.timers.tick(4999)
  assert.equal(s.late(), false)
  t.mock.timers.tick(1)
  assert.equal(s.late(), true)
  s.end()
})

test('a value that comes after the gateway gave up ends the line, and a refusal does not', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  const s = half()
  await settle()
  // Home Assistant takes six seconds. The gateway waits five for its answer, so nothing was accepted before.
  s.raise()
  t.mock.timers.tick(5000)
  s.answer('error')
  assert.deepEqual([s.late(), s.note()], [true, 'Not confirmed'])
  t.mock.timers.tick(1000)
  s.report(70.5)
  // The desk still holds its note, which the sheet leaves out for a thermostat.
  assert.deepEqual([s.late(), s.target(), s.note()], [false, 70.5, 'Not confirmed'])
  s.raise()
  s.answer('error')
  s.raise()
  s.answer('rejected')
  assert.deepEqual([s.late(), s.note()], [true, 'Change refused'], 'the first change is still not reported')
  s.end()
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
    s.observe([s.live], () => [{ pending: true, note: '' }])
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
