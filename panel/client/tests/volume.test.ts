import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import { TRANSPORT_VIEW_ID, createTransport } from './transport/playback.ts'

// Volume steps for the selected speaker (OP1225). Every model and ID here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const MODEL: Model = { kitchen: { state: 'paused', volume: 35 }, den: { state: 'playing', volume: 60 } }
const GRANTS: readonly string[] = ['kitchen.playback', 'den.playback', 'kitchen.volume', 'den.volume']

/** A real session on the room view over a mock socket, with the one control bound to it. */
function rig(model: Model = MODEL, capabilities: readonly string[] = GRANTS) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({
    connect: net.connect,
    initialViewId: TRANSPORT_VIEW_ID,
    newRequestId: () => `r${++next}`,
    random: () => 1,
  })
  const sync = (epoch: number, current: Model = model) => {
    net.last.open()
    const requestId = net.last.sent.at(-1)?.requestId
    net.last.push({ type: 'snapshot', requestId, viewId: TRANSPORT_VIEW_ID, epoch, seq: 0, available: true, model: current, schemaVersion: 1 })
  }
  session.start()
  sync(1)
  const transport = createTransport(session, capabilities)
  return {
    net,
    session,
    transport,
    sync,
    view: () => read(transport.view),
    /** Selected speaker, then its volume: status, reported text, note, and what a step up and down would ask for. */
    vol: () => {
      const { selected, volume } = read(transport.view)
      return volume && [selected, volume.status, volume.value, volume.note, volume.up, volume.down]
    },
    /** The playback control beside it: status, observed value and whether a press is taken. */
    play: () => {
      const { status, value, canPress } = read(transport.view)
      return [status, value, canPress]
    },
    commands: () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command'),
    diff: (seq: number, changes: Model, removed: string[] = []) => net.last.push({ type: 'diff', epoch: 1, seq, changes, removed }),
    result: (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status }),
  }
}

test('a step sends one level to the selected speaker, and only the model changes the level shown', () => {
  const { net, session, transport, view, vol, commands, diff, result } = rig()
  assert.deepEqual(vol(), ['kitchen', 'ready', '35%', '', 40, 30])
  assert.equal(view().volume?.level, 35)

  // Selection sends nothing, and each speaker shows its own reported level.
  const sent = structuredClone(net.last.sent)
  transport.select('den')
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
  assert.deepEqual(net.last.sent, sent)

  assert.equal(transport.step(1), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'den.volume', args: { from: 60, level: 65 } }])
  // Pending at once and both steps off. The level shown is still the reported one, with no optimistic overlay.
  assert.deepEqual(vol(), ['den', 'pending', '60%', 'Raising', null, null])
  assert.equal(view().volume?.level, 60)
  assert.deepEqual(read(session.state).display, read(session.state).model)
  // Neither direction is taken while pending.
  assert.equal(transport.step(1), false)
  assert.equal(transport.step(-1), false)
  assert.equal(commands().length, 1)

  // Neither the acknowledgement nor the confirmation is read as the new level: only the model is.
  result('r3', 'accepted')
  assert.deepEqual(vol(), ['den', 'pending', '60%', 'Raising', null, null])
  result('r3', 'confirmed')
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
  diff(1, { den: { state: 'playing', volume: 65 } })
  assert.deepEqual(vol(), ['den', 'ready', '65%', '', 70, 60])

  // A step down asks for five less than the level reported now.
  assert.equal(transport.step(-1), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'den.volume', args: { from: 65, level: 60 } })
  assert.deepEqual(vol(), ['den', 'pending', '65%', 'Lowering', null, null])
  result('r4', 'confirmed')

  // A direction that is not a step is not taken, and after destroy nothing is.
  assert.equal(transport.step(0 as 1), false)
  assert.equal(transport.step(5 as 1), false)
  transport.destroy()
  assert.equal(transport.step(1), false)
  assert.equal(commands().length, 2)
})

