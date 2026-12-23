import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import { flush, read } from './helpers.ts'
import { LOAD_TIMEOUT_MS, ROTATE_MS, createFrame, type FrameEnv } from './frame/frame.ts'

// Offline photo frame (OP1198). Every ID and photo here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }))
afterEach(() => mock.timers.reset())

const IDS: readonly string[] = ['p-a', 'p-b', 'p-c']

/** A frame over a loader the test answers by hand and a page that only counts object URLs. */
function rig(ids: readonly string[] = IDS, { idle = false, visible = true, undecodable = [] as string[] } = {}) {
  const owner = new WeakMap<Blob, string>()
  const active = new Set<string>()
  const asked: string[] = []
  const waiting: { id: string; resolve: (blob: Blob) => void; reject: (error: Error) => void }[] = []
  const watchers = new Set<() => void>()
  const peak = { urls: 0, loads: 0, decodes: 0 }
  let made = 0
  let decoding = 0
  let homes = 0

  const env: FrameEnv = {
    createUrl(blob) {
      const url = `blob:frame/${owner.get(blob)}#${++made}`
      active.add(url)
      peak.urls = Math.max(peak.urls, active.size)
      return url
    },
    revokeUrl(url) {
      assert.ok(active.delete(url), `${url} is revoked once, and only after it was made`)
    },
    async decode(url) {
      peak.decodes = Math.max(peak.decodes, ++decoding)
      await Promise.resolve()
      decoding -= 1
      if (undecodable.some((id) => url.includes(`/${id}#`))) throw new Error('undecodable')
    },
    visible: () => visible,
    watch(changed) {
      watchers.add(changed)
      return () => void watchers.delete(changed)
    },
  }
  const signals: AbortSignal[] = []
  const load = (id: string, signal: AbortSignal) =>
    new Promise<Blob>((resolve, reject) => {
      signals.push(signal)
      asked.push(id)
      waiting.push({ id, resolve, reject })
      peak.loads = Math.max(peak.loads, waiting.length)
    })
  const frame = createFrame({ ids, load, home: () => void (homes += 1), idle }, env)

  const take = (id: string) => {
    const index = waiting.findIndex((entry) => entry.id === id)
    assert.notEqual(index, -1, `${id} is being loaded`)
    return waiting.splice(index, 1)[0]
  }
  const photo = (id: string, text = id): Blob => {
    const blob = new Blob([text])
    owner.set(blob, id)
    return blob
  }
  return {
    frame,
    peak,
    active,
    asked,
    watchers,
    signals,
    homes: () => homes,
    /** Answers the load of `id` with a photo. */
    async give(id: string, blob: unknown = photo(id)) {
      take(id).resolve(blob as Blob)
      await flush()
    },
    async fail(id: string) {
      take(id).reject(new Error('unavailable'))
      await flush()
    },
    async tick(ms: number) {
      mock.timers.tick(ms)
      await flush()
    },
    async setVisible(next: boolean) {
      visible = next
      for (const changed of [...watchers]) changed()
      await flush()
    },
    /** Status and ID shown. It also holds every state to the rule that a shown URL is live and belongs to that ID. */
    see() {
      const { status, id, url } = read(frame.view)
      assert.equal(url !== null, status === 'ready')
      if (url) assert.ok(active.has(url) && url.includes(`/${id}#`), `${url} is the live photo for ${id}`)
      return [status, id]
    },
  }
}

test('rotates in order every fifteen seconds with one photo shown and at most the next one ready', async () => {
  const { frame, peak, active, asked, give, tick, see } = rig()
  assert.deepEqual(see(), ['loading', null])
  assert.deepEqual(asked, ['p-a'], 'only the first photo is asked for')

  await give('p-a')
  assert.deepEqual(see(), ['ready', 'p-a'])
  assert.deepEqual(asked, ['p-a', 'p-b'], 'the next photo is loaded only after the first is shown')
  await give('p-b')
  assert.equal(active.size, 2)
  assert.deepEqual(asked, ['p-a', 'p-b'], 'nothing is loaded beyond the next photo')

  await tick(ROTATE_MS - 1)
  assert.deepEqual(see(), ['ready', 'p-a'])
  await tick(1)
  assert.deepEqual(see(), ['ready', 'p-b'])
  assert.equal(active.size, 1, 'the photo that left is revoked in the same step')
  await give('p-c')
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['ready', 'p-c'])

  // After the last photo the first comes again, loaded afresh.
  await give('p-a')
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['ready', 'p-a'])
  assert.deepEqual(asked, ['p-a', 'p-b', 'p-c', 'p-a', 'p-b'])
  assert.deepEqual(peak, { urls: 2, loads: 1, decodes: 1 })
  frame.destroy()
})

