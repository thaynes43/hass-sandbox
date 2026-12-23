import { fetchPicture } from './carousel.ts'
import { writable } from './store.ts'

/**
 * The movie posters this display holds. Each is fetched once, decoded, and kept while it is
 * wanted, so a new category or page shows pictures that are already here and asks the gateway
 * for nothing. Home and the sheet share them: a poster seen in one is ready in the other.
 */
export interface Print {
  /** An object URL, or empty while the gateway has no picture for this revision. */
  readonly src: string
  /** Kept so the browser keeps the picture ready: a new <img> with the same address draws at once. */
  readonly image?: unknown
}

/** At most 48 KB each, so a full store is under 3 MB. */
const KEEP = 60
const AT_ONCE = 4

/** Resolves without a picture when there is none, and rejects when asking again may help. */
export type LoadPoster = (revision: string, signal: AbortSignal) => Promise<Print>

export function posterStore(load: LoadPoster, drop: (src: string) => void) {
  const held = writable<ReadonlyMap<string, Print>>(new Map())
  const wants = new Map<object, readonly string[]>()
  const loading = new Map<string, AbortController>()
  const again = new Set<string>()
  let pause: ReturnType<typeof setTimeout> | undefined
  let refusals = 0

  // Whoever asked last is what the reader is looking at.
  const wanted = () => [...wants.values()].reverse().flat()

  function put(revision: string, print: Print) {
    const next = new Map(held.get()).set(revision, print)
    const keep = new Set(wanted())
    for (const [each, { src }] of next) {
      if (next.size <= KEEP) break
      if (keep.has(each)) continue
      next.delete(each)
      if (src) drop(src)
    }
    held.set(next)
  }

  function forget(revisions: Iterable<string>) {
    const next = new Map(held.get())
    for (const each of revisions) if (!next.get(each)?.src) next.delete(each)
    held.set(next)
    start()
  }

  function start() {
    if (pause) return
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
    put(revision, print ?? { src: '' })
    if (print) {
      refusals = 0
      if (!print.src) setTimeout(() => forget([revision]), 300_000)
    } else {
      // Busy, or away. Everything waits, longer each time, so a restart is not met with a flood.
      again.add(revision)
      pause ??= setTimeout(() => {
        pause = undefined
        const missed = [...again]
        again.clear()
        forget(missed)
      }, Math.min(30_000, 1000 * 2 ** refusals++))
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

export const posters = posterStore(async (revision, signal) => {
  const src = await fetchPicture('./assets/art/' + revision, 48_000, signal)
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
}, src => URL.revokeObjectURL(src))

/** The posters of `count` titles from `at`, in order. Titles without one are skipped. */
export function artOf(rows: readonly { readonly art?: string }[], at: number, count: number): string[] {
  return rows.slice(at, at + count).flatMap(({ art }) => art ?? [])
}
