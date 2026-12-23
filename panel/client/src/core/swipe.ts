/** A finger must travel this far sideways, and at least twice as far as it moved up or down. */
export const SWIPE_MIN_PX = 64

/**
 * What a finished touch means: 1 for the next text (a swipe left), -1 for the
 * previous one (a swipe right), 0 for a tap, a short drag or a mostly vertical
 * move, which is left to scroll the text.
 */
export function swipeStep(dx: number, dy: number): -1 | 0 | 1 {
  if (!Number.isFinite(dx) || !Number.isFinite(dy)) return 0
  if (Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) < 2 * Math.abs(dy)) return 0
  return dx < 0 ? 1 : -1
}
