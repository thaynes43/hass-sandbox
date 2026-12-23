import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { bindRoom } from '../src/core/device-controls.ts'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import type { FeedbackReason, SessionState } from '../src/core/session.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { describe, readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { devicePress } from '../src/views/device-press.ts'
import { MockNet, read } from './helpers.ts'

const room = 'rooms/kitchen-dining'
const lightKey = 'item_' + 'a'.repeat(24)
const fanKey = 'item_' + 'b'.repeat(24)
const grants = [lightKey + '.set', lightKey + '.level', fanKey + '.set', fanKey + '.level']
const lamp = { label: 'Pendant', group: 'lights', kind: 'light', state: 'on', attributes: { brightness: 128 } }
const fan = { label: 'Ceiling fan', group: 'fans', kind: 'fan', state: 'on', attributes: { percentage: 40 } }

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

function live(model: Model, patch: Partial<SessionState> = {}): SessionState {
  return {
    phase: 'live', requestedViewId: room, viewId: room, epoch: 7, seq: 0,
    model, display: model, available: true, stale: false, denied: false,
    controlsEnabled: true, pendingActions: [], feedback: null,
    stats: { reconnects: 0, lastReconnectMs: null, resyncs: 0, dropped: 0 },
    ...patch,
  }
}

function setup(model: Model = { [lightKey]: lamp, [fanKey]: fan }) {
  const calls: { id: string; args: Model }[] = []
  const binding = bindRoom(room, (id, args) => { calls.push({ id, args }); return 'command' })
  const cache: EntryCache = new WeakMap()
  const update = (state = live(model), allowed: readonly string[] = grants) => {
    const entries = readView(state.viewId, state.model, cache).entries
    return { controls: binding.update(state, entries, allowed), entries }
  }
  return { binding, calls, update, cache }
}

function get(entries: readonly Entry[], key = lightKey): Entry {
  const entry = entries.find(item => item.key === key)
  assert.ok(entry)
  return entry
}

test('room controls send explicit power intents and bounded light/fan percentages', () => {
  const { update, calls } = setup()
  const { controls, entries } = update()
  const light = get(entries)
  const blower = get(entries, fanKey)
  assert.equal(controls.level(light)?.value, 50)
  assert.equal(controls.level(blower)?.value, 40)
  controls.power(light)?.invoke()
  controls.power(blower)?.invoke()
  controls.level(light)?.invoke(1)
  controls.level(blower)?.invoke(100)
  assert.deepEqual(calls, [
    { id: lightKey + '.set', args: { on: false } },
    { id: fanKey + '.set', args: { on: false } },
    { id: lightKey + '.level', args: { percent: 1 } },
    { id: fanKey + '.level', args: { percent: 100 } },
  ])
})

test('off is authoritative zero and power sends on without inventing a level', () => {
  const { update, calls } = setup({ [lightKey]: { ...lamp, state: 'off', attributes: {} } })
  const { controls, entries } = update()
  const entry = get(entries)
  assert.equal(controls.level(entry)?.value, 0)
  controls.power(entry)?.invoke()
  controls.level(entry)?.invoke(1)
  assert.deepEqual(calls.map(call => call.args), [{ on: true }, { percent: 1 }])
})

test('unknown readings disable power and never supply a guessed level', () => {
  for (const state of [null, 'unknown', 'unavailable', 'starting']) {
    const { update, calls } = setup({ [lightKey]: { ...lamp, state } })
    const { controls, entries } = update()
    const entry = get(entries)
    assert.equal(controls.power(entry)?.enabled, false)
    assert.equal(controls.level(entry), undefined)
    controls.power(entry)?.invoke()
    assert.deepEqual(calls, [])
  }
})

test('missing, nonnumeric, fractional and out-of-range level attributes are not controls', () => {
  for (const [key, source, attribute, max] of [
    [lightKey, lamp, 'brightness', 255], [fanKey, fan, 'percentage', 100],
  ] as const) {
    for (const value of [undefined, null, '50', true, 0, -1, 1.5, max + 1, NaN, Infinity]) {
      const { update } = setup({ [key]: { ...source, attributes: { [attribute]: value } } })
      const { controls, entries } = update()
      assert.equal(controls.level(get(entries, key)), undefined, `${attribute}: ${String(value)}`)
      assert.equal(controls.power(get(entries, key))?.enabled, true)
    }
    for (const value of [1, max]) {
      const { update } = setup({ [key]: { ...source, attributes: { [attribute]: value } } })
      const { controls, entries } = update()
      assert.equal(controls.level(get(entries, key))?.value, value === max ? 100 : 1)
    }
  }
})

