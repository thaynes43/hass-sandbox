/**
 * Chromium can send the click following touchend to a replacement button.
 * Only accept a pointer click on the button where that press started.
 * Keyboard and accessibility activation do not need a pointer.
 */
export function heldPress(button: HTMLButtonElement) {
  let pointer: number | null = null
  const reset = (event: PointerEvent) => {
    if (event.pointerId === pointer) pointer = null
  }
  const start = (event: PointerEvent) => {
    if (event.isPrimary && event.button === 0 && !button.disabled) pointer = event.pointerId
  }
  const check = (event: MouseEvent) => {
    if (event.detail === 0) return
    const armed = pointer !== null && (!('pointerId' in event) || event.pointerId === pointer)
    if (armed) pointer = null
    else {
      event.preventDefault()
      event.stopImmediatePropagation()
    }
  }
  button.addEventListener('pointerdown', start)
  button.addEventListener('pointercancel', reset)
  button.addEventListener('click', check, true)
  return {
    destroy() {
      button.removeEventListener('pointerdown', start)
      button.removeEventListener('pointercancel', reset)
      button.removeEventListener('click', check, true)
    },
  }
}
