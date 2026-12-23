import type { Slide } from './carousel.ts'
import { describe, type Countdown, type Entry } from './view-model.ts'

/** One countdown as a picture with its words: what Home's card needs. The sheet's own reading is in countdown-sheet.ts. */
export interface Scene extends Slide {
  readonly row: Countdown
}

/** The key names a countdown by its title, target and picture. */
export const sceneKey = ({ title, target, art }: Countdown): string => JSON.stringify([title, target, art])

/**
 * The countdowns in the reported order. A new reading or a new order keeps the scene on screen,
 * and a new picture replaces it. Twins show once.
 */
export function countdownScenes(rows: readonly Countdown[]): Scene[] {
  const scenes: Scene[] = []
  for (const row of rows) {
    const key = sceneKey(row)
    if (!scenes.some((scene) => scene.key === key)) scenes.push({ key, row, ...(row.art && { src: `./assets/art/${row.art}` }) })
  }
  return scenes
}

/** Every countdown of the entries that have a reading now. The view has checked each one already. */
export const listedCountdowns = (entries: readonly Entry[], now: number): Countdown[] =>
  entries.flatMap((entry) => describe(entry, now).tone === 'na' ? [] : entry.countdowns ?? [])

/** The scene to show: the one a reader turned to while it is listed, else the publisher's, else the first. */
export function sceneAt(scenes: readonly Scene[], held?: string): number {
  const at = scenes.findIndex(({ key }) => key === held)
  return at < 0 ? Math.max(scenes.findIndex(({ row }) => row.active), 0) : at
}