test('level invocation rejects zero, fractions, out-of-range values and unchanged values', () => {
  const { update, calls } = setup()
  const { controls, entries } = update()
  const level = controls.level(get(entries))
  assert.ok(level)
  for (const value of [-1, 0, 1.5, 101, NaN, Infinity, level.value]) level.invoke(value)
  assert.deepEqual(calls, [])
})

test('grants are exact and independent for power and level', () => {
  const { update, calls } = setup()
  for (const allowed of [[], [lightKey], [lightKey + '.*'], [fanKey + '.set']]) {
    const { controls, entries } = update(undefined, allowed)
    assert.equal(controls.power(get(entries)), undefined)
    assert.equal(controls.level(get(entries)), undefined)
  }
  const power = update(undefined, [lightKey + '.set'])
  assert.ok(power.controls.power(get(power.entries)))
  assert.equal(power.controls.level(get(power.entries)), undefined)
  const level = update(undefined, [lightKey + '.level'])
  assert.equal(level.controls.power(get(level.entries)), undefined)
  assert.ok(level.controls.level(get(level.entries)))
  assert.deepEqual(calls, [])
})

test('foreign rooms, nonlive states and absent authoritative models revoke held handles', () => {
  const model = { [lightKey]: lamp }
  const patches: Partial<SessionState>[] = [
    { viewId: 'rooms/shed' }, { requestedViewId: 'rooms/shed' },
    { phase: 'syncing' }, { phase: 'offline' }, { controlsEnabled: false },
    { stale: true }, { available: false }, { denied: true }, { epoch: null }, { model: null },
  ]
  for (const patch of patches) {
    const { binding, update, calls } = setup(model)
    const original = update()
    const entry = get(original.entries)
    const held = original.controls.power(entry)
    assert.ok(held)
    const blocked = binding.update(live(model, patch), original.entries, grants)
    assert.equal(blocked.power(entry), undefined)
    assert.equal(blocked.level(entry), undefined)
    held.invoke()
    assert.deepEqual(calls, [], JSON.stringify(patch))
  }
})

test('only known room bindings and opaque supported device entries can expose actions', () => {
  const model = { [lightKey]: lamp }
  const entry = get(readView(room, model).entries)
  for (const viewId of ['home', 'diagnostics', 'rooms/made-up']) {
    const binding = bindRoom(viewId, () => { assert.fail('must not send'); return null })
    const controls = binding.update(live(model, { viewId, requestedViewId: viewId }), [entry], grants)
    assert.equal(controls.power(entry), undefined)
  }
  for (const bad of [
    { ...entry, key: 'lamp' }, { ...entry, kind: 'switch' }, { ...entry, group: 'switches' },
    { ...entry, key: 'item_' + 'c'.repeat(24) },
  ]) {
    const { binding } = setup(model)
    const allowed = [bad.key + '.set', bad.key + '.level']
    const controls = binding.update(live(model), [bad], allowed)
    assert.equal(controls.power(bad), undefined)
    assert.equal(controls.level(bad), undefined)
  }
})

test('a pending operation disables both operations while retaining only its own pending marker', () => {
  const model = { [lightKey]: lamp }
  for (const operation of ['set', 'level']) {
    const { update, calls } = setup(model)
    const { controls, entries } = update(live(model, {
      pendingActions: [lightKey + '.' + operation],
      feedback: { id: 1, actionId: lightKey + '.set', reason: 'rejected' },
    }))
    const entry = get(entries)
    const power = controls.power(entry)
    const level = controls.level(entry)
    assert.ok(power)
    assert.ok(level)
    assert.equal(power.enabled, false)
    assert.equal(level.enabled, false)
    assert.equal(power.pending, operation === 'set')
    assert.equal(level.pending, operation === 'level')
    assert.equal(power.note, '')
    power.invoke()
    level.invoke(75)
    assert.deepEqual(calls, [])
  }
})

