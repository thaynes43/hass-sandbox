import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Player } from '../src/core/music-sheet.ts'
import { volumeDrag } from '../src/core/music-volume.ts'

const player: Player = {
  id: 'one', home: 'home', label: 'Test speaker', state: 'playing', revision: 'first',
  percent: 25, muted: false, title: null, artist: null, actions: ['volume'],
}

function slider() {
  const calls: number[] = []
  const shown: (number | null)[] = []
  const drag = volumeDrag(percent => shown.push(percent))
  const volume = { enabled: true, pending: false, value: 25, invoke: (value: number) => calls.push(value) }
  const track = Object.assign(new EventTarget(), {
    getBoundingClientRect: () => ({ left: 100, width: 200 }), setPointerCapture() {},
  })
  const at = (clientX: number, patch = {}) => ({
    isTrusted: true, currentTarget: track, isPrimary: true, pointerId: 1, button: 0, clientX, ...patch,
  }) as unknown as PointerEvent
  const key = (name: string, patch = {}) => ({ isTrusted: true, key: name, repeat: false, preventDefault() {}, ...patch }) as KeyboardEvent
  return { calls, shown, drag, volume, track, at, key }
}

test('a tap or drag previews locally and sends one whole percentage on release', () => {
  const { calls, shown, drag, volume, at } = slider()
  drag.down(at(160), player, volume)
  drag.move(at(200))
  drag.sync(player, volume)
  drag.move(at(900))
  drag.move(at(0))
  drag.move(at(174))
  drag.move(at(300, { pointerId: 2 }))
  drag.up(at(300, { pointerId: 2 }))
  assert.deepEqual(shown, [30, 50, 100, 0, 37])
  assert.deepEqual(calls, [])
  drag.up(at(174))
  drag.up(at(174))
  assert.deepEqual(calls, [37])
  assert.equal(shown.at(-1), null)
  drag.down(at(200), player, volume)
  drag.up(at(150))
  assert.equal(calls.length, 1)
})

test('another speaker, a lost grant or a pending state cancels a held drag, a new track does not', () => {
  const { calls, shown, drag, volume, at, key } = slider()
  for (const end of [
    () => drag.cancel(),
    () => drag.keydown(key('Escape'), player, volume),
    () => drag.sync({ ...player, id: 'two' }, volume),
    () => drag.sync(player, { ...volume, pending: true }),
    () => drag.sync(player, { ...volume, enabled: false }),
    () => drag.sync(undefined, undefined),
  ]) {
    drag.down(at(200), player, volume)
    end()
    drag.up(at(200))
    assert.deepEqual(calls, [])
    assert.equal(shown.at(-1), null)
  }
  drag.down(at(200), player, volume)
  drag.sync({ ...player, revision: 'second', title: 'Next track' }, volume)
  drag.up(at(200))
  assert.deepEqual(calls, [50])
})

test('synthetic events, secondary presses, invalid geometry and failed capture cannot set volume', () => {
  const { calls, shown, drag, volume, at, track } = slider()
  drag.down(at(200), player, { ...volume, pending: true })
  drag.down(at(200), player, undefined)
  drag.down(at(200, { isTrusted: false }), player, volume)
  drag.down(at(200, { isPrimary: false }), player, volume)
  drag.down(at(200, { button: 2 }), player, volume)
  drag.up(at(200))
  assert.deepEqual([shown, calls], [[], []])
  drag.down(at(200), player, volume)
  drag.move(at(150, { isTrusted: false }))
  drag.up(at(150, { isTrusted: false }))
  assert.deepEqual(shown, [50])
  track.getBoundingClientRect = () => ({ left: 100, width: 0 })
  drag.up(at(200))
  track.getBoundingClientRect = () => ({ left: 100, width: 200 })
  track.setPointerCapture = () => { throw new Error('lost pointer') }
  drag.down(at(200), player, volume)
  drag.up(at(200))
  assert.deepEqual(calls, [])
})

test('held keys move precisely, Escape cancels, and Home and End reach both endpoints', () => {
  const { calls, shown, drag, volume, key } = slider()
  drag.keydown(key('ArrowRight'), player, volume)
  drag.keydown(key('ArrowRight', { repeat: true }), player, volume)
  drag.keydown(key('PageUp'), player, volume)
  assert.deepEqual([shown, calls], [[26, 27, 37], []])
  drag.keyup(key('Shift'))
  assert.equal(calls.length, 0)
  drag.keyup(key('PageUp'))
  drag.keyup(key('ArrowRight'))
  drag.keydown(key('ArrowLeft', { repeat: true }), player, volume)
  drag.keydown(key('Tab'), player, volume)
  drag.keyup(key('ArrowLeft'))
  drag.keydown(key('PageDown'), player, volume)
  drag.keydown(key('Escape'), player, volume)
  drag.keyup(key('PageDown'))
  for (const name of ['Home', 'End']) {
    drag.keydown(key(name), player, volume)
    drag.keyup(key(name))
  }
  assert.deepEqual(calls, [37, 0, 100])
})

test('a slide that began before its code was there is done in order, with the pointer it already holds', () => {
  const { calls, shown, drag, volume, at, track } = slider()
  track.setPointerCapture = () => { throw new Error('the finger has left') }
  const steps = [at(160), at(200), at(200)].map(event => Object.assign(event, { currentTarget: null }))
  // Home knew the speaker by its own key only. Then the gateway's first reading names it.
  const resting = { ...player, id: '' }
  drag.down(steps[0], resting, volume, track as unknown as Parameters<typeof drag.down>[3])
  drag.sync(player, volume)
  drag.move(steps[1])
  drag.up(steps[2])
  drag.cancel()
  assert.deepEqual([shown, calls], [[30, 50, 50, null], [50]])
  drag.down(at(160), resting, volume, track as unknown as Parameters<typeof drag.down>[3])
  drag.sync({ ...player, home: 'other' }, volume)
  drag.up(at(200))
  assert.deepEqual(calls, [50], 'another speaker still ends it')
})
