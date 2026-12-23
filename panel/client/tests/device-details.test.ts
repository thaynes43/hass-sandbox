import assert from 'node:assert/strict'
import { test } from 'node:test'
import { bindRoom } from '../src/core/device-controls.ts'
import { tilting } from '../src/core/tilting.ts'
import { deviceDetails, FAVORITES, kelvin } from '../src/core/device-details.ts'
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
  [more.warmth, more.hue, more.vivid, more.position, more.tilt, more.next, more.previous, more.mute, more.favorite(FAVORITES[0])].filter(Boolean).length
const LIGHT = { warmth: { min: 2202, max: 6535, value: 2700 }, color: { hue: 219, saturation: 50 } }

test('a control needs both what the device reports and its own grant', () => {
  assert.equal(controls(open('light', 'on', LIGHT, [])), 0)
  assert.equal(controls(open('light', 'on', LIGHT, ['set', 'level'])), 0)
  assert.equal(controls(open('light', 'on', undefined, ['warmth', 'color'])), 0)
  assert.equal(controls(open('cover', 'open', { position: 40, tilt: 10 }, ['shade_open', 'position'])), 1)
  assert.equal(controls(open('media_player', 'playing', { next: true, muted: false }, ['next', 'previous', 'mute'])), 2)
  // A grant for another kind of device never adds a control, and Home has none.
  assert.equal(controls(open('cover', 'open', LIGHT, ['warmth', 'color'])), 0)
  assert.equal(controls(open('light', 'on', { position: 40 }, ['position'])), 0)
  assert.equal(controls(open('media_player', 'playing', { next: true, muted: false }, ['next', 'mute'], 'home')), 0)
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

test('a color keeps its strength, a white light starts vivid, and favorites are fixed', () => {
  const { more, calls } = open('light', 'on', LIGHT, ['color'])
  assert.deepEqual([more.hue?.value, more.vivid?.value], [44, 3])
  more.hue?.invoke(10)
  more.vivid?.invoke(1)
  more.favorite(FAVORITES[3])?.invoke()
  assert.deepEqual(calls, [['color', { hue: 10, saturation: 60 }], ['color', { hue: 44, saturation: 20 }], ['color', { hue: 2, saturation: 60 }]])
  const white = open('light', 'on', { color: {} }, ['color'])
  assert.equal(white.more.vivid, undefined)
  white.more.hue?.invoke(5)
  assert.deepEqual(white.calls, [['color', { hue: 5, saturation: 100 }]])
  for (const { hue, saturation } of FAVORITES) assert.ok(hue >= 0 && hue < 72 && saturation % 20 === 0)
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
  const speaker = open('media_player', 'playing', { next: true, previous: true, muted: true }, ['next', 'previous', 'mute'])
  for (const press of [speaker.more.next, speaker.more.previous, speaker.more.mute]) press?.invoke()
  assert.deepEqual(speaker.calls, [['next', {}], ['previous', {}], ['mute', { on: false }]])
  // An idle speaker has no track to skip, but can still be muted.
  const idle = open('media_player', 'idle', { next: true, muted: false }, ['next', 'mute'])
  assert.deepEqual([idle.more.next?.enabled, idle.more.mute?.enabled], [false, true])
  for (const state of [null, 'unavailable']) {
    const gone = open('cover', state, { position: 40 }, ['position'])
    gone.more.position?.invoke(75)
    assert.deepEqual([gone.more.position?.enabled, gone.calls], [false, []])
  }
})

test('a TV offers Off, steps and one key for play or pause only as it reports them', () => {
  const ops = ['play', 'pause', 'volume', 'mute', 'off', 'louder', 'quieter', 'toggle']
  const tv = (state: string | null, details: Model, volume_level?: number) =>
    open('media_player', state, details, ops, room, volume_level === undefined ? {} : { volume_level })
  const bar = { off: true, steps: true, toggle: true }
  for (const state of ['on', 'playing', 'paused', 'idle', 'buffering']) {
    const { more, calls, controls, entry } = tv(state, bar, .28)
    assert.equal(controls.volume(entry), undefined, 'HA refuses a level, so there is none to slide')
    const steps = controls.adjustments(entry).filter(button => button.id.startsWith('volume'))
    assert.deepEqual(steps.map(({ id, enabled }) => [id, enabled]), [['volume-down', true], ['volume-up', true]], state)
    for (const press of [...steps, more.off, more.toggle]) press?.invoke()
    assert.deepEqual(calls, ['quieter', 'louder', 'off', ...state === 'on' ? ['toggle'] : []].map(op => [op, {}]), state)
  }
  const ends = (level?: number) => { const { controls, entry } = tv('on', bar, level); return ['quieter', 'louder'].map(op => controls.action(entry, op as 'louder')?.enabled) }
  assert.deepEqual([ends(0), ends(1), ends()], [[false, true], [true, false], [true, true]])
  // Its own speakers take a level, also from an HDMI input. While it buffers the keys wait where they are.
  const own = tv('on', { off: true }, .3)
  own.controls.volume(own.entry)?.invoke(40)
  own.controls.adjustments(own.entry).find(button => button.id === 'volume-up')?.invoke()
  assert.deepEqual(own.calls, [['volume', { percent: 40 }], ['volume', { percent: 35 }]])
  const waits = tv('buffering', { off: true }, .3)
  assert.deepEqual([waits.controls.volume(waits.entry)?.value, waits.controls.volume(waits.entry)?.enabled], [30, false])
  assert.deepEqual(waits.controls.adjustments(waits.entry).filter(button => button.id.startsWith('volume')).map(button => button.enabled), [false, false])
  // A speaker reports none of it, and a TV that is off is not switched off again.
  const speaker = tv('playing', { next: true, muted: false }, .3)
  assert.deepEqual([speaker.more.off, speaker.more.toggle], [undefined, undefined])
  for (const state of ['off', 'standby', null]) assert.ok(!tv(state, bar).more.off?.enabled)
})

test('a shade offers Tilt Open and Tilt Close only as it reports them, until its slats are there', () => {
  const ops = ['shade_open', 'shade_stop', 'shade_close', 'tilt_open', 'tilt_close']
  let count = 0
  const shade = (state: string, details: Model) => {
    const opened = open('cover', state, details, ops)
    // Each its own shade: one that has had the keys keeps their place.
    const entry = { ...opened.entry, key: `shade_${count++}` }
    return { ...opened, keys: ['tilt_open', 'tilt_close'].map(op => opened.controls.action(opened.entry, op as 'tilt_open')), had: tilting(entry), entry }
  }
  const able = (state: string, details: Model) => shade(state, details).keys.map(key => key?.enabled)
  assert.deepEqual(able('closed', { position: 0, tilt: 0, tilting: true }), [true, false])
  assert.deepEqual(able('closed', { position: 0, tilt: 98, tilting: true }), [false, true])
  assert.deepEqual(able('closed', { position: 0, tilt: 50, tilting: true }), [true, true])
  assert.deepEqual(able('open', { position: 100, tilt: 0, tilting: true }), [true, false], 'up, it comes down to tilt')
  assert.deepEqual(able('opening', { position: 60, tilt: 98, tilting: true }), [true, true], 'on its way that is an old reading')
  assert.deepEqual(able('closed', { position: 0, tilt: 50 }), [false, false])
  assert.equal(shade('closed', { position: 0, tilt: 50 }).had, false)
  const { keys, calls, entry, had } = shade('closed', { position: 0, tilt: 50, tilting: true })
  for (const key of keys) key?.invoke()
  assert.deepEqual([calls, had], [[['tilt_open', {}], ['tilt_close', {}]], true])
  assert.equal(tilting({ ...entry, state: null, raw: { state: null } } as typeof entry), true, 'it keeps their place while it does not answer')
})