test('feedback belongs only to its exact action and never changes the authoritative reading', () => {
  const model = { [lightKey]: lamp }
  const messages: Record<FeedbackReason, string> = {
    interrupted: 'Interrupted by Stop',
    rejected: 'Change refused', timeout: 'No confirmation', error: 'Not confirmed',
    disconnected: 'Connection lost', unavailable: 'No confirmation',
  }
  for (const reason of Object.keys(messages) as FeedbackReason[]) {
    const { update } = setup(model)
    const { controls, entries } = update(live(model, { feedback: { id: 1, actionId: lightKey + '.level', reason } }))
    const entry = get(entries)
    assert.equal(controls.power(entry)?.note, '')
    assert.equal(controls.level(entry)?.note, messages[reason])
    assert.equal(controls.level(entry)?.value, 50)
    assert.equal(entry.state, 'on')
  }
})

test('unrelated authoritative updates preserve a held handle through readView EntryCache', () => {
  const model = { [lightKey]: lamp, [fanKey]: fan }
  const { update, calls } = setup(model)
  const original = update()
  const entry = get(original.entries)
  const held = original.controls.level(entry)
  assert.ok(held)
  const next = update(live({ ...model, [fanKey]: { ...fan, state: 'off' } }, { seq: 1 }))
  assert.equal(get(next.entries), entry)
  held.invoke(75)
  assert.deepEqual(calls, [{ id: lightKey + '.level', args: { percent: 75 } }])
})

test('a changed reading followed by the original reading never revives the old held handle', () => {
  const model = { [lightKey]: lamp }
  const { update, calls } = setup(model)
  const original = update()
  const entry = get(original.entries)
  const heldPower = original.controls.power(entry)
  const heldLevel = original.controls.level(entry)
  assert.ok(heldPower)
  assert.ok(heldLevel)
  update(live({ [lightKey]: { ...lamp, attributes: { brightness: 255 } } }, { seq: 1 }))
  const returned = update(live(model, { seq: 2 }))
  assert.equal(get(returned.entries), entry)
  heldPower.invoke()
  heldLevel.invoke(75)
  assert.deepEqual(calls, [])
  returned.controls.level(entry)?.invoke(75)
  assert.equal(calls.length, 1)
})

test('new epochs, removed grants, pending transitions and unmount clear held handles permanently', () => {
  const model = { [lightKey]: lamp }
  for (const transition of ['epoch', 'grant', 'pending', 'clear']) {
    const { binding, update, calls } = setup(model)
    const original = update()
    const held = original.controls.power(get(original.entries))
    assert.ok(held)
    if (transition === 'epoch') update(live(model, { epoch: 8 }))
    if (transition === 'grant') update(live(model), [])
    if (transition === 'pending') update(live(model, { pendingActions: [lightKey + '.level'] }))
    if (transition === 'clear') binding.clear()
    update(live(model))
    held.invoke()
    assert.deepEqual(calls, [], transition)
  }
})

test('a real session preserves readings while pending and surfaces rejection without replay', () => {
  const net = new MockNet()
  let request = 0
  const session = new PanelSession({ connect: net.connect, initialViewId: room, newRequestId: () => `r${++request}` })
  const binding = bindRoom(room, (id, args) => session.command(id, args))
  const cache: EntryCache = new WeakMap()
  let current = binding.update(read(session.state), [], grants)
  let entries: readonly Entry[] = []
  const unsubscribe = session.state.subscribe(state => {
    entries = readView(state.viewId, state.model, cache).entries
    current = binding.update(state, entries, grants)
  })
  try {
    session.start()
    net.last.open()
    net.last.push({ type: 'snapshot', requestId: 'r2', viewId: room, epoch: 7, seq: 0,
      available: true, schemaVersion: 1, model: { [lightKey]: lamp } })
    const entry = get(entries)
    const held = current.power(entry)
    assert.ok(held)
    held.invoke()
    assert.equal(current.power(entry)?.pending, true)
    assert.equal(current.level(entry)?.enabled, false)
    assert.equal(current.level(entry)?.value, 50)
    held.invoke()
    const commands = () => net.last.sent.filter(frame => frame.type === 'command')
    assert.equal(commands().length, 1)
    assert.deepEqual(commands()[0], { type: 'command', requestId: 'r3', epoch: 7,
      actionId: lightKey + '.set', args: { on: false } })
    net.last.push({ type: 'result', requestId: 'r3', status: 'rejected' })
    assert.equal(current.power(entry)?.pending, false)
    assert.equal(current.power(entry)?.note, 'Change refused')
    assert.equal(current.level(entry)?.value, 50)
    net.last.push({ type: 'heartbeat', id: 'down', available: false })
    held.invoke()
    assert.equal(current.power(entry), undefined)
    net.last.push({ type: 'heartbeat', id: 'up', available: true })
    assert.equal(current.power(entry), undefined)
    assert.equal(commands().length, 1)
  } finally {
    unsubscribe()
    binding.clear()
    session.stop()
  }
})

