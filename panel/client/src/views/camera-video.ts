export type CameraPhase = 'idle' | 'starting' | 'playing' | 'stalled' | 'failed'
const validKey = (key: unknown) => typeof key === 'string' && /^[\w-]{1,64}$/.test(key)
const visible = () => !document.hidden && document.visibilityState === 'visible'
const playbackTimeout = 18_000
const cooldown = 300_000
const recoveryKey = 'panel-camera-recovery'
let nextRecovery = 0

// Share the watchdog cooldown across wall/focus changes. Store only a time,
// never camera keys, epochs or media. Restricted displays can use memory alone.
function coolingDown() {
  if (performance.now() < nextRecovery) return true
  try {
    const last = Number(window.localStorage.getItem(recoveryKey))
    const age = Date.now() - last
    return Number.isSafeInteger(last) && last > 0 && age >= 0 && age < cooldown
  } catch {
    return false
  }
}

// One view owns one request, one SourceBuffer and one object URL. The parent
// keeps the still underneath until play() confirms playback.
export function playCamera(
  video: HTMLVideoElement, target: string | readonly string[], epoch: number,
  show: (state: CameraPhase) => void, switching = false,
) {
  // Retain the exact admitted order even if the calling view replaces its list.
  const requested = Array.isArray(target) ? [...target] : target
  const opened = performance.now()
  const deadline = opened + 300_000 // A recovery cannot extend the original live output.
  let attempt: AbortController
  let timer: ReturnType<typeof setTimeout>
  let done = false
  function finish(state: 'idle' | 'failed') {
    if (done) return
    done = true
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', stop)
    attempt.abort()
    show(state)
  }
  const stop = () => finish('idle')
  const fail = () => finish('failed')

  function recover() {
    if (done || !visible()) return stop()
    const remaining = deadline - performance.now()
    // Avoid starting a stream that would need a sub-second stop timer.
    if (remaining < 1000 || coolingDown()) return fail()
    nextRecovery = performance.now() + cooldown
    try {
      window.localStorage.setItem(recoveryKey, String(Date.now()))
    } catch { /* the in-memory deadline still applies */ }
    timer = setTimeout(fail, remaining)
    start(true)
  }

  function start(retry: boolean) {
    attempt = new AbortController()
    show('starting')
    connect(video, requested, epoch, attempt.signal, switching && !retry, state => {
      if (state === 'playing') return show(state)
      if (state === 'failed' || retry || coolingDown()) return fail()
      // Release the slot at the existing 18s cutoff. Wait on stills for
      // 30s without progress and at least 45s since this player opened.
      const now = performance.now()
      const due = Math.max(opened + 45_000, now + 30_000 - playbackTimeout)
      if (due >= deadline) return fail()
      attempt.abort()
      timer = setTimeout(recover, due - now)
      show('stalled')
    })
  }

  if (!visible()) return () => {}
  document.addEventListener('visibilitychange', stop)
  start(false)
  return stop
}

