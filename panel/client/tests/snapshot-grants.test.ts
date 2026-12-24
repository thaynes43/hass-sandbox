import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { parseServerMessage, type Model } from '../src/core/protocol.ts'
import { CommandDesk, ConnectedPanelSession } from '../src/core/commands.ts'
import { HomePanelSession, ReadOnlyPanelSession } from '../src/core/session.ts'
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
  const session = new ConnectedPanelSession({
    connect: net.connect, initialViewId: ROOM, newRequestId: () => `r${++id}`, random: () => 1,
  })
  session.start()
  net.last.open()
  return { session, net, state: () => read(session.state) }
}

test('snapshot parser preserves only bounded distinct device action lists', () => {
  const maximum = Array.from({ length: 128 }, (_, i) => ['play', 'pause', 'volume', 'key_next', 'key_previous', 'key_mute']
    .map(op => 'item_' + i.toString(16).padStart(24, '0') + '.' + op)).flat()
  for (const grants of [[GRANTS[0]], [GRANTS[1]], GRANTS, [...GRANTS].reverse(), [...GRANTS, OTHER + '.level'], maximum]) {
    const parsed = parseServerMessage(JSON.stringify(frame(1, { grants })))
    assert.ok(parsed?.type === 'snapshot')
    assert.deepEqual(parsed.grants, grants)
    assert.equal(Object.isFrozen(parsed.grants), true)
  }
  const invalid = [
    undefined, null, [], {}, 'all', [1], [GRANTS[0], GRANTS[0]],
    [...GRANTS, GRANTS[0]], [...maximum, GRANTS[0]],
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

test('an action this client does not know is left out, and the device keeps the rest', () => {
  const { net, session, state } = boot()
  const later = `${KEY}.some_later_action`
  net.last.push(frame(1, { grants: [later, ...GRANTS, `${OTHER}.another`] }))
  assert.deepEqual(state().grants, GRANTS)
  assert.equal(session.sendGranted(later, {}), null)
  assert.notEqual(session.sendGranted(GRANTS[0], { on: false }), null)

  const refused = [
    [later], // nothing this client can do
    [...GRANTS, later, later], // repeated
    [...GRANTS, `${KEY}.Later`], [...GRANTS, `${KEY}.later-1`], [...GRANTS, `${KEY}.`], [...GRANTS, `${KEY}._later`],
    [...GRANTS, `${KEY}.${'a'.repeat(33)}`], [...GRANTS, `${later}\n`], [...GRANTS, `x${later}`], [...GRANTS, 1],
    [...GRANTS, ...Array.from({ length: 767 }, (_, i) => `item_${i.toString(16).padStart(24, '0')}.later`)], // too many
  ]
  for (const [index, grants] of refused.entries()) {
    net.last.push(frame(index * 2 + 2, { grants }))
    assert.equal(state().grants, undefined, JSON.stringify(grants).slice(-60))
    net.last.push(frame(index * 2 + 3))
    assert.deepEqual(state().grants, GRANTS)
  }
})

test('only the connected control session retains immutable accepted grants', () => {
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
  assert.equal('sendGranted' in reader, false)
  assert.deepEqual(read(reader.state).model, { [KEY]: LIGHT })
})

/** Home's session, which gets its command code only when the first controls load. */
function bootHome() {
  const net = new MockNet()
  let id = 0
  const session = new HomePanelSession({
    connect: net.connect, initialViewId: ROOM, newRequestId: () => `r${++id}`, random: () => 1,
  })
  session.start()
  net.last.open()
  const commands = () => net.last.sent.filter(message => message.type === 'command')
  return { session, net, commands, state: () => read(session.state), equip: () => session.equip(host => new CommandDesk(host)) }
}

test('a session without its command code keeps and withdraws grants, and sends nothing', () => {
  const { net, commands, state } = bootHome()
  net.last.push(frame())
  assert.deepEqual(state().grants, GRANTS)
  assert.equal(state().controlsEnabled, true)
  assert.deepEqual([state().pendingActions, state().feedback, state().display], [[], null, { [KEY]: LIGHT }])
  net.last.push(frame(2, { grants: undefined }))
  assert.equal(state().grants, undefined)
  net.last.push(frame(3))
  assert.deepEqual(state().grants, GRANTS)
  net.last.drop()
  assert.equal(state().grants, undefined)
  assert.equal(state().feedback, null)
  assert.deepEqual(commands(), [])
})

test('command code that loads late acts on the grants already here, once for every surface', () => {
  const { net, commands, state, equip } = bootHome()
  net.last.push(frame())
  const desk = equip()
  assert.equal(equip(), desk)
  assert.deepEqual(state().grants, GRANTS)
  const requestId = desk.sendGranted(GRANTS[0], { on: false })
  assert.notEqual(requestId, null)
  assert.deepEqual(state().pendingActions, [GRANTS[0]])
  assert.equal(commands().length, 1)
  assert.equal(desk.sendGranted(GRANTS[0], { on: false }), null, 'still pending')
  net.last.push({ v: 1, type: 'result', requestId, status: 'rejected' })
  assert.equal(state().feedback?.reason, 'rejected')
  assert.deepEqual(state().pendingActions, [])
  net.last.push(frame(2, { grants: undefined }))
  assert.equal(desk.sendGranted(GRANTS[0], { on: false }), null)
  assert.equal(commands().length, 1)
})

test('a new command to a device ends the word on its last one, and leaves that of another device', () => {
  const { net, session, state } = boot()
  const [set, level] = GRANTS, other = OTHER + '.set'
  net.last.push(frame(1, { grants: [set, level, other], model: { [KEY]: LIGHT, [OTHER]: LIGHT } }))
  net.last.push({ v: 1, type: 'result', requestId: session.sendGranted(set, { on: false }), status: 'rejected' })
  assert.equal(state().feedback?.actionId, set)
  assert.notEqual(session.sendGranted(other, { on: false }), null)
  assert.equal(state().feedback?.actionId, set)
  assert.notEqual(session.sendGranted(level, { percent: 40 }), null)
  assert.equal(state().feedback, null)
})

test('command code that loads late withdraws a grant it does not accept before it can be used', async () => {
  const { net, commands, state, equip } = bootHome()
  net.last.push(frame(1, { model: { [KEY]: { ...LIGHT, kind: 'switch' } } }))
  assert.deepEqual(state().grants, GRANTS)
  const desk = equip()
  assert.equal(desk.sendGranted(GRANTS[0], { on: false }), null)
  assert.deepEqual(commands(), [])
  await Promise.resolve()
  assert.equal(state().grants, undefined)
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

test('a grant must match a model device and its exact action group', () => {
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

test('light grants never apply to Home or an unknown room, even with a matching model key', () => {
  const { net, session, state } = boot()
  net.last.push(frame())
  for (const [index, viewId] of ['home', 'rooms/unknown'].entries()) {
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

test('connected dispatch checks exact grants and argument bounds and reserves only the selected device', () => {
  const { net, session, state } = boot()
  const fan = { ...LIGHT, group: 'fans', kind: 'fan', attributes: { percentage: 50, percentage_step: 100 / 6 } }
  const grants = [...GRANTS, OTHER + '.level']
  net.last.push(frame(1, { model: { [KEY]: LIGHT, [OTHER]: fan }, grants }))
  assert.deepEqual(state().grants, grants)
  assert.equal('command' in session, false)
  assert.equal(session.sendGranted(OTHER + '.set', { on: true }), null)
  for (const args of [{}, { on: 1 }, { on: true, extra: 'x' }, { percent: 2 }]) {
    assert.equal(session.sendGranted(GRANTS[0], args), null)
  }
  for (const percent of [0, -1, 101, 25.5, '50', Infinity, NaN]) {
    assert.equal(session.sendGranted(GRANTS[1], { percent }), null)
  }
  assert.equal(session.sendGranted(GRANTS[0], { on: false }), 'r3')
  assert.equal(session.sendGranted(GRANTS[1], { percent: 75 }), null)
  assert.equal(session.sendGranted(OTHER + '.level', { percent: 83 }), 'r4')
  assert.deepEqual(state().pendingActions, [KEY + '.set', OTHER + '.level'])
  // Navigation clears both reservations and their deadlines. No later reply can
  // change the next view's feedback even if the same opaque key is present.
  session.setView('rooms/living-room')
  assert.deepEqual(state().pendingActions, [])
  assert.equal(session.sendGranted(GRANTS[0], { on: false }), null)
  net.last.push(frame(2, { viewId: 'rooms/living-room', requestId: 'r5' }))
  net.last.push({ type: 'result', requestId: 'r3', status: 'error' })
  mock.timers.tick(3100)
  assert.deepEqual(state().grants, GRANTS)
  assert.equal(state().feedback, null)
  assert.equal(net.last.sent.filter(row => row.type === 'command').length, 2)
})

test('a changed target type revokes even a shared power suffix until a fresh snapshot', () => {
  const { net, session, state } = boot()
  net.last.push(frame(1, { grants: [GRANTS[0]] }))
  net.last.push({ type: 'diff', epoch: 1, seq: 1, removed: [], changes: {
    [KEY]: { ...LIGHT, kind: 'switch', group: 'switches' },
  } })
  assert.equal(state().grants, undefined)
  assert.equal(session.sendGranted(GRANTS[0], { on: true }), null)
})

test('Home only accepts matching climate, media and entry actions', () => {
  const { net, session, state } = boot()
  session.setView('home')
  let epoch = 0
  for (const [kind, group, ops] of [
    ['climate', 'climate', ['temperature']],
    ['media_player', 'music', ['play', 'pause', 'volume']],
    ['lock', 'locks', ['lock', 'unlock']],
    ['cover', 'garage', ['open_door', 'close_door']],
  ] as const) {
    const grants = ops.map(op => KEY + '.' + op)
    const home = { viewId: 'home', requestId: 'r3', model: { [KEY]: { ...LIGHT, kind, group } } }
    net.last.push(frame(++epoch, { ...home, grants }))
    assert.deepEqual(state().grants, grants)
    assert.equal(session.sendGranted(grants[0], { step: 41 }), null)
    net.last.push(frame(++epoch, { ...home, grants: [...grants, KEY + '.shade_open'] }))
    assert.equal(state().grants, undefined)
  }
})

test('only post-dispatch confirmation reports scene activation and the message expires', () => {
  const { net, session, state } = boot()
  const id = KEY + '.activate'
  const scene = { ...LIGHT, state: null, unknown: true, kind: 'scene', group: 'scenes' }
  net.last.push(frame(1, { model: { [KEY]: scene }, grants: [id] }))
  assert.equal(session.sendGranted(id, { on: true }), null)
  const requestId = session.sendGranted(id, {})
  assert.ok(requestId)
  net.last.push({ type: 'result', requestId, status: 'accepted' })
  assert.equal(state().activated, undefined)
  net.last.push({ type: 'result', requestId, status: 'confirmed' })
  assert.equal(state().activated, id)
  assert.deepEqual(state().model, { [KEY]: scene })
  mock.timers.tick(5000)
  assert.equal(state().activated, undefined)
})

test('the extra room commands are accepted beside the others and take only their own bounded values', () => {
  const ops = ['set', 'level', 'warmth', 'color', 'shade_open', 'shade_close', 'shade_stop', 'position', 'tilt', 'play', 'pause', 'volume', 'key_next', 'key_previous', 'key_mute']
  const grants = ops.map(op => `${KEY}.${op}`)
  assert.ok(parseServerMessage(JSON.stringify(frame(1, { grants }))))
  // A name that only looks like one of them is left out; a malformed one refuses the whole list.
  for (const op of ['flash', 'open', 'shade_open_door', 'shade_tilt', 'position_door', 'unlock_door', 'next', 'previous', 'mute', 'key_', 'monkey_next']) {
    const { net, state } = boot()
    net.last.push(frame(1, { grants: [...GRANTS, `${KEY}.${op}`] }))
    assert.deepEqual(state().grants, GRANTS, op)
  }
  const { net, state } = boot()
  net.last.push(frame(1, { grants: [...GRANTS, `${KEY}.warmth.x`] }))
  assert.equal(state().grants, undefined)
  const send = (op: string, args: Model) => {
    const { net, session } = boot()
    const [kind, group] = ['position', 'tilt'].includes(op) ? ['cover', 'covers'] : op.startsWith('key_') ? ['media_player', 'media'] : ['light', 'lights']
    net.last.push(frame(1, { model: { [KEY]: { ...LIGHT, kind, group } }, grants: [`${KEY}.${op}`] }))
    return session.sendGranted(`${KEY}.${op}`, args) !== null
  }
  for (const [op, args] of [['warmth', { step: 0 }], ['warmth', { step: 100 }], ['color', { hue: 0, saturation: 0 }], ['color', { hue: 5, saturation: 10 }], ['color', { hue: 71, saturation: 100 }],
    ['position', { percent: 0 }], ['tilt', { percent: 100 }], ['key_mute', { on: true }], ['key_next', {}], ['key_previous', {}]] as const) assert.ok(send(op, args), op)
  for (const [op, args] of [['warmth', { step: 101 }], ['warmth', { step: 2.5 }], ['warmth', { percent: 5 }], ['color', { hue: 72, saturation: 60 }], ['color', { hue: 5 }],
    ['color', { hue: 5, saturation: 101 }], ['color', { hue: 5, saturation: -1 }], ['position', { percent: 101 }], ['position', { percent: -1 }], ['tilt', { percent: '5' }], ['tilt', {}],
    ['level', { percent: 0 }], ['set', { on: true, extra: 1 }]] as const) assert.ok(!send(op, args as Model), op)
  // What a described key takes is the gateway's to say, and to check: `offered` in its room_keys.py.
  assert.ok(send('key_mute', { on: 1 }))
})

test('connected command deadlines include service acknowledgement and the device observation window', () => {
  for (const [kind, group, initial, op, deadline] of [
    ['media_player', 'music', 'paused', 'play', 10_000],
    ['cover', 'covers', 'closed', 'shade_open', 32_000],
    ['cover', 'covers', 'open', 'shade_close', 32_000],
    ['cover', 'covers', 'opening', 'shade_stop', 10_000],
    ['cover', 'covers', 'open', 'position', 32_000],
    ['cover', 'covers', 'open', 'tilt', 32_000],
    ['lock', 'locks', 'unlocked', 'lock', 17_000],
    ['lock', 'locks', 'locked', 'unlock', 17_000],
    ['cover', 'garage', 'closed', 'open_door', 37_000],
    ['cover', 'garage', 'open', 'close_door', 37_000],
    ['cover', 'garage', 'opening', 'stop_door', 37_000],
  ] as const) {
    const { net, session, state } = boot()
    const home = group !== 'covers'
    if (home) session.setView('home')
    const id = KEY + '.' + op
    const entry = { ...LIGHT, kind, group, state: initial, attributes: group === 'garage' ? { device_class: 'garage' } : {} }
    net.last.push(frame(1, {
      ...(home ? { viewId: 'home', requestId: 'r3' } : {}), model: { [KEY]: entry }, grants: [id],
    }))
    const requestId = session.sendGranted(id, op === 'position' || op === 'tilt' ? { percent: 40 } : {})
    assert.ok(requestId)
    mock.timers.tick(4900)
    net.last.push({ type: 'result', requestId, status: 'accepted' })
    // A healthy gateway keeps replying throughout a long movement.
    for (let remaining = deadline - 4901; remaining > 0; remaining -= 5000) {
      mock.timers.tick(Math.min(remaining, 5000))
      net.last.push({ type: 'heartbeat', id: 'alive', available: true })
    }
    assert.deepEqual(state().pendingActions, [id])
    assert.equal(state().feedback, null)
    mock.timers.tick(1)
    assert.deepEqual(state().pendingActions, [])
    assert.equal(state().feedback?.reason, 'timeout')
    assert.equal(net.last.sent.filter(message => message.type === 'command').length, 1)
    session.stop()
  }
})

test('a shade stops during any move of its own, and nothing says that it stands still', () => {
  const ops = ['shade_open', 'shade_close', 'position', 'tilt', 'shade_stop']
  for (const move of ops.slice(0, 4)) {
    const { net, session, state } = boot()
    const shade = { label: 'Test shade', kind: 'cover', group: 'covers', state: 'open', attributes: { current_position: 40 } }
    net.last.push(frame(1, { model: { [KEY]: shade }, grants: ops.map(op => `${KEY}.${op}`) }))
    const send = (op: string) => session.sendGranted(`${KEY}.${op}`, ['position', 'tilt'].includes(op) ? { percent: 70 } : {})
    const moving = send(move)
    assert.ok(moving, move)
    for (const op of ops.slice(0, 4)) assert.equal(send(op), null, `${op} during ${move}`)
    const stop = send('shade_stop')
    assert.ok(stop, move)
    for (const op of ops) assert.equal(send(op), null, `${op} during ${move} and its Stop`)
    assert.deepEqual(state().pendingActions, [`${KEY}.${move}`, `${KEY}.shade_stop`])
    net.last.push({ type: 'result', requestId: stop, status: 'accepted' })
    net.last.push({ type: 'result', requestId: moving, status: 'interrupted' })
    net.last.push({ type: 'result', requestId: stop, status: 'confirmed' })
    assert.deepEqual(state().pendingActions, [])
    assert.equal(state().feedback, null)
    // A move that fails still says so.
    const failed = send(move)
    net.last.push({ type: 'result', requestId: failed, status: 'error' })
    assert.equal(state().feedback?.reason, 'error')
  }
})

test('a door or lock command says how long ago the last heartbeat or snapshot was read, and no other does', t => {
  let now = 5000.4
  t.mock.method(performance, 'now', () => now)
  const kinds = [['garage', 'cover', 'closed', 'open_door'], ['garage', 'cover', 'open', 'close_door'], ['garage', 'cover', 'opening', 'stop_door'],
    ['locks', 'lock', 'unlocked', 'lock'], ['locks', 'lock', 'locked', 'unlock'], ['climate', 'climate', 'heat', 'temperature']] as const
  for (const [group, kind, state, op] of kinds) {
    const net = new MockNet()
    let id = 0
    const session = new ConnectedPanelSession({ connect: net.connect, newRequestId: () => `r${++id}`, random: () => 1 })
    session.start()
    net.last.open()
    const view = (requestId: string, epoch: number, extra: object) => net.last.push({ ...snapshot(requestId, 'home', epoch),
      model: { [KEY]: { label: 'Made up', kind, group, state, attributes: {} } }, grants: [`${KEY}.${op}`], ...extra })
    view('r1', 1, { heard: true })
    const heard = () => {
      now += 1200
      assert.ok(session.sendGranted(`${KEY}.${op}`, op === 'temperature' ? { step: 1 } : {}))
      const sent = net.last.sent.at(-1)!
      net.last.push({ type: 'result', requestId: sent.requestId, status: 'rejected' })
      return 'heard' in sent ? sent.heard : 'nothing'
    }
    const entry = op !== 'temperature'
    now += 300.2
    assert.equal(heard(), entry ? 1500 : 'nothing', op + ' after the snapshot')
    // A reading is no measure: the gateway cannot tell which one this display has seen last. Nor is a clock that somebody sets.
    net.last.push({ type: 'diff', epoch: 1, seq: 1, changes: {}, removed: ['other'] })
    mock.timers.setTime(Date.now() + 1000)
    assert.equal(heard(), entry ? 2700 : 'nothing', op + ' after a reading')
    net.last.push({ type: 'heartbeat', id: 'hb-1', available: true })
    assert.equal(heard(), entry ? 1200 : 'nothing', op + ' after a heartbeat')
    // After a rollback the gateway may be older than this page, and refuse a command with a field it does not know.
    for (const [index, extra] of [{}, { heard: 1 }].entries()) {
      const { length } = net.sockets
      net.last.drop()
      while (net.sockets.length === length) mock.timers.tick(100)
      net.last.open()
      view(String(net.last.sent.at(-1)?.requestId), index + 2, extra)
      assert.equal(heard(), 'nothing', op + ' to an older gateway')
    }
    session.stop()
  }
})
