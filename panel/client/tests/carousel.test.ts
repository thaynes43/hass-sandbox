import assert from 'node:assert/strict'
import { afterEach, mock, test } from 'node:test'
import { beside, fetchPicture, flung, sideOf } from '../src/core/carousel.ts'

const slides = ['a', 'b', 'c', 'd'].map((key) => ({ key }))

test('the list turns round both ends, and a single slide has no neighbour', () => {
  assert.equal(beside(slides, 3, 1)?.key, 'a')
  assert.equal(beside(slides, 0, -1)?.key, 'd')
  assert.equal(beside(slides.slice(0, 1), 0, 1), undefined)
  assert.equal(beside([], 0, 1), undefined)
})

test('a slide comes in from the side it is on', () => {
  assert.equal(sideOf(slides, 'b', 'c'), 1)
  assert.equal(sideOf(slides, 'b', 'a'), -1)
  assert.equal(sideOf(slides, 'a', 'd'), -1)
  assert.equal(sideOf(slides, 'd', 'a'), 1)
  // The other one of a pair is the next one, and so is anything after a slide that was removed.
  assert.equal(sideOf(slides.slice(0, 2), 'b', 'a'), 1)
  assert.equal(sideOf(slides, 'gone', 'a'), 1)
})

test('a drag turns after a fifth of the width or a quick flick, and otherwise springs back', () => {
  assert.equal(flung(-93, 460, 2000), 1)
  assert.equal(flung(93, 460, 2000), -1)
  assert.equal(flung(-91, 460, 2000), 0)
  assert.equal(flung(-60, 460, 150), 1)
  assert.equal(flung(-60, 460, 400), 0)
  assert.equal(flung(-20, 460, 10), 0)
  assert.equal(flung(0, 460, 0), 0)
})

const fetched = globalThis.fetch
const create = URL.createObjectURL
afterEach(() => {
  globalThis.fetch = fetched
  URL.createObjectURL = create
})
const answer = (status: number, type = 'image/jpeg', size = 4) =>
  new Response(new Uint8Array(size), { status, headers: { 'content-type': type } })

test('a picture is one same-origin image request, and anything else is no picture', async () => {
  const ask = mock.fn((..._args: Parameters<typeof fetch>) => Promise.resolve(answer(200)))
  globalThis.fetch = ask
  URL.createObjectURL = () => 'blob:one'
  const { signal } = new AbortController()
  assert.equal(await fetchPicture('./assets/art/x', 10, signal), 'blob:one')
  const [path, options] = ask.mock.calls[0].arguments
  assert.equal(path, './assets/art/x')
  assert.deepEqual([options?.mode, options?.redirect, options?.cache, options?.headers],
    ['same-origin', 'error', 'no-store', { 'X-Panel-Frame': '1' }])
  for (const other of [answer(404), answer(200, 'text/html'), answer(200, 'image/jpeg', 0), answer(200, 'image/jpeg', 11)]) {
    globalThis.fetch = () => Promise.resolve(other)
    assert.equal(await fetchPicture('./assets/art/x', 10, signal), '')
  }
})

test('a busy gateway and a stopped request never read as a missing picture', async () => {
  for (const status of [429, 503]) {
    globalThis.fetch = () => Promise.resolve(answer(status))
    await assert.rejects(fetchPicture('./assets/art/x', 10, new AbortController().signal))
  }
  const stop = new AbortController()
  globalThis.fetch = () => { stop.abort(); return Promise.resolve(answer(200)) }
  URL.createObjectURL = () => assert.fail('a stopped request leaves no object URL behind')
  await assert.rejects(fetchPicture('./assets/art/x', 10, stop.signal))
})