test('a dim light reports the same positive percentage on every surface and control', () => {
  for (const [brightness, expected] of [[1, 1], [2, 1], [3, 1], [4, 2], [127, 50], [255, 100]]) {
    const { update } = setup({ [lightKey]: { ...lamp, attributes: { brightness } } })
    const { entries, controls } = update()
    const entry = get(entries)
    assert.equal(controls.level(entry)?.value, expected)
    assert.equal(describe(entry, Date.now()).detail, `${expected}%`)
    assert.deepEqual(attributeRows(entry, Date.now()), [['Brightness', `${expected}%`]])
  }
})

function device(kind: string, group: string, state: string | null, attributes: Model, ops: string[], viewId = room) {
  const model = { [lightKey]: { label: 'Device', group, kind, state, attributes } }
  const entry = get(readView(viewId, model).entries)
  const calls: { id: string; args: Model }[] = []
  const binding = bindRoom(viewId, (id, args) => { calls.push({ id, args }); return 'sent' }, true)
  const actions = ops.map(op => lightKey + '.' + op)
  const controls = binding.update(live(model, { viewId, requestedViewId: viewId }), [entry], actions)
  return { binding, controls, calls, entry, buttons: controls.adjustments(entry) }
}

test('LAN fan levels use the reported step and require an exact observed speed', () => {
  for (const percentage_step of [16.6667, 100 / 6]) {
    const { controls, entry, calls } = device('fan', 'fans', 'on', { percentage: 50, percentage_step }, ['level'])
    const level = controls.level(entry)
    assert.ok(level)
    assert.deepEqual(level.steps, [16, 33, 50, 66, 83, 100])
    for (const value of [0, 17, 50, 55, 67, 99, 66]) level.invoke(value)
    assert.deepEqual(calls, [{ id: entry.key + '.level', args: { percent: 66 } }])
  }
  for (const [percentage, percentage_step] of [[50, undefined], [50, 0], [50, 19], [50, '16.6667'], [51, 100 / 6]]) {
    const { controls, entry } = device('fan', 'fans', 'on', { percentage, percentage_step }, ['level', 'set'])
    assert.equal(controls.level(entry), undefined)
    assert.equal(controls.power(entry)?.enabled, true)
  }
})

test('thermostat steps are half-degrees, only on a supported live single target', () => {
  const { buttons, calls } = device('climate', 'climate', 'heat', { temperature: 60 }, ['temperature'], 'home')
  assert.deepEqual(buttons.map(button => button.enabled), [false, true])
  for (const button of buttons) button.invoke()
  assert.deepEqual(calls, [{ id: lightKey + '.temperature', args: { step: 1 } }])
  assert.deepEqual(buttons.map(button => button.label), ['−0.5°', '+0.5°'])
  for (const [mode, temperature] of [['off', 70], ['heat_cool', 72], ['heat', '70'], ['heat', 59.9], ['heat', 80.1], ['heat', NaN], ['cool', Infinity], ['heat', true], ['heat', null]] as const) {
    assert.deepEqual(device('climate', 'climate', mode, { temperature }, ['temperature']).buttons, [])
  }
  assert.deepEqual(device('climate', 'climate', 'heat', { current_temperature: 69.2, target_temp_low: 68, target_temp_high: 72 }, ['temperature']).buttons, [])
  assert.deepEqual(device('climate', 'climate', 'cool', { temperature: 70 }, []).buttons, [])
})

