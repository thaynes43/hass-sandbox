/**
 * The gateway allows eight pending illustrations and replenishes its burst at
 * one new image per second. Reserve some burst capacity for Home. The shared
 * Photo loader still owns all fetch, timeout, retry and blob lifetimes.
 */
export type PosterQueue = (path: string, signal: globalThis.AbortSignal, load: () => Promise<boolean | void>, selected?: boolean) => void

// A sheet can close while its gateway work continues. Keep admission history
// across openings: another component instance must not mint a fresh burst.
export const moviePosters: PosterQueue = posterQueue()

export function posterQueue(now = () => performance.now()): PosterQueue {
  const waiting: { path: string; run: () => void }[] = []
  // A short history of successful revisions lets Back use the gateway cache
  // without spending another cold slot. No images survive in the queue.
  const recent: string[] = []
  let active = 0
  let credits = 8
  let since = now()
  let timer: ReturnType<typeof setTimeout> | undefined

  function next() {
    if (!waiting.length) {
      clearTimeout(timer)
      timer = undefined
      return
    }
    if (active >= 8) return
    const elapsed = Math.floor((now() - since) / 1000)
    since += elapsed * 1000
    credits = Math.min(8, credits + elapsed)
    const warm = waiting.findIndex(task => recent.includes(task.path))
    if (warm < 0 && !credits) {
      // Only arm a refill when a visible poster is actually waiting.
      timer ??= setTimeout(() => {
        timer = undefined
        next()
      }, 1000)
      return
    }
    if (warm < 0) credits--
    waiting.splice(Math.max(warm, 0), 1)[0].run()
    next()
  }

  return (path, signal, load, selected) => {
    if (signal.aborted) return
    function cancel() {
      waiting.splice(waiting.indexOf(task), 1)
      if (!waiting.length) next()
    }
    function run() {
      signal.removeEventListener('abort', cancel)
      active++
      void load().then(ok => {
        if (ok && !recent.includes(path)) {
          if (recent.length === 16) recent.shift()
          recent.push(path)
        }
      }).finally(() => {
        active--
        next()
      })
    }
    const task = { path, run }
    signal.addEventListener('abort', cancel, { once: true })
    // Selection gets the next free slot, never an extra fetch credit.
    if (selected) waiting.unshift(task)
    else waiting.push(task)
    next()
  }
}
