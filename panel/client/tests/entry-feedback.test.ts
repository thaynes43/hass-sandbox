import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test, type TestContext } from 'node:test'
import { bindRoom, entryButtons, type DeviceControls } from '../src/core/device-controls.ts'
import { ConnectedPanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import type { Model } from '../src/core/protocol.ts'
import { deviceIcon } from '../src/views/device-icons.ts'
import { send, stands, type Question } from '../src/views/entry-question.ts'
import { MockNet, read, snapshot } from './helpers.ts'

const key = 'item_' + 'a'.repeat(24)
const other = 'item_' + 'b'.repeat(24)
const garage = { label: 'Door', kind: 'cover', group: 'garage', state: 'closed', attributes: { device_class: 'garage' } }
const lock = { label: 'Lock', kind: 'lock', group: 'locks', state: 'locked', attributes: {} }

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

// Exercise the connected snapshot, grants and command lifecycle over memory only.
function panel(t: TestContext, item: typeof garage | typeof lock, operations: string[]) {
  const net = new MockNet()
  let id = 0
  const session = new ConnectedPanelSession({ connect: net.connect, newRequestId: () => 'r' + ++id })
  const binding = bindRoom('home', (action, args) => session.sendGranted(action, args))
  const cache: EntryCache = new WeakMap()
  let controls: DeviceControls
  let entries: readonly Entry[]
  const unsubscribe = session.state.subscribe(state => {
    entries = readView(state.viewId, state.model, cache).entries
    controls = binding.update(state, entries, state.grants ?? [])
  })
  t.after(() => { unsubscribe(); binding.clear(); session.stop() })
  session.start()
  net.last.open()
  const grants = [key, other].flatMap(target => operations.map(op => target + '.' + op))
  net.last.push({ ...snapshot('r1', 'home', 1), model: { [key]: item, [other]: item }, grants })
  let seq = 0
  function change(state: string | null, position?: number, target = key, also?: string) {
    const attributes = state ? { ...item.attributes, ...(position !== undefined && { current_position: position }) } : {}
    net.last.push({ type: 'diff', epoch: 1, seq: ++seq, changes: { [target]: { ...item, state, attributes, ...(also && { also }) } }, removed: [] })
  }
  function tile(target = key) {
    const entry = entries.find(row => row.key === target)
    assert.ok(entry)
    const row = entryButtons(controls, entry)
    return { entry, controls, feedback: row?.feedback, row }
  }
  /** Another layer of the page changes, which ends every handle as shell/control-store.ts does it. */
  function layer() {
    binding.clear()
    const state = read(session.state)
    controls = binding.update(state, entries, state.grants ?? [])
  }
  const commands = () => net.sockets.flatMap(socket => socket.sent.filter(frame => frame.type === 'command'))
  return { net, session, tile, change, commands, layer }
}

for (const [item, op, verb, moving, endpoint, opposite] of [
  [garage, 'open_door', 'Open', 'opening', 'open', 'close_door'],
  [{ ...garage, state: 'open' }, 'close_door', 'Close', 'closing', 'closed', 'open_door'],
  [lock, 'unlock', 'Unlock', 'unlocking', 'unlocked', 'lock'],
  [{ ...lock, state: 'unlocked' }, 'lock', 'Lock', 'locking', 'locked', 'unlock'],
] as const) {
  test(verb + ' stays pending through motion and reversal until its own result', t => {
    const { net, tile, change, commands } = panel(t, item, [op, opposite])
    const first = tile()
    const held = first.controls.action(first.entry, op)
    assert.ok(held?.enabled)
    assert.deepEqual(commands(), [])
    held.invoke()
    assert.equal(tile().row?.busy?.op, op, 'pulse immediately, before any gateway acknowledgement')
    assert.equal(tile().entry.state, item.state)
    assert.equal(tile().row?.next, undefined)
    assert.equal(tile(other).row?.busy, undefined)
    net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
    for (const state of [moving, endpoint]) {
      change(state)
      const current = tile()
      assert.equal(current.entry.state, state)
      assert.equal(current.row?.busy?.op, op)
      assert.deepEqual(current.feedback, { verb, pending: true, note: '' })
      assert.equal(tile(other).feedback, undefined)
      const reverse = current.controls.action(current.entry, opposite)
      assert.equal(reverse?.enabled, false)
      reverse?.invoke()
      held.invoke()
    }
    net.last.push({ type: 'result', requestId: 'r2', status: 'error' })
    const failed = tile()
    assert.equal(failed.row?.busy, undefined)
    assert.deepEqual(failed.feedback, { verb, pending: false, note: 'Not confirmed' })
    assert.equal(tile(other).feedback, undefined)
    assert.equal(failed.controls.action(failed.entry, opposite)?.enabled, true)
    assert.equal(failed.entry.state, endpoint)
    mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
    assert.equal(tile().feedback, undefined)
    assert.deepEqual(commands(), [{ type: 'command', requestId: 'r2', epoch: 1, actionId: key + '.' + op, args: {} }])
  })
}

test('externally observed movement pulses only its direction, without granting Stop', t => {
  const { tile, change, commands } = panel(t, garage, ['open_door', 'close_door'])
  assert.deepEqual(tile().row?.buttons.map(b => b.verb), ['Close', 'Stop', 'Open'])
  change('opening')
  assert.equal(tile().row?.busy?.op, 'open_door')
  assert.equal(tile().row?.next, undefined)
  assert.equal(tile().feedback, undefined)
  change('open')
  assert.equal(tile().row?.busy, undefined)
  assert.equal(tile().row?.buttons.find(b => b.current)?.op, 'open_door')
  assert.equal(tile().row?.next?.op, 'close_door')
  assert.deepEqual(commands(), [])
})

test('loss of a garage reading preserves the row and the result without authorizing a button', t => {
  const { tile, change, commands, net } = panel(t, garage, ['open_door', 'close_door', 'stop_door'])
  tile().row?.next?.action?.invoke()
  change(null)
  assert.deepEqual(tile().row?.buttons.map(b => b.action?.enabled), [false, false, false])
  assert.equal(tile().row?.busy, undefined)
  assert.equal(tile().feedback?.pending, true)
  net.last.push({ type: 'result', requestId: 'r2', status: 'error' })
  assert.equal(tile().feedback?.note, 'Not confirmed')
  assert.equal(tile().row?.next, undefined)
  assert.equal(commands().length, 1)
})

test('a jam or unknown reading stops a pending lock pulse without guessing a result', t => {
  const { tile, change, commands, net } = panel(t, lock, ['unlock', 'lock'])
  assert.deepEqual(tile().row?.buttons.map(b => b.verb), ['Unlock', 'Lock'])
  tile().row?.next?.action?.invoke()
  assert.equal(tile().row?.busy?.op, 'unlock')
  for (const state of ['jammed', 'unknown', 'unavailable']) {
    change(state)
    assert.equal(tile().row?.busy, undefined)
    assert.equal(tile().row?.next, undefined)
    assert.equal(tile().feedback?.pending, true)
  }
  net.last.push({ type: 'result', requestId: 'r2', status: 'error' })
  assert.equal(tile().feedback?.note, 'Not confirmed')
  assert.equal(commands().length, 1)
})

test('a refusal and confirmation on different doors resolve independently', t => {
  const { net, tile, change, commands } = panel(t, garage, ['open_door', 'close_door'])
  for (const target of [key, other]) {
    const row = tile(target)
    row.controls.action(row.entry, 'open_door')?.invoke()
  }
  change('opening')
  net.last.push({ type: 'result', requestId: 'r2', status: 'rejected' })
  assert.deepEqual(tile().feedback, { verb: 'Open', pending: false, note: 'Nothing was sent' })
  assert.equal(tile(other).feedback?.pending, true)
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.equal(tile(other).feedback, undefined)
  assert.equal(tile(other).entry.state, 'closed')
  assert.equal(tile().feedback?.note, 'Nothing was sent')
  assert.equal(commands().length, 2)
})

test('a one-way grant shows the original timeout without creating a reverse command', t => {
  const { net, tile, change, commands } = panel(t, garage, ['open_door'])
  const first = tile()
  first.controls.action(first.entry, 'open_door')?.invoke()
  change('opening')
  for (let elapsed = 0; elapsed < 35_000; elapsed += 5000) {
    mock.timers.tick(5000)
    net.last.push({ type: 'heartbeat', id: 'live', available: true })
  }
  assert.equal(tile().feedback?.pending, true)
  mock.timers.tick(2000)
  change('open')
  const late = tile()
  assert.equal(late.row?.busy, undefined)
  assert.deepEqual(late.feedback, { verb: 'Open', pending: false, note: 'No confirmation' })
  assert.equal(late.controls.action(late.entry, 'close_door'), undefined)
  assert.equal(commands().length, 1)
})

test('loss of authority clears waiting and invalidates held handles without replay', t => {
  const { net, session, tile, commands } = panel(t, lock, ['unlock', 'lock'])
  const first = tile()
  const held = first.controls.action(first.entry, 'unlock')
  held?.invoke()
  assert.equal(tile().feedback?.pending, true)
  net.last.push({ type: 'heartbeat', id: 'down', available: false })
  assert.equal(tile().row, undefined)
  assert.equal(tile().feedback, undefined)
  net.last.push({ type: 'heartbeat', id: 'up', available: true })
  assert.equal(tile().controls.action(tile().entry, 'unlock'), undefined)
  net.last.drop()
  assert.equal(read(session.state).stale, true)
  assert.equal(tile().feedback, undefined)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  net.last.open()
  net.last.push({ ...snapshot('r3', 'home', 2), model: { [key]: lock }, grants: [key + '.unlock'] })
  assert.equal(tile().controls.action(tile().entry, 'unlock')?.enabled, true)
  held?.invoke()
  assert.equal(commands().length, 1)
})

test('a malformed grant list confers neither actions nor feedback', t => {
  const { tile, commands } = panel(t, garage, ['open_door', 'close_door.extra'])
  const row = tile()
  assert.equal(row.controls.action(row.entry, 'open_door'), undefined)
  assert.equal(row.row, undefined)
  assert.equal(row.feedback, undefined)
  assert.deepEqual(commands(), [])
})

test('a changed or invalid reading invalidates the original confirmation handle', t => {
  const { tile, change, commands } = panel(t, lock, ['unlock', 'lock'])
  const first = tile()
  const held = first.controls.action(first.entry, 'unlock')
  assert.ok(held?.enabled)
  for (const [state, offered] of [['jammed', true], ['unknown', true], ['unavailable', false], ['locked ', false]] as const) {
    change(state)
    const row = tile()
    assert.equal(row.controls.action(row.entry, 'unlock')?.enabled, offered)
    assert.equal(row.controls.action(row.entry, 'lock')?.enabled, offered)
    assert.equal(row.feedback, undefined)
    held.invoke()
    assert.deepEqual(commands(), [], 'the old reading sends nothing')
  }
  change('locked')
  held.invoke()
  assert.deepEqual(commands(), [])
})

test('the reported garage class distinguishes a room cover from a shade regardless of label', () => {
  const icon = (device_class: unknown) => deviceIcon(readView('rooms/driveway-garage', {
    [key]: { ...garage, group: 'covers', label: 'Garage', attributes: { device_class } },
  }).entries[0])
  assert.equal(icon('garage').name, 'garage')
  for (const value of ['shade', 'blind', 'garage ', true, null, ['garage']]) {
    assert.equal(icon(value).name, 'shades')
    assert.notEqual(icon(value).path, icon('garage').path)
  }
})

test('a device keeps the icon the gateway sends, and its name never chooses one', () => {
  const icon = (row: Model) => deviceIcon(readView('rooms/primary', { [key]: {
    label: 'Nightstands', group: 'lights', kind: 'light', state: 'off', attributes: {}, ...row,
  } }).entries[0])
  // A made-up drawing: it goes in as it came, and always as a filled shape.
  const drawing = 'M4 4h16v16H4Zm2.5 2,.5-1a3 3 0 0 1-2 2Z'
  assert.deepEqual(icon({ icon: drawing, label: 'Night floor lamp spotlight' }), { name: 'own', path: drawing, filled: true })
  assert.deepEqual([icon({ icon: 'fan' }), icon({ icon: 'bike' })].map(({ name, filled }) => [name, filled]), [['fan', true], ['bike', false]])
  // No icon, or one this client cannot draw, gives the plain icon of the kind.
  for (const label of ['Nightstands', 'Night light', 'Dining main chandelier', 'Wall sconce']) assert.equal(icon({ label }).name, 'bulb')
  const plain = icon({})
  for (const unusable of ['mdi:lamp', 'lamp', 'toString', '__proto__', '', 7, null, [drawing], { path: drawing },
    // Only path data goes into the page, all of it, and no more than a fixed length.
    'M', 'm4 4h16', '4 4h16', ' ' + drawing, drawing + '\n', drawing + '"', drawing + '"/><script>', 'M4 4url(#a)', 'M4 4&#34;', 'M4\u00a04',
    'M' + '1 '.repeat(200) + '1',
  ]) assert.deepEqual(icon({ icon: unusable }), plain, JSON.stringify(unusable))
  assert.equal(icon({ icon: 'M' + '1 '.repeat(200) }).name, 'own')
  const kinds = [['cover', 'covers', 'closed', 'shades'], ['cover', 'covers', 'open', 'shades'], ['media_player', 'media', 'idle', 'media'],
    ['switch', 'switches', 'on', 'switch'], ['fan', 'fans', 'on', 'fan'], ['sensor', 'sensors', '5', 'sensor']] as const
  for (const [kind, group, state, expected] of kinds) assert.equal(icon({ kind, group, state }).name, expected)
})

for (const [initial, direction, moving] of [
  ['closed', 'open_door', 'opening'], ['open', 'close_door', 'closing'],
] as const) {
  test('a separately granted Stop interrupts ' + moving + ' only on its own result', t => {
    const { net, tile, change, commands, session } = panel(t, { ...garage, state: initial }, ['open_door', 'close_door', 'stop_door'])
    const first = tile()
    assert.equal(first.controls.action(first.entry, 'stop_door')?.enabled, false)
    first.controls.action(first.entry, direction)?.invoke()
    net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
    change(moving)
    const door = tile()
    assert.equal(door.row?.busy?.op, direction)
    assert.equal(door.row?.next?.op, 'stop_door')
    assert.equal(door.feedback?.pending, true)
    const stop = door.controls.action(door.entry, 'stop_door')
    assert.ok(stop?.enabled)
    stop.invoke()
    assert.equal(tile().row?.busy?.op, 'stop_door')
    assert.equal(tile().row?.next, undefined)
    stop.invoke()
    assert.equal(session.sendGranted(key + '.stop_door', {}), null)
    net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
    assert.deepEqual(tile().feedback, { verb: 'Stop', pending: true, note: '' })
    assert.deepEqual(read(session.state).pendingActions, [key + '.' + direction, key + '.stop_door'])
    change('open')
    assert.equal(tile().controls.action(tile().entry, 'close_door')?.enabled, false)
    net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
    assert.deepEqual(read(session.state).pendingActions, [key + '.' + direction])
    net.last.push({ type: 'result', requestId: 'r2', status: 'interrupted' })
    assert.equal(tile().feedback?.note, 'Interrupted')
    assert.equal(tile().controls.action(tile().entry, 'close_door')?.enabled, true)
    assert.equal(tile(other).feedback, undefined)
    assert.deepEqual(commands().map(c => c.actionId), [key + '.' + direction, key + '.stop_door'])
  })
}

test('what the gateway still says of a command after its view was left is no lost frame', t => {
  const { net, tile, change, session } = panel(t, garage, ['open_door', 'stop_door'])
  change('opening', 20)
  tile().controls.action(tile().entry, 'stop_door')!.invoke()
  session.setView('rooms/primary')
  for (const status of ['accepted', 'confirmed']) net.last.push({ type: 'result', requestId: 'r2', status })
  assert.equal(read(session.state).stats.dropped, 0)
  net.last.push({ type: 'result', requestId: 'r2', status: 'confirmed' })
  assert.equal(read(session.state).stats.dropped, 1)
})

test('a door that goes on after its Stop was taken says so and takes another Stop, and only that', t => {
  const { net, tile, change, commands, session } = panel(t, garage, ['open_door', 'close_door', 'stop_door'])
  const on = () => tile().row!.buttons.filter(button => button.action?.enabled).map(button => button.op).join()
  const stop = () => tile().controls.action(tile().entry, 'stop_door')!.invoke()
  const sent = () => commands().filter(command => command.actionId === key + '.stop_door').length
  const reads = () => [tile().row!.again, tile().row!.busy?.op, on()]
  change('opening', 20, key, 'close_door')
  change('opening', 20, other, 'close_door')
  assert.deepEqual(reads(), [false, 'open_door', 'close_door,stop_door'])
  stop()
  mock.timers.tick(4000)
  assert.deepEqual(reads(), [false, 'stop_door', ''], 'HA has not taken it yet')
  net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
  mock.timers.tick(2999)
  change('opening', 30, key, 'close_door')
  assert.deepEqual(reads(), [false, 'stop_door', ''])
  stop()
  mock.timers.tick(1)
  assert.deepEqual(reads(), [true, undefined, 'stop_door'], 'the way back waits for the Stop, as at the gateway, and no key outshines it')
  assert.equal(tile(other).row!.again, false, 'another door')
  mock.timers.tick(2000)
  change('opening', 40, key, 'close_door')
  assert.deepEqual([sent(), ...reads()], [1, true, undefined, 'stop_door'], 'nothing goes out by itself')
  stop()
  stop()
  assert.deepEqual([sent(), ...reads()], [2, false, 'stop_door', ''])
  // What the gateway says of the first one is no word on the second.
  net.last.push({ type: 'result', requestId: 'r2', status: 'error' })
  assert.deepEqual([tile().feedback, read(session.state).pendingActions], [{ verb: 'Stop', pending: true, note: '' }, [key + '.stop_door']])
  assert.equal(read(session.state).stats.dropped, 0, 'it is no lost frame either')
  net.last.push({ type: 'result', requestId: 'r2', status: 'error' })
  net.last.push({ type: 'result', requestId: 'unknown', status: 'error' })
  assert.equal(read(session.state).stats.dropped, 2, 'the same word twice is one, and so is one on what nobody asked for')
  net.last.push({ type: 'result', requestId: 'r3', status: 'accepted' })
  mock.timers.tick(3000)
  assert.equal(tile().row!.again, true)
  change('open', 45)
  assert.deepEqual([tile().row!.again, on()], [false, ''], 'it stands')
  net.last.push({ type: 'result', requestId: 'r3', status: 'confirmed' })
  assert.deepEqual([tile().feedback, on()], [undefined, 'close_door'])
  mock.timers.tick(60_000)
  assert.equal(sent(), 2)
})

test('a Stop that waits is not talked over by the movement it took back', t => {
  const { net, tile, change } = panel(t, garage, ['open_door', 'close_door', 'stop_door'])
  change('opening', 20, key, 'close_door')
  tile().controls.action(tile().entry, 'close_door')!.invoke()
  tile().controls.action(tile().entry, 'stop_door')!.invoke()
  net.last.push({ type: 'result', requestId: 'r2', status: 'interrupted' })
  assert.deepEqual(tile().feedback, { verb: 'Stop', pending: true, note: '' })
  change('open', 40)
  for (const status of ['accepted', 'confirmed']) net.last.push({ type: 'result', requestId: 'r3', status })
  assert.deepEqual(tile().feedback, { verb: 'Close', pending: false, note: 'Interrupted' })
})

test('a door or a lock that does not start is not told again', t => {
  for (const [item, op] of [[garage, 'open_door'], [{ ...garage, state: 'open' }, 'close_door'], [lock, 'unlock']] as const) {
    const { net, tile, commands } = panel(t, item, [op])
    const press = () => tile().controls.action(tile().entry, op)!.invoke()
    press()
    net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
    mock.timers.tick(3000)
    press()
    assert.deepEqual([tile().row!.again, tile().row!.next, commands().length], [false, undefined, 1], op)
  }
})

test('a Stop that HA did not take, and one that worked in time, need no second look', t => {
  for (const [status, state, again] of [['error', 'opening', true], ['rejected', 'opening', false], ['confirmed', 'open', false], ['error', 'open', false]] as const) {
    const { net, tile, change } = panel(t, garage, ['open_door', 'close_door', 'stop_door'])
    change('opening', 20)
    tile().controls.action(tile().entry, 'stop_door')!.invoke()
    if (status === 'confirmed') net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
    change(state, 21)
    net.last.push({ type: 'result', requestId: 'r2', status })
    assert.equal(tile().row!.again, again, `${status}, ${state}`)
    mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
    assert.equal(tile().row!.again, false)
  }
})

for (const [state, op, moving, also, back, end] of [
  ['closed', 'open_door', 'opening', 'close_door', 'closing', 'closed'], ['open', 'close_door', 'closing', 'open_door', 'opening', 'open'],
] as const) {
  test(`a door that is ${moving} takes the way back beside its own command, and Stop beside both`, t => {
    const { net, tile, change, commands } = panel(t, { ...garage, state }, DOOR_OPS)
    const enabled = () => tile().row?.buttons.filter(button => button.action?.enabled).map(button => button.op)
    const press = (name: 'open_door' | 'close_door' | 'stop_door') => tile().controls.action(tile().entry, name)?.invoke()
    const result = (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status })
    const verb = { open_door: 'Open', close_door: 'Close' }[also]
    assert.deepEqual(enabled(), [op])
    press(op)
    result('r2', 'accepted')
    change(moving, 40)
    assert.deepEqual(enabled(), ['stop_door'], 'only what the gateway names')
    change(moving, 41, key, also)
    assert.deepEqual(enabled()?.sort(), [also, 'stop_door'].sort())
    press(also)
    assert.deepEqual(commands().at(-1)?.actionId, key + '.' + also)
    assert.deepEqual(enabled(), ['stop_door'], 'Stop is there throughout')
    assert.deepEqual(tile().feedback, { verb, pending: true, note: '' }, 'it says what it was asked last')
    assert.equal(tile().row?.busy?.op, op, 'the pulse is on the way it really moves')
    result('r3', 'accepted')
    // It stops to turn. Where it stands still, no way back may go out beside a command.
    change('open', 41, key, 'open_door')
    assert.deepEqual(enabled(), [])
    change(back, 41, key, op)
    result('r2', 'interrupted')
    assert.deepEqual(tile().feedback, { verb, pending: true, note: '' }, 'the first way ends without a word')
    assert.equal(tile().row?.busy?.op, also)
    assert.deepEqual(enabled()?.sort(), [op, 'stop_door'].sort())
    change(end, end === 'open' ? 100 : 0)
    result('r3', 'confirmed')
    assert.equal(tile().feedback, undefined)
    assert.equal(commands().length, 2)
  })
}

