import { writable, type Readable } from '../../src/core/store.ts'

/**
 * Offline camera stills (OP1195): nine fixed cells over injected camera
 * descriptors and an injected loader that returns one JPEG per call. A cell
 * shows a still picture with its state, never a stream. It is test code:
 * nothing in `src/` imports it, and it opens no connection of its own.
 */
export const GRID_CELLS = 9
/** The least time between two requests for the same camera. */
export const REFRESH_MS = 5_000
/** A load that has not answered by now is given up, so one camera cannot hold up the rest. */
export const LOAD_TIMEOUT_MS = 10_000
/** A still this old that has not been replaced is marked as old. */
export const STALE_MS = 20_000
/** An expanded still returns to the grid after this long without a real interaction. */
export const SELECTION_IDLE_MS = 60_000
/** The view asks for Home after this long without a real interaction. */
export const HOME_IDLE_MS = 120_000
export const MAX_STILL_BYTES = 300_000

export interface CameraSource {
  id: string
  label: string
}

/**
 * - `empty`: the cell has no camera. It is not a button.
 * - `loading`: no still has arrived yet.
 * - `still`: the picture shown was requested less than `STALE_MS` ago.
 * - `stale`: the picture shown is older than that and has not been replaced.
 * - `unavailable`: the last load failed, timed out or was not a JPEG. No picture is shown.
 */
export type CameraStatus = 'empty' | 'loading' | 'still' | 'stale' | 'unavailable'

export const STATUS_NOTES: Readonly<Record<CameraStatus, string>> = {
  empty: 'No camera',
  loading: 'Loading',
  still: 'Still',
  stale: 'Old still',
  unavailable: 'Unavailable',
}

export interface CameraCell {
  index: number
  /** Null for a cell with no camera. */
  id: string | null
  label: string
  status: CameraStatus
  note: string
  /** An object URL this grid made and will revoke. Null whenever there is no picture to show. */
  url: string | null
  /** When the request for the picture shown was sent. */
  takenAt: number | null
}

export interface CameraGridView {
  /** Always `GRID_CELLS` cells, in the order given. */
  cells: readonly CameraCell[]
  selected: string | null
  /** The selected camera's cell, while one is expanded. */
  expanded: CameraCell | null
  /** True while nothing is being refreshed: the page is hidden or the view has asked for Home. */
  paused: boolean
}

export interface CameraClock {
  now(): number
  setTimeout(run: () => void, ms: number): unknown
  clearTimeout(handle: unknown): void
}

export interface CameraUrls {
  create(blob: Blob): string
  revoke(url: string): void
}

export interface CameraVisibility {
  hidden(): boolean
  subscribe(run: () => void): () => void
}

/** One still for one camera. Honor abort on timeout or teardown to keep only one transfer active. */
export type CameraLoad = (id: string, signal: AbortSignal) => Promise<Blob>

export interface CameraGridOptions {
  cameras: readonly CameraSource[]
  load: CameraLoad
  /** Told the one selected camera, and null when there is none. */
  select: (id: string | null) => void
  home: () => void
  clock?: CameraClock
  urls?: CameraUrls
  visibility?: CameraVisibility
}

export interface CameraGrid {
  readonly view: Readable<CameraGridView>
  /** Expands one camera. False for an ID the grid does not show. */
  open(id: string): boolean
  /** Returns to the grid. False when nothing is expanded. */
  back(): boolean
  /** A real interaction that is neither of the above, such as a touch on the view. */
  touch(): void
  /** The picture at `url` could not be drawn. */
  failed(id: string, url: string): void
  destroy(): void
}

const systemClock: CameraClock = {
  now: () => Date.now(),
  setTimeout: (run, ms) => setTimeout(run, ms),
  clearTimeout: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
}

const objectUrls: CameraUrls = {
  create: (blob) => URL.createObjectURL(blob),
  revoke: (url) => URL.revokeObjectURL(url),
}

const alwaysVisible: CameraVisibility = { hidden: () => false, subscribe: () => () => {} }

type VisibilityDocument = Pick<Document, 'visibilityState' | 'addEventListener' | 'removeEventListener'>

/** Page visibility of the document a grid is mounted in. */
export function documentVisibility(doc: VisibilityDocument): CameraVisibility {
  return {
    hidden: () => doc.visibilityState === 'hidden',
    subscribe(run) {
      doc.addEventListener('visibilitychange', run)
      return () => doc.removeEventListener('visibilitychange', run)
    },
  }
}

