import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { parseServerMessage } from '../src/core/protocol.ts'
import { PanelSession, ReadOnlyPanelSession } from '../src/core/session.ts'
import { MockNet, read, snapshot } from './helpers.ts'

const ROOM = 'rooms/kitchen-dining'
const KEY = 'item_0123456789abcdef01234567'
const OTHER = 'item_abcdef0123456789abcdef01'
const GRANTS = [`${KEY}.set`, `${KEY}.level`]
const LIGHT = { label: 'Test light', kind: 'light', group: 'lights', state: 'on', attributes: {} }

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

function frame(epoch = 1, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return { ...snapshot('r2', ROOM, epoch), model: { [KEY]: LIGHT }, grants: GRANTS, ...extra }
}

function boot() {
  const net = new MockNet()
  let id = 0
  const session = new PanelSession({
    connect: net.connect, initialViewId: ROOM, newRequestId: () => `r${++id}`, random: () => 1,
  })
  session.start()
  net.last.open()
  return { session, net, state: () => read(session.state) }
}

test('snapshot parser preserves only bounded distinct same-target pilot action lists', () => {
  for (const grants of [[GRANTS[0]], [GRANTS[1]], GRANTS, [...GRANTS].reverse()]) {
    const parsed = parseServerMessage(JSON.stringify(frame(1, { grants })))
    assert.ok(parsed?.type === 'snapshot')
    assert.deepEqual(parsed.grants, grants)
    assert.equal(Object.isFrozen(parsed.grants), true)
  }
  const invalid = [
    undefined, null, [], {}, 'all', [1], [GRANTS[0], GRANTS[0]],
    [...GRANTS, GRANTS[0]], [GRANTS[0], `${OTHER}.level`],
    [`${KEY}.toggle`], [`${KEY.toUpperCase()}.set`], [`${KEY}.set\n`],
    ['light.test.set'], ['item_abc.set'],
  ]
  for (const grants of invalid) {
    const parsed = parseServerMessage(JSON.stringify(frame(1, { grants })))
    assert.ok(parsed?.type === 'snapshot')
    assert.equal(parsed.grants, undefined)
    assert.deepEqual(parsed.model, { [KEY]: LIGHT })
  }
})

test('only the command session retains immutable accepted pilot grants', () => {
  const { net, state } = boot()
  assert.equal(state().grants, undefined)
  net.last.push(frame())
  assert.deepEqual(state().grants, GRANTS)
  assert.equal(Object.isFrozen(state().grants), true)
  assert.equal(state().controlsEnabled, true)
  assert.equal(net.last.sent.some(message => message.type === 'command'), false)

  const readNet = new MockNet()
  let id = 0
  const reader = new ReadOnlyPanelSession({
    connect: readNet.connect, initialViewId: ROOM, newRequestId: () => `r${++id}`,
  })
  reader.start()
  readNet.last.open()
  readNet.last.push(frame())
  assert.equal('grants' in read(reader.state), false)
  assert.equal('command' in reader, false)
  assert.deepEqual(read(reader.state).model, { [KEY]: LIGHT })
})

test('accepted snapshots with omitted or malformed grants revoke authority while updating the model', () => {
  const { net, state } = boot()
  net.last.push(frame())
  for (const [index, grants] of [undefined, [], [GRANTS[0], `${OTHER}.level`], null].entries()) {
    const epoch = index * 2 + 2
    net.last.push(frame(epoch, { grants }))
    assert.equal(state().epoch, epoch)
    assert.equal(state().grants, undefined)
    assert.deepEqual(state().model, { [KEY]: LIGHT })
    net.last.push(frame(epoch + 1))
    assert.deepEqual(state().grants, GRANTS)
  }
})

test('a grant must name a model light in the lights group', () => {
  const { net, state } = boot()
  const models = [
    {}, { [OTHER]: LIGHT }, { [KEY]: null }, { [KEY]: [] },
    { [KEY]: { ...LIGHT, kind: 'fan' } }, { [KEY]: { ...LIGHT, group: 'fans' } },
  ]
  for (const [index, model] of models.entries()) {
    net.last.push(frame(index + 1, { model }))
    assert.equal(state().grants, undefined)
    assert.deepEqual(state().model, model)
  }
  net.last.push(frame(models.length + 1))
  assert.deepEqual(state().grants, GRANTS)
})

