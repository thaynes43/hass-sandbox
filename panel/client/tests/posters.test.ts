import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { artOf, posterStore, type Print } from '../src/core/posters.ts'

beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }))
afterEach(() => mock.timers.reset())
const settle = () => new Promise(resolve => setImmediate(resolve))
const names = (from: number, count: number) => Array.from({ length: count }, (_, at) => `p${from + at}`)

/** A store whose requests are answered by hand, or at once with `auto`. */
function shelf(auto = false) {
  const asked: string[] = []
  const dropped: string[] = []
  const signals: AbortSignal[] = []
  const waiting = new Map<string, { resolve: (print: Print) => void; reject: (error: Error) => void }>()
  const store = posterStore((revision, signal) => {
    asked.push(revision)
    signals.push(signal)
    return auto ? Promise.resolve({ src: 'blob:' + revision })
      : new Promise((resolve, reject) => waiting.set(revision, { resolve, reject }))
  }, src => dropped.push(src))
  return { store, asked, dropped, signals, waiting, has: (revision: string) => store.held.get().get(revision)?.src }
}

test('a poster is fetched once: turning through the same shelves asks for nothing again', async () => {
  const { store, asked } = shelf(true)
  const home = {}
  for (let minute = 0; minute < 60; minute++) {
    for (let at = 0; at < 4; at++) {
      store.want(home, [...names(at * 4, 4), ...names(0, 16)])
      await settle()
    }
  }
  assert.deepEqual([...asked].sort(), names(0, 16).sort())
})

test('four load at a time, the most urgent first, and whoever asks last comes before', async () => {
  const { store, asked, waiting } = shelf()
  store.want('home' as never as object, names(0, 8))
  assert.deepEqual(asked, names(0, 4))
  store.want('sheet' as never as object, ['chosen', ...names(20, 2)])
  waiting.get('p0')?.resolve({ src: 'blob:p0' })
  await settle()
  assert.deepEqual(asked.slice(4), ['chosen'])
  // A page left before its turn is never asked for.
  store.want('sheet' as never as object, [])
  waiting.get('p1')?.resolve({ src: 'blob:p1' })
  await settle()
  assert.deepEqual(asked.slice(5), ['p4'])
})

test('a busy gateway is left alone for ten seconds and then asked again', async () => {
  const { store, asked, waiting, has } = shelf()
  store.want({}, ['p0', 'p1'])
  const refuse = async () => {
    for (const each of waiting.values()) each.reject(new Error('busy'))
    waiting.clear()
    await settle()
  }
  await refuse()
  // Known to be missing, so a turn does not wait for it.
  assert.equal(has('p0'), '')
  mock.timers.tick(9_999)
  assert.equal(asked.length, 2)
  mock.timers.tick(1)
  assert.deepEqual(asked.slice(2), ['p0', 'p1'])
  waiting.get('p0')?.resolve({ src: 'blob:p0' })
  await settle()
  assert.equal(has('p0'), 'blob:p0')
})

test('a picture that is late is asked for soon, and one that stays away only every five minutes', async () => {
  const { store, asked, waiting } = shelf()
  store.want({}, ['p0'])
  const none = async () => {
    waiting.get('p0')?.resolve({ src: '' })
    await settle()
  }
  for (let asks = 1; asks < 5; asks++) {
    await none()
    mock.timers.tick(9_999)
    assert.equal(asked.length, asks)
    mock.timers.tick(1)
    assert.equal(asked.length, asks + 1)
  }
  await none()
  mock.timers.tick(299_999)
  assert.equal(asked.length, 5)
  mock.timers.tick(1)
  assert.equal(asked.length, 6)
  // A gateway that is busy then holds everything up for ten seconds, not for five minutes.
  waiting.get('p0')?.reject(new Error())
  await settle()
  mock.timers.tick(10_000)
  assert.equal(asked.length, 7)
})

test('a store takes the route and the size of its kind, and posters take what the art route sends', () => {
  const source = readFileSync(new URL('../src/core/posters.ts', import.meta.url), 'utf8')
  assert.match(source, /pictures = \(bytes: number, base = '\.\/assets\/art\/', keep\?: number\) => posterStore\(/)
  assert.match(source, /fetchPicture\(base \+ revision, bytes, signal\)/)
  assert.match(source, /export const posters = pictures\(64_000\)/)
})

test('the store stays small, and never drops a picture that is wanted', async () => {
  const { store, dropped, has } = shelf(true)
  const home = {}, sheet = {}
  store.want(home, names(0, 4))
  await settle()
  for (let page = 1; page < 12; page++) {
    store.want(sheet, names(page * 14, 14))
    for (let at = 0; at < 6; at++) await settle()
  }
  assert.ok(store.held.get().size <= 60)
  for (const each of [...names(0, 4), ...names(11 * 14, 14)]) assert.equal(has(each), 'blob:' + each)
  assert.equal(new Set(dropped).size, dropped.length, 'each address is released once')
  assert.ok(dropped.length > 0 && dropped.every(src => !has(src.slice(5))))
})

test('a store can keep fewer, and still holds all that is wanted', async () => {
  const dropped: string[] = []
  const store = posterStore(revision => Promise.resolve({ src: 'blob:' + revision }), src => dropped.push(src), 2)
  store.want({}, names(0, 4))
  await settle()
  assert.equal(store.held.get().size, 4)
  const other = {}
  store.want(other, ['x'])
  await settle()
  assert.deepEqual([store.held.get().size, dropped], [5, []])
  store.want(other, ['y'])
  await settle()
  assert.deepEqual([...store.held.get().keys()], [...names(0, 4), 'y'])
  assert.deepEqual(dropped, ['blob:x'])
})

test('a refused display keeps no picture, and one still on its way is released when it lands', async () => {
  const { store, dropped, signals, waiting } = shelf()
  store.want({}, ['p0', 'p1'])
  waiting.get('p0')?.resolve({ src: 'blob:p0' })
  await settle()
  store.clear()
  assert.equal(store.held.get().size, 0)
  assert.deepEqual(dropped, ['blob:p0'])
  assert.ok(signals[1].aborted)
  waiting.get('p1')?.resolve({ src: 'blob:p1' })
  await settle()
  assert.deepEqual(dropped, ['blob:p0', 'blob:p1'])
  assert.equal(store.held.get().size, 0)
})

test('a request that never ends gives up its place after eighteen seconds', async () => {
  const signals: AbortSignal[] = []
  const store = posterStore((_, signal) => new Promise((_resolve, reject) => {
    signals.push(signal)
    signal.addEventListener('abort', () => reject(new Error('aborted')))
  }), () => {})
  store.want({}, ['p0'])
  mock.timers.tick(18_000)
  await settle()
  assert.ok(signals[0].aborted)
  assert.equal(store.held.get().get('p0')?.src, '')
})

test('the posters of a page are read in order, without the titles that have none', () => {
  const rows = [{ art: 'a' }, {}, { art: 'b' }, { art: 'c' }]
  assert.deepEqual(artOf(rows, 0, 3), ['a', 'b'])
  assert.deepEqual(artOf(rows, 3, 4), ['c'])
})