test('off-grid thermostat targets offer only adjacent supported positions with exact target labels', () => {
  for (const viewId of ['home', 'rooms/primary']) {
    for (const mode of ['heat', 'cool']) {
      for (const [temperature, lower, higher] of [[60.01, 0, 1], [69.2, 18, 19], [70.25, 20, 21], [79.99, 39, 40]]) {
        const { buttons, calls, binding } = device('climate', 'climate', mode, { temperature }, ['temperature'], viewId)
        assert.deepEqual(buttons.map(button => button.enabled), [true, true])
        assert.deepEqual(buttons.map(button => button.label), [`${60 + lower / 2}°`, `${60 + higher / 2}°`])
        assert.equal(calls.length, 0)
        for (const button of buttons) button.invoke()
        assert.deepEqual(calls.map(call => call.args), [{ step: lower }, { step: higher }])
        binding.clear()
        for (const button of buttons) button.invoke()
        assert.equal(calls.length, 2)
      }
    }
  }
})

test('media actions stay independent and use bounded, reported volume', () => {
  const player = device('media_player', 'music', 'playing', { volume_level: 0.98 }, ['play', 'pause', 'volume'], 'home')
  assert.deepEqual(player.buttons.map(item => item.enabled), [false, true, true, true])
  for (const button of player.buttons) button.invoke()
  assert.deepEqual(player.calls.map(row => row.args), [{}, { percent: 93 }, { percent: 100 }])
  const paused = device('media_player', 'media', 'paused', { volume_level: 0.25 }, ['play'])
  assert.deepEqual(paused.buttons.map(item => item.label), ['Play'])
  assert.equal(paused.buttons[0].enabled, true)
  const unknown = device('media_player', 'media', 'unknown', { volume_level: 0.5 }, ['volume', 'play'])
  assert.equal(unknown.buttons.length, 1)
  assert.equal(unknown.buttons[0].enabled, false)
})

test('a speaker volume slider sends one whole percent and refuses everything else', () => {
  const key = 'item_' + 'c'.repeat(24)
  const allowed = [key + '.volume']
  const speaker = (state: string | null, volume_level: unknown) =>
    ({ [key]: { label: 'Speaker', group: 'media', kind: 'media_player', state, attributes: { volume_level } } })
  const { update, calls } = setup(speaker('paused', 0.254))
  const { controls, entries } = update(live(speaker('paused', 0.254)), allowed)
  const volume = controls.volume(get(entries, key))
  assert.equal(volume?.value, 25)
  assert.equal(volume?.enabled, true)
  for (const percent of [25, -1, 101, 30.5, NaN, Infinity]) volume?.invoke(percent)
  assert.deepEqual(calls, [])
  volume?.invoke(0)
  volume?.invoke(100)
  assert.deepEqual(calls, [0, 100].map(percent => ({ id: key + '.volume', args: { percent } })))
  // Another speaker's or another control's grant gives no slider.
  for (const grants of [[], [key + '.play'], [lightKey + '.volume']]) {
    const next = update(live(speaker('paused', 0.25)), grants)
    assert.equal(next.controls.volume(get(next.entries, key)), undefined)
  }
  for (const [state, level] of [['off', 0.2], ['unknown', 0.2], [null, 0.2], ['playing', 1.2], ['playing', -0.1], ['playing', '0.2'], ['playing', undefined]] as const) {
    const next = update(live(speaker(state, level)), allowed)
    assert.equal(next.controls.volume(get(next.entries, key)), undefined, `${state} ${level}`)
  }
})