test('a step to the photo still being loaded waits for that load and then starts a full interval', async () => {
  const { frame, peak, asked, give, tick, see } = rig()
  await give('p-a')
  assert.equal(frame.next(), true)
  await tick(LOAD_TIMEOUT_MS - 1)
  assert.deepEqual(see(), ['ready', 'p-a'], 'the photo shown stays until the one asked for settles')
  assert.deepEqual(asked, ['p-a', 'p-b'], 'the load under way is used, not started again')

  await give('p-b')
  assert.deepEqual(see(), ['ready', 'p-b'])
  await give('p-c')
  await tick(ROTATE_MS - 1)
  assert.deepEqual(see(), ['ready', 'p-b'])
  await tick(1)
  assert.deepEqual(see(), ['ready', 'p-c'])
  assert.deepEqual(peak, { urls: 2, loads: 1, decodes: 1 })
  frame.destroy()
})

test('manual steps go either way, one load at a time, and restart the interval', async () => {
  const { frame, peak, active, asked, give, tick, see } = rig()
  assert.equal(read(frame.view).canStep, true)
  await give('p-a')
  await give('p-b')

  // Next takes the photo that is already loaded.
  await tick(ROTATE_MS - 1)
  assert.equal(frame.next(), true)
  assert.deepEqual(see(), ['ready', 'p-b'])
  await flush()
  await give('p-c')
  await tick(ROTATE_MS - 1)
  assert.deepEqual(see(), ['ready', 'p-b'], 'the step started a new interval')

  // Previous gives up the photo ahead, keeps showing the current one and loads the earlier one.
  assert.equal(active.size, 2)
  assert.equal(frame.previous(), true)
  assert.equal(active.size, 1)
  assert.deepEqual(see(), ['ready', 'p-b'])
  await flush()
  assert.equal(asked.at(-1), 'p-a')
  await tick(LOAD_TIMEOUT_MS - 1)
  assert.deepEqual(see(), ['ready', 'p-b'], 'the photo shown stays while the step is being loaded')
  await give('p-a')
  assert.deepEqual(see(), ['ready', 'p-a'])

  // Two quick presses land two photos on. The load they overtook is dropped when it arrives.
  assert.deepEqual(asked.slice(-2), ['p-a', 'p-b'])
  frame.next()
  frame.next()
  assert.deepEqual(see(), ['ready', 'p-a'])
  await give('p-b')
  assert.deepEqual(see(), ['ready', 'p-a'])
  assert.equal(active.size, 1)
  await give('p-c')
  assert.deepEqual(see(), ['ready', 'p-c'])

  // A press and its opposite ask for the photo already shown.
  frame.previous()
  frame.next()
  await flush()
  assert.deepEqual(see(), ['ready', 'p-c'])
  assert.deepEqual(peak, { urls: 2, loads: 1, decodes: 1 })
  frame.destroy()

  const single = rig(['p-a'])
  await single.give('p-a')
  assert.deepEqual([single.frame.next(), single.frame.previous(), read(single.frame.view).canStep], [false, false, false])
  await single.tick(ROTATE_MS * 2)
  assert.deepEqual(single.asked, ['p-a'], 'one photo is neither rotated nor loaded again')
  single.frame.destroy()
})

test('a photo that cannot be loaded is shown as unavailable, never as another photo, and steps still work', async () => {
  const { frame, peak, active, asked, give, fail, tick, see } = rig(['p-a', 'p-b', 'p-c', 'p-d', 'p-e'], { undecodable: ['p-d'] })
  await give('p-a')
  await fail('p-b')
  assert.deepEqual(see(), ['ready', 'p-a'], 'a failed photo ahead does not disturb the one shown')
  assert.deepEqual(asked, ['p-a', 'p-b'], 'a failure is not retried at once')

  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['unavailable', 'p-b'])
  assert.equal(active.size, 0, 'the earlier photo is not kept under the new ID')
  assert.equal(read(frame.view).canStep, true)

  // An empty result, a result that is not a photo and a photo that cannot be decoded all fail the same way.
  await give('p-c', new Blob([]))
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['unavailable', 'p-c'])
  await give('p-d')
  assert.equal(active.size, 0, 'the URL of an undecodable photo is revoked')
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['unavailable', 'p-d'])
  await give('p-e', { size: 4 })
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['unavailable', 'p-e'])

  // Rotation carries on to a photo that loads, and a manual step out of a failure works.
  await give('p-a')
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['ready', 'p-a'])
  await fail('p-b')
  assert.equal(frame.previous(), true)
  await flush()
  await fail('p-e')
  assert.deepEqual(see(), ['unavailable', 'p-e'], 'a failed step leaves no photo rather than the old one')
  assert.equal(active.size, 0)
  assert.equal(frame.next(), true)
  await flush()
  await give('p-a')
  assert.deepEqual(see(), ['ready', 'p-a'])

  // The shown image failing to render ends the same way. A URL that is not the one shown changes nothing.
  frame.broken('blob:frame/other#0')
  assert.deepEqual(see(), ['ready', 'p-a'])
  frame.broken(read(frame.view).url)
  assert.deepEqual(see(), ['unavailable', 'p-a'])
  assert.deepEqual(peak, { urls: 1, loads: 1, decodes: 1 })
  frame.destroy()
  assert.equal(active.size, 0)
})