test('a door that stands half open offers both ways, and Stop only on its way', t => {
  const { tile, change } = panel(t, { ...garage, state: 'open' }, DOOR_OPS)
  const enabled = () => tile().row?.buttons.filter(button => button.action?.enabled).map(button => button.op)
  change('open', 40, key, 'open_door')
  assert.deepEqual(enabled(), ['close_door', 'open_door'])
  change('open', 100)
  assert.deepEqual(enabled(), ['close_door'])
})

test('a way back that is refused says so beside the first way, and another panel\'s way back ends that one aloud', t => {
  const { net, tile, change } = panel(t, garage, DOOR_OPS)
  const result = (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status })
  tile().controls.action(tile().entry, 'open_door')?.invoke()
  result('r2', 'accepted')
  change('opening', 40, key, 'close_door')
  tile().controls.action(tile().entry, 'close_door')?.invoke()
  result('r3', 'rejected')
  assert.deepEqual(tile().feedback, { verb: 'Close', pending: false, note: 'Nothing was sent' })
  assert.equal(tile().row?.busy?.op, 'open_door')
  mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
  assert.deepEqual(tile().feedback, { verb: 'Open', pending: true, note: '' })
  change('closing', 40, key, 'open_door')
  result('r2', 'interrupted')
  assert.deepEqual(tile().feedback, { verb: 'Open', pending: false, note: 'Interrupted' })
})

