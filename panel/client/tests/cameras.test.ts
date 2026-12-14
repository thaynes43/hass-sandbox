import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import {
  GRID_CELLS,
  HOME_IDLE_MS,
  LOAD_TIMEOUT_MS,
  MAX_STILL_BYTES,
  REFRESH_MS,
  SELECTION_IDLE_MS,
  STALE_MS,
  STATUS_NOTES,
  blankGrid,
  createCameraGrid,
  documentVisibility,
  gridCameras,
  jpegOf,
  type CameraGridView,
  type CameraSource,
} from './cameras/camera-grid.ts'
import { read } from './helpers.ts'

// Offline camera stills (OP1195). Every camera, label and byte here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const NINE: readonly CameraSource[] = Array.from({ length: 9 }, (_, index) => ({
  id: `cam${index + 1}`,
  label: `Synthetic ${index + 1}`,
}))
const IDS = NINE.map((camera) => camera.id)

/** The smallest thing that starts like a JPEG. It is never decoded. */
function jpeg(type = 'image/jpeg'): Blob {
  return new Blob([new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0xff, 0xd9])], { type })
}

/** Lets promise chains and blob reads finish. The fake clock does not move. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 30; turn += 1) await new Promise<void>((resolve) => setImmediate(resolve))
}

async function pass(ms: number, step = 250): Promise<void> {
  for (let left = ms; left > 0; left -= step) {
    mock.timers.tick(Math.min(step, left))
    await settle()
  }
}

type Answer = (id: string) => Promise<Blob>

function rig(cameras: readonly CameraSource[] = NINE, options: { hidden?: boolean; answer?: Answer | null } = {}) {
  const signals: AbortSignal[] = []
  const calls: { id: string; at: number }[] = []
  const held: { id: string; resolve: (blob: Blob) => void; reject: (error: Error) => void }[] = []
  const created: string[] = []
  const revoked: string[] = []
  const selections: (string | null)[] = []
  const state = {
    hidden: options.hidden ?? false,
    homes: 0,
    inFlight: 0,
    most: 0,
    answer: (options.answer === undefined ? async () => jpeg() : options.answer) as Answer | null,
  }
  const listeners = new Set<() => void>()
  const load = (id: string, signal: AbortSignal): Promise<Blob> => {
    signals.push(signal)
    calls.push({ id, at: Date.now() })
    state.inFlight += 1
    state.most = Math.max(state.most, state.inFlight)
    const request = state.answer
      ? state.answer(id)
      : new Promise<Blob>((resolve, reject) => held.push({ id, resolve, reject }))
    const done = () => void (state.inFlight -= 1)
    request.then(done, done)
    return request
  }
  const grid = createCameraGrid({
    cameras,
    load,
    select: (id) => selections.push(id),
    home: () => void (state.homes += 1),
    urls: {
      create: () => {
        created.push(`blob:synthetic/${created.length + 1}`)
        return created.at(-1) as string
      },
      revoke: (url) => void revoked.push(url),
    },
    visibility: {
      hidden: () => state.hidden,
      subscribe(run) {
        listeners.add(run)
        return () => void listeners.delete(run)
      },
    },
  })
  const see = (): CameraGridView => read(grid.view)
  const at = (id: string) => {
    const found = see().cells.find((cell) => cell.id === id)
    assert.ok(found, `cell ${id}`)
    return found
  }
  const show = (hidden: boolean) => {
    state.hidden = hidden
    for (const run of [...listeners]) run()
  }
  const live = () => created.filter((url) => !revoked.includes(url))
  return { grid, signals, calls, held, created, revoked, selections, state, listeners, see, at, show, live }
}

test('the grid is always nine cells in the order given, whatever it is handed', () => {
  assert.equal(GRID_CELLS, 9)
  assert.deepEqual(gridCameras(NINE), NINE)
  const twelve = Array.from({ length: 12 }, (_, index) => ({ id: `c${index}`, label: `L${index}` }))
  assert.deepEqual(gridCameras(twelve).map((camera) => camera.id), twelve.slice(0, 9).map((camera) => camera.id))
  const odd = [
    { id: 'a', label: '  Front  ' },
    { id: 'a', label: 'Again' },
    { id: '', label: 'No ID' },
    null,
    { id: 7, label: 'Number' },
    { id: 'b', label: '' },
    { id: 'c' },
  ] as unknown as CameraSource[]
  assert.deepEqual(gridCameras(odd), [
    { id: 'a', label: 'Front' },
    { id: 'b', label: 'Camera 2' },
    { id: 'c', label: 'Camera 3' },
  ])
  assert.deepEqual(gridCameras(undefined as unknown as CameraSource[]), [])

  for (const cameras of [[], odd, NINE, twelve]) {
    const blank = blankGrid(cameras)
    assert.equal(blank.cells.length, 9)
    assert.deepEqual(blank.cells.map((cell) => cell.index), [0, 1, 2, 3, 4, 5, 6, 7, 8])
    assert.ok(blank.cells.every((cell) => cell.url === null && cell.takenAt === null))
    const { grid, see } = rig(cameras, { answer: null })
    assert.equal(see().cells.length, 9)
    assert.deepEqual(see().cells.map((cell) => [cell.id, cell.label, cell.status]), blank.cells.map((cell) => [cell.id, cell.label, cell.status]))
    grid.destroy()
  }
  const { grid, see, calls } = rig(odd, { answer: null })
  assert.deepEqual(see().cells.map((cell) => cell.status), ['loading', 'loading', 'loading', 'empty', 'empty', 'empty', 'empty', 'empty', 'empty'])
  assert.deepEqual(see().cells.slice(3).map((cell) => [cell.id, cell.label, cell.note]), Array(6).fill([null, 'No camera', '']))
  assert.equal(grid.open('nope'), false)
  grid.destroy()
  const none = rig([])
  assert.equal(none.calls.length, 0)
  none.grid.destroy()
  assert.equal(calls.length, 1)
})

test('stills load one at a time in order and each cell shows what it has, never more', async () => {
  const { grid, calls, held, state, see, at, created, live } = rig(NINE, { answer: null })
  assert.deepEqual(calls.map((call) => call.id), ['cam1'])
  assert.ok(see().cells.every((cell) => cell.status === 'loading' && cell.note === 'Loading' && cell.url === null))
  for (let index = 0; index < 9; index += 1) {
    assert.equal(held.length, index + 1, 'the next load waits for the one before it')
    assert.equal(state.inFlight, 1)
    held[index].resolve(jpeg())
    await settle()
    assert.deepEqual([at(IDS[index]).status, at(IDS[index]).note, at(IDS[index]).url], ['still', 'Still', created[index]])
    assert.equal(at(IDS[index]).takenAt, 1_000_000)
  }
  assert.deepEqual(calls.map((call) => call.id), IDS)
  assert.equal(state.most, 1)
  assert.equal(live().length, 9)
  // Nothing is asked for again until the five seconds are up.
  await settle()
  assert.equal(calls.length, 9)
  for (const note of Object.values(STATUS_NOTES)) assert.doesNotMatch(note, /live|stream|now/i)
  grid.destroy()
})

test('no camera is asked for more than once in five seconds, however long the grid is shown', async () => {
  assert.equal(REFRESH_MS, 5_000)
  const { grid, calls, state, created, revoked, live, see } = rig()
  await settle()
  for (let second = 0; second < 110; second += 1) {
    await pass(1_000, 500)
    if (second % 20 === 0) grid.touch()
  }
  for (const id of IDS) {
    const times = calls.filter((call) => call.id === id).map((call) => call.at)
    assert.ok(times.length >= 20 && times.length <= 23, `${id} was loaded ${times.length} times in 110 s`)
    for (let index = 1; index < times.length; index += 1) {
      assert.ok(times[index] - times[index - 1] >= REFRESH_MS, `${id} waited ${times[index] - times[index - 1]} ms`)
    }
  }
  assert.equal(state.most, 1)
  // Each camera holds one URL at a time: every replaced picture was released.
  assert.equal(live().length, 9)
  assert.equal(created.length - revoked.length, 9)
  assert.deepEqual(see().cells.map((cell) => cell.url).sort(), live().sort())
  grid.destroy()
  assert.deepEqual(live(), [])
})

test('a failed load leaves the cell unavailable with no picture and the rest carry on', async () => {
  const bad: Record<string, () => Promise<Blob>> = {
    cam2: () => Promise.reject(new Error('synthetic failure')),
    cam3: () => {
      throw new Error('synthetic throw')
    },
    cam4: async () => jpeg('image/png'),
    cam5: async () => new Blob([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0, 0, 0, 0])], { type: 'image/jpeg' }),
    cam6: async () => new Blob([], { type: 'image/jpeg' }),
    cam7: async () => 'not a blob' as unknown as Blob,
    cam8: async () => new Blob([new Uint8Array([0xff, 0xd8, 0xff]), new Uint8Array(MAX_STILL_BYTES)], { type: 'image/jpeg' }),
  }
  let failing = true
  const { grid, at, see, created, revoked, live, calls } = rig(NINE, {
    answer: (id) => (failing && bad[id] ? bad[id]() : Promise.resolve(jpeg(id === 'cam9' ? '' : 'image/jpeg'))),
  })
  await settle()
  assert.deepEqual(see().cells.map((cell) => cell.status), ['still', ...Array(7).fill('unavailable'), 'still'])
  for (const id of Object.keys(bad)) assert.deepEqual([at(id).note, at(id).url, at(id).takenAt], ['Unavailable', null, null])
  assert.equal(created.length, 2)
  assert.deepEqual(calls.map((call) => call.id), IDS)

  // A camera that comes back shows a still again; one that goes away loses its picture at once.
  failing = false
  bad.cam1 = () => Promise.reject(new Error('synthetic failure'))
  failing = true
  const first = at('cam1').url
  await pass(REFRESH_MS)
  assert.deepEqual([at('cam1').status, at('cam1').url], ['unavailable', null])
  assert.ok(revoked.includes(first as string))
  failing = false
  await pass(REFRESH_MS)
  assert.ok(see().cells.every((cell) => cell.status === 'still' && cell.url !== null))
  assert.equal(live().length, 9)
  grid.destroy()
  assert.deepEqual(live(), [])
})

test('only a JPEG is shown, and one with no type is given the right one', async () => {
  assert.equal(await jpegOf(null), null)
  assert.equal(await jpegOf(new Uint8Array([0xff, 0xd8, 0xff, 0xe0])), null)
  assert.equal(await jpegOf(new Blob([new Uint8Array([0xff, 0xd8, 0xff])], { type: 'image/jpeg' })), null)
  assert.equal(await jpegOf(jpeg('text/html')), null)
  assert.equal(await jpegOf(jpeg('image/svg+xml')), null)
  const typed = jpeg()
  assert.equal(await jpegOf(typed), typed)
  const bare = await jpegOf(jpeg(''))
  assert.equal(bare?.type, 'image/jpeg')
  assert.equal(bare?.size, typed.size)
})

test('a load that never answers is given up, is not asked again and its late answer is dropped', async () => {
  const { grid, signals, calls, held, at, created, state } = rig(NINE.slice(0, 2), { answer: null })
  assert.deepEqual(calls.map((call) => call.id), ['cam1'])
  await pass(LOAD_TIMEOUT_MS - 250)
  assert.equal(at('cam1').status, 'loading')
  assert.equal(calls.length, 1, 'nothing else starts while the first is waited for')
  assert.equal(signals[0].aborted, false)
  await pass(250)
  assert.deepEqual(signals.map((signal) => signal.aborted), [true, false])
  assert.equal(at('cam1').status, 'unavailable')
  assert.deepEqual(calls.map((call) => call.id), ['cam1', 'cam2'])
  held[1].resolve(jpeg())
  await settle()
  assert.equal(at('cam2').status, 'still')
  // The first request is still out, so that camera is not asked a second time.
  state.answer = async () => jpeg()
  await pass(30_000)
  assert.ok(calls.slice(2).every((call) => call.id === 'cam2'))
  state.answer = null
  await pass(REFRESH_MS)
  assert.deepEqual(held.map((request) => request.id), ['cam1', 'cam2', 'cam2'])
  held[2].resolve(jpeg())
  await settle()
  const before = created.length
  const asked = calls.length
  held[0].resolve(jpeg())
  await settle()
  assert.equal(at('cam1').url, null, 'a picture of unknown age is not shown')
  assert.equal(created.length, before)
  // Once it has answered, it is asked again, and that answer is shown.
  assert.deepEqual(calls.slice(asked).map((call) => call.id), ['cam1'])
  held[3].resolve(jpeg())
  await settle()
  assert.equal(at('cam1').status, 'still')
  grid.destroy()
})

test('one camera is expanded at a time and the selection is withdrawn before any other', async () => {
  const { grid, selections, see, at } = rig()
  await settle()
  assert.deepEqual(selections, [], 'nothing is selected until someone selects')
  assert.equal(see().expanded, null)
  assert.equal(grid.back(), false)
  assert.equal(grid.open('cam4'), true)
  assert.deepEqual(selections, ['cam4'])
  assert.deepEqual([see().selected, see().expanded?.id, see().expanded?.label], ['cam4', 'cam4', 'Synthetic 4'])
  assert.equal(see().expanded?.url, at('cam4').url)
  assert.equal(see().cells.length, 9)
  // The same one again says nothing new; an unknown one changes nothing.
  assert.equal(grid.open('cam4'), true)
  assert.equal(grid.open('cam99'), false)
  assert.deepEqual(selections, ['cam4'])
  // Another one: the first is cleared before the second is announced.
  assert.equal(grid.open('cam7'), true)
  assert.deepEqual(selections, ['cam4', null, 'cam7'])
  assert.equal(grid.back(), true)
  assert.deepEqual(selections, ['cam4', null, 'cam7', null])
  assert.deepEqual([see().selected, see().expanded], [null, null])
  assert.equal(grid.back(), false)
  assert.deepEqual(selections, ['cam4', null, 'cam7', null])
  grid.open('cam2')
  grid.destroy()
  assert.deepEqual(selections, ['cam4', null, 'cam7', null, 'cam2', null], 'leaving clears the selection')
  grid.destroy()
  assert.equal(grid.open('cam1'), false)
  assert.deepEqual(selections.length, 6)
  for (let index = 1; index < selections.length; index += 1) {
    assert.ok(selections[index] === null || selections[index - 1] === null, 'never two selections in a row')
  }
})

test('a listener that throws does not break the selection or the way home', async () => {
  let homes = 0
  const grid = createCameraGrid({
    cameras: NINE,
    load: async () => jpeg(),
    select: () => {
      throw new Error('synthetic listener failure')
    },
    home: () => {
      homes += 1
      throw new Error('synthetic listener failure')
    },
    urls: { create: () => 'blob:synthetic/x', revoke: () => {} },
  })
  assert.equal(grid.open('cam1'), true)
  assert.equal(read(grid.view).selected, 'cam1')
  await pass(HOME_IDLE_MS, 5_000)
  assert.equal(homes, 1)
  assert.equal(read(grid.view).selected, null)
  grid.destroy()
})

test('while one camera is expanded only that one is refreshed, still no faster than every five seconds', async () => {
  const { grid, calls, at, see } = rig()
  await settle()
  assert.equal(calls.length, 9)
  grid.open('cam5')
  const from = calls.length
  for (let round = 0; round < 5; round += 1) {
    await pass(10_000)
    grid.touch()
  }
  const during = calls.slice(from)
  assert.ok(during.every((call) => call.id === 'cam5'))
  assert.ok(during.length >= 9 && during.length <= 10, `${during.length} loads in 50 s`)
  const times = calls.filter((call) => call.id === 'cam5').map((call) => call.at)
  for (let index = 1; index < times.length; index += 1) assert.ok(times[index] - times[index - 1] >= REFRESH_MS)
  assert.equal(see().expanded?.status, 'still')
  // The ones that were not refreshed say so when the grid comes back, until they are.
  assert.equal(at('cam1').status, 'stale')
  assert.equal(at('cam1').note, 'Old still')
  grid.back()
  await settle()
  assert.ok(see().cells.every((cell) => cell.status === 'still'))
  assert.deepEqual(calls.slice(from + during.length).map((call) => call.id).sort(), IDS.filter((id) => id !== 'cam5').sort())
  grid.destroy()
})

test('an expanded still returns to the grid after a minute idle and the view goes Home after two', async () => {
  assert.deepEqual([SELECTION_IDLE_MS, HOME_IDLE_MS], [60_000, 120_000])
  const { grid, selections, state, see, calls } = rig()
  await settle()
  grid.open('cam3')
  await pass(SELECTION_IDLE_MS - 500, 500)
  assert.equal(see().selected, 'cam3')
  await pass(500)
  assert.deepEqual([see().selected, see().expanded], [null, null])
  assert.deepEqual(selections, ['cam3', null])
  assert.equal(state.homes, 0)
  // Leaving the still by itself is not an interaction: Home is still counted from the tap.
  await pass(HOME_IDLE_MS - SELECTION_IDLE_MS - 500, 500)
  assert.equal(state.homes, 0)
  assert.equal(see().paused, false)
  await pass(500)
  assert.equal(state.homes, 1)
  assert.equal(see().paused, true)
  assert.deepEqual(selections, ['cam3', null])
  // Having asked for Home, the view stops loading and does not ask twice.
  const after = calls.length
  await pass(HOME_IDLE_MS * 2, 5_000)
  assert.equal(calls.length, after)
  assert.equal(state.homes, 1)
  assert.ok(see().cells.every((cell) => cell.status === 'stale'), 'what is left on screen is marked old')
  // A touch brings it back and starts the count again.
  grid.touch()
  await settle()
  assert.equal(see().paused, false)
  assert.ok(see().cells.every((cell) => cell.status === 'still'))
  await pass(HOME_IDLE_MS - 500, 500)
  assert.equal(state.homes, 1)
  await pass(500)
  assert.equal(state.homes, 2)
  grid.destroy()
})

test('only a real interaction puts the idle exits off', async () => {
  const { grid, selections, state, see, show } = rig()
  await settle()
  grid.open('cam1')
  // Loads, old pictures and the page being hidden and shown are not interactions.
  await pass(30_000)
  show(true)
  show(false)
  await pass(29_500, 500)
  assert.equal(see().selected, 'cam1')
  grid.touch()
  await pass(SELECTION_IDLE_MS - 500, 500)
  assert.equal(see().selected, 'cam1', 'a touch starts the minute again')
  await pass(500)
  assert.equal(see().selected, null)
  // Home went with the same touch: two minutes from it, not from the start.
  await pass(HOME_IDLE_MS - SELECTION_IDLE_MS - 500, 500)
  assert.equal(state.homes, 0)
  grid.open('cam2')
  grid.back()
  await pass(HOME_IDLE_MS - 500, 500)
  assert.equal(state.homes, 0)
  await pass(500)
  assert.equal(state.homes, 1)
  // Home with a still expanded clears it first.
  grid.open('cam6')
  for (let round = 0; round < 3; round += 1) {
    await pass(50_000)
    grid.open('cam6')
  }
  assert.deepEqual(selections.slice(-1), ['cam6'])
  grid.destroy()
  assert.equal(selections.at(-1), null)
  assert.equal(state.homes, 1)
})

test('a still that is not replaced is marked old, and Home with one expanded clears it', async () => {
  const { grid, at, see, state, selections } = rig(NINE.slice(0, 1), { answer: null })
  const first = rig(NINE.slice(0, 1))
  await settle()
  assert.equal(first.at('cam1').status, 'still')
  first.show(true)
  await pass(STALE_MS - 250)
  assert.equal(first.at('cam1').status, 'still')
  await pass(250)
  assert.deepEqual([first.at('cam1').status, first.at('cam1').note], ['stale', 'Old still'])
  assert.ok(first.at('cam1').url, 'the old picture is still shown, labelled')
  assert.equal(first.calls.length, 1)
  // A refresh that never answers takes the picture down when it is given up.
  first.state.answer = null
  first.show(false)
  assert.equal(first.calls.length, 2)
  await pass(LOAD_TIMEOUT_MS)
  assert.deepEqual([first.at('cam1').status, first.at('cam1').url], ['unavailable', null])
  first.grid.destroy()

  assert.equal(at('cam1').url, null)
  grid.open('cam1')
  mock.timers.tick(SELECTION_IDLE_MS - 1)
  grid.open('cam1')
  mock.timers.tick(SELECTION_IDLE_MS - 1)
  assert.equal(see().selected, 'cam1')
  assert.equal(state.homes, 0)
  grid.destroy()
  assert.deepEqual(selections, ['cam1', null])
})

test('nothing is loaded while the page is hidden and old pictures are marked when it returns', async () => {
  const quiet = rig(NINE, { hidden: true })
  await pass(20_000, 1_000)
  assert.equal(quiet.calls.length, 0, 'a grid mounted hidden asks for nothing')
  assert.equal(quiet.see().paused, true)
  quiet.show(false)
  await settle()
  assert.equal(quiet.calls.length, 9)
  assert.equal(quiet.see().paused, false)
  quiet.grid.destroy()

  const { grid, calls, show, see, held, state, at, listeners } = rig()
  await settle()
  assert.equal(calls.length, 9)
  show(true)
  assert.equal(see().paused, true)
  await pass(45_000, 1_000)
  assert.equal(calls.length, 9, 'no refresh while hidden')
  assert.ok(see().cells.every((cell) => cell.status === 'stale'))
  state.answer = null
  show(false)
  assert.equal(see().paused, false)
  assert.equal(calls.length, 10, 'one load, not nine, when the page is shown again')
  assert.ok(see().cells.every((cell) => cell.status === 'stale' && cell.url !== null))
  // A load already out when the page is hidden is taken, and nothing follows it.
  show(true)
  held[0].resolve(jpeg())
  await settle()
  assert.equal(at('cam1').status, 'still')
  assert.equal(calls.length, 10)
  show(false)
  assert.equal(calls.length, 11)
  assert.equal(listeners.size, 1)
  grid.destroy()
  assert.equal(listeners.size, 0)
})

test('a picture that cannot be drawn is taken down, and only the one that failed', async () => {
  const { grid, at, revoked, calls } = rig(NINE.slice(0, 3))
  await settle()
  const url = at('cam2').url as string
  grid.failed('cam2', 'blob:synthetic/other')
  grid.failed('cam9', url)
  assert.equal(at('cam2').status, 'still')
  grid.failed('cam2', url)
  assert.deepEqual([at('cam2').status, at('cam2').url], ['unavailable', null])
  assert.deepEqual(revoked, [url])
  assert.equal(calls.length, 3, 'it is not asked again before its turn')
  await pass(REFRESH_MS)
  assert.equal(at('cam2').status, 'still')
  grid.destroy()
})

test('destroy releases every URL, stops every timer and ignores what arrives afterwards', async () => {
  const { grid, calls, held, created, revoked, selections, state, see } = rig(NINE, { answer: null })
  held[0].resolve(jpeg())
  await settle()
  assert.equal(created.length, 1)
  assert.equal(held.length, 2)
  grid.open('cam1')
  grid.destroy()
  assert.deepEqual(revoked, created)
  assert.deepEqual(selections, ['cam1', null])
  assert.ok(see().cells.every((cell) => cell.url === null && cell.status !== 'still' && cell.status !== 'stale'))
  assert.deepEqual([see().selected, see().expanded], [null, null])
  held[1].resolve(jpeg())
  await settle()
  await pass(HOME_IDLE_MS * 2, 10_000)
  grid.touch()
  grid.failed('cam1', created[0])
  assert.equal(grid.back(), false)
  assert.equal(calls.length, 2)
  assert.equal(created.length, 1, 'a late answer makes no URL')
  assert.deepEqual(selections, ['cam1', null])
  assert.equal(state.homes, 0)
})

test('page visibility is read from the document the grid is mounted in', () => {
  const listeners = new Map<string, EventListenerOrEventListenerObject>()
  const doc = {
    visibilityState: 'visible' as DocumentVisibilityState,
    addEventListener: (type: string, run: EventListenerOrEventListenerObject) => void listeners.set(type, run),
    removeEventListener: (type: string, run: EventListenerOrEventListenerObject) => {
      if (listeners.get(type) === run) listeners.delete(type)
    },
  }
  const visibility = documentVisibility(doc as unknown as Document)
  assert.equal(visibility.hidden(), false)
  doc.visibilityState = 'hidden'
  assert.equal(visibility.hidden(), true)
  let runs = 0
  const stop = visibility.subscribe(() => (runs += 1))
  assert.deepEqual([...listeners.keys()], ['visibilitychange'])
  ;(listeners.get('visibilitychange') as () => void)()
  assert.equal(runs, 1)
  stop()
  assert.equal(listeners.size, 0)
})

const camerasDir = new URL('./cameras/', import.meta.url)
const sourceOf = (name: string) => readFileSync(new URL(name, camerasDir), 'utf8')
const themeRoles = new Set(
  [...readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8').matchAll(/^\s*(--[a-z-]+):/gm)].map((match) => match[1]),
)

test('the component compiles clean, keeps its styles to itself and uses theme roles only', () => {
  const source = sourceOf('Cameras.svelte')
  const { warnings, css, js } = compile(source, { filename: 'Cameras.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  assert.ok(js.code.length > 0)
  assert.ok(css?.code)
  for (const rule of css.code.split('}').filter((part) => part.includes('{'))) {
    assert.match(rule.split('{')[0], /\.svelte-[a-z0-9]+/, `scoped selector: ${rule.split('{')[0].trim()}`)
  }
  const roles = [...css.code.matchAll(/var\((--[a-z-]+)/g)].map((match) => match[1])
  assert.ok(roles.length > 0)
  for (const role of roles) assert.ok(themeRoles.has(role), `${role} is a role app.css defines`)
  assert.doesNotMatch(css.code, /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|light-dark|color-mix|url\(|@import|@font-face/i)
  assert.doesNotMatch(css.code, /var\([^)]*,/, 'no fallback value')
  assert.doesNotMatch(css.code, /blur|backdrop-filter|opacity|transition|animation|@keyframes/)
  for (const declaration of css.code.matchAll(/(?:^|[;{\s])(color|background-color|border-color|border|background):\s*([^;}]+)/g)) {
    if (declaration[1] === 'border') assert.match(declaration[2], /var\(--/, declaration[0])
    else assert.match(declaration[2], /^var\(--[a-z-]+\)$/, declaration[0])
  }
  // Three equal columns and three equal rows, fixed in the stylesheet.
  assert.match(css.code, /grid-template:\s*repeat\(3, minmax\(0, 1fr\)\) \/ repeat\(3, minmax\(0, 1fr\)\)/)
})

test('the component keeps the agreed hooks, shows stills only and reaches for no runtime', () => {
  const source = sourceOf('Cameras.svelte')
  for (const hook of [
    'data-testid="cameras"',
    'data-testid="cameras-grid"',
    'data-testid="camera-{id}"',
    'data-testid="camera-back"',
    'data-testid="cameras-status-{id}"',
    'data-testid="cameras-expanded"',
    'data-testid="cameras-empty-{cell.index}"',
    'data-status={cell.status}',
    'data-status={shown.status}',
    '{#each view.cells as cell (cell.index)}',
    'onclick={() => grid?.open(id)}',
    'onclick={() => grid?.back()}>Back<',
    'onpointerdown={() => grid?.touch()}',
    'onerror={() => grid?.failed(id, url)}',
    '>{cell.label}<',
    '>{cell.note}<',
    '>{shown.label}<',
    '>{shown.note}<',
  ]) {
    assert.ok(source.includes(hook), `the component keeps ${hook}`)
  }
  assert.equal(source.match(/<button\b/g)?.length, 2, 'a camera button and Back')
  assert.equal(source.match(/type="button"/g)?.length, 2)
  // A picture is an <img> over an object URL the grid made: no stream, no player, no drawing surface.
  assert.equal(source.match(/<img\b/g)?.length, 2)
  assert.equal(source.match(/src=\{url\}/g)?.length, 2)
  assert.doesNotMatch(source, /<(?:video|canvas|iframe|picture|source|object|embed|audio|a|input|select|form|dialog)\b|\{@html|srcset/)
  const markup = source.slice(source.indexOf('</script>'), source.indexOf('<style>'))
  assert.doesNotMatch(markup, /\blive\b|stream|playing|entity|service/i)
  assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|requestAnimationFrame|Date\.now|localStorage|sessionStorage|callService|location|import\(|console\./)
  assert.doesNotMatch(source, /style=|bind:|PanelSession|runtime|createObjectURL|document\b/)
})

test('the grid stays test code: no transport or storage, and nothing in src imports it', () => {
  const allowed: Record<string, string[]> = {
    'camera-grid.ts': ['../../src/core/store.ts'],
    'mount.ts': ['svelte', './Cameras.svelte', './camera-grid.ts'],
    'Cameras.svelte': ['./camera-grid.ts'],
  }
  assert.deepEqual(readdirSync(camerasDir).sort(), Object.keys(allowed).sort())
  for (const [name, imports] of Object.entries(allowed)) {
    const source = sourceOf(name)
    assert.deepEqual([...source.matchAll(/from '([^']+)'/g)].map((match) => match[1]), imports, name)
    assert.doesNotMatch(source, /\bfetch\b|new WebSocket|XMLHttpRequest|EventSource|setInterval|requestAnimationFrame|localStorage|sessionStorage|callService|console\.|process\.env|https?:\/\//, name)
    // Only the policy module keeps time or makes a URL.
    if (name !== 'camera-grid.ts') assert.doesNotMatch(source, /setTimeout|Date\.now|createObjectURL/, name)
  }
  assert.match(
    sourceOf('mount.ts'),
    /^export function mountCameras\(target: Element, props: CamerasProps\): \(\) => Promise<void> \{$/m,
  )
  const policy = sourceOf('camera-grid.ts')
  assert.equal(policy.match(/createObjectURL/g)?.length, 1)
  assert.equal(policy.match(/revokeObjectURL/g)?.length, 1)

  const src = new URL('../src/', import.meta.url)
  const files = readdirSync(src, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile())
  assert.ok(files.length > 20)
  for (const entry of files) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|camera-grid|Cameras\.svelte|mountCameras/, `${entry.name} does not reach into the tests`)
  }
  assert.doesNotMatch(readFileSync(new URL('../index.html', import.meta.url), 'utf8'), /tests\/|camera/i)
})

test('destroy cancels the load deadline even when the loader never settles', () => {
  const pending: AbortSignal[] = []
  const active = new Set<unknown>()
  const grid = createCameraGrid({
    cameras: NINE,
    load: (_, signal) => {
      pending.push(signal)
      return new Promise<Blob>(() => {})
    },
    select: () => {},
    home: () => {},
    clock: {
      now: () => 0,
      setTimeout(run) {
        active.add(run)
        return run
      },
      clearTimeout(handle) {
        active.delete(handle)
      },
    },
  })
  assert.ok(active.size >= 2)
  grid.destroy()
  assert.equal(active.size, 0)
  assert.equal(pending[0].aborted, true)
})