test('shades, scenes and switches each require their own grant and reading', () => {
  const ops = ['shade_open', 'shade_close', 'shade_stop']
  const moving = device('cover', 'covers', 'opening', {}, ops)
  assert.deepEqual(moving.buttons.map(item => item.enabled), [false, true, true])
  for (const button of moving.buttons) button.invoke()
  assert.deepEqual(moving.calls.map(item => item.id), [lightKey + '.shade_stop', lightKey + '.shade_close'])
  for (const state of ['open', 'closed', 'opening', 'closing', 'unknown', 'unavailable', null]) {
    const stop = device('cover', 'covers', state, {}, ops).buttons[1]
    assert.deepEqual([stop.label, stop.enabled], ['Stop', !!state && state.length < 8 && state !== 'unknown'], String(state))
  }
  for (const device_class of ['garage', 'gate', 'door']) {
    assert.deepEqual(device('cover', 'covers', 'open', { device_class }, ops).buttons, [])
  }
  const scene = device('scene', 'scenes', 'unknown', {}, ['activate'])
  scene.buttons[0].invoke()
  assert.deepEqual(scene.calls, [{ id: lightKey + '.activate', args: {} }])
  assert.equal(device('scene', 'scenes', null, {}, ['activate']).buttons[0].enabled, false)
  const relay = device('switch', 'switches', 'off', {}, ['set', 'level'])
  relay.controls.power(relay.entry)?.invoke()
  assert.deepEqual(relay.calls, [{ id: lightKey + '.set', args: { on: true } }])
  assert.equal(relay.controls.level(relay.entry), undefined)
})

test('entry actions match the view and door class, and a cleared confirmation can never fire', () => {
  const invalid = device('lock', 'doors', 'locked', {}, ['unlock'])
  assert.equal(invalid.controls.action(invalid.entry, 'unlock'), undefined)
  const lock = device('lock', 'doors', 'locked', {}, ['unlock'], 'rooms/entrance')
  const armed = lock.controls.action(lock.entry, 'unlock')
  assert.ok(armed?.enabled)
  lock.binding.clear()
  armed.invoke()
  assert.deepEqual(lock.calls, [])
  const door = device('cover', 'garage', 'closed', { device_class: 'garage' }, ['open_door', 'close_door'], 'home')
  assert.equal(door.controls.action(door.entry, 'close_door')?.enabled, false)
  door.controls.action(door.entry, 'open_door')?.invoke()
  assert.deepEqual(door.calls, [{ id: lightKey + '.open_door', args: {} }])
  const gate = device('cover', 'garage', 'closed', { device_class: 'gate' }, ['open_door'], 'home')
  assert.equal(gate.controls.action(gate.entry, 'open_door')?.enabled, false)
})

test('a shade reporting open may open further only at a known partial position', () => {
  for (const current_position of [undefined, null, true, '44', -1, 0, 100, 101, NaN, Infinity, 0.5, 44, 99.5]) {
    const { buttons, calls } = device('cover', 'covers', 'open', { current_position }, ['shade_open', 'shade_close', 'shade_stop'])
    const partial = typeof current_position === 'number' && current_position > 0 && current_position < 100
    assert.deepEqual(buttons.map(button => button.enabled), [partial, true, true])
    buttons[0].invoke()
    assert.deepEqual(calls, partial ? [{ id: lightKey + '.shade_open', args: {} }] : [])
  }
  const garage = device('cover', 'covers', 'open', { device_class: 'garage', current_position: 40 }, ['shade_open'])
  assert.deepEqual(garage.buttons, [])
})

test('a native button click uses its original handle once and a moved, cancelled or synthetic press sends nothing', () => {
  const { press, move, cancel, invoke } = devicePress()
  const target = new EventTarget()
  const pointer = {
    isTrusted: true, currentTarget: target, isPrimary: true, pointerId: 1, button: 0, clientX: 0, clientY: 0, detail: 1,
  } as PointerEvent
  const hits: string[] = []
  const current = () => hits.push('new')
  press(pointer, () => hits.push('original'))
  invoke(pointer, current)
  invoke(pointer, current)
  press(pointer, current)
  move({ ...pointer, clientY: 12 })
  invoke(pointer, current)
  press(pointer, current)
  cancel(pointer)
  invoke(pointer, current)
  invoke({ ...pointer, isTrusted: false, detail: 0 }, current)
  assert.deepEqual(hits, ['original'])
})

test('a finger that landed on a disabled button sends nothing, even if it lifts once the button is enabled', () => {
  const { press, invoke } = devicePress()
  const target = Object.assign(new EventTarget(), { disabled: true })
  const pointer = {
    isTrusted: true, currentTarget: target, isPrimary: true, pointerId: 1, button: 0, clientX: 0, clientY: 0, detail: 1,
  } as unknown as PointerEvent
  let sent = 0
  const send = () => { sent += 1 }
  press(pointer, send)
  target.disabled = false
  invoke(pointer, send)
  assert.equal(sent, 0)
  press(pointer, send)
  invoke(pointer, send)
  assert.equal(sent, 1, 'the next press counts')
})