test('a step is kept within 0 to 100 and never asks for the level already reported', () => {
  const { transport, vol, commands, diff, result } = rig({ kitchen: { state: 'playing', volume: 98 }, den: { state: 'idle', volume: 3 } })
  assert.deepEqual(vol(), ['kitchen', 'ready', '98%', '', 100, 93])
  assert.equal(transport.step(1), true)
  assert.deepEqual(commands()[0].args, { from: 98, level: 100 })
  result('r3', 'confirmed')
  diff(1, { kitchen: { state: 'playing', volume: 100 } })
  // At the top a step up is off and sends nothing. A step down still works.
  assert.deepEqual(vol(), ['kitchen', 'ready', '100%', '', null, 95])
  assert.equal(transport.step(1), false)
  assert.equal(commands().length, 1)

  transport.select('den')
  assert.deepEqual(vol(), ['den', 'ready', '3%', '', 8, 0])
  assert.equal(transport.step(-1), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'den.volume', args: { from: 3, level: 0 } })
  result('r4', 'confirmed')
  diff(2, { den: { state: 'idle', volume: 0 } })
  // At the bottom a step down is off and sends nothing. Zero is a real level, and a step up leaves it.
  assert.deepEqual(vol(), ['den', 'ready', '0%', '', 5, null])
  assert.equal(transport.step(-1), false)
  assert.equal(commands().length, 2)
  assert.equal(transport.step(1), true)
  assert.deepEqual(commands()[2].args, { from: 0, level: 5 })
  for (const frame of commands()) assert.deepEqual(Object.keys(frame.args as Model), ['from', 'level'])
})

test('a missing or invalid volume is never read as zero and takes no step, while playback goes on', () => {
  const invalid: unknown[] = [undefined, null, '35', 35.5, -1, 101, true, [35], { level: 35 }, Number.NaN, Number.POSITIVE_INFINITY]
  for (const volume of invalid) {
    const entry = volume === undefined ? { state: 'paused' } : { state: 'paused', volume }
    const { transport, view, vol, play, commands, diff } = rig({ kitchen: entry, den: { state: 'playing', volume: 60 } })
    assert.deepEqual(vol(), ['kitchen', 'missing', '--', '', null, null], String(volume))
    assert.equal(view().volume?.level, null)
    assert.equal(transport.step(1), false)
    assert.equal(transport.step(-1), false)
    assert.equal(commands().length, 0)
    // Playback of the same speaker is as it was without a volume.
    assert.deepEqual(play(), ['ready', 'Paused', true])
    // The other speaker is untouched, and a valid report brings the control back.
    transport.select('den')
    assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
    transport.select('kitchen')
    diff(1, { kitchen: { state: 'paused', volume: 20 } })
    assert.deepEqual(vol(), ['kitchen', 'ready', '20%', '', 25, 15])
    // A report that drops the volume takes it away again.
    diff(2, { kitchen: { state: 'paused' } })
    assert.deepEqual(vol(), ['kitchen', 'missing', '--', '', null, null])
    assert.equal(transport.step(1), false)
    assert.equal(commands().length, 0)
  }
})

test('an invalid or buffering playback state, an outage, a refusal and a stale link each turn the steps off', () => {
  const { net, transport, vol, commands, diff } = rig({ kitchen: { state: 'stopped', volume: 35 }, den: { state: 'buffering', volume: 60 } })
  const refused = () => {
    assert.equal(transport.step(1), false)
    assert.equal(transport.step(-1), false)
    assert.equal(commands().length, 0)
  }
  assert.deepEqual(vol(), ['kitchen', 'missing', '--', '', null, null])
  refused()
  transport.select('den')
  assert.deepEqual(vol(), ['den', 'buffering', '60%', '', null, null])
  refused()
  diff(1, { den: { state: 'playing', volume: 60 } })
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
  diff(2, {}, ['den'])
  assert.deepEqual(vol(), ['den', 'missing', '--', '', null, null])
  refused()
  diff(3, { den: { state: 'playing', volume: 60 } })

  // Upstream down.
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.deepEqual(vol(), ['den', 'missing', '--', '', null, null])
  refused()

  // A lost link: the last level is shown as last known, and no step is taken until a fresh snapshot.
  const lost = rig()
  lost.net.last.drop()
  assert.deepEqual(lost.vol(), ['kitchen', 'stale', '35%', 'Last known', null, null])
  assert.equal(lost.transport.step(1), false)
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  lost.sync(1)
  assert.deepEqual(lost.vol(), ['kitchen', 'ready', '35%', '', 40, 30])

  // A view that is not the room, and a display the gateway refuses.
  const away = rig()
  away.session.setView('home')
  assert.deepEqual(away.vol(), ['kitchen', 'missing', '--', '', null, null])
  assert.equal(away.transport.step(1), false)
  const shut = rig()
  shut.net.last.handlers.onClose(4403)
  assert.deepEqual(shut.vol(), ['kitchen', 'denied', '--', 'Not enabled here', null, null])
  assert.equal(shut.transport.step(1), false)
  assert.equal(lost.commands().length + away.commands().length + shut.commands().length, 0)
})

