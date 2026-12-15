/**
 * Chromium can send the click following touchend to a replacement button.
 * Only accept a pointer click on the button where that press started.
 * Keyboard and accessibility activation do not need a pointer.
 */
export function heldPress(button: HTMLButtonElement) {
  let pointer: number | null = null
  const reset = () => { pointer = null }
  const start = (event: PointerEvent) => {
    pointer = event.isPrimary && event.button === 0 && !button.disabled ? event.pointerId : null
  }
  const check = (event: MouseEvent) => {
    const armed = pointer !== null && (!('pointerId' in event) || event.pointerId === pointer)
    reset()
    if (event.detail !== 0 && !armed) {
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
