/**
 * A button acts on the handle seen at press time, never a replacement from a
 * newer model. The native click is the only submission, including on touch.
 * A press that sends something does nothing within `repeat` ms of the last one
 * that did, so a double tap cannot undo itself once the first tap has landed.
 */
export function devicePress(repeat = 0) {
  type Invoke = (() => void) | undefined
  let held: { target: EventTarget | null; invoke: Invoke; sends?: boolean } | undefined
  let origin: { pointer: number; x: number; y: number } | undefined
  let acted = -Infinity

  function cancel(event: Event) {
    // A new press can precede the previous button's blur.
    if (held && held.target === event.currentTarget) {
      held.invoke = undefined
      origin = undefined
    }
  }
  function press(event: PointerEvent, invoke: Invoke, sends = true) {
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    held = { target: event.currentTarget, invoke: sends && event.timeStamp - acted < repeat ? undefined : invoke, sends }
    origin = { pointer: event.pointerId, x: event.clientX, y: event.clientY }
  }
  /** True when this movement ended the press. */
  function move(event: PointerEvent) {
    if (origin?.pointer !== event.pointerId || Math.hypot(event.clientX - origin.x, event.clientY - origin.y) <= 10) return false
    cancel(event)
    return true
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
    const sends = held?.sends
    held = origin = undefined
    if (action && sends) acted = event.timeStamp
    action?.()
  }
  /** Something else on this control just acted, such as a slide. */
  const rest = (event: Event) => { acted = event.timeStamp }
  return { press, move, cancel, keyPress, invoke, rest }
}