test('volume and playback are granted apart, each by an exact entry for the exact speaker', () => {
  // Volume only: playback is denied and unsent, volume works.
  const only = rig(MODEL, ['kitchen.volume'])
  assert.deepEqual(only.play(), ['denied', 'Paused', false])
  assert.equal(only.transport.press(), false)
  assert.deepEqual(only.vol(), ['kitchen', 'ready', '35%', '', 40, 30])
  assert.equal(only.transport.step(1), true)
  assert.deepEqual(only.commands().map((frame) => [frame.actionId, frame.args]), [['kitchen.volume', { from: 35, level: 40 }]])
  // The other speaker has no volume grant: it shows its level, takes no step, and the kitchen's command does not move to it.
  only.transport.select('den')
  assert.deepEqual(only.vol(), ['den', 'denied', '60%', 'Not enabled here', null, null])
  assert.equal(only.transport.step(1), false)
  assert.equal(only.transport.step(-1), false)
  assert.equal(only.commands().length, 1)

  // Playback only, or entries that merely resemble a volume grant: no volume control at all, playback as before.
  for (const capabilities of [
    ['kitchen.playback', 'den.playback'],
    ['kitchen.playback', 'kitchen.*', 'volume', '*.volume', 'kitchen.volume.set', ' kitchen.volume', 'Kitchen.volume', 'attic.volume'],
    [],
  ]) {
    const { transport, view, vol, play, commands } = rig(MODEL, capabilities)
    assert.equal(vol(), null)
    assert.equal(view().volume, null)
    assert.equal(transport.step(1), false)
    assert.equal(transport.step(-1), false)
    transport.select('den')
    assert.equal(vol(), null)
    assert.equal(transport.step(1), false)
    assert.equal(commands().length, 0)
    transport.select('kitchen')
    assert.deepEqual(play(), capabilities.length ? ['ready', 'Paused', true] : ['denied', 'Paused', false])
    assert.equal(transport.press(), capabilities.length > 0)
    assert.deepEqual(commands().map((frame) => frame.actionId), capabilities.length ? ['kitchen.playback'] : [])
  }
})

