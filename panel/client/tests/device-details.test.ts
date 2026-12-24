import assert from 'node:assert/strict'
import { test } from 'node:test'
import { bindRoom } from '../src/core/device-controls.ts'
import { deviceDetails, FAVORITES, kelvin, shadeOf, WHEEL } from '../src/core/device-details.ts'
import type { Model } from '../src/core/protocol.ts'
import type { SessionState } from '../src/core/session.ts'
import { readView } from '../src/core/view-model.ts'

const key = 'item_' + 'a'.repeat(24)
const room = 'rooms/kitchen-dining'
const GROUP = { light: 'lights', cover: 'covers', media_player: 'media' } as const

function open(kind: keyof typeof GROUP, state: string | null, details: unknown, ops: string[], viewId = room, attributes: Model = {}) {
  const model: Model = { [key]: { label: 'Fixture', group: viewId === 'home' ? 'music' : GROUP[kind], kind, state, attributes, details } }
  const entry = readView(viewId, model).entries[0]
  const calls: [string, Model][] = []
  const binding = bindRoom(viewId, (id, args) => { calls.push([id.slice(key.length + 1), args]); return 'sent' }, true)
  const session = {
    phase: 'live', requestedViewId: viewId, viewId, epoch: 3, seq: 0, model, display: model, available: true, stale: false, denied: false,
    controlsEnabled: true, pendingActions: [], feedback: null,
  } as unknown as SessionState
  const controls = binding.update(session, [entry], ops.map(op => `${key}.${op}`))
  return { more: deviceDetails(controls, entry), calls, controls, entry }
}

const controls = ({ more }: ReturnType<typeof open>) =>
  [more.warmth, more.color, more.position, more.tilt, more.favorite(FAVORITES[0])].filter(Boolean).length
const LIGHT = { warmth: { min: 2202, max: 6535, value: 2700 }, color: { hue: 219, saturation: 50 } }

test('a control needs both what the device reports and its own grant', () => {
  assert.equal(controls(open('light', 'on', LIGHT, [])), 0)
  assert.equal(controls(open('light', 'on', LIGHT, ['set', 'level'])), 0)
  assert.equal(controls(open('light', 'on', undefined, ['warmth', 'color'])), 0)
  assert.equal(controls(open('cover', 'open', { position: 40, tilt: 10 }, ['shade_open', 'position'])), 1)
  // A grant for another kind of device never adds a control, and Home has none.
  assert.equal(controls(open('cover', 'open', LIGHT, ['warmth', 'color'])), 0)
  assert.equal(controls(open('light', 'on', { position: 40 }, ['position'])), 0)
  assert.equal(controls(open('light', 'on', LIGHT, ['warmth', 'color'], 'home')), 0)
})

test('warmth stays inside the range the light reports and sends the step, never a temperature', () => {
  const { more, calls } = open('light', 'on', LIGHT, ['warmth'])
  assert.deepEqual([more.warmth?.min, more.warmth?.max, more.warmth?.value], [5, 90, 14])
  assert.deepEqual([kelvin(5), kelvin(90), kelvin(14)], [2250, 6500, 2700])
  more.warmth?.invoke(14)
  more.warmth?.invoke(30)
  assert.deepEqual(calls, [['warmth', { step: 30 }]])
  assert.equal(open('light', 'off', { warmth: { min: 2202, max: 6535 } }, ['warmth']).more.warmth?.value, -1)
  for (const warmth of [{}, { min: 6500, max: 2200 }, { min: '2200', max: 6500 }, { min: 2200 }, { min: 0, max: 9000 }, null, 3]) {
    assert.equal(open('light', 'on', { warmth }, ['warmth']).more.warmth, undefined)
  }
})

test('a place on the wheel is a color and how strong it is, and favorites are fixed', () => {
  const { more, calls } = open('light', 'on', LIGHT, ['color'])
  assert.deepEqual(shadeOf(more.color!.value), { hue: 44, saturation: 50 })
  more.color?.invoke(more.color.value)
  for (const [hue, saturation] of [[10, 60], [44, 0], [0, 100], [71, 100]]) {
    assert.deepEqual(shadeOf(hue * WHEEL + saturation), { hue, saturation })
    more.color?.invoke(hue * WHEEL + saturation)
  }
  more.favorite(FAVORITES[3])?.invoke()
  assert.deepEqual(calls, [[10, 60], [44, 0], [0, 100], [71, 100], [2, 60]].map(([hue, saturation]) => ['color', { hue, saturation }]))
  const white = open('light', 'on', { color: {} }, ['color'])
  assert.equal(white.more.color?.value, -1, 'a light that shows no color is nowhere on the wheel')
  white.more.color?.invoke(5 * WHEEL + 100)
  assert.deepEqual(white.calls, [['color', { hue: 5, saturation: 100 }]])
  for (const { hue, saturation } of FAVORITES) assert.ok(hue >= 0 && hue < 72 && saturation % 20 === 0)
})

