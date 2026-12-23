import { levelAt } from '../core/music-rest.ts'
import type { volumeDrag } from '../core/music-volume.ts'
import { firstTouch, LATE_MS } from './device-press.ts'

type Drag = ReturnType<typeof volumeDrag>

/**
 * A slide whose code may still be on its way. The knob follows the finger from the first touch.
 * The steps wait, and are then done in order. A new slide replaces one that still waits, and
 * the steps of a slide are kept or dropped together.
 */
export function volumeTouch(
  load: () => Promise<Drag>, epoch: () => number | undefined, draw: (percent: number | null) => void, say: (text: string) => void,
) {
  let loaded = false
  let waits = false
  let landed = 0
  const touch = firstTouch(() => load().then(drag => {
    loaded = true
    return drag
  }), state => {
    waits = state === 'waiting'
    if (state === 'failed') draw(null)
    say(state === 'failed' ? 'Not sent · try again' : '')
  })
  return {
    /** When the level was given: at the lift, or at the landing of a slide that had to wait. */
    since: () => landed,
    lift() {
      if (loaded) landed = Date.now()
    },
    step(run: (drag: Drag) => void, begins = false) {
      if (begins) landed = Date.now()
      else if (!waits && !loaded) return
      const at = epoch()
      const from = landed
      void touch.press(run, () => at === epoch() && from === landed && Date.now() - from < LATE_MS)
    },
    follow(event: { buttons: number; clientX: number; currentTarget: Parameters<typeof levelAt>[0] }) {
      if (waits && event.buttons) draw(levelAt(event.currentTarget, event.clientX))
    },
  }
}