/** The first nine usable descriptors: a non-empty ID seen once. A missing label gets a plain one. */
export function gridCameras(cameras: readonly CameraSource[]): CameraSource[] {
  const kept: CameraSource[] = []
  const seen = new Set<string>()
  for (const camera of Array.isArray(cameras) ? (cameras as readonly unknown[]) : []) {
    if (kept.length === GRID_CELLS) break
    if (typeof camera !== 'object' || camera === null) continue
    const { id, label } = camera as Partial<CameraSource>
    if (typeof id !== 'string' || id === '' || seen.has(id)) continue
    seen.add(id)
    const text = typeof label === 'string' ? label.trim() : ''
    kept.push({ id, label: text === '' ? `Camera ${kept.length + 1}` : text })
  }
  return kept
}

function cell(index: number, camera: CameraSource | undefined, status: CameraStatus): CameraCell {
  return camera
    ? { index, id: camera.id, label: camera.label, status, note: STATUS_NOTES[status], url: null, takenAt: null }
    : { index, id: null, label: STATUS_NOTES.empty, status: 'empty', note: '', url: null, takenAt: null }
}

/** The grid before anything has loaded: nine cells and no picture. */
export function blankGrid(cameras: readonly CameraSource[]): CameraGridView {
  const kept = gridCameras(cameras)
  const cells = Array.from({ length: GRID_CELLS }, (_, index) => cell(index, kept[index], 'loading'))
  return { cells, selected: null, expanded: null, paused: false }
}

/** The blob as a JPEG, or null when it is not one. Only the first three bytes are read. */
export async function jpegOf(value: unknown): Promise<Blob | null> {
  if (!(value instanceof Blob) || value.size < 4 || value.size > MAX_STILL_BYTES) return null
  const type = value.type.toLowerCase()
  if (type !== '' && type !== 'image/jpeg') return null
  const head = new Uint8Array(await value.slice(0, 3).arrayBuffer())
  if (head[0] !== 0xff || head[1] !== 0xd8 || head[2] !== 0xff) return null
  return type === '' ? new Blob([value], { type: 'image/jpeg' }) : value
}

interface Slot {
  index: number
  id: string
  label: string
  status: Exclude<CameraStatus, 'empty'>
  url: string | null
  takenAt: number | null
  /** When the last request for this camera was sent. */
  startedAt: number | null
  /** A request for this camera has not answered yet, even if it was given up. */
  outstanding: boolean
}

