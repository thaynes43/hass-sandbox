import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline photo frame (OP1198): shows one photo at a time from an injected
 * loader and keeps at most the next one ready. It is test code: nothing in
 * `src/` imports it, and it reaches no network, session or setting.
 */
export const ROTATE_MS = 15_000
/** A load or decode that takes longer than this counts as failed. */
export const LOAD_TIMEOUT_MS = 10_000

export interface FrameOptions {
  /** Opaque photo IDs, shown in this order and then again from the first. */
  ids: readonly string[]
  /** Honor abort on timeout, wake or teardown. A rejection, a timeout, an empty or non-Blob result is a failed load. */
  load: (id: string, signal: AbortSignal) => Promise<Blob>
  /** Called once, by the first touch of an idle frame. */
  home: () => void
  /** Idle frame: no manual buttons, and the first touch returns Home. */
  idle: boolean
}

/** What the frame needs from the page. Tests pass fakes; the default uses the document. */
export interface FrameEnv {
  createUrl(blob: Blob): string
  revokeUrl(url: string): void
  /** Resolves when the image behind `url` is decoded and rejects when it cannot be. */
  decode(url: string, signal: AbortSignal): Promise<void>
  visible(): boolean
  /** Calls `changed` whenever visibility may have changed. Returns the function that stops it. */
  watch(changed: () => void): () => void
}

/**
 * - `loading`: nothing has been shown yet.
 * - `ready`: `url` is the decoded photo for `id`.
 * - `unavailable`: the photo for `id` could not be loaded, or there are no photos. No photo is shown.
 */
export type FrameStatus = 'loading' | 'ready' | 'unavailable'

export interface FrameView {
  status: FrameStatus
  /** The photo this state is about. A shown `url` always belongs to this ID. */
  id: string | null
  url: string | null
  /** Whether the manual buttons do anything: not idle, and more than one photo. */
  canStep: boolean
}

export interface Frame {
  view: Readable<FrameView>
  next(): boolean
  previous(): boolean
  /** The first touch of an idle frame: calls `home` once and stops rotation. False when it did nothing. */
  wake(): boolean
  /** The shown image failed to render: stop showing it. */
  broken(url: string | null): void
  /** Stops everything and revokes every object URL, at once. */
  destroy(): void
}

interface Slot {
  index: number
  /** Null when the photo at `index` could not be loaded. */
  url: string | null
}

function pageEnv(): FrameEnv {
  return {
    createUrl: (blob) => URL.createObjectURL(blob),
    revokeUrl: (url) => URL.revokeObjectURL(url),
    async decode(url, signal) {
      const image = new Image()
      image.src = url
      const stop = () => image.removeAttribute('src')
      signal.addEventListener('abort', stop, { once: true })
      try {
        await image.decode()
      } finally {
        signal.removeEventListener('abort', stop)
      }
    },
    visible: () => document.visibilityState === 'visible',
    watch(changed) {
      document.addEventListener('visibilitychange', changed)
      return () => document.removeEventListener('visibilitychange', changed)
    },
  }
}