test('a refused Stop never confirms motion, replays or revives a held Stop', t => {
  const { net, tile, change, commands, session } = panel(t, garage, ['open_door', 'stop_door'])
  const first = tile()
  first.controls.action(first.entry, 'open_door')?.invoke()
  change('opening')
  const door = tile()
  const stop = door.controls.action(door.entry, 'stop_door')
  stop?.invoke()
  net.last.push({ type: 'result', requestId: 'r3', status: 'rejected' })
  assert.equal(tile().row?.busy?.op, 'open_door')
  assert.deepEqual(tile().feedback, { verb: 'Stop', pending: false, note: 'Nothing was sent' })
  assert.deepEqual(read(session.state).pendingActions, [key + '.open_door'])
  stop?.invoke()
  const fresh = tile().controls.action(tile().entry, 'stop_door')
  assert.ok(fresh?.enabled)
  change('closing')
  assert.equal(tile().row?.busy?.op, 'close_door')
  fresh.invoke()
  change('unknown')
  assert.equal(tile().controls.action(tile().entry, 'stop_door')?.enabled, false)
  assert.equal(commands().length, 2)
})

test('a lock request nobody has answered says so until the house gives up, and a refusal keeps its own words', t => {
  const { net, tile } = panel(t, lock, ['unlock', 'lock'])
  let seq = 0
  const report = (pending?: string) => net.last.push({ type: 'diff', epoch: 1, seq: ++seq, removed: [],
    changes: { [key]: { ...lock, ...(pending ? { pending } : {}) } } })
  const result = (status: string) => net.last.push({ type: 'result', requestId: net.last.sent.at(-1)?.requestId, status })
  const ask = () => { const { entry, controls } = tile(); controls.action(entry, 'unlock')?.invoke() }
  ask()
  report('unlocking')
  assert.deepEqual(tile().feedback, { verb: 'Unlock', pending: true, note: '' })
  // Ten seconds: the command ends. Every display still reads Unlocking.
  result('error')
  assert.deepEqual(tile().feedback, { verb: 'Unlock', pending: false, note: 'Not confirmed yet' })
  assert.equal(tile().row?.busy?.op, 'unlock')
  // After that, and on a display that pressed nothing, only the time since the request can tell. The sheet keeps it.
  mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
  assert.deepEqual(tile().feedback, { verb: 'Unlock', pending: true, note: '' })
  // The house gives up, or the lock answers late.
  report('error')
  assert.equal(tile().feedback, undefined)
  assert.equal(tile().row?.busy, undefined)
  report()
  ask()
  report('unlocking')
  result('rejected')
  assert.equal(tile().feedback?.note, 'Nothing was sent')
})

