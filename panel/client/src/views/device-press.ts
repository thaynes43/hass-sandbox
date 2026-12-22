/**
 * A button acts on the handle seen at press time, never a replacement from a
 * newer model. The native click is the only submission, including on touch.
 */
export function devicePress() {
  type Invoke = (() => void) | undefined
  let held: { target: EventTarget | null; invoke: Invoke } | undefined
  let origin: { pointer: number; x: number; y: number } | undefined

  function cancel(event: Event) {
    // A new press can precede the previous button's blur.
    if (held && held.target === event.currentTarget) {
      held.invoke = undefined
      origin = undefined
    }
  }
  function press(event: PointerEvent, invoke: Invoke) {
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    held = { target: event.currentTarget, invoke }
    origin = { pointer: event.pointerId, x: event.clientX, y: event.clientY }
  }
  function move(event: PointerEvent) {
    if (origin?.pointer === event.pointerId && Math.hypot(event.clientX - origin.x, event.clientY - origin.y) > 10) cancel(event)
  }
  function keyPress(event: KeyboardEvent, invoke: Invoke) {
    if (event.key === 'Escape') cancel(event)
    if (!event.isTrusted || (event.key !== 'Enter' && event.key !== ' ')) return
    if (event.repeat) event.preventDefault()
    else held = { target: event.currentTarget, invoke }
  }
  function invoke(event: MouseEvent, fallback: Invoke) {
    if (!event.isTrusted) return
    // Assistive technology can send a click without pointer or key events.
    const action = held?.target === event.currentTarget ? held.invoke : event.detail === 0 ? fallback : undefined
    held = origin = undefined
    action?.()
  }
  return { press, move, cancel, keyPress, invoke }
}
