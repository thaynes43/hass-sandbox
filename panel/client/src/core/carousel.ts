/** One picture of a carousel. A new key is a new slide, so name the picture and its words in it. */
export interface Slide {
  readonly key: string
  /** The gateway image to load, such as `./assets/art/<revision>`. Without one the words stand alone. */
  readonly src?: string
}

/** The slide `step` places from `at`, round the ends. A list of one has no other. */
export function beside<T extends Slide>(slides: readonly T[], at: number, step: number): T | undefined {
  const count = slides.length
  return count > 1 ? slides[(((at + step) % count) + count) % count] : undefined
}

/** The side a slide comes in from: 1 the right, as for the next one, -1 the left. */
export function sideOf(slides: readonly Slide[], from: string, to: string): 1 | -1 {
  const at = slides.findIndex(({ key }) => key === from)
  return at >= 0 && slides.length > 2 && beside(slides, at, -1)?.key === to ? -1 : 1
}

/** What a finished drag asks for: a fifth of the width, or a short quick flick. */
export function flung(dx: number, width: number, ms: number): -1 | 0 | 1 {
  const far = Math.abs(dx)
  if (!(far > width / 5 || (far > 24 && far > ms * 0.3))) return 0
  return dx < 0 ? 1 : -1
}

/**
 * One image from the gateway as an object URL the caller must revoke, or '' when it is not
 * to be had. Throws when the request failed or the gateway is busy, which a retry may cure.
 */
export async function fetchPicture(path: string, limit: number, signal: AbortSignal): Promise<string> {
  const response = await fetch(path, {
    signal, mode: 'same-origin', redirect: 'error', cache: 'no-store', headers: { 'X-Panel-Frame': '1' },
  })
  if (response.status === 429 || response.status === 503) throw new Error()
  if (!response.ok || response.headers.get('content-type') !== 'image/jpeg') return ''
  const image = await response.blob()
  signal.throwIfAborted()
  return image.size && image.size <= limit ? URL.createObjectURL(image) : ''
}