export function createFrame(options: FrameOptions, env: FrameEnv = pageEnv()): Frame {
  const ids = [...options.ids]
  const count = ids.length
  const store = writable<FrameView>({ status: 'loading', id: null, url: null, canStep: false })

  let current: Slot | null = null
  /** The next photo in order, already loaded. Only ever set while no load is running. */
  let ahead: Slot | null = null
  /** The position asked for that is not shown yet. */
  let goal: number | null = count > 0 ? 0 : null
  /** The one load that may be running. Its URL is revoked here on destroy. */
  let flight: { url: string | null; cancel: () => void } | null = null
  let pumping = false
  let closed = false
  let woken = false
  let timer: ReturnType<typeof setTimeout> | null = null

  const step = (from: number, by: number): number => (from + by + count) % count
  const release = (slot: Slot | null): void => {
    if (slot?.url) env.revokeUrl(slot.url)
  }

  function publish(): void {
    store.set({
      status: current ? (current.url ? 'ready' : 'unavailable') : goal === null ? 'unavailable' : 'loading',
      id: current ? ids[current.index] : null,
      url: current?.url ?? null,
      canStep: !closed && !options.idle && count > 1,
    })
  }

  /** One rotation timer at most. It runs only while a settled position is visible. */
  function arm(): void {
    if (timer !== null) clearTimeout(timer)
    timer = null
    if (closed || woken || count < 2 || !current || goal !== null || !env.visible()) return
    const from = current.index
    timer = setTimeout(() => {
      timer = null
      go(step(from, 1))
    }, ROTATE_MS)
  }

  function show(slot: Slot): void {
    release(current)
    current = slot
    goal = null
    publish()
    arm()
  }

  function go(index: number): void {
    if (closed || woken) return
    if (ahead?.index === index) {
      const slot = ahead
      ahead = null
      show(slot)
    } else {
      // The photo shown stays until the one asked for settles. The preloaded one makes room for it.
      release(ahead)
      ahead = null
      goal = current?.index === index ? null : index
      arm()
    }
    void pump()
  }

  /** Loads and decodes one photo. Never rejects, and leaves no URL behind unless it succeeds. */
  async function fetchSlot(index: number): Promise<Slot> {
    const controller = new AbortController()
    const { signal } = controller
    const cancelled = new Promise<boolean>((resolve) => {
      signal.addEventListener('abort', () => resolve(false), { once: true })
    })
    const cancel = () => {
      clearTimeout(deadline)
      controller.abort()
    }
    const deadline = setTimeout(cancel, LOAD_TIMEOUT_MS)
    const held: { url: string | null; cancel: () => void } = { url: null, cancel }
    flight = held
    const work = (async () => {
      const blob = await options.load(ids[index], signal)
      if (signal.aborted || closed || woken || !(blob instanceof Blob) || blob.size === 0) return false
      held.url = env.createUrl(blob)
      await env.decode(held.url, signal)
      return true
    })().catch(() => false)
    const loaded = await Promise.race([work, cancelled])
    clearTimeout(deadline)
    if (flight === held) flight = null
    if (!loaded && held.url) {
      env.revokeUrl(held.url)
      held.url = null
    }
    return { index, url: held.url }
  }

  /** Runs loads one after another: first the position asked for, then the next photo in order. */
  async function pump(): Promise<void> {
    if (pumping) return
    pumping = true
    while (!closed && !woken && env.visible()) {
      const index = goal ?? (current && !ahead && count > 1 ? step(current.index, 1) : null)
      if (index === null) break
      const slot = await fetchSlot(index)
      if (closed || woken) release(slot)
      else if (goal === index) show(slot)
      else if (goal === null && current && step(current.index, 1) === index) ahead = slot
      else release(slot)
    }
    pumping = false
  }

  function manual(by: number): boolean {
    if (closed || woken || options.idle || count < 2) return false
    go(step(goal ?? current?.index ?? 0, by))
    return true
  }

  const unwatch = env.watch(() => {
    if (closed) return
    arm()
    void pump()
  })
  publish()
  void pump()

  return {
    view: { subscribe: store.subscribe },
    next: () => manual(1),
    previous: () => manual(-1),
    wake() {
      if (closed || woken || !options.idle) return false
      woken = true
      flight?.cancel()
      arm()
      options.home()
      return true
    },
    broken(url) {
      if (closed || !url || current?.url !== url) return
      env.revokeUrl(url)
      current = { index: current.index, url: null }
      publish()
    },
    destroy() {
      if (closed) return
      closed = true
      flight?.cancel()
      arm()
      unwatch()
      release(current)
      release(ahead)
      if (flight?.url) env.revokeUrl(flight.url)
      if (flight) flight.url = null
      current = ahead = flight = null
      goal = null
      publish()
    },
  }
}
