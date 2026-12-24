import { fetchPicture } from './carousel.ts'
import { writable } from './store.ts'

/**
 * The pictures this display holds. Each is fetched once, decoded, and kept while it is wanted,
 * so a new category or page shows pictures that are already here and asks the gateway for
 * nothing. Home and the sheets share them: a poster or cover seen in one is ready in the other.
 */
export interface Print {
  /** An object URL, or empty while the gateway has no picture for this revision. */
  readonly src: string
  /** Kept so the browser keeps the picture ready: a new <img> with the same address draws at once. */
  readonly image?: unknown
}

const AT_ONCE = 4

/** Resolves without a picture when there is none, and rejects when asking again may help. */
export type LoadPoster = (revision: string, signal: AbortSignal) => Promise<Print>

/**
 * Keeps `keep` pictures, and more only while more are wanted. With `alone`, a picture that is refused
 * holds up no other: for the few of a carousel, which cannot flood the gateway.
 */
export function posterStore(load: LoadPoster, drop: (src: string) => void, keep = 60, alone = false) {
  const held = writable<ReadonlyMap<string, Print>>(new Map())
  const wants = new Map<object, readonly string[]>()
  const loading = new Map<string, AbortController>()
  const tries = new Map<string, number>()
  let paused = false

  // Whoever asked last is what the reader is looking at.
  const wanted = () => [...wants.values()].reverse().flat()

  function put(revision: string, print: Print) {
    const next = new Map(held.get()).set(revision, print)
    const needed = new Set(wanted())
    for (const [each, { src }] of next) {
      if (next.size <= keep) break
      if (needed.has(each)) continue
      next.delete(each)
      if (src) drop(src)
    }
    held.set(next)
  }

  function start() {
    if (paused) return
    for (const revision of wanted()) {
      if (loading.size >= AT_ONCE) return
      if (!held.get().has(revision) && !loading.has(revision)) void one(revision)
    }
  }

  async function one(revision: string) {
    const controller = new AbortController()
    loading.set(revision, controller)
    const limit = setTimeout(() => controller.abort(), 18_000)
    const print = await load(revision, controller.signal).catch(() => null)
    clearTimeout(limit)
    // Cleared while it was on its way.
    if (loading.get(revision) !== controller) return print?.src && drop(print.src)
    loading.delete(revision)
    // Its view was closed meanwhile, so the gateway had to refuse it. That says nothing about the pictures of the next view.
    if (!print && !wanted().includes(revision)) return start()
    put(revision, print ?? { src: '' })
    const retry = () => {
      if (!print) paused = false
      const next = new Map(held.get())
      if (!next.get(revision)?.src) next.delete(revision)
      held.set(next)
      start()
    }
    // Busy or away: everything waits, so a restart is not met with a flood. No picture: it may only be
    // late, so it is asked for soon at first and seldom after that.
    if (!print && !alone) {
      paused = true
      setTimeout(retry, 10_000)
    } else if (!print?.src) {
      const asks = (tries.get(revision) ?? 0) + 1
      tries.set(revision, asks)
      if (print && asks > 4) setTimeout(retry, 300_000)
      else if (alone && asks < 2) setTimeout(retry, 2000)
      else setTimeout(retry, 10_000)
    }
    start()
  }

  return {
    held,
    /** Replaces what this owner wants, most urgent first. An empty list lets go of it. */
    want(owner: object, revisions: readonly string[]) {
      wants.delete(owner)
      if (revisions.length) wants.set(owner, revisions)
      start()
    },
    /** A refused display keeps no picture. */
    clear() {
      for (const controller of loading.values()) controller.abort()
      loading.clear()
      for (const { src } of held.get().values()) if (src) drop(src)
      held.set(new Map())
    },
  }
}

/**
 * A store for one kind of picture, from one route of the gateway. Any larger than `bytes` counts as none.
 * Every picture name the house reports becomes an address only here, and only as one plain name below its route.
 */
export const pictures = (bytes: number, base = './assets/art/', keep?: number, alone?: boolean) => posterStore(async (revision, signal) => {
  const path = base + revision
  const src = /^\.\/assets\/[a-z]+\/[\w-]+$/.test(path) ? await fetchPicture(path, bytes, signal) : ''
  if (!src) return { src }
  const image = new Image()
  image.src = src
  try {
    await image.decode()
    return { src, image }
  } catch {
    URL.revokeObjectURL(src)
    return { src: '' }
  }
}, src => URL.revokeObjectURL(src), keep, alone)

/** Movie posters, covers and the countdowns' small pictures. Sixty of at most 64 KB: under 4 MB. */
export const posters = pictures(64_000)

/** The posters of `count` titles from `at`, in order. Titles without one are skipped. */
export function artOf(rows: readonly { readonly art?: string }[], at: number, count: number): string[] {
  return rows.slice(at, at + count).flatMap(({ art }) => art ?? [])
}