test('a light that does not answer keeps its color and warmth controls in place, and none can be used', () => {
  const details = { warmth: { min: 2000, max: 6500, value: 2700 }, color: { hue: 120, saturation: 60 } }
  const before = open('light', 'on', details, ['warmth', 'color']).more
  const gone = open('light', 'unavailable', {}, ['warmth', 'color'])
  assert.deepEqual([gone.more.warmth?.value, gone.more.color?.value], [before.warmth?.value, before.color?.value])
  assert.deepEqual([gone.more.warmth?.enabled, gone.more.color?.enabled, gone.more.tint], [false, false, null])
  gone.more.color?.invoke(5 * WHEEL + 100)
  gone.more.favorite(FAVORITES[1])?.invoke()
  assert.deepEqual(gone.calls, [])
  // It answers again, without colors: they are gone.
  const plain = open('light', 'on', {}, ['warmth', 'color'])
  assert.deepEqual([plain.more.warmth, plain.more.color], [undefined, undefined])
})

test('a light that is only switched offers no brightness, also while it does not answer', () => {
  const lamp = open('light', 'off', { plain: true }, ['set', 'level'])
  assert.deepEqual([lamp.controls.level(lamp.entry), !!lamp.controls.power(lamp.entry), lamp.more.plain], [undefined, true, true])
  assert.equal(open('light', 'unavailable', {}, ['set', 'level']).more.plain, true)
  const dims = open('light', 'off', {}, ['set', 'level'])
  assert.deepEqual([dims.controls.level(dims.entry)?.value, dims.more.plain], [0, undefined])
})

test('shades and speakers send whole bounded values, and nothing while unavailable', () => {
  const shade = open('cover', 'open', { position: 40, tilt: 100 }, ['position', 'tilt'])
  shade.more.position?.invoke(75)
  shade.more.tilt?.invoke(0)
  assert.deepEqual(shade.calls, [['position', { percent: 75 }], ['tilt', { percent: 0 }]])
  // The place a shade already has is no change, unless it is only passing it. A tilt has no such way.
  for (const [state, sent] of [['open', 0], ['closed', 0], ['opening', 1], ['closing', 1]] as const) {
    const { more, calls } = open('cover', state, { position: 40, tilt: 100 }, ['position', 'tilt'])
    more.position?.invoke(40)
    more.tilt?.invoke(100)
    assert.deepEqual(calls, [['position', { percent: 40 }]].slice(0, sent), state)
    assert.deepEqual([more.position?.passing, more.tilt?.passing], [!!sent, false], state)
  }
  // The rule for a tilt, the same as the gateway's: cloth down, or a tilt above 0 while it stands still.
  for (const [state, position, tilt, ready] of [
    ['closed', 0, 0, true], ['closed', 0, 98, true], ['closing', 0, 0, true], ['open', 50, 100, true], ['open', undefined, 30, true],
    ['open', 40, 0, false], ['open', 100, 0, false], ['open', undefined, 0, false], ['opening', 100, 98, false], ['closing', 20, 98, false],
  ] as const) {
    const name = `${state} ${position}/${tilt}`
    const { more, calls } = open('cover', state, { position, tilt }, ['position', 'tilt'])
    assert.deepEqual([more.tilt?.enabled, more.tilts, more.tilt?.value], [ready, ready, tilt], name)
    more.tilt?.invoke(60)
    assert.deepEqual(calls, ready ? [['tilt', { percent: 60 }]] : [], name)
    if (position !== undefined) assert.equal(more.position?.enabled, true, name + ' keeps its position')
  }
  for (const position of [-1, 101, 4.5, '40', null, true]) assert.equal(open('cover', 'open', { position }, ['position']).more.position, undefined)
  for (const state of [null, 'unavailable']) {
    const gone = open('cover', state, { position: 40 }, ['position'])
    gone.more.position?.invoke(75)
    assert.deepEqual([gone.more.position?.enabled, gone.calls], [false, []])
  }
})

test('a TV on a sound bar has no level to slide or step here, and one with its own speakers has', () => {
  const tv = (state: string, details: Model) => open('media_player', state, details, ['play', 'pause', 'volume'], room, { volume_level: .3 })
  const level = ({ controls, entry }: ReturnType<typeof open>) => controls.adjustments(entry).filter(button => button.id.startsWith('volume'))
  for (const state of ['on', 'playing', 'paused', 'idle', 'buffering']) {
    const bar = tv(state, { steps: true })
    assert.deepEqual([bar.controls.volume(bar.entry), level(bar)], [undefined, []], 'its keys come from the gateway')
  }
  const own = tv('on', {})
  own.controls.volume(own.entry)?.invoke(40)
  level(own).find(button => button.id === 'volume-up')?.invoke()
  assert.deepEqual(own.calls, [['volume', { percent: 40 }], ['volume', { percent: 35 }]])
  // While it buffers the keys wait where they are.
  const waits = tv('buffering', {})
  assert.deepEqual([waits.controls.volume(waits.entry)?.value, waits.controls.volume(waits.entry)?.enabled], [30, false])
  assert.deepEqual(level(waits).map(button => button.enabled), [false, false])
})