test('grants never apply to another room or Home even with a matching model key', () => {
  const { net, session, state } = boot()
  net.last.push(frame())
  for (const [index, viewId] of ['home', 'rooms/living-room'].entries()) {
    session.setView(viewId)
    assert.equal(state().grants, undefined)
    net.last.push(frame(index + 2, { requestId: `r${index + 3}`, viewId }))
    assert.equal(state().viewId, viewId)
    assert.equal(state().grants, undefined)
  }
})

test('rejected, replayed, older and malformed snapshots revoke without replacing the model', () => {
  const { net, state } = boot()
  let epoch = 1
  for (const bad of [
    () => frame(epoch, { requestId: 'old' }),
    () => frame(epoch, { viewId: 'home' }),
    () => frame(epoch),
    () => frame(epoch - 1),
    () => frame(epoch + 1, { seq: 1 }),
  ]) {
    net.last.push(frame(epoch))
    assert.deepEqual(state().grants, GRANTS)
    const model = state().model
    net.last.push(bad())
    assert.equal(state().grants, undefined)
    assert.equal(state().epoch, epoch)
    assert.equal(state().model, model)
    epoch += 2
  }
})

test('model removal or kind/group changes revoke grants until a new accepted snapshot', () => {
  const { net, state } = boot()
  net.last.push(frame())
  net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: { [KEY]: { ...LIGHT, state: 'off' } }, removed: [] })
  assert.deepEqual(state().grants, GRANTS)
  net.last.push({ type: 'diff', epoch: 1, seq: 2, changes: { [KEY]: { ...LIGHT, group: 'fans' } }, removed: [] })
  assert.equal(state().grants, undefined)
  net.last.push({ type: 'diff', epoch: 1, seq: 3, changes: { [KEY]: LIGHT }, removed: [] })
  assert.equal(state().grants, undefined)
  net.last.push(frame(2))
  assert.deepEqual(state().grants, GRANTS)
  net.last.push({ type: 'diff', epoch: 2, seq: 1, changes: {}, removed: [KEY] })
  assert.equal(state().grants, undefined)
})

test('upstream loss and resync revoke grants; heartbeats and old diffs cannot restore them', () => {
  const { net, state } = boot()
  net.last.push(frame())
  net.last.push({ type: 'heartbeat', id: 'down', available: false })
  assert.equal(state().grants, undefined)
  net.last.push({ type: 'heartbeat', id: 'up', available: true })
  assert.equal(state().grants, undefined)
  net.last.push(frame(2))
  assert.deepEqual(state().grants, GRANTS)
  net.last.push({ type: 'diff', epoch: 2, seq: 2, changes: {}, removed: [] })
  assert.equal(state().phase, 'syncing')
  assert.equal(state().grants, undefined)
  net.last.push({ type: 'diff', epoch: 2, seq: 1, changes: {}, removed: [] })
  assert.equal(state().grants, undefined)
  net.last.push(frame(3, { requestId: 'r3' }))
  assert.deepEqual(state().grants, GRANTS)
  net.last.push(frame(4, { requestId: 'r3', available: false }))
  assert.equal(state().grants, undefined)
})

test('disconnect, refusal, stop and liveness expiry clear grants synchronously', () => {
  for (const lose of [
    ({ net }: ReturnType<typeof boot>) => net.last.drop(),
    ({ net }: ReturnType<typeof boot>) => net.last.handlers.onClose(4403),
    ({ session }: ReturnType<typeof boot>) => session.stop(),
    () => mock.timers.tick(8000),
  ]) {
    const context = boot()
    context.net.last.push(frame())
    assert.deepEqual(context.state().grants, GRANTS)
    lose(context)
    assert.equal(context.state().grants, undefined)
    assert.equal(context.state().stale, true)
    context.session.stop()
  }
})