test('a lost link is told on the row of a lock or a door for five seconds from its return, beside the fresh state', t => {
  for (const [item, op, verb, fresh] of [[lock, 'unlock', 'Unlock', 'jammed'], [garage, 'open_door', 'Open', 'opening']] as const) {
    // From the moment the link is lost to its return. The time without a link does not count.
    for (const [away, told] of [[0, true], [3000, true], [20_000, true], [40_000, true], [61_000, false]] as const) {
      const { net, tile, session } = panel(t, item, [op])
      tile().controls.action(tile().entry, op)?.invoke()
      net.last.drop()
      assert.equal(tile().row, undefined, 'no row without a link')
      mock.timers.tick(away)
      for (let wait = 0; net.last.closed && wait < 100; wait++) mock.timers.tick(100)
      net.last.open()
      net.last.push({ ...snapshot(String(net.last.sent[0].requestId), 'home', 1),
        model: { [key]: { ...item, state: fresh } }, grants: [key + '.' + op, ...(op === 'unlock' ? [] : [key + '.stop_door'])] })
      const says = told ? { verb, pending: false, note: 'Connection lost' } : undefined
      assert.deepEqual(tile().feedback, says, `${op} after ${away} ms`)
      assert.equal(tile().entry.state, fresh)
      mock.timers.tick(DEFAULT_TIMINGS.feedbackMs - 1)
      net.last.push({ type: 'heartbeat', id: 'hb-9', available: true })
      assert.deepEqual(tile().feedback, says)
      mock.timers.tick(1)
      assert.equal(tile().feedback, undefined)
      // What is told later has its own five seconds, also a minute after the link was lost.
      for (let beat = 0; beat < 60 && away < 40_000; beat++) {
        if (beat % 5 === 0) {
          tile().controls.action(tile().entry, op === 'unlock' ? op : 'stop_door')?.invoke()
          net.last.push({ type: 'result', requestId: net.last.sent.at(-1)?.requestId, status: 'rejected' })
        }
        assert.equal(tile().feedback?.note, 'Nothing was sent', `${beat} s later`)
        mock.timers.tick(999)
        net.last.push({ type: 'heartbeat', id: 'hb-' + beat, available: true })
        assert.equal(tile().feedback?.note, 'Nothing was sent', `${beat} s and more later`)
        mock.timers.tick(1)
      }
      session.stop()
    }
  }
})