function connect(
  video: HTMLVideoElement, target: string | readonly string[], epoch: number,
  signal: AbortSignal, switching: boolean, report: (state: 'playing' | 'stalled' | 'failed') => void,
) {
  let url = ''
  let pending = 0
  let timer: ReturnType<typeof setTimeout>

  signal.addEventListener('abort', () => {
    clearTimeout(timer)
    if (url) {
      URL.revokeObjectURL(url)
      video.removeAttribute('src')
      video.load()
    }
  }, { once: true })
  const fail = () => { if (!signal.aborted) report('failed') }

  function watchPlayback() {
    let last = video.currentTime
    if (!Number.isFinite(last) || last < 0) return fail()
    let advanced = false
    function stalled() {
      // A missing event alone does not establish a freeze. Only retry when
      // the clock is still at the last observed playback position.
      if (!advanced || video.currentTime !== last || video.paused || video.ended || video.seeking || !visible()) return fail()
      report('stalled')
    }
    clearTimeout(timer)
    timer = setTimeout(stalled, playbackTimeout)
    video.addEventListener('timeupdate', () => {
      const time = video.currentTime
      if (!Number.isFinite(time) || time < 0) return fail()
      if (time <= last || video.paused || video.ended || video.seeking) return
      last = time
      advanced = true
      pending = 0
      clearTimeout(timer)
      timer = setTimeout(stalled, playbackTimeout)
    }, { signal })
    report('playing')
  }
  function once(target: EventTarget, event: string) {
    return new Promise<void>((resolve) => {
      target.addEventListener(event, () => resolve(), { once: true, signal })
    })
  }

  async function stream() {
    if (!globalThis.MediaSource || !Number.isSafeInteger(epoch) || epoch < 1) return fail()
    const headers: Record<string, string> = { 'X-Panel-Epoch': String(epoch) }
    let path = './media/cameras/wall/mosaic'
    if (typeof target === 'string') {
      if (!validKey(target)) return fail()
      path = `./media/cameras/${target}/live`
    } else {
      if (!Array.isArray(target) || target.length !== 9 || new Set(target).size !== 9 || !target.every(validKey)) return fail()
      headers['X-Panel-Keys'] = target.join()
    }
    const open = () => fetch(path, {
      method: 'GET', mode: 'same-origin', cache: 'no-store', redirect: 'error',
      headers, signal,
    })
    let response = await open()
    // A just-aborted player may still be releasing the gateway's one slot.
    if (switching && !signal.aborted && !response.redirected && response.status === 503) {
      await response.body?.cancel()
      if (signal.aborted) return
      await new Promise<void>(resolve => setTimeout(resolve, 1000))
      if (signal.aborted || !visible()) return fail()
      response = await open()
    }
    if (response.redirected || response.status !== 200 || response.headers.get('content-type') !== 'application/octet-stream' || !response.body) return fail()
    if (signal.aborted) return
    const reader = response.body.getReader()
    let codecs = ''
    let buffer: SourceBuffer | undefined
    let started = false
    while (!signal.aborted) {
      const { value, done } = await reader.read()
      if (signal.aborted || done) return fail()
      let bytes = value
      if (!buffer) {
        // Only the codec line is framed. LF and the first MP4 bytes can
        // share a read, and the binary payload can itself contain LFs.
        const lf = bytes.indexOf(10)
        const count = lf < 0 ? bytes.length : lf
        if (codecs.length + count >= 96) return fail()
        codecs += String.fromCharCode(...bytes.subarray(0, count))
        if (lf < 0) continue
        if (!/^avc1\.[\da-f]{6}(,mp4a\.40\.\d{1,2})?$/i.test(codecs)) return fail()
        const type = `video/mp4; codecs="${codecs}"`
        if (!MediaSource.isTypeSupported(type)) return fail()
        const source = new MediaSource()
        source.addEventListener('sourceclose', fail, { signal })
        video.addEventListener('error', fail, { signal })
        video.muted = true
        url = URL.createObjectURL(source)
        video.src = url
        await once(source, 'sourceopen')
        if (signal.aborted) return
        buffer = source.addSourceBuffer(type)
        buffer.addEventListener('error', fail, { signal })
        bytes = bytes.subarray(count + 1)
      }

      // Never queue a second read or append. Even a coalesced fetch chunk
      // goes through MSE in bounded pieces, paced by actual playback.
      for (let i = 0; i < bytes.length; i += 262144) {
        const part = bytes.subarray(i, i + 262144)
        // Bound input even if MSE never produces a playable range.
        pending += part.length
        if (pending > 16 * 1024 * 1024) return fail()
        buffer.appendBuffer(part)
        await once(buffer, 'updateend')
        if (signal.aborted) return
        const ranges = buffer.buffered
        if (!ranges.length) continue
        if (!started) {
          started = true
          // HLS fragments need not start at timestamp zero.
          video.currentTime = ranges.start(0)
          void video.play().then(() => {
            if (!signal.aborted) watchPlayback()
          }, fail)
        }
        while (ranges.end(ranges.length - 1) - video.currentTime > 8) {
          await once(video, 'timeupdate')
          if (signal.aborted) return
        }
        if (video.currentTime - ranges.start(0) > 8) {
          buffer.remove(0, video.currentTime - 4)
          await once(buffer, 'updateend')
          if (signal.aborted) return
        }
      }
    }
  }

  // Allow a cold HA stream to publish its first complete HLS segment.
  timer = setTimeout(fail, 75_000)
  void stream().catch(fail)
}
