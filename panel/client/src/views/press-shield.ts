import { OPENING_MS } from '../core/opening.ts'

let shield: HTMLElement | undefined
let holders = 0

const swallow = (event: Event) => {
  // A touch that already scrolls cannot be cancelled, and trying it is an error in the console.
  if (event.cancelable) event.preventDefault()
  event.stopImmediatePropagation()
}

/**
 * Covers the page, so a press reaches no control under it and takes no focus. All callers
 * share one shield, and it goes when the last of them has called what it got back.
 */
export function cover(): () => void {
  if (!holders++) {
    shield = document.createElement('div')
    shield.className = 'sheet-exit'
    shield.setAttribute('aria-hidden', 'true')
    for (const type of ['pointerdown', 'touchstart', 'click']) shield.addEventListener(type, swallow, { passive: false })
    document.body.append(shield)
  }
  let held = true
  return () => {
    if (!held) return
    held = false
    if (!--holders) shield?.remove()
  }
}

/**
 * Covers a sheet while it opens. A hidden page has slow timers and nobody pressing it,
 * so there the shield goes at once instead of waiting for the return.
 */
export function coverOpening(): () => void {
  if (document.hidden) return () => {}
  const release = cover()
  const timer = setTimeout(end, OPENING_MS)
  document.addEventListener('visibilitychange', hidden)
  function hidden() { if (document.hidden) end() }
  function end() {
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', hidden)
    release()
  }
  return end
}
