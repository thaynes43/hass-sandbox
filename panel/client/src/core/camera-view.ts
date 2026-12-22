import type { ReadOnlySessionState } from './session.ts'
import { bannerText } from './status.ts'
import { describe, type Entry } from './view-model.ts'

// Both the lazy grid and its text fallback use the same Home bindings.
// readView validated each opaque key, so none can contain a comma or slash.
export function cameraEntries(entries: readonly Entry[]) {
  return entries.filter(e => e.group === 'cameras' && e.kind === 'camera').slice(0, 9)
}

export function cameraDemand(rows: readonly Entry[], live: ReadOnlySessionState, epoch: number | null, visible: boolean) {
  if (!visible || !epoch || epoch !== live.epoch || live.viewId !== 'home' || bannerText(live)) return ''
  return rows.filter(e => e.state && describe(e, 0).tone !== 'na').map(e => e.key).join()
}

export interface CameraSelection {
  key: string
  gridKeys: string
}

// Stopping the watcher withdraws every key, including the playing camera.
// Keep its original demand while focused. Only the selected still refreshes.
export function cameraFeedKeys(available: string, selection: CameraSelection | null) {
  return selection && available.split(',').includes(selection.key) ? selection.gridKeys : available
}

const path = '/media/cameras'
const direct = { mode: 'same-origin', cache: 'no-store', redirect: 'error' } as const
const timeout = () => AbortSignal.timeout(10_000)

async function demand(epoch: number, keys: string[], signal: AbortSignal) {
  const response = await fetch(path, {
    ...direct, method: 'POST', signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ epoch, keys }),
  })
  await response.body?.cancel()
  return response
}

function getStill(epoch: number, key: string, signal: AbortSignal) {
  return fetch(path + '/' + key, {
    ...direct, signal, headers: { Accept: 'image/jpeg', 'X-Panel-Epoch': String(epoch) },
  })
}

// Same transport as the connected fixture. Read into a fixed-size buffer so
// even a misleading length cannot turn a still into an unbounded download.
async function still(epoch: number, key: string, signal: AbortSignal) {
  const { status, headers, body } = await getStill(epoch, key, signal)
  const size = Number(headers.get('content-length'))
  if (status !== 200 || headers.get('content-type') !== 'image/jpeg' || headers.has('content-encoding') ||
      headers.get('cache-control') !== 'no-store' || !Number.isInteger(size) || size < 4 || size > 300_000 || !body) {
    await body?.cancel()
    return
  }
  const bytes = new Uint8Array(size)
  let offset = 0
  for await (const chunk of body) {
    bytes.set(chunk, offset)
    offset += chunk.length
  }
  if (offset === size && bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255) {
    return new Blob([bytes], { type: 'image/jpeg' })
  }
}

// A release must finish before a quick reopen can declare its demand.
// The per-key interval likewise survives closing, hiding and changing epoch.
let pending = Promise.resolve()
const due = new Map<string, number>()

export function watchCameras(
  epoch: number, keys: string[], selected: () => string,
  publish: (frames: ReadonlyMap<string, string> | null) => void,
  setVideoEnabled: (enabled: boolean, wall: boolean) => void,
) {
  const controller = new AbortController()
  const { signal } = controller
  const request = () => AbortSignal.any([signal, timeout()])
  const pictures = new Map<string, string>()
  const expiry = new Map<string, ReturnType<typeof setTimeout>>()
  let timer: ReturnType<typeof setTimeout>
  let poller: AbortController | undefined
  let playback: AbortController | undefined
  let renewAt = 0
  let video = false
  let sent = false

  function replace(key: string, blob?: Blob) {
    clearTimeout(expiry.get(key))
    const old = pictures.get(key)
    if (old) URL.revokeObjectURL(old)
    pictures.set(key, blob ? URL.createObjectURL(blob) : '')
    if (signal.aborted) return
    if (blob) expiry.set(key, setTimeout(() => replace(key), 20_000))
    publish(new Map(pictures))
  }

  // One transfer at a time. Selection narrows refresh, never the binding.
  async function next(round: AbortSignal) {
    for (const key of keys) {
      const focus = selected()
      const now = performance.now()
      if ((focus && key !== focus) || (due.get(key) ?? 0) > now) continue
      due.set(key, now + 5000)
      renewAt = now + 25_000
      try {
        const blob = await still(epoch, key, AbortSignal.any([round, timeout()]))
        if (round.aborted) return
        replace(key, blob)
      } catch {
        if (round.aborted) return
        replace(key)
      }
    }
    timer = setTimeout(() => next(round), 5000)
  }

  // Pause even an in-flight JPEG while video is visible. A resumed poll
  // gets a fresh signal and still observes the per-key rate limit.
  function pause() {
    clearTimeout(timer)
    poller?.abort()
    poller = undefined
  }

  function setPlaying(playing: boolean) {
    if (signal.aborted || !sent) return
    if (playing && video) {
      pause()
      playback ??= new AbortController()
    } else if (!poller) {
      playback?.abort()
      playback = undefined
      poller = new AbortController()
      void next(poller.signal)
    }
  }

  // An admitted media GET renews the 150s grant. Activity can extend the
  // client idle deadline by 120s, so allow a new GET after 25s of playback.
  // No background refresh and no extra picture to decode or display.
  function activity() {
    const now = performance.now()
    if (!playback || signal.aborted || now < renewAt) return
    const key = selected() || keys[0]
    if (!key || !keys.includes(key) || (due.get(key) ?? 0) > now) return
    renewAt = now + 25_000
    due.set(key, now + 5000)
    void getStill(epoch, key, AbortSignal.any([playback.signal, timeout()]))
      .then(response => response.body?.cancel()).catch(() => {})
  }

  async function release() {
    if (sent) {
      sent = false
      await demand(epoch, [], timeout()).catch(() => {})
    }
  }

  pending = pending.then(async () => {
    if (signal.aborted) return
    sent = true
    try {
      const response = await demand(epoch, keys, request())
      sent = response.status === 204
      video = sent && response.headers.get('x-panel-camera-video') === '1'
      if (!signal.aborted) setVideoEnabled(video, video && response.headers.get('x-panel-camera-wall') === '1')
    } catch {
      // A lost reply may hide acceptance.
      await release()
    }
    if (signal.aborted) return
    publish(sent ? new Map() : null)
    setPlaying(false)
  })

  return {
    activity,
    setPlaying,
    failed(key: string, url = pictures.get(key)) {
      if (!signal.aborted && url === pictures.get(key)) replace(key)
    },
    stop() {
      if (signal.aborted) return
      controller.abort()
      playback?.abort()
      setVideoEnabled(false, false)
      pause()
      for (const key of keys) replace(key)
      pending = pending.then(release)
    },
  }
}