test('a load that never answers times out, and its late answer makes no URL', async () => {
  const { frame, active, asked, give, tick, see, signals } = rig(['p-a', 'p-b'])
  await tick(LOAD_TIMEOUT_MS - 1)
  assert.deepEqual(see(), ['loading', null])
  await tick(1)
  assert.deepEqual(see(), ['unavailable', 'p-a'])
  assert.deepEqual(asked, ['p-a', 'p-b'])
  assert.deepEqual(signals.map(s => s.aborted), [true, false])
  await give('p-a')
  assert.deepEqual(see(), ['unavailable', 'p-a'])
  assert.equal(active.size, 0)
  frame.destroy()
  assert.ok(signals[1].aborted)

  const empty = rig([])
  assert.deepEqual(empty.see(), ['unavailable', null])
  assert.deepEqual([empty.frame.next(), empty.frame.previous(), read(empty.frame.view).canStep], [false, false, false])
  await empty.tick(ROTATE_MS * 2)
  assert.deepEqual(empty.asked, [])
  empty.frame.destroy()
})

test('the first touch of an idle frame returns Home once and the frame does nothing more', async () => {
  const { frame, active, asked, homes, give, tick, see } = rig(IDS, { idle: true })
  await give('p-a')
  await give('p-b')
  assert.deepEqual([read(frame.view).canStep, frame.next(), frame.previous()], [false, false, false])
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['ready', 'p-b'], 'an idle frame still rotates')

  assert.equal(frame.wake(), true)
  assert.equal(frame.wake(), false)
  assert.equal(homes(), 1)
  // Only `home` was called: no further load, rotation or step follows the touch.
  const before = [...asked]
  await give('p-c')
  await tick(ROTATE_MS * 3)
  assert.deepEqual(see(), ['ready', 'p-b'])
  assert.deepEqual(asked, before)
  assert.equal(active.size, 1, 'a load that was under way when touched makes no URL')
  frame.destroy()
  assert.equal(active.size, 0)

  const viewer = rig()
  assert.equal(viewer.frame.wake(), false)
  assert.equal(viewer.homes(), 0, 'a frame that is not idle never goes Home by itself')
  viewer.frame.destroy()
})

test('a hidden page suspends rotation and loading, and a visible one starts a full interval', async () => {
  const { frame, peak, asked, give, tick, setVisible, see } = rig()
  await give('p-a')
  await give('p-b')
  await tick(ROTATE_MS - 1)
  await setVisible(false)
  await tick(ROTATE_MS * 4)
  assert.deepEqual(see(), ['ready', 'p-a'])
  assert.deepEqual(asked, ['p-a', 'p-b'])

  await setVisible(true)
  await tick(ROTATE_MS - 1)
  assert.deepEqual(see(), ['ready', 'p-a'])
  await tick(1)
  assert.deepEqual(see(), ['ready', 'p-b'])

  // Hidden while the next photo is on its way: it is kept when it arrives, and nothing follows it.
  await setVisible(false)
  await give('p-c')
  await tick(ROTATE_MS * 2)
  assert.deepEqual(see(), ['ready', 'p-b'])
  assert.deepEqual(asked, ['p-a', 'p-b', 'p-c'])
  await setVisible(true)
  await tick(ROTATE_MS)
  assert.deepEqual(see(), ['ready', 'p-c'])
  assert.deepEqual(peak, { urls: 2, loads: 1, decodes: 1 })
  frame.destroy()

  // Mounted while hidden: nothing is loaded until the page shows.
  const hidden = rig(IDS, { visible: false })
  await hidden.tick(ROTATE_MS)
  assert.deepEqual(hidden.asked, [])
  await hidden.setVisible(true)
  assert.deepEqual(hidden.asked, ['p-a'])
  hidden.frame.destroy()
})

