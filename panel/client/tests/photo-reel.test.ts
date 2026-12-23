import assert from 'node:assert/strict'
import { afterEach, mock, test } from 'node:test'
import { photoFrame, photoPlace, photoReel, photoStep, playPhoto } from '../src/core/photo-reel.ts'
import { parseEntry, type Entry } from '../src/core/view-model.ts'

// Made-up names. A real one is the gateway's opaque 24 hex characters.
const name = (n: number) => n.toString(16).padStart(24, '0')
const names = (...list: number[]) => list.map(name)

function frame(raw: Record<string, unknown> = {}): Entry {
  const entry = parseEntry('frame', {
    label: 'Photo frame', group: 'photos', kind: 'sensor', state: 'playing', attributes: {}, photoRevision: name(4), ...raw,
  }, new Set(['photos']))
  assert.ok(entry)
  return entry
}
const rail = (photos: string[], place: number, of: number) => ({ photoRail: { photos, place, of } })
const long = frame(rail(names(1, 2, 3, 4, 5, 6, 7), 2, 20))
const short = frame(rail(names(3, 4, 5), 2, 3))

afterEach(() => mock.reset())

test('a rail is kept only when it is whole and holds the photo on display', () => {
  assert.deepEqual(long.photoRail, { photos: names(1, 2, 3, 4, 5, 6, 7), place: 2, of: 20 })
  for (const bad of [
    undefined, null, [], {}, { photos: names(1, 2), place: 1, of: 2 }, { photos: [name(4), 'photo_0001.jpg'], place: 1, of: 2 },
    { photos: names(1, 2, 3, 4, 5, 6, 7, 8), place: 4, of: 8 }, { photos: names(4), place: '1', of: 1 }, { photos: names(4), place: 1 },
  ]) assert.equal(frame({ photoRail: bad }).photoRail, undefined)
  assert.equal(frame({ state: 'idle', ...rail(names(4), 1, 1) }).photoRail, undefined)
  assert.equal(frame({ photoRevision: 'x', ...rail(names(4), 1, 1) }).photoRail, undefined)
})

test('slides name the photo and the exact size, and start with the one on display alone', () => {
  assert.deepEqual(photoReel(long, '432x554', undefined, false), {
    slides: [{ key: name(4), src: `./assets/frame/${name(4)}-432x554` }], at: 0, ends: true,
  })
  const reel = photoReel(long, '432x554')
  assert.deepEqual(reel.slides.map(({ key }) => key), names(1, 2, 3, 4, 5, 6, 7))
  assert.equal(reel.at, 3)
  assert.deepEqual(photoReel(frame(), '10x10').slides.map(({ key }) => key), names(4))
})

test('a photo the reader turned to stays in place until it is reported or leaves the album', () => {
  assert.equal(photoReel(long, '1x1', name(6)).at, 5)
  assert.deepEqual(photoReel(long, '1x1', name(6), false).slides.map(({ key }) => key), names(6))
  assert.equal(photoReel(long, '1x1', name(99)).at, 3)
})

test('a step wraps in a whole album and stops at the end of a window', () => {
  assert.equal(photoStep(photoReel(short, '1x1', name(5)), 1), name(3))
  assert.equal(photoStep(photoReel(short, '1x1', name(3)), -1), name(5))
  assert.equal(photoStep(photoReel(long, '1x1'), 1), name(5))
  assert.equal(photoStep(photoReel(long, '1x1', name(7)), 1), undefined)
  assert.equal(photoStep(photoReel(long, '1x1', name(1)), -1), undefined)
})

test('the place follows the held photo round the album, and pausing is said in words', () => {
  assert.equal(photoPlace(long, undefined, false), '2 of 20')
  assert.equal(photoPlace(long, name(5), true), '3 of 20 · Paused')
  assert.equal(photoPlace(long, name(1), true), '19 of 20 · Paused')
  assert.equal(photoPlace(frame(), undefined, true), 'Paused')
  assert.equal(photoPlace(frame(), undefined, false), '')
})

test('a command goes out once for an admitted display, and waits only for a busy frame', async () => {
  mock.timers.enable({ apis: ['setTimeout'] })
  const asked: [string, RequestInit][] = []
  let answers: (number | Error)[] = []
  mock.method(globalThis, 'fetch', async (path: string, init: RequestInit) => {
    asked.push([path, init])
    const answer = answers.shift()
    if (typeof answer !== 'number') throw answer
    return new Response(null, { status: answer })
  })
  const body = { op: 'show', photo: name(5) } as const
  assert.equal(await playPhoto(body, () => undefined), false)
  assert.equal(asked.length, 0)
  answers = [200]
  assert.equal(await playPhoto(body, () => 7), true)
  const [path, init] = asked[0]
  assert.equal(path, './assets/photo-settings')
  assert.deepEqual([init.method, init.mode, init.redirect, init.cache, init.body], ['POST', 'same-origin', 'error', 'no-store', JSON.stringify(body)])
  assert.equal(new Headers(init.headers).get('X-Panel-Epoch'), '7')
  for (const refused of [403, 409, 503, 504, new Error('offline')]) {
    asked.length = 0
    answers = [refused]
    assert.equal(await playPhoto(body, () => 7), false)
    assert.equal(asked.length, 1)
  }
  answers = [429, 429, 200]
  asked.length = 0
  const waiting = playPhoto(body, () => 7)
  for (let step = 0; step < 2; step++) {
    await new Promise((resolve) => setImmediate(resolve))
    mock.timers.tick(1000)
  }
  assert.equal(await waiting, true)
  assert.equal(asked.length, 3)
  mock.timers.reset()
})

test('without a photo, the frame is found among the readings of its group', () => {
  const picker = frame({ state: 'photo_0009.jpg', photoRevision: undefined })
  const fetcher = frame({ state: 'idle', photoRevision: undefined })
  const playing = frame({ photoRevision: undefined })
  const paused = frame({ state: 'paused', photoRevision: undefined })
  assert.equal(photoFrame([picker, fetcher, playing]), playing)
  assert.equal(photoFrame([fetcher, paused, picker]), paused)
  assert.equal(photoFrame([picker, fetcher, frame({ state: 'unavailable', photoRevision: undefined })]), undefined)
})
