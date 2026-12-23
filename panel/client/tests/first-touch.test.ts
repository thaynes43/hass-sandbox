import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { firstTouch } from '../src/views/device-press.ts'

beforeEach(() => mock.timers.enable({ apis: ['Date'] }))
afterEach(() => mock.timers.reset())

function setup() {
  const loads: { done(code: string): void; fail(): void }[] = []
  const shown: string[] = []
  const did: string[] = []
  const touch = firstTouch(() => new Promise<string>((done, fail) => loads.push({ done, fail: () => fail(new Error('lost')) })),
    state => shown.push(state))
  const press = (name: string, valid?: () => boolean) => touch.press(code => did.push(name + ' with ' + code), valid)
  return { loads, shown, did, touch, press }
}

test('nothing loads before a touch, and the finger, not the click, starts it', async () => {
  const { loads, shown, did, touch, press } = setup()
  assert.equal(loads.length, 0)
  touch.wake()
  touch.wake()
  assert.equal(loads.length, 1)
  assert.deepEqual(shown, [], 'a touch that becomes a slide or a scroll claims nothing')
  loads[0].done('code')
  await press('pause')
  assert.deepEqual([did, loads.length], [['pause with code'], 1])
})

test('a press that has to wait shows at once and is done exactly once, and later ones do not wait', async () => {
  const { loads, shown, did, touch, press } = setup()
  touch.wake()
  const waiting = press('pause')
  assert.deepEqual([shown, did], [['waiting'], []])
  loads[0].done('code')
  assert.equal(await waiting, 1, 'the result of what was done')
  assert.deepEqual([shown, did], [['waiting', ''], ['pause with code']])
  void press('next')
  assert.deepEqual([shown.length, did], [2, ['pause with code', 'next with code']], 'done before the click returns')
})

test('presses that wait together are done in their order', async () => {
  const { loads, did, press } = setup()
  const all = Promise.all([press('one'), press('two')])
  loads[0].done('code')
  await all
  assert.deepEqual([did, loads.length], [['one with code', 'two with code'], 1])
})

test('a failed load is a failed press, is not kept for later, and the next press loads again', async () => {
  const { loads, shown, did, touch, press } = setup()
  touch.wake()
  const lost = press('pause')
  loads[0].fail()
  assert.equal(await lost, undefined)
  assert.deepEqual([shown, did], [['waiting', 'failed'], []])
  const next = press('mute')
  assert.equal(loads.length, 2)
  loads[1].done('code')
  await next
  assert.deepEqual([shown.slice(2), did], [['waiting', ''], ['mute with code']])
})

test('a load that fails with no press waiting is silent', async () => {
  const { loads, shown, touch } = setup()
  touch.wake()
  loads[0].fail()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(shown, [])
})

test('nothing is done for a card that has gone, or once nobody expects it', async () => {
  for (const [wait, valid] of [[0, () => false], [5000, () => true]] as const) {
    const { loads, shown, did, press } = setup()
    const waiting = press('open', valid)
    mock.timers.tick(wait)
    loads[0].done('code')
    await waiting
    assert.deepEqual([shown, did], [['waiting', 'failed'], []])
  }
})