export function createCameraGrid(options: CameraGridOptions): CameraGrid {
  const clock = options.clock ?? systemClock
  const urls = options.urls ?? objectUrls
  const visibility = options.visibility ?? alwaysVisible
  const slots: Slot[] = gridCameras(options.cameras).map((camera, index) => ({
    index,
    id: camera.id,
    label: camera.label,
    status: 'loading',
    url: null,
    takenAt: null,
    startedAt: null,
    outstanding: false,
  }))
  const byId = new Map(slots.map((slot) => [slot.id, slot]))

  let selected: string | null = null
  let published: string | null = null
  let destroyed = false
  /** The view asked for Home and nothing has been touched since. */
  let left = false
  /** One load is being waited for. */
  let busy = false
  let cursor = 0
  let transfer: AbortController | null = null
  let loadTimer: unknown = null
  let refreshTimer: unknown = null
  let staleTimer: unknown = null
  let selectionTimer: unknown = null
  let homeTimer: unknown = null

  const snapshot = (): CameraGridView => {
    const cells = Array.from({ length: GRID_CELLS }, (_, index): CameraCell => {
      const slot = slots[index]
      if (!slot) return cell(index, undefined, 'empty')
      const { id, label, status, url, takenAt } = slot
      return { index, id, label, status, note: STATUS_NOTES[status], url, takenAt }
    })
    const expanded = selected === null ? null : (cells.find((entry) => entry.id === selected) ?? null)
    return { cells, selected, expanded, paused: left || visibility.hidden() }
  }
  const view = writable<CameraGridView>(snapshot())

  const stop = (handle: unknown): null => {
    if (handle !== null) clock.clearTimeout(handle)
    return null
  }

  /** Marks every picture that has grown old and wakes again when the next one will. */
  function sweep(): void {
    staleTimer = stop(staleTimer)
    if (destroyed) return
    const now = clock.now()
    let soonest = Infinity
    for (const slot of slots) {
      if (slot.status !== 'still' || slot.takenAt === null) continue
      const at = slot.takenAt + STALE_MS
      if (at <= now) slot.status = 'stale'
      else soonest = Math.min(soonest, at)
    }
    if (soonest < Infinity) staleTimer = clock.setTimeout(publish, soonest - now)
  }

  function publish(): void {
    if (destroyed) return
    sweep()
    view.set(snapshot())
  }

  function release(slot: Slot): void {
    const { url } = slot
    slot.url = null
    slot.takenAt = null
    if (url === null) return
    try {
      urls.revoke(url)
    } catch {
      // Nothing more can be done for a URL the page refuses to release.
    }
  }

  function fail(slot: Slot): void {
    release(slot)
    slot.status = 'unavailable'
  }

  function accept(slot: Slot, blob: Blob, startedAt: number): void {
    let url: string
    try {
      url = urls.create(blob)
    } catch {
      fail(slot)
      return
    }
    release(slot)
    slot.url = url
    slot.takenAt = startedAt
    slot.status = 'still'
  }

  function begin(slot: Slot): void {
    const startedAt = clock.now()
    busy = true
    slot.outstanding = true
    slot.startedAt = startedAt
    cursor = (slot.index + 1) % slots.length
    const controller = new AbortController()
    transfer = controller
    let waiting = true
    /** Ends the wait once, whether by an answer or by the time limit. */
    const settle = (blob: Blob | null): void => {
      if (!waiting) return
      waiting = false
      transfer = null
      loadTimer = stop(loadTimer)
      busy = false
      if (destroyed) return
      if (blob) accept(slot, blob, startedAt)
      else fail(slot)
      publish()
      pump()
    }
    loadTimer = clock.setTimeout(() => {
      controller.abort()
      settle(null)
    }, LOAD_TIMEOUT_MS)
    const answered = (blob: Blob | null): void => {
      slot.outstanding = false
      // An answer that comes after the wait was given up is dropped: how old it is cannot be known.
      if (waiting) settle(blob)
      else pump()
    }
    let request: Promise<Blob>
    try {
      request = Promise.resolve(options.load(slot.id, controller.signal))
    } catch {
      request = Promise.reject(new Error('load failed'))
    }
    request.then(jpegOf).then(answered, () => answered(null))
  }

  /** Starts the next due load, or waits for the first one that will be due. Never more than one at a time. */
  function pump(): void {
    if (destroyed || left || busy || visibility.hidden()) return
    refreshTimer = stop(refreshTimer)
    const now = clock.now()
    let soonest = Infinity
    for (let step = 0; step < slots.length; step += 1) {
      const slot = slots[(cursor + step) % slots.length]
      // While one camera is expanded, the eight that are not shown are left alone.
      if (slot.outstanding || (selected !== null && slot.id !== selected)) continue
      const due = slot.startedAt === null ? now : slot.startedAt + REFRESH_MS
      if (due <= now) {
        begin(slot)
        return
      }
      soonest = Math.min(soonest, due)
    }
    if (soonest < Infinity) refreshTimer = clock.setTimeout(pump, soonest - now)
  }

  function emit(id: string | null): void {
    if (published === id) return
    published = id
    try {
      options.select(id)
    } catch {
      // A listener that throws does not change what is selected here.
    }
  }

  function setSelected(id: string | null): void {
    if (selected === id) return
    // The old selection is withdrawn before a new one is announced, so there is never more than one.
    if (selected !== null) emit(null)
    selected = id
    if (id !== null) emit(id)
  }

  function arm(): void {
    selectionTimer = stop(selectionTimer)
    homeTimer = stop(homeTimer)
    if (destroyed) return
    if (selected !== null) {
      selectionTimer = clock.setTimeout(() => {
        selectionTimer = null
        setSelected(null)
        publish()
        pump()
      }, SELECTION_IDLE_MS)
    }
    homeTimer = clock.setTimeout(() => {
      homeTimer = null
      selectionTimer = stop(selectionTimer)
      refreshTimer = stop(refreshTimer)
      setSelected(null)
      left = true
      publish()
      try {
        options.home()
      } catch {
        // The view has stopped refreshing either way.
      }
    }, HOME_IDLE_MS)
  }

  /** Only a person's action comes here. A load, a timer or a visibility change never does. */
  function interacted(): void {
    left = false
    arm()
    publish()
    pump()
  }

  const unsubscribe = visibility.subscribe(() => {
    if (destroyed) return
    if (visibility.hidden()) refreshTimer = stop(refreshTimer)
    publish()
    pump()
  })

  arm()
  publish()
  pump()

  return {
    view,
    open(id) {
      if (destroyed || !byId.has(id)) return false
      setSelected(id)
      interacted()
      return true
    },
    back() {
      if (destroyed || selected === null) return false
      setSelected(null)
      interacted()
      return true
    },
    touch() {
      if (!destroyed) interacted()
    },
    failed(id, url) {
      const slot = byId.get(id)
      if (destroyed || !slot || slot.url !== url) return
      fail(slot)
      publish()
    },
    destroy() {
      if (destroyed) return
      setSelected(null)
      destroyed = true
      transfer?.abort()
      transfer = null
      loadTimer = stop(loadTimer)
      refreshTimer = stop(refreshTimer)
      staleTimer = stop(staleTimer)
      selectionTimer = stop(selectionTimer)
      homeTimer = stop(homeTimer)
      unsubscribe()
      for (const slot of slots) {
        release(slot)
        slot.status = 'unavailable'
      }
      view.set(snapshot())
    },
  }
}