test('destroy revokes every URL at once, stops the timer and ignores what arrives later', async () => {
  const { frame, active, asked, watchers, give, tick, see } = rig()
  await give('p-a')
  await give('p-b')
  assert.equal(active.size, 2)
  frame.destroy()
  assert.equal(active.size, 0, 'the shown and the preloaded photo are both revoked')
  assert.equal(watchers.size, 0)
  assert.deepEqual(see(), ['unavailable', null])
  assert.equal(read(frame.view).canStep, false)
  assert.deepEqual([frame.next(), frame.previous(), frame.wake()], [false, false, false])
  await tick(ROTATE_MS * 3)
  assert.deepEqual(asked, ['p-a', 'p-b'])
  frame.destroy()

  // Destroyed while a load is in flight: its answer makes no URL.
  const loading = rig()
  loading.frame.destroy()
  assert.ok(loading.signals[0].aborted)
  await loading.give('p-a')
  assert.deepEqual([loading.active.size, loading.peak.urls], [0, 0])

  // Destroyed while a photo is being decoded: its URL is revoked then, not when the decode ends.
  const decoding = rig()
  const blob = new Blob(['p-a'])
  decoding.frame.view.subscribe(() => undefined)
  void decoding.give('p-a', blob)
  await Promise.resolve()
  await Promise.resolve()
  assert.equal(decoding.active.size, 1)
  decoding.frame.destroy()
  assert.equal(decoding.active.size, 0)
  await flush()
  assert.deepEqual([decoding.active.size, decoding.peak.urls], [0, 1])
  assert.deepEqual(decoding.see(), ['unavailable', null])
})

test('the component compiles clean on theme roles, keeps the agreed hooks and stays test code', () => {
  const dir = new URL('./frame/', import.meta.url)
  const sources = Object.fromEntries(readdirSync(dir).map((name) => [name, readFileSync(new URL(name, dir), 'utf8')]))
  assert.deepEqual(Object.keys(sources).sort(), ['Frame.svelte', 'frame.ts', 'mount.ts'])
  for (const [name, source] of Object.entries(sources)) {
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setInterval|Storage\b|callService|console\.|https?:\/\/|\{@html|runtime|autoplay|<video|<audio/, name)
    assert.doesNotMatch(source, /from '(?!svelte'|\.\/|\.\.\/\.\.\/src\/core\/store\.ts')/, `${name} imports only Svelte, its own folder and the store`)
  }
  assert.match(sources['mount.ts'], /export function mountFrame\(target: Element, props: FrameProps\): \(\) => Promise<void>/)
  assert.match(sources['frame.ts'], /ids: readonly string\[\]\n[^}]*load: \(id: string, signal: AbortSignal\) => Promise<Blob>\n[^}]*home: \(\) => void\n[^}]*idle: boolean\n\}/)
  assert.equal(sources['frame.ts'].match(/createObjectURL/g)?.length, 1, 'object URLs are made in one place')

  const component = sources['Frame.svelte']
  for (const hook of ['data-testid="frame-photo"', 'data-testid="frame-next"', 'data-testid="frame-previous"', 'data-testid="frame-wake"', 'disabled={!view.canStep}', '{#key view.url}']) {
    assert.equal(component.split(hook).length - 1, hook.startsWith('disabled') ? 2 : 1, hook)
  }
  // The idle surface and the manual buttons are never rendered together, and one image element exists at a time.
  assert.match(component, /\{#if idle\}[\s\S]*frame-wake[\s\S]*\{:else\}[\s\S]*frame-previous[\s\S]*frame-next[\s\S]*\{\/if\}/)
  assert.equal(component.match(/<img\b/g)?.length, 1)
  assert.match(component, /ontouchend=\{\(event\) => \{\s*event\.preventDefault\(\)\s*frame\?\.wake\(\)/)
  const { warnings, css } = compile(component, { filename: 'Frame.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  const app = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const roles = [...(css?.code ?? '').matchAll(/var\((--[a-z-]+)\)/g)].map((match) => match[1])
  assert.ok(roles.length > 10)
  for (const role of roles) assert.ok(app.includes(`${role}:`), `${role} is a theme role`)
  assert.doesNotMatch(css?.code ?? '', /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|color-mix|var\([^)]*,|transition|animation/i)

  const src = new URL('../src/', import.meta.url)
  for (const entry of readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    if (entry.name === 'camera-view.ts' && entry.parentPath.endsWith('/src/core')) {
      assert.equal(text.match(/createObjectURL/g)?.length, 1)
      assert.ok(text.includes('URL.createObjectURL(blob)'))
    } else if (entry.name === 'camera-video.ts' && entry.parentPath.endsWith('/src/views')) {
      assert.equal(text.match(/createObjectURL/g)?.length, 1)
      assert.ok(text.includes('URL.createObjectURL(source)'))
    } else if (entry.name === 'carousel.ts' && entry.parentPath.endsWith('/src/core')) {
      assert.equal(text.match(/createObjectURL/g)?.length, 1)
      assert.ok(text.includes('URL.createObjectURL(image)'))
    } else if (entry.name !== 'Photo.svelte') assert.doesNotMatch(text, /createObjectURL/)
    assert.doesNotMatch(text, /tests\/|mountFrame|createFrame/, `${entry.name} does not reach into the tests`)
  }
})