test('Home playback offers the one action that fits the reported state, and only when granted', () => {
  const media = (state: string | null, ops: string[]) => device('media_player', 'music', state, {}, ops, 'home')
  for (const [state, operation] of [['playing', 'pause'], ['paused', 'play'], ['idle', 'play']]) {
    const player = media(state, ['play', 'pause'])
    const playback = player.controls.playback(player.entry)
    assert.equal(playback?.operation, operation)
    assert.equal(playback?.enabled, true)
    playback?.invoke()
    assert.deepEqual(player.calls, [{ id: lightKey + '.' + operation, args: {} }])
  }
  for (const state of ['off', 'standby', 'buffering', 'unknown', 'unavailable', '', null]) {
    const player = media(state, ['play', 'pause'])
    assert.equal(player.controls.playback(player.entry), undefined, String(state))
  }
  // No grant, or only another one: no button at all.
  for (const player of [media('playing', []), media('playing', ['play', 'volume'])]) {
    assert.equal(player.controls.playback(player.entry), undefined)
  }
  const light = device('light', 'lights', 'on', {}, ['set'])
  assert.equal(light.controls.playback(light.entry), undefined)
})

test('Home playback retains the submitted action across player updates and reports its own failure', () => {
  for (const [op, from, to, reverse, verb] of [
    ['pause', 'playing', 'paused', 'play', 'Pause'],
    ['play', 'idle', 'playing', 'pause', 'Play'],
  ] as const) {
    for (const both of [true, false]) {
      const ops = both ? [op, reverse] : [op]
      const { binding, controls, entry, calls } = device('media_player', 'music', from, {}, ops, 'home')
      const id = entry.key + '.' + op
      const allowed = ops.map(name => entry.key + '.' + name)
      const update = (state: string, patch: Partial<SessionState>, grants = allowed) => {
        const model = { [entry.key]: { ...entry, state } }
        const player = get(readView('home', model).entries)
        const session = live(model, { viewId: 'home', requestedViewId: 'home', ...patch })
        return binding.update(session, [player], grants).playback(player)
      }
      controls.playback(entry)?.invoke()
      for (const state of ['buffering', to]) {
        const pending = update(state, { pendingActions: [id] })
        assert.equal(pending?.operation, op)
        assert.equal(pending?.pending, true)
        assert.equal(pending?.enabled, false)
        pending?.invoke()
      }
      const feedback = { id: 1, actionId: id, reason: both ? 'error' : 'timeout' } as const
      const failed = update(to, { feedback })
      assert.equal(failed?.note, verb + (both ? ' · Not confirmed' : ' · No confirmation'))
      assert.equal(failed?.operation, both ? reverse : op)
      assert.equal(failed?.enabled, both)
      if (!both) failed?.invoke()
      assert.deepEqual(calls, [{ id, args: {} }])
      assert.equal(update(to, { feedback }, []), undefined)
      assert.equal(update(to, {})?.operation, both ? reverse : undefined)
    }
  }
})