test('the cards that may act on Home come and go with the grants of its snapshot', t => {
  const { net, session } = panel(t, lock, ['lock'])
  const cards = () => read(session.state).cards
  const home = (epoch: number, extra: object) => {
    session.setView('home')
    net.last.push({ ...snapshot(net.last.sent.at(-1)!.requestId as string, 'home', epoch), model: { [key]: lock }, grants: [key + '.lock'], ...extra })
  }
  assert.equal(cards(), undefined)
  home(2, { cards: ['music', 'timer'] })
  assert.deepEqual(cards(), ['music', 'timer'])
  home(3, { cards: ['timer'], grants: undefined })
  assert.equal(cards(), undefined, 'a display without grants acts on nothing')
  for (const [at, cards_] of ['timer', [5], ['Timer'], ['timer.add'], Array(33).fill('timer')].entries()) {
    home(4 + at, { cards: cards_ })
    assert.equal(cards(), undefined, JSON.stringify(cards_))
    assert.ok(read(session.state).grants, 'the rest of the snapshot stands')
  }
})

/** What a first tap leaves behind, and whether it still stands on what the panel shows now. */
function asking({ tile, session }: ReturnType<typeof panel>) {
  const { entry, row } = tile()
  assert.ok(row?.next?.action?.enabled)
  const asked: Question = { item: entry, op: row.next.op, epoch: read(session.state).epoch, until: Infinity, invoke: row.next.action.invoke }
  return {
    asked, open: () => stands(asked, tile().entry, tile().row?.next?.op, read(session.state).epoch),
    confirm: () => send(asked, tile().entry, read(session.state).epoch, tile().row?.buttons.find(button => button.op === asked.op)?.action?.invoke),
  }
}

