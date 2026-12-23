import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import type { Player } from '../src/core/music-sheet.ts'
import { volumeDrag } from '../src/core/music-volume.ts'
import { volumeTouch } from '../src/views/volume-touch.ts'

beforeEach(() => mock.timers.enable({ apis: ['Date'], now: 100_000 }))
afterEach(() => mock.timers.reset())
const settled = () => new Promise(resolve => setImmediate(resolve))

const player: Player = {
  id: '', home: 'home', label: 'Test speaker', state: 'playing', revision: '',
  percent: 25, muted: false, title: null, artist: null, actions: ['volume'],
}

/** The slider as the view wires it, 100 wide, so that a position is a percentage. */
function slider() {
  const loads: { done(): void; fail(): void }[] = []
  const sent: [number, number][] = []
  const at: { knob: number | null; says: string; epoch: number } = { knob: null, says: '', epoch: 7 }
  const touch = volumeTouch(() => new Promise((done, fail) => loads.push({
    done: () => done(volumeDrag(percent => {
      at.knob = percent
      at.says = percent === null ? '' : `Volume ${percent}%`
    })), fail: () => fail(new Error('lost')),
  })), () => at.epoch, percent => { at.knob = percent }, text => { at.says = text })
  const volume = { value: 25, enabled: true, pending: false, invoke: (percent: number) => void sent.push([percent, touch.since()]) }
  const track = { getBoundingClientRect: () => ({ left: 0, width: 100 }), setPointerCapture() {} } as unknown as globalThis.HTMLElement
  const event = (clientX: number, buttons = 1) =>
    ({ isTrusted: true, isPrimary: true, pointerId: 1, button: 0, buttons, clientX, currentTarget: track }) as unknown as globalThis.PointerEvent & { currentTarget: globalThis.HTMLElement }
  const move = (x: number, buttons = 1) => {
    touch.follow(event(x, buttons))
    touch.step(drag => drag.move(event(x, buttons)))
  }
  const down = (x: number) => {
    touch.step(drag => drag.down(event(x), player, volume, track), true)
    move(x)
  }
  const up = (x: number) => {
    touch.lift()
    touch.step(drag => drag.up(event(x, 0)))
    touch.step(drag => drag.cancel())
  }
  return { at, loads, sent, down, move, up, touch }
}

test('the knob follows the finger before the code is there, and the level is sent once', async () => {
  const { at, loads, sent, down, move, up } = slider()
  move(60, 0)
  assert.deepEqual([at.knob, loads.length], [null, 0], 'a pointer passing over it is no touch')
  down(80)
  assert.equal(at.knob, 80)
  move(65)
  assert.equal(at.knob, 65)
  mock.timers.tick(1000)
  up(65)
  assert.deepEqual([at.knob, sent, loads.length], [65, [], 1], 'it stays where the finger left it')
  loads[0].done()
  await settled()
  assert.deepEqual([sent, at.knob, at.says], [[[65, 100_000]], null, ''], 'with the time of the landing')
})

test('the finger can still be down when the code arrives', async () => {
  const { at, loads, sent, down, move, up } = slider()
  down(80)
  loads[0].done()
  await settled()
  assert.deepEqual([at.knob, at.says], [80, 'Volume 80%'])
  mock.timers.tick(8000)
  move(40)
  up(40)
  assert.deepEqual(sent, [[40, 108_000]], 'a long slide is as young as its lift')
})

test('of two slides that wait, the last one counts', async () => {
  const { at, loads, sent, down, up } = slider()
  down(80)
  up(80)
  mock.timers.tick(700)
  down(50)
  assert.equal(at.knob, 50)
  up(50)
  loads[0].done()
  await settled()
  assert.deepEqual([sent, at.knob, at.says], [[[50, 100_700]], null, ''])
})

test('a failed load gives the knob back and says so, and only a new touch tries again', async () => {
  const { at, loads, sent, down, move, up, touch } = slider()
  down(80)
  loads[0].fail()
  await settled()
  assert.deepEqual([at.knob, at.says], [null, 'Not sent · try again'])
  move(90)
  up(90)
  touch.step(drag => drag.sync(player, undefined))
  await settled()
  assert.deepEqual([at.knob, at.says, loads.length, sent], [null, 'Not sent · try again', 1, []])
  mock.timers.tick(1000)
  down(30)
  assert.deepEqual([at.knob, at.says, loads.length], [30, '', 2])
  loads[1].done()
  await settled()
  up(30)
  assert.deepEqual([sent.map(([percent]) => percent), at.says], [[30], ''])
})

test('a slide that waited too long, or into another session, is dropped as a whole', async () => {
  for (const late of [true, false]) {
    const { at, loads, sent, down, up } = slider()
    down(80)
    mock.timers.tick(4000)
    up(80)
    if (late) mock.timers.tick(1000)
    else at.epoch = 8
    loads[0].done()
    await settled()
    assert.deepEqual([sent, at.knob, at.says], [[], null, 'Not sent · try again'])
  }
})