test('a press on a shade survives the reports of its movement, and nothing else does', () => {
  const garage = { label: 'Door', group: 'covers', kind: 'cover', state: 'opening', attributes: { device_class: 'garage', current_position: 40 } }
  const shade = { ...garage, label: 'Shade', attributes: { current_position: 40 } }
  const moved = (row: typeof shade | typeof garage, state = 'opening') => ({ [lightKey]: { ...row, state, attributes: { ...row.attributes, current_position: 52 } } })
  const ops = ['shade_open', 'shade_stop', 'shade_close', 'position']
  const press = (row: typeof shade | typeof garage, op: string, next: Model, patch: Partial<SessionState> = {}, allowed = [`${lightKey}.${op}`]) => {
    const { update, calls } = setup({ [lightKey]: row })
    const { controls, entries } = update(live({ [lightKey]: row }), [`${lightKey}.${op}`])
    const held = controls.handle(get(entries), op, true)
    assert.ok(held?.enabled, op)
    update(live(next, patch), allowed)
    held.submit({})
    return calls.length
  }
  for (const op of ops) {
    assert.equal(press(shade, op, moved(shade)), 1, op)
    assert.equal(press(shade, op, moved(shade, 'open')), 1, op + ' as it comes to rest')
    // Gone, no longer allowed, another session or another command under way: still never.
    assert.equal(press(shade, op, {}), 0, op)
    assert.equal(press(shade, op, moved(shade), {}, []), 0, op)
    assert.equal(press(shade, op, moved(shade), { stale: true }), 0, op)
    assert.equal(press(shade, op, moved(shade), { epoch: 8 }), 0, op)
    assert.equal(press(shade, op, moved(shade), { pendingActions: [`${lightKey}.${op}`] }), 0, op)
    // A motion that began meanwhile takes back every other press, but not the Stop that ends it.
    assert.equal(press(shade, op, moved(shade), { pendingActions: [`${lightKey}.shade_open`] }), op === 'shade_stop' ? 1 : 0, op)
  }
  // A tilt depends on how the shade stands, so a new reading takes it back.
  assert.equal(press(shade, 'tilt', moved(shade)), 0)
  // `supportsAction` gives the door commands to Home only, so ask there.
  const door = { ...garage, group: 'garage' }
  const calls: string[] = []
  const binding = bindRoom('home', id => { calls.push(id); return 'command' })
  const cache: EntryCache = new WeakMap()
  const at = (model: Model) => {
    const state = live(model, { viewId: 'home', requestedViewId: 'home' })
    const { entries } = readView('home', model, cache)
    return { entry: get(entries), controls: binding.update(state, entries, [`${lightKey}.stop_door`]) }
  }
  const first = at({ [lightKey]: door })
  const stop = first.controls.handle(first.entry, 'stop_door', true)
  assert.ok(stop?.enabled)
  at(moved(door))
  stop.submit({})
  assert.deepEqual(calls, [])
})

test('a press on a TV survives what it reports meanwhile, where the press means the same', () => {
  const tv = { label: 'TV', group: 'media', kind: 'media_player', state: 'on', attributes: { volume_level: .28 }, details: { off: true, steps: true } }
  const next = { [lightKey]: { ...tv, state: 'playing', attributes: { volume_level: .29 } } }
  for (const [op, sent] of [['off', 1], ['louder', 1], ['quieter', 1], ['toggle', 0], ['mute', 0], ['next', 0]] as const) {
    const { update, calls } = setup({ [lightKey]: tv })
    const { controls, entries } = update(live({ [lightKey]: tv }), [`${lightKey}.${op}`])
    const held = controls.handle(get(entries), op, true)
    assert.ok(held?.enabled, op)
    update(live(next), [`${lightKey}.${op}`])
    held.submit({})
    assert.equal(calls.length, sent, op)
  }
})

test('a shade offers its Stop, and only its Stop, while a move is pending', () => {
  const key = 'item_' + 'c'.repeat(24)
  const model = { [key]: { label: 'Shade', group: 'covers', kind: 'cover', state: 'open', attributes: { current_position: 40 } } }
  const ops = ['shade_open', 'shade_close', 'shade_stop', 'position', 'tilt'].map(op => `${key}.${op}`)
  for (const move of ['shade_open', 'shade_close', 'position', 'tilt']) {
    const { update, calls } = setup(model)
    const enabled = (pending: string[]) => {
      const { controls, entries } = update(live(model, { pendingActions: pending.map(op => `${key}.${op}`) }), ops)
      const entry = get(entries, key)
      controls.handle(entry, 'position', true)?.submit({ percent: 10 })
      controls.action(entry, 'shade_stop')?.invoke()
      return ['shade_open', 'shade_close'].map(op => controls.action(entry, op as 'shade_open')?.enabled)
        .concat(controls.handle(entry, 'position', true)?.enabled, controls.action(entry, 'shade_stop')?.enabled)
    }
    assert.deepEqual(enabled([move]), [false, false, false, true], move)
    assert.deepEqual(calls, [{ id: `${key}.shade_stop`, args: {} }])
    assert.deepEqual(enabled([move, 'shade_stop']), [false, false, false, false], move)
    assert.equal(calls.length, 1)
  }
})
