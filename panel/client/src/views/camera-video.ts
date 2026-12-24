export type CameraPhase = 'idle' | 'starting' | 'playing' | 'stalled' | 'failed'
const validKey = (key: unknown) => typeof key === 'string' && /^[\w-]{1,64}$/.test(key)
const visible = () => !document.hidden && document.visibilityState === 'visible'
// A picture that stands still for this long is said to have stalled, and the stills take over.
const playbackTimeout = 8000
// Cameras stay on screen for hours, so a stream that ends is opened again after these waits. Somebody
// stands in front of a single camera, which never waits longer than 10 seconds. The wall may wait 30.
const RETRY_MS = [2000, 5000, 10_000, 30_000]
const STEADY_MS = 60_000

// One view owns one request, one SourceBuffer and one object URL at a time. The
// parent keeps the still underneath until play() confirms playback.
export function playCamera(
  video: HTMLVideoElement, target: string | readonly string[], epoch: number,
  show: (state: CameraPhase, sound?: boolean) => void,
) {
  // Retain the exact admitted order even if the calling view replaces its list.
  const requested = Array.isArray(target) ? [...target] : target
  let attempt: AbortController
  let timer: ReturnType<typeof setTimeout>
  let done = false
  let tries = 0
  let seen = false

  function stop() {
    if (done) return
    done = true
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', stop)
    attempt.abort()
    show('idle')
  }

  function start() {
    if (!visible()) return stop()
    let since = Infinity
    attempt = new AbortController()
    show('starting')
    connect(video, requested, epoch, attempt.signal, (playing, sound) => {
      if (playing) {
        seen = true
        since = performance.now()
        return show('playing', sound)
      }
      attempt.abort()
      if (performance.now() - since >= STEADY_MS) tries = 0
      timer = setTimeout(start, RETRY_MS[Math.min(tries++, Array.isArray(target) ? 3 : 2)])
      show(seen ? 'stalled' : 'failed')
    })
  }

  if (!visible()) return () => {}
  document.addEventListener('visibilitychange', stop)
  video.muted = true
  start()
  return stop
}

function connect(
  video: HTMLVideoElement, target: string | readonly string[], epoch: number,
  signal: AbortSignal, report: (playing: boolean, sound?: boolean) => void,
) {
  let url = ''
  let codecs = ''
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
  const fail = () => { if (!signal.aborted) report(false) }

  function watchPlayback() {
    let last = video.currentTime
    if (!Number.isFinite(last) || last < 0) return fail()
    clearTimeout(timer)
    timer = setTimeout(fail, playbackTimeout)
    video.addEventListener('timeupdate', () => {
      const time = video.currentTime
      if (!Number.isFinite(time) || time < 0) return fail()
      if (time <= last || video.paused || video.ended || video.seeking) return
      last = time
      pending = 0
      clearTimeout(timer)
      timer = setTimeout(fail, playbackTimeout)
    }, { signal })
    report(true, codecs.includes(','))
  }

  // Every pause of the network or the display leaves the picture further behind, for hours.
  // What was never needed for half a minute is such a delay, so skip it.
  function follow(buffer: SourceBuffer) {
    let spare = Infinity
    let since = performance.now()
    video.addEventListener('timeupdate', () => {
      const ranges = buffer.buffered
      if (!ranges.length || video.seeking) return
      spare = Math.min(spare, ranges.end(ranges.length - 1) - video.currentTime)
      if (performance.now() - since < 30_000) return
      if (spare > 2) video.currentTime += spare - 1
      spare = Infinity
      since = performance.now()
    }, { signal })
  }

  // Only a tap turns the sound on. If the browser refuses it after a restart, play without.
  async function play() {
    try {
      await video.play()
    } catch (error) {
      if (signal.aborted || video.muted) throw error
      video.muted = true
      await video.play()
    }
    if (!signal.aborted) watchPlayback()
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
    const response = await fetch(path, {
      method: 'GET', mode: 'same-origin', cache: 'no-store', redirect: 'error',
      headers, signal,
    })
    if (response.redirected || response.status !== 200 || response.headers.get('content-type') !== 'application/octet-stream' || !response.body) return fail()
    if (signal.aborted) return
    const reader = response.body.getReader()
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
        url = URL.createObjectURL(source)
        video.src = url
        await once(source, 'sourceopen')
        if (signal.aborted) return
        buffer = source.addSourceBuffer(type)
        buffer.addEventListener('error', fail, { signal })
        follow(buffer)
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
          // HLS fragments need not start at timestamp zero. A camera's first picture can be ten
          // seconds old. The gateway says how much of the start is. A jump ends where the buffer does.
          const from = ranges.start(0) + Number(response.headers.get('x-panel-skip'))
          if (ranges.end(ranges.length - 1) < from) continue
          started = true
          video.currentTime = from
          void play().catch(fail)
        }
        while (ranges.end(ranges.length - 1) - video.currentTime > 8) {
          await once(video, 'timeupdate')
          if (signal.aborted) return
        }
        // A removal takes whole keyframe groups. Cutting into the one on screen freezes the
        // picture, and cameras send a keyframe every 5 seconds or less often. Stay well behind it.
        if (video.currentTime - ranges.start(0) > 24) {
          buffer.remove(0, video.currentTime - 12)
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
