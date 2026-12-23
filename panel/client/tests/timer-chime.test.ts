import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { CHIME_KEY, MAX_RING_MS, createChime, ringing } from '../src/core/timer-chime.ts'
import type { ViewData } from '../src/core/view-model.ts'
import { read } from './helpers.ts'

// The kitchen timer chime (OP1418), over a stand-in for Web Audio.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const settle = async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve() }
const param = () => ({ value: 0, setValueAtTime() {}, exponentialRampToValueAtTime() {} })

/** `allow` is the browser's answer to playing sound. Nine tones make one bell. */
class Audio extends EventTarget {
  static allow = true
  static tones = 0
  static made = 0
  state = 'suspended'
  currentTime = 0
  destination = {}
  constructor() { super(); Audio.made += 1 }
  async resume() { if (Audio.allow) this.turn('running') }
  async suspend() { this.turn('suspended') }
  turn(state: string) { this.state = state; this.dispatchEvent(new Event('statechange')) }
  createGain() { return { gain: param(), connect() {} } }
  createOscillator() { return { type: '', frequency: param(), connect() {}, start() { Audio.tones += 1 }, stop() {} } }
}

function rig({ kept = null as string | null, allow = true, none = false } = {}) {
  Object.assign(Audio, { allow, tones: 0, made: 0 })
  const store = new Map<string, string>(kept === null ? [] : [[CHIME_KEY, kept]])
  const touches = new EventTarget()
  const chime = createChime({
    audio: () => none ? null : new Audio() as unknown as AudioContext,
    storage: { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => void store.set(key, value), removeItem: (key) => void store.delete(key) },
    touches,
  })
  return { chime, store, touch: () => touches.dispatchEvent(new Event('pointerup')), status: () => read(chime.status), bells: () => Audio.tones / 9 }
}

test('it is off until someone turns it on, and then says so with one bell', async () => {
  const r = rig()
  r.chime.rings(['a'])
  r.touch()
  mock.timers.tick(20_000)
  assert.deepEqual([r.status(), r.bells(), Audio.made], ['off', 0, 0])
  r.chime.rings([])
  r.chime.tap()
  await settle()
  assert.deepEqual([r.status(), r.bells(), r.store.get(CHIME_KEY)], ['on', 1, 'on'])
  mock.timers.tick(20_000)
  assert.equal(r.bells(), 1)
})

test('it repeats every five seconds until the ring ends, and one bell serves several rings', async () => {
  const r = rig({ kept: 'on' })
  await settle()
  assert.deepEqual([r.status(), r.bells()], ['on', 0])
  r.chime.rings(['a', 'b'])
  assert.equal(r.bells(), 1)
  mock.timers.tick(5000)
  assert.equal(r.bells(), 2)
  r.chime.rings(['b'])
  mock.timers.tick(5000)
  assert.equal(r.bells(), 3)
  r.chime.rings([])
  mock.timers.tick(60_000)
  assert.equal(r.bells(), 3)
  r.chime.rings(['a'])
  assert.equal(r.bells(), 4)
})

test('one ring stops at the cap, and only a new ring starts it again', async () => {
  const r = rig({ kept: 'on' })
  await settle()
  r.chime.rings(['a'])
  for (let at = 0; at < MAX_RING_MS + 60_000; at += 5000) mock.timers.tick(5000)
  assert.equal(r.bells(), MAX_RING_MS / 5000)
  r.chime.rings(null)
  r.chime.rings(['a'])
  assert.equal(r.bells(), MAX_RING_MS / 5000)
  r.chime.rings([])
  r.chime.rings(['a'])
  assert.equal(r.bells(), MAX_RING_MS / 5000 + 1)
})

test('it is silent while the readings are not live', async () => {
  const r = rig({ kept: 'on' })
  await settle()
  r.chime.rings(['a'])
  r.chime.rings(null)
  mock.timers.tick(30_000)
  assert.equal(r.bells(), 1)
})

test('while the browser blocks sound it says so, and the next touch starts it', async () => {
  const r = rig({ kept: 'on', allow: false })
  r.chime.rings(['a'])
  await settle()
  assert.deepEqual([r.status(), r.bells()], ['blocked', 0])
  r.touch()
  await settle()
  assert.equal(r.status(), 'blocked')
  Audio.allow = true
  r.touch()
  await settle()
  assert.deepEqual([r.status(), r.bells(), Audio.made], ['on', 1, 1])
  // The click of that same touch lands on the button: it must not turn the sound off.
  r.chime.tap()
  assert.equal(r.status(), 'on')
  mock.timers.tick(1000)
  r.chime.tap()
  await settle()
  assert.deepEqual([r.status(), r.store.get(CHIME_KEY)], ['off', 'off'])
  mock.timers.tick(30_000)
  assert.equal(r.bells(), 1)
})

test('a screen without audio says it is unsupported, and lost storage does no harm', () => {
  assert.equal(rig({ kept: 'on', none: true }).status(), 'unsupported')
  const fail = () => { throw new Error('blocked') }
  const chime = createChime({ audio: () => null, storage: { getItem: fail, setItem: fail, removeItem: fail }, touches: new EventTarget() })
  chime.tap()
  assert.equal(read(chime.status), 'unsupported')
})

test('only a live Home view rings, and a running timer beside a stale ring does not', () => {
  const live = { denied: false, stale: false, available: true, phase: 'live' as const }
  const pair = (slot: number, state: string, ring: string) => [
    { key: `t${slot}`, label: 'T', kind: 'timer', state, attributes: {}, timerSlot: slot },
    { key: `r${slot}`, label: 'T', kind: 'input_boolean', state: ring, attributes: {}, timerSlot: slot },
  ]
  const view = (viewId: string) => ({ viewId, entries: [], skipped: 0,
    byGroup: { timers: [...pair(1, 'idle', 'on'), ...pair(2, 'active', 'on'), ...pair(3, 'idle', 'off')] } }) as unknown as ViewData
  assert.deepEqual(ringing(view('home'), live), ['r1'])
  assert.equal(ringing(view('rooms/kitchen'), live), null)
  for (const change of [{ denied: true }, { stale: true }, { available: false }, { phase: 'syncing' as never }]) {
    assert.equal(ringing(view('home'), { ...live, ...change }), null)
  }
})
