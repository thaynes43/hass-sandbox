import { beside, type Slide } from './carousel.ts'
import type { Entry } from './view-model.ts'

/** What the photo frame does for a hand on the picture. A photo is named, so a repeat never skips one. */
export type Playback = { op: 'show'; photo: string } | { op: 'pause'; paused: boolean } | { op: 'next' | 'previous' }

/** The most pixels the gateway draws for one photo: `_MAX_PIXELS` there. */
export const MAX_PIXELS = 800_000

/** The picture in device pixels, or the largest of its shape. The display enlarges only that one. */
export function photoSize(width: number, height: number, scale: number): string {
  const fit = Math.min(scale, Math.sqrt(MAX_PIXELS / (width * height)))
  const [w, h] = [width, height].map((side) => fit < scale ? Math.floor(side * fit) : Math.round(side * fit))
  return w > 9 && h > 9 ? `${w}x${h}` : ''
}

/**
 * What still has to be asked after `next`. A turn pauses the frame, so it replaces all that waits.
 * Play or pause replaces only another one: a turn that waits still goes first.
 */
export function photoQueue(waiting: Playback[], next: Playback): Playback[] {
  return [...(next.op === 'pause' ? waiting.filter(({ op }) => op !== 'pause') : []), next]
}

/**
 * The slides of one frame at the picture's size in device pixels. `at` is the photo `held` by the
 * reader while the frame has yet to report it, else the one on display. A long album is a window
 * around the display's photo: its ends are not neighbors, so a step over them has no slide.
 */
export function photoReel(entry: Entry, size: string, held?: string, near = true): { slides: Slide[]; at: number; ends: boolean } {
  const { photoRevision: shown = '', photoRail: rail } = entry
  const goal = held && rail?.photos.includes(held) ? held : shown
  const photos = rail && near ? rail.photos : [goal]
  const slides = photos.map((key) => ({ key, src: `./assets/frame/${key}-${size}` }))
  return { slides, at: photos.indexOf(goal), ends: !!rail && rail.of > photos.length }
}

/** The photo one step along, or nothing at the end of the window. */
export function photoStep({ slides, at, ends }: ReturnType<typeof photoReel>, step: number): string | undefined {
  return ends && !slides[at + step] ? undefined : beside(slides, at, step)?.key
}

/** "10 of 20", and the paused state. The place is the display's own, so a held photo adds its distance. */
export function photoPlace(entry: Entry, held: string | undefined, paused: boolean): string {
  const { photoRevision: shown = '', photoRail: rail } = entry
  const moved = rail && held && rail.photos.includes(held) ? rail.photos.indexOf(held) - rail.photos.indexOf(shown) : 0
  const place = rail && `${((rail.place - 1 + moved + rail.of) % rail.of) + 1} of ${rail.of}`
  return [place, paused && 'Paused'].filter(Boolean).join(' · ')
}

/**
 * Asks the frame. True once it reports the change. The gateway checks this display again, so a
 * display that may no longer act (`admitted` answers undefined) does not even ask.
 */
export async function playPhoto(body: Playback, admitted: () => number | undefined): Promise<boolean> {
  for (let attempt = 0; attempt < 3; attempt++) {
    const epoch = admitted()
    if (epoch === undefined) return false
    const response = await fetch('./assets/photo-settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Panel-Epoch': String(epoch) },
      mode: 'same-origin', redirect: 'error', cache: 'no-store', body: JSON.stringify(body),
      signal: globalThis.AbortSignal.timeout(9000),
    }).catch(() => null)
    // Another display is moving the frame. It answers within a moment.
    if (response?.status !== 429) return !!response?.ok
    await new Promise((resolve) => setTimeout(resolve, 1000))
  }
  return false
}

/** The frame among the readings of its group, when it has no photo to show. An unavailable one cannot be told apart. */
export function photoFrame(entries: readonly Entry[]): Entry | undefined {
  return entries.find((entry) => entry.state === 'playing' || entry.state === 'paused')
}
