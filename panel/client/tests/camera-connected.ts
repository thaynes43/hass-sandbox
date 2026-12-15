// Only the connected browser check imports this entry (OP1280).
import { mountCameras } from './cameras/mount.ts'
import { GRID_CELLS, LOAD_TIMEOUT_MS, MAX_STILL_BYTES, type CameraSource } from './cameras/camera-grid.ts'
import '../src/styles/app.css'

/**
 * The existing nine-cell still grid over the gateway's own camera routes. The
 * page origin is the only host: a still's address is this fixed path plus one
 * key that was checked when the view opened, so no caller can name a URL.
 * Nothing is stored, and nothing is asked for twice except by the grid's own
 * refresh.
 */
const PATH = '/media/cameras'
/** One path segment that needs no encoding and cannot leave the path. */
const KEY = /^[A-Za-z0-9_-]{1,64}$/
/** Canonical decimal, at most six digits. The byte limit is applied to the number. */
const LENGTH = /^[1-9][0-9]{0,5}$/
const MAX_LABEL = 80 // Same code-point limit as the connected camera binding.

/** Same origin only, never from a cache and never through a redirect. */
const DIRECT = { mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error' } as const

type Stop = () => Promise<void>

/** One view at a time: the gateway holds one demand for this page's session. */
let open = false

function refuse(what: string): never {
  throw new TypeError(`cameras: ${what}`)
}

function failed(what: string): Error {
  return new Error(`cameras: ${what}`)
}

/** One to nine descriptors with exactly an `id` and a `label`, each ID a plain key seen once. */
function checked(cameras: unknown): CameraSource[] {
  if (!Array.isArray(cameras) || cameras.length < 1 || cameras.length > GRID_CELLS) refuse('cameras')
  const kept: CameraSource[] = []
  const seen = new Set<string>()
  for (let index = 0; index < cameras.length; index += 1) {
    const camera: unknown = cameras[index]
    if (typeof camera !== 'object' || camera === null || Object.getPrototypeOf(camera) !== Object.prototype) {
      refuse('camera')
    }
    const names = Object.keys(camera)
    if (names.length !== 2 || !names.includes('id') || !names.includes('label')) refuse('camera')
    const { id, label } = camera as Record<string, unknown>
    if (typeof id !== 'string' || !KEY.test(id) || seen.has(id)) refuse('camera id')
    if (typeof label !== 'string' || label.length > MAX_LABEL * 2 || Array.from(label).length > MAX_LABEL || label.trim() === '') refuse('camera label')
    seen.add(id)
    kept.push({ id, label })
  }
  return kept
}

/** The address of the camera routes on the page's own origin. */
function routes(): string {
  const { origin, protocol } = window.location
  if ((protocol !== 'http:' && protocol !== 'https:') || typeof origin !== 'string' || !origin.startsWith(`${protocol}//`)) {
    refuse('page origin')
  }
  return origin + PATH
}

/** The answer came straight from the address asked, on this origin. */
function direct(response: Response, url: string): boolean {
  return response.type === 'basic' && !response.redirected && response.url === url
}

/** Gives up whatever body has not been read. */
function drop(response: Response): void {
  const { body } = response
  if (body && !body.locked) void body.cancel().catch(() => {})
}

/** Declares the keys this page shows under `epoch`. An empty list withdraws them. */
async function demand(url: string, epoch: number, keys: readonly string[], signal: AbortSignal): Promise<void> {
  const response = await fetch(url, {
    ...DIRECT,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ epoch, keys }),
    signal,
  })
  drop(response)
  if (!direct(response, url) || response.status !== 204) throw failed('demand refused')
}

function noStore(value: string | null): boolean {
  return (value ?? '').split(',').some((part) => part.trim().toLowerCase() === 'no-store')
}

