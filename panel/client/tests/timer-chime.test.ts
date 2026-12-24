import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { CHIME_KEY, MAX_RING_MS, createChime, pageChime, ringing, type ChimePage } from '../src/core/timer-chime.ts'
import { writable } from '../src/core/store.ts'
import { readView, type ViewData } from '../src/core/view-model.ts'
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
  static cuts = 0
  state = 'suspended'
  currentTime = 0
  destination = {}
  constructor() { super(); Audio.made += 1 }
  async resume() { if (Audio.allow) this.turn('running') }
  async suspend() { this.turn('suspended') }
  turn(state: string) { this.state = state; this.dispatchEvent(new Event('statechange')) }
  createGain() { return { gain: param(), connect() {}, disconnect() { Audio.cuts += 1 } } }
  createOscillator() { return { type: '', frequency: param(), connect() {}, start() { Audio.tones += 1 }, stop() {} } }
}

function rig({ kept = null as string | null, allow = true, none = false } = {}) {
  Object.assign(Audio, { allow, tones: 0, made: 0, cuts: 0 })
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

const live = (viewId: string) => ({
  denied: false, stale: false, available: true, phase: 'live' as const, epoch: 4, requestedViewId: viewId, viewId,
})
const home = { ...live('home'), grants: ['admitted'] }
const room = live('rooms/kitchen-dining')

test('Home needs wall admission and a verified idle timer paired with an active indicator', () => {
  const pair = (slot: number, state: string, ring: string) => [
    { key: `t${slot}`, label: 'T', kind: 'timer', state, attributes: {}, timerSlot: slot },
    { key: `r${slot}`, label: 'T', kind: 'input_boolean', state: ring, attributes: {}, timerSlot: slot },
  ]
  const view = { viewId: 'home', entries: [], skipped: 0,
    byGroup: { timers: [...pair(1, 'idle', 'on'), ...pair(2, 'active', 'on'), ...pair(3, 'unavailable', 'on')] } } as unknown as ViewData
  assert.deepEqual(ringing(view, home), ['1'])
  assert.equal(ringing(view, live('home')), null)
  for (const change of [{ denied: true }, { stale: true }, { available: false }, { phase: 'syncing' as const },
    { requestedViewId: room.viewId }, { epoch: null }, { grants: [] }]) {
    assert.equal(ringing(view, { ...home, ...change }), null)
  }
})

test('only a current room alarm projection rings, without exposing extra room entries', () => {
  const view = readView(room.viewId, { ringingSlots: [1, 3] })
  assert.deepEqual([view.entries, view.skipped, ringing(view, room)], [[], 0, ['1', '3']])
  assert.deepEqual(ringing(readView(room.viewId, {}), room), [])
  for (const change of [home, { denied: true }, { stale: true }, { available: false }, { phase: 'syncing' as const },
    { requestedViewId: 'home' }, { epoch: null }]) assert.equal(ringing(view, { ...room, ...change }), null)
  // The gateway sends each of its three slots once at most, to rooms alone: its test_home_wire.py holds that contract.
  assert.equal(ringing(readView('home', { ringingSlots: [1] }), { ...room, viewId: 'home', requestedViewId: 'home', grants: [] }), null)
  for (const invalid of [null, true, 1, 'x', {}]) {
    assert.deepEqual(ringing(readView(room.viewId, { ringingSlots: invalid }), room), [])
  }
})

test('a rapid view switch mutes scheduled tones without restarting the bell or its cap', async () => {
  const r = rig({ kept: 'on' })
  await settle()
  r.chime.rings(['1'])
  mock.timers.tick(300)
  r.chime.rings(null)
  assert.equal(Audio.cuts, 1)
  r.chime.rings(ringing(readView(room.viewId, { ringingSlots: [1] }), room))
  assert.equal(r.bells(), 1)
  mock.timers.tick(4700)
  assert.equal(r.bells(), 2)
  r.chime.rings([])
  assert.equal(Audio.cuts, 2)
  mock.timers.tick(60_000)
  assert.equal(r.bells(), 2)
})

test('a stop tap cuts the last bell immediately and a failed stop does not mute a live alarm', async () => {
  const r = rig({ kept: 'on' })
  await settle()
  r.chime.rings(['1', '2'])
  r.chime.quiet(1)
  assert.equal(Audio.cuts, 0)
  r.chime.rings(['2'])
  r.chime.quiet(2)
  assert.equal(Audio.cuts, 1)
  mock.timers.tick(5000)
  assert.deepEqual([r.bells(), r.status()], [2, 'on'])
})

test('unlocking sound after a ring clears does not play the old alarm', async () => {
  const r = rig({ allow: false })
  r.chime.rings(['1'])
  r.chime.tap()
  await settle()
  r.chime.rings([])
  Audio.allow = true
  r.touch()
  await settle()
  assert.deepEqual([r.bells(), r.status()], [0, 'on'])
})

test('the kitchen display chimes from the start, whatever its storage lost or kept from before', async () => {
  for (const kept of [null, 'off', 'on']) {
    const r = rig({ kept })
    r.chime.byDefault(true)
    await settle()
    assert.deepEqual([r.status(), r.bells(), r.store.get(CHIME_KEY) ?? null], ['on', 0, kept], 'and nobody chose it')
    r.chime.rings(['1'])
    assert.equal(r.bells(), 1)
  }
  const r = rig({ allow: false })
  r.chime.byDefault(true)
  r.chime.rings(['1'])
  await settle()
  assert.deepEqual([r.status(), r.bells()], ['blocked', 0], 'the browser still decides')
  Audio.allow = true
  r.touch()
  await settle()
  assert.deepEqual([r.status(), r.bells()], ['on', 1])
})

test('silence chosen in the kitchen stays, and another screen never chimes by itself', async () => {
  const r = rig()
  r.chime.byDefault(true)
  await settle()
  mock.timers.tick(1000)
  r.chime.tap()
  await settle()
  assert.deepEqual([r.status(), r.store.get(CHIME_KEY)], ['off', 'mute'])
  const again = rig({ kept: 'mute' })
  again.chime.byDefault(true)
  again.chime.rings(['1'])
  await settle()
  assert.deepEqual([again.status(), again.bells()], ['off', 0])
  again.chime.tap()
  await settle()
  assert.deepEqual([again.status(), again.bells(), again.store.get(CHIME_KEY)], ['on', 1, 'on'])
  // The setting moved to another display. What someone turned on stays on.
  again.chime.byDefault(false)
  assert.equal(again.status(), 'on')
  for (const kept of [null, 'off', 'mute']) {
    const other = rig({ kept })
    other.chime.byDefault(true)
    other.chime.byDefault(false)
    other.chime.rings(['1'])
    await settle()
    assert.deepEqual([other.status(), other.bells()], ['off', 0])
  }
})

test('the page follows the gateway, and between two snapshots its last word stands', async () => {
  Object.assign(Audio, { allow: true, tones: 0, made: 0, cuts: 0 })
  const target = new EventTarget()
  Object.assign(globalThis, { window: Object.assign(target, { AudioContext: Audio }) })
  try {
    const state = writable({ ...room, cards: undefined as string[] | undefined })
    const view = { get: () => readView(room.viewId, { ringingSlots: [1] }) }
    const chime = pageChime({ view, session: { state } as unknown as ChimePage['session'], storage: () => null })
    const said = async (change: object) => {
      state.set({ ...room, cards: undefined, ...change })
      await settle()
      return read(chime.status)
    }
    assert.equal(read(chime.status), 'off')
    assert.equal(await said({ cards: ['chime'] }), 'on')
    assert.equal(Audio.tones, 9)
    assert.equal(await said({ available: false }), 'on')
    assert.equal(await said({ cards: ['timer', 'chime'] }), 'on')
    assert.equal(await said({ cards: ['timer'] }), 'off')
  } finally {
    Reflect.deleteProperty(globalThis, 'window')
  }
})