test('a rejection, an error and a timeout each end as a volume fault, show the reported level and retry nothing', () => {
  for (const [ending, note] of [['rejected', 'Not accepted'], ['error', 'Failed'], ['timeout', 'No confirmation']] as const) {
    const { net, transport, view, vol, play, commands, result } = rig()
    transport.step(1)
    result('r3', 'accepted')
    if (ending === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
    else result('r3', ending)
    assert.deepEqual(vol(), ['kitchen', 'fault', '35%', note, 40, 30], ending)
    assert.equal(view().volume?.reason, ending)
    // The fault is the volume's: playback of the same speaker shows none.
    assert.deepEqual(play(), ['ready', 'Paused', true], ending)
    net.last.push({ type: 'heartbeat', id: 'h1', available: true })
    mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
    assert.equal(view().volume?.status, 'fault', 'the fault outlives the session feedback')
    assert.equal(commands().length, 1, ending)

    // A late result for the ended command changes nothing. The next step starts clean from the reported level.
    result('r3', 'confirmed')
    assert.equal(view().volume?.status, 'fault', ending)
    assert.equal(transport.step(-1), true)
    assert.deepEqual(vol(), ['kitchen', 'pending', '35%', 'Lowering', null, null], ending)
    assert.equal(view().volume?.reason, null)
    assert.deepEqual(commands()[1].args, { from: 35, level: 30 })
  }
})

test('a volume command in flight stays with its speaker and its action when the selection changes', () => {
  const { transport, vol, play, commands, result } = rig()
  assert.equal(transport.step(1), true)
  assert.deepEqual(vol(), ['kitchen', 'pending', '35%', 'Raising', null, null])
  // Volume in flight does not hold playback of the same speaker, and a press is its own command.
  assert.deepEqual(play(), ['ready', 'Paused', true])
  assert.equal(transport.press(), true)
  assert.deepEqual(commands().map((frame) => [frame.actionId, frame.args]), [
    ['kitchen.volume', { from: 35, level: 40 }],
    ['kitchen.playback', { playing: true }],
  ])

  // The den shows its own level and takes its own step. Choosing it sent nothing and moved nothing.
  transport.select('den')
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
  assert.equal(commands().length, 2)
  assert.equal(transport.step(-1), true)
  assert.deepEqual(commands()[2], { type: 'command', requestId: 'r5', epoch: 1, actionId: 'den.volume', args: { from: 60, level: 55 } })

  // The kitchen's volume rejection and playback error land while the den is selected: neither shows on the den.
  result('r3', 'rejected')
  result('r4', 'error')
  assert.deepEqual(vol(), ['den', 'pending', '60%', 'Lowering', null, null])
  assert.deepEqual(play(), ['ready', 'Playing', true])
  result('r5', 'confirmed')
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])

  // Back on the kitchen each fault is on the action it belongs to, and nothing was sent again.
  transport.select('kitchen')
  assert.deepEqual(vol(), ['kitchen', 'fault', '35%', 'Not accepted', 40, 30])
  assert.deepEqual(play(), ['fault', 'Paused', true])
  assert.equal(read(transport.view).note, 'Failed')
  assert.equal(commands().length, 3)

  // A playback fault alone leaves the volume ready, and a timeout that lands off-screen stays with the kitchen.
  assert.equal(transport.step(1), true)
  transport.select('den')
  mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
  transport.select('kitchen')
  assert.deepEqual(vol(), ['kitchen', 'fault', '35%', 'No confirmation', 40, 30])
  assert.equal(commands().length, 4)
})

test('a lost link ends a volume command in flight as a fault on its speaker and replays nothing', () => {
  const { net, transport, sync, vol, commands } = rig()
  transport.step(1)
  transport.select('den')
  net.last.drop()
  assert.deepEqual(vol(), ['den', 'stale', '60%', 'Last known', null, null])
  assert.equal(transport.step(1), false)
  transport.select('kitchen')
  assert.deepEqual(vol(), ['kitchen', 'stale', '35%', 'Last known', null, null])

  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  sync(1)
  assert.deepEqual(vol(), ['kitchen', 'fault', '35%', 'Connection lost', 40, 30])
  transport.select('den')
  assert.deepEqual(vol(), ['den', 'ready', '60%', '', 65, 55])
  assert.deepEqual(commands().map((frame) => frame.actionId), ['kitchen.volume'])
})

test('a gesture that names what it saw is taken only while that speaker and level are still shown', () => {
  const { transport, vol, commands, diff } = rig()
  const seen = { speaker: 'kitchen', level: 35 } as const
  // The selection moved under the gesture: nothing goes to the den.
  transport.select('den')
  assert.equal(transport.step(1, seen), false)
  // The level moved under the gesture: the step is not recomputed from the new level.
  transport.select('kitchen')
  diff(1, { kitchen: { state: 'paused', volume: 50 } })
  assert.equal(transport.step(1, seen), false)
  assert.equal(commands().length, 0)
  // A gesture that still matches is taken once.
  assert.equal(transport.step(1, { speaker: 'kitchen', level: 50 }), true)
  assert.deepEqual(commands().map((frame) => [frame.actionId, frame.args]), [['kitchen.volume', { from: 50, level: 55 }]])
  assert.deepEqual(vol(), ['kitchen', 'pending', '50%', 'Raising', null, null])
})

test('volume requires the same two-field reading as the relay', () => {
  const { transport, commands, vol } = rig({ kitchen: { state: 'playing', volume: 40, muted: false } })
  assert.equal(transport.step(1), false)
  assert.equal(commands().length, 0)
  assert.equal(vol()?.[1], 'missing')
})