/** How many bytes the answer says it carries, or null when it is not an acceptable still. */
function declared(response: Response, url: string): number | null {
  if (!direct(response, url) || response.status !== 200) return null
  const { headers } = response
  if (headers.get('content-type')?.trim().toLowerCase() !== 'image/jpeg') return null
  // An encoded body would make the declared length describe something other than the picture.
  if (headers.has('content-encoding') || !noStore(headers.get('cache-control'))) return null
  const text = headers.get('content-length') ?? ''
  if (!LENGTH.test(text)) return null
  const length = Number(text)
  return length <= MAX_STILL_BYTES ? length : null
}

/** One still. Status, type and length are checked before a byte is read, and the count after. */
async function still(url: string, epoch: number, signal: AbortSignal): Promise<Blob> {
  const response = await fetch(url, {
    ...DIRECT,
    method: 'GET',
    headers: { Accept: 'image/jpeg', 'X-Panel-Epoch': String(epoch) },
    signal,
  })
  const length = declared(response, url)
  if (length === null || !response.body) {
    drop(response)
    throw failed('still refused')
  }
  const reader = response.body.getReader()
  const chunks: Uint8Array<ArrayBuffer>[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > length) throw failed('still too long')
      chunks.push(value)
    }
  } catch (error) {
    void reader.cancel().catch(() => {})
    throw error
  }
  if (size !== length) throw failed('still too short')
  return new Blob(chunks, { type: 'image/jpeg' })
}

/**
 * Test hook (OP1280): declares demand for `cameras` under `epoch`, then mounts
 * the still grid under `target`. The promise settles once the gateway has
 * accepted the demand and the grid is mounted, with a `stop` that removes the
 * grid, aborts whatever is in flight and withdraws the demand. Every call of
 * `stop` returns the same promise. It rejects when the withdrawal was not
 * accepted, after the grid is gone.
 */
export async function openCameras(
  target: HTMLElement,
  epoch: number,
  cameras: { id: string; label: string }[],
  onHome: () => void,
): Promise<Stop> {
  if (!(target instanceof HTMLElement) || !target.isConnected || target.ownerDocument !== document) refuse('target')
  if (typeof epoch !== 'number' || !Number.isSafeInteger(epoch) || epoch < 1) refuse('epoch')
  const shown = checked(cameras)
  if (typeof onHome !== 'function') refuse('onHome')
  const url = routes()
  if (open) throw failed('already open')
  open = true

  const keys = shown.map((camera) => camera.id)
  const session = new AbortController()
  const withdraw = (): Promise<void> => demand(url, epoch, [], AbortSignal.timeout(LOAD_TIMEOUT_MS))
  let stopped = false
  let unmount: Stop

  try {
    await demand(url, epoch, keys, AbortSignal.any([session.signal, AbortSignal.timeout(LOAD_TIMEOUT_MS)]))
  } catch (error) {
    // A lost response can hide a successful subscription. Clear it before
    // allowing another view to open, without repeating the original request.
    await withdraw().catch(() => {})
    open = false
    throw error
  }
  try {
    if (!target.isConnected) throw failed('target removed')
    unmount = mountCameras(target, {
      cameras: shown,
      load(id, signal) {
        if (stopped || !keys.includes(id) || !(signal instanceof AbortSignal)) return Promise.reject(failed('still refused'))
        return still(`${url}/${id}`, epoch, AbortSignal.any([signal, session.signal]))
      },
      // The grid keeps the one selection itself. Demand stays the declared keys until the view stops.
      select: () => {},
      home: () => {
        if (!stopped) onHome()
      },
    })
  } catch (error) {
    stopped = true
    session.abort()
    await withdraw().catch(() => {})
    open = false
    throw error
  }

  let closing: Promise<void> | null = null
  const close = async (): Promise<void> => {
    stopped = true
    session.abort()
    const errors: unknown[] = []
    await unmount().catch((error: unknown) => errors.push(error))
    await withdraw().catch((error: unknown) => errors.push(error))
    open = false
    if (errors.length > 0) throw errors[0]
  }
  return () => (closing ??= close())
}

Object.assign(window, { openCameras })