const DOOR_OPS = ['open_door', 'close_door', 'stop_door']

test('Stop is asked of a moving door, not of one reading: its question outlives the reports and a fresh Stop goes out once', t => {
  const door = panel(t, { ...garage, state: 'opening' }, DOOR_OPS)
  const { asked, open } = asking(door)
  assert.equal(asked.op, 'stop_door')
  for (let position = 1; position <= 28; position++) {
    door.change('opening', position)
    assert.equal(open(), true)
  }
  // Turning round is still moving.
  door.change('closing', 27)
  assert.equal(open(), true)
  // The other door has its own readings and its own question.
  door.change('open', 100, other)
  assert.equal(open(), true)
  assert.equal(stands(asked, door.tile(other).entry, 'stop_door', 1), false)
  // The handle of the first tap ended with the first report. Confirm takes the one on the newest reading.
  asked.invoke()
  assert.deepEqual(door.commands(), [])
  const fresh = door.tile().row?.next?.action
  fresh?.invoke()
  fresh?.invoke()
  assert.deepEqual(door.commands().map(command => command.actionId), [key + '.stop_door'])
  // On its way out: a second Confirm has nothing to stand on.
  assert.equal(open(), false)
})

test('the way back is asked of one motion: it outlives the reports and ends with that motion, the link or the offer', t => {
  const door = panel(t, { ...garage, state: 'opening' }, DOOR_OPS)
  const report = (state: string, position: number, also?: string) => door.change(state, position, key, also)
  const ask = () => {
    report('opening', 10, 'close_door')
    const { entry, controls } = door.tile()
    const action = controls.action(entry, 'close_door')
    assert.ok(action?.enabled)
    const { epoch } = read(door.session.state)
    const asked: Question = { item: entry, op: 'close_door', epoch, until: Infinity, invoke: action.invoke }
    return (now = epoch) => {
      const { entry, row } = door.tile()
      return stands(asked, entry, row?.buttons.find(button => button.op === 'close_door' && button.action?.enabled)?.op, now)
    }
  }
  const open = ask()
  for (let position = 11; position <= 28; position++) {
    report('opening', position, 'close_door')
    assert.equal(open(), true)
  }
  assert.equal(open(2), false, 'another link')
  // Close is still on offer, but now it is another question.
  for (const [state, position, also] of [['open', 100], ['open', 40, 'open_door']] as const) {
    const open = ask()
    report(state, position, also)
    assert.equal(door.tile().controls.action(door.tile().entry, 'close_door')?.enabled, true)
    assert.equal(open(), false, state + ' ' + position)
  }
  const turned = ask()
  report('closing', 27, 'open_door')
  assert.equal(turned(), false)
  // Half open at rest, a newer position takes the question back as any reading does.
  report('open', 40, 'open_door')
  const { entry, controls } = door.tile()
  const asked: Question = { item: entry, op: 'open_door', epoch: 1, until: 0, invoke: controls.action(entry, 'open_door')!.invoke }
  assert.equal(stands(asked, door.tile().entry, 'open_door', 1), true)
  report('open', 41, 'open_door')
  assert.equal(stands(asked, door.tile().entry, 'open_door', 1), false)
  // It starts to close by itself. Open is on offer again, but now it would send the door back.
  report('closing', 40, 'open_door')
  assert.equal(door.tile().controls.action(door.tile().entry, 'open_door')?.enabled, true)
  assert.equal(stands(asked, door.tile().entry, 'open_door', 1), false)
})

