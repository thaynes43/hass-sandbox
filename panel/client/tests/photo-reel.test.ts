import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, mock, test } from 'node:test'
import { MAX_PIXELS, photoFrame, photoPlace, photoReel, photoSize, photoStep, type Playback } from '../src/core/photo-reel.ts'
import { askPhoto, photoQueue, playPhoto } from '../src/core/photo-play.ts'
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

test('a picture is asked for in device pixels, and never beyond what the gateway draws', () => {
  assert.equal(photoSize(427, 570, 1), '427x570')
  assert.equal(photoSize(284, 348, 1.5), '426x522')
  assert.equal(photoSize(0, 0, 1), '')
  assert.equal(photoSize(400, 6, 1), '')
  const gateway = readFileSync(new URL('../../gateway/panel_gateway/photo_frame.py', import.meta.url), 'utf8')
  assert.equal(Number(/^_MAX_PIXELS: Final = ([\d_]+)$/m.exec(gateway)?.[1].replaceAll('_', '')), MAX_PIXELS)
  // Displays measured in review: 3840 x 2160, 1920 x 1080 at 2x and a large settings sheet.
  for (const [width, height, scale] of [[897, 1197, 1], [427, 570, 2], [1253, 1616, 1], [505, 535, 2], [390, 527, 2]]) {
    const [w, h] = photoSize(width, height, scale).split('x').map(Number)
    assert.ok(w * h <= MAX_PIXELS && w * h > MAX_PIXELS * .99, `${w} x ${h}`)
    assert.ok(Math.abs(w / h - width / height) < 0.002, 'the picture keeps its shape')
  }
})

test('the gateway never sends a photo larger than the carousel accepts', () => {
  const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
  const sent = /^_MAX_BYTES: Final = ([\d_]+)$/m.exec(read('../../gateway/panel_gateway/photo_frame.py'))?.[1]
  const accepted = /const shared = pictures\(([\d_]+), ''/.exec(read('../src/views/Carousel.svelte'))?.[1]
  assert.ok(sent && accepted && Number(sent.replaceAll('_', '')) <= Number(accepted.replaceAll('_', '')), `${sent} of ${accepted}`)
})

test('quick presses end where the last one points and drop no turn', () => {
  const show = (n: number): Playback => ({ op: 'show', photo: name(n) })
  const pause = (paused: boolean): Playback => ({ op: 'pause', paused })
  const press = (...presses: Playback[]) => presses.reduce<Playback[]>(photoQueue, [])
  assert.deepEqual(press(pause(false), pause(true)), [pause(true)], 'Play, then Pause while Next is on its way')
  assert.deepEqual(press(show(5), pause(false)), [show(5), pause(false)], 'the turn goes first')
  assert.deepEqual(press(show(5), pause(false), pause(true)), [show(5), pause(true)])
  assert.deepEqual(press(show(5), show(6)), [show(6)], 'only the last photo counts')
  assert.deepEqual(press(pause(false), show(6)), [show(6)], 'a turn pauses by itself')
})

test('presses made while the first is on its way go out in order, and everyone who pressed hears the end', async () => {
  const asked: Playback[] = []
  const answers: ((status: number) => void)[] = []
  mock.method(globalThis, 'fetch', (_: string, init: RequestInit) => {
    asked.push(JSON.parse(String(init.body)))
    return new Promise((resolve) => answers.push((status) => resolve(new Response(null, { status }))))
  })
  const heard: string[] = []
  const card = (done: boolean) => heard.push(`card ${done}`)
  const sheet = (done: boolean) => heard.push(`sheet ${done}`)
  const turn: Playback = { op: 'show', photo: name(5) }
  const first = askPhoto(turn, () => 7, card)
  void askPhoto({ op: 'pause', paused: false }, () => 7, card)
  void askPhoto({ op: 'pause', paused: true }, () => 7, sheet)
  assert.deepEqual(asked, [turn])
  answers[0](503)
  await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(asked, [turn, { op: 'pause', paused: true }], 'Play was taken back before it went out')
  assert.deepEqual(heard, [], 'the first answer is not the end')
  answers[1](200)
  await first
  assert.deepEqual(heard, ['card true', 'sheet true'])
  const again = askPhoto(turn, () => 7, card)
  answers[2](503)
  await again
  assert.deepEqual(heard.slice(2), ['card false'])
})