test('a Stop question ends once the door rests or its reading, link or permission goes', t => {
  const moving = { ...garage, state: 'closing' }
  for (const state of ['open', 'closed', 'unknown', 'unavailable', null]) {
    const door = panel(t, moving, DOOR_OPS)
    const { asked, open } = asking(door)
    door.change(state, 40)
    assert.equal(open(), false, String(state))
    assert.notEqual(door.tile().row?.next?.op, 'stop_door')
    asked.invoke()
    assert.deepEqual(door.commands(), [])
  }
  const model = { [key]: moving, [other]: moving }
  for (const grants of [DOOR_OPS.map(op => `${key}.${op}`), [`${key}.open_door`]]) {
    const door = panel(t, moving, DOOR_OPS)
    const { asked, open } = asking(door)
    door.net.last.push({ ...snapshot('r1', 'home', 2), model, grants })
    // The same door, still moving, even with the same permission: another snapshot is another link.
    assert.equal(read(door.session.state).epoch, 2)
    assert.equal(open(), false)
    asked.invoke()
    assert.deepEqual(door.commands(), [])
  }
  const door = panel(t, moving, DOOR_OPS)
  const { open } = asking(door)
  door.net.last.drop()
  assert.equal(open(), false)
})

test('Confirm says whether anything left, whatever happened since the question', t => {
  for (const [item, ops] of [[garage, DOOR_OPS], [lock, ['unlock', 'lock']]] as const) {
    const quiet = panel(t, item, [...ops])
    assert.equal(asking(quiet).confirm(), true)
    assert.equal(quiet.commands().length, 1)

    // The question is still on the sheet, but its handle is gone.
    const covered = panel(t, item, [...ops]), under = asking(covered)
    covered.layer()
    assert.equal(under.open(), true)
    assert.equal(under.confirm(), false)
    assert.deepEqual(covered.commands(), [])
    assert.equal(asking(covered).confirm(), true, 'the next try goes out')

    const again = panel(t, item, [...ops]), before = asking(again)
    again.net.last.push({ ...snapshot('r1', 'home', 2), model: { [key]: item }, grants: ops.map(op => `${key}.${op}`) })
    assert.equal(read(again.session.state).epoch, 2)
    assert.equal(before.confirm(), false, 'another link')
    assert.deepEqual(again.commands(), [])
  }
})

test('Stop and the way back still go out when the command that moved the door ends after the question', t => {
  for (const status of ['confirmed', 'error']) for (const op of ['stop_door', 'close_door'] as const) {
    const door = panel(t, garage, DOOR_OPS), { net, tile, change, commands } = door
    assert.equal(asking(door).confirm(), true)
    net.last.push({ type: 'result', requestId: 'r2', status: 'accepted' })
    change('opening', 40, key, 'close_door')
    const { entry, controls } = tile(), action = () => tile().controls.action(tile().entry, op)
    const asked: Question = { item: entry, op, epoch: 1, until: Infinity, invoke: controls.action(entry, op)!.invoke }
    net.last.push({ type: 'result', requestId: 'r2', status })
    assert.equal(tile().entry, entry, 'no newer reading')
    assert.equal(asked.invoke(), false, 'the first handle has ended')
    assert.equal(send(asked, tile().entry, 1, action()?.invoke), true)
    assert.deepEqual(commands().map(command => command.actionId), [key + '.open_door', `${key}.${op}`])
  }
})

test('Open, Close, Lock and Unlock stay strict: any newer reading takes the question back, and none becomes a Stop', t => {
  for (const [item, op, moving] of [
    [garage, 'open_door', 'opening'], [{ ...garage, state: 'open' }, 'close_door', 'closing'],
    [lock, 'unlock', 'unlocking'], [{ ...lock, state: 'unlocked' }, 'lock', 'locking'],
  ] as const) {
    for (const [state, position] of [[item.state, 1], [moving, 1]] as const) {
      const door = panel(t, item, item.kind === 'lock' ? ['lock', 'unlock'] : DOOR_OPS)
      const { asked, open } = asking(door)
      assert.equal(asked.op, op)
      assert.equal(open(), true)
      door.change(state, position)
      assert.equal(open(), false, `${op} on ${state}`)
      asked.invoke()
      assert.deepEqual(door.commands(), [])
    }
  }
})

test('a lock that jammed, says nothing or failed offers both keys; one that cannot be reached offers none', t => {
  const { net, tile, commands } = panel(t, lock, ['unlock', 'lock'])
  let seq = 0
  const read = (reading: Model) => {
    net.last.push({ type: 'diff', epoch: 1, seq: ++seq, changes: { [key]: { ...lock, ...reading } }, removed: [] })
    const { row, entry } = tile()
    return [row?.buttons.filter(button => button.action?.enabled).map(button => button.op).join(' '), row?.busy?.op, entry.state]
  }
  for (const [reading, keys, state] of [
    [{ state: 'locked' }, 'unlock', 'locked'],
    [{ state: 'unlocked' }, 'lock', 'unlocked'],
    [{ state: 'jammed' }, 'unlock lock', 'jammed'],
    [{ state: 'open' }, 'unlock lock', 'open'],
    [{ state: null, unknown: true }, 'unlock lock', 'unknown'],
    [{ state: 'locked', pending: 'error' }, 'unlock lock', 'locked'],
    [{ state: 'unlocked', pending: 'error' }, 'unlock lock', 'unlocked'],
    [{ state: null }, '', null],
    [{ state: 'locking' }, '', 'locking'],
    [{ state: 'Jammed' }, '', 'Jammed'],
  ] as const) {
    assert.deepEqual(read(reading), [keys, state === 'locking' ? 'lock' : undefined, state], JSON.stringify(reading))
  }
  // A request helper stuck at "locking" shows as under way. The same key still takes another try.
  assert.deepEqual(read({ state: 'unlocked', pending: 'locking' }), ['lock', 'lock', 'unlocked'])
  tile().row?.buttons.find(button => button.op === 'lock')?.action?.invoke()
  assert.deepEqual(commands().map(command => command.actionId), [key + '.lock'])
})

test('with both keys on offer a question is for the pressed one, and any newer reading takes it back', t => {
  for (const op of ['lock', 'unlock'] as const) {
    const { tile, change, commands, session } = panel(t, { ...lock, state: 'jammed' }, ['unlock', 'lock'])
    const { entry, row } = tile()
    const action = row?.buttons.find(button => button.op === op)?.action
    assert.ok(action?.enabled)
    const { epoch } = read(session.state)
    const asked: Question = { item: entry, op, epoch, until: 0, invoke: action.invoke }
    const open = () => {
      const now = tile()
      return stands(asked, now.entry, now.row?.buttons.find(button => button.op === op && button.action?.enabled)?.op, epoch)
    }
    assert.equal(open(), true)
    change('unknown')
    assert.equal(open(), false, 'still on offer, but not on this reading')
    asked.invoke()
    assert.deepEqual(commands(), [])
  }
})

test('a lock in a room says unknown apart from unavailable', () => {
  const state = (reading: Model) => readView('rooms/entrance', { [key]: { ...lock, group: 'doors', ...reading } }).entries[0].state
  assert.deepEqual([state({ state: null, unknown: true }), state({ state: null })], ['unknown', null])
})
